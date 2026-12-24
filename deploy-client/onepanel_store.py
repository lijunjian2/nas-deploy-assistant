"""1Panel 应用商店接入：从 1Panel-dev/appstore 拉取应用目录，解析模板并适配为可独立运行的 Compose。

工作方式：
1. 通过 GitHub API（自动加速）读取仓库文件树，得到全部应用 key、版本目录、配置文件清单，缓存到本地；
2. 并发抓取各应用根目录 data.yml（名称、简介、分类标签、官网/仓库地址），缓存 12 小时；
3. 选中应用时按需读取 ``apps/<key>/<version>/docker-compose.yml`` 与 ``data.yml``（表单字段），
   把 1Panel 专有的 ``${CONTAINER_NAME}``、``${PANEL_APP_PORT_*}``、``${PANEL_DB_*}`` 等变量
   替换为当前 NAS 可直接运行的值；需要 MySQL / PostgreSQL / Redis 的应用会自动附带数据库容器；
4. 生成的 Compose 交由 ``app_store.install_app`` 走统一的一键安装、AI 修复与健康检查流程。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import net_accel
import yaml_mini
from deploy_engine import DeployError, LogFn

REPO = "1Panel-dev/appstore"
BRANCH = "dev"

# GitHub API 走加速站（gh-proxy 支持 api.github.com 透传），直连作为兜底
TREE_API_BASES = (
    "https://gh-proxy.com/https://api.github.com",
    "https://api.github.com",
)
RAW_BASES = (
    "https://gh-proxy.com/https://raw.githubusercontent.com",
    "https://ghproxy.net/https://raw.githubusercontent.com",
    "https://gh-proxy.com/https://raw.githubusercontent.com",
    "https://raw.githubusercontent.com",
)
RAW_BASES = tuple(dict.fromkeys(RAW_BASES))

TREE_FILE = "onepanel_tree.json"
META_FILE = "onepanel_meta.json"
TREE_TTL = 6 * 3600.0
META_TTL = 12 * 3600.0
MAX_DATA_FILE = 128 * 1024
MAX_SYNC_FILES = 512

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")

DB_VARS = {
    "PANEL_DB_HOST", "PANEL_DB_PORT", "PANEL_DB_NAME", "PANEL_DB_USER",
    "PANEL_DB_USER_PASSWORD", "PANEL_DB_ROOT_USER", "PANEL_DB_ROOT_PASSWORD", "PANEL_DB_TYPE",
}
REDIS_VARS = {"PANEL_REDIS_HOST", "PANEL_REDIS_PORT", "PANEL_REDIS_ROOT_PASSWORD"}
DIALECTS = ("mysql", "mariadb", "postgresql", "postgres")
# 非 HTTP 的常见端口：主端口是这些时用 TCP 探活，避免空等 60 秒 HTTP 超时
NON_HTTP_PORTS = {
    22, 25, 110, 143, 465, 587, 993, 995, 1883, 2181, 2375, 2376, 3306, 5432, 5672,
    6379, 9092, 9200, 9300, 11211, 27017, 4369, 5671, 15672, 27000,
}
# 这些变量缺失说明模板依赖 1Panel 的特殊运行环境 / 本地构建，无法直接独立运行
HARD_UNSUPPORTED_VARS = {"IMAGE", "IMAGE_NAME", "CODE_DIR", "APP_PORT", "PANEL_WEBSITE_DIR", "BUILD_CONTEXT"}
AUTO_VARS = {
    "TIME_ZONE": "Asia/Shanghai",
    "TZ": "Asia/Shanghai",
    "PANEL_LANGUAGE": "zh",
}
_DETAIL_CACHE: dict[tuple, dict] = {}


# ---------------------------------------------------------------------------
# 本地缓存文件
# ---------------------------------------------------------------------------

def _read_json(name: str) -> dict:
    path = net_accel.cache_dir() / name
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(name: str, data: dict) -> None:
    path = net_accel.cache_dir() / name
    try:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 远端读取
# ---------------------------------------------------------------------------

def _raw_bases() -> list[str]:
    try:
        return net_accel.ordered_bases("github_raw", RAW_BASES, probe_path="/", timeout=2.0)
    except Exception:
        return list(RAW_BASES)


def _fetch_raw_text(rel_path: str, timeout: float = 7.0, max_bytes: int = 1024 * 1024) -> str:
    """读取 appstore 仓库内的 raw 文件：多个加速线路并发取最快成功的一条。"""
    bases = _raw_bases()
    urls = [f"{base}/{REPO}/{BRANCH}/{rel_path}" for base in bases[:3]]
    try:
        data, _ = net_accel.race_get(urls, timeout=timeout, max_bytes=max_bytes)
        return data.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - 全部线路失败
        raise DeployError(f"读取 1Panel 应用商店文件失败（{rel_path}）：{exc}") from exc


def _fetch_raw_bytes(rel_path: str, timeout: float = 10.0, max_bytes: int = MAX_DATA_FILE) -> bytes:
    bases = _raw_bases()
    urls = [f"{base}/{REPO}/{BRANCH}/{rel_path}" for base in bases[:3]]
    try:
        data, _ = net_accel.race_get(urls, timeout=timeout, max_bytes=max_bytes)
        return data
    except Exception as exc:  # noqa: BLE001
        raise DeployError(f"读取 1Panel 应用商店文件失败（{rel_path}）：{exc}") from exc


def _fetch_tree(force: bool = False) -> dict:
    cached = _read_json(TREE_FILE)
    now = time.time()
    if cached and not force and now - float(cached.get("fetched_at") or 0) < TREE_TTL:
        return cached
    urls = [f"{base}/repos/{REPO}/git/trees/{BRANCH}?recursive=1" for base in TREE_API_BASES]
    try:
        data, _ = net_accel.race_get(urls, timeout=18.0, max_bytes=8 * 1024 * 1024)
        payload = json.loads(data.decode("utf-8", "replace"))
        entries = []
        for item in payload.get("tree") or []:
            path = str(item.get("path") or "")
            if not path.startswith("apps/"):
                continue
            entries.append([path, str(item.get("type") or ""), int(item.get("size") or 0)])
        if not entries:
            raise ValueError("仓库文件树为空")
        result = {"fetched_at": now, "sha": payload.get("sha") or "", "entries": entries}
        _write_json(TREE_FILE, result)
        return result
    except Exception as exc:  # noqa: BLE001
        if cached and cached.get("entries"):
            return cached
        raise DeployError(f"获取 1Panel 应用商店仓库目录失败：{exc}") from exc


# ---------------------------------------------------------------------------
# 文件树解析
# ---------------------------------------------------------------------------

def _version_key(version: str) -> tuple:
    nums = [int(x) for x in re.findall(r"\d+", version)]
    return (nums, version)


def _preferred_version(versions: list[str]) -> str:
    if not versions:
        return ""
    numeric = [v for v in versions if re.match(r"^\d", v)]
    if numeric:
        return max(numeric, key=_version_key)
    for pref in ("latest", "stable", "master", "server"):
        if pref in versions:
            return pref
    return sorted(versions)[-1]


def parse_tree(entries: list) -> dict[str, dict]:
    """把 [path, type, size] 列表整理为 {key: {versions: {ver: {...}}}}。"""
    apps: dict[str, dict] = {}
    for item in entries:
        path, typ, size = item[0], item[1], int(item[2] or 0)
        parts = str(path).split("/")
        if len(parts) < 3 or parts[0] != "apps" or not parts[1]:
            continue
        key = parts[1]
        info = apps.setdefault(key, {"key": key, "versions": {}, "root_files": {}})
        if len(parts) == 3:
            if typ == "tree":
                info["versions"].setdefault(parts[2], {"files": set(), "all_files": set(), "data": []})
            else:
                info["root_files"][parts[2]] = size
            continue
        ver = info["versions"].get(parts[2])
        if ver is None:
            continue
        rel = "/".join(parts[3:])
        if typ == "tree":
            ver["all_files"].add(rel)
        else:
            ver["all_files"].add(rel)
            if len(parts) == 4:
                ver["files"].add(parts[3])
            elif parts[3] == "data" and len(parts) >= 5:
                if parts[-1] != ".gitkeep" and size <= MAX_DATA_FILE:
                    ver["data"].append([rel[len("data/"):], size])
    return apps


def _load_index(force: bool = False) -> dict[str, dict]:
    tree = _fetch_tree(force=force)
    return parse_tree(tree.get("entries") or [])


# ---------------------------------------------------------------------------
# 元数据同步
# ---------------------------------------------------------------------------

def _field_label(raw: Any, fallback: str = "") -> str:
    if isinstance(raw, dict):
        for k in ("zh", "zh-Hans", "zh-hant", "en"):
            val = raw.get(k)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for val in raw.values():
            if isinstance(val, str) and val.strip():
                return val.strip()
        return fallback
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return fallback


def parse_root_meta(text: str) -> dict:
    """解析应用根目录 data.yml，得到展示用元数据。"""
    data = yaml_mini.load(text or "")
    if not isinstance(data, dict):
        return {}
    ap = data.get("additionalProperties")
    ap = ap if isinstance(ap, dict) else {}
    tags_raw = data.get("tags")
    if not isinstance(tags_raw, list):
        tags_raw = ap.get("tags") if isinstance(ap.get("tags"), list) else []
    tags: list[str] = []
    for item in tags_raw[:8]:
        s = str(item).strip()
        if s and s not in tags:
            tags.append(s)
    desc = (
        str(ap.get("shortDescZh") or "").strip()
        or _field_label(ap.get("description"), "")
        or str(data.get("description") or data.get("title") or "").strip()
    )
    github = str(ap.get("github") or "").strip()
    if github.startswith("http://"):
        github = "https://" + github[len("http://"):]
    return {
        "name": str(data.get("name") or ap.get("name") or "").strip(),
        "short": desc,
        "title": str(data.get("title") or "").strip(),
        "tags": tags,
        "github": github,
        "website": str(ap.get("website") or "").strip(),
        "document": str(ap.get("document") or "").strip(),
        "type": str(ap.get("type") or "").strip(),
        "archs": [str(x) for x in (ap.get("architectures") or []) if x] if isinstance(ap.get("architectures"), list) else [],
    }


def _pretty_name(key: str) -> str:
    return " ".join(p.capitalize() if p.islower() and len(p) > 3 else p for p in re.split(r"[-_]", key) if p)


def sync_store(force: bool = False, workers: int = 16) -> dict:
    """同步 1Panel 应用商店目录：返回全部应用及展示元数据（带本地缓存）。"""
    started = time.perf_counter()
    apps = _load_index(force=force)
    cache = _read_json(META_FILE)
    meta: dict = cache.get("apps") if isinstance(cache.get("apps"), dict) else {}
    now = time.time()
    fresh = (not force) and (now - float(cache.get("synced_at") or 0) < META_TTL)
    if fresh:
        pending = [k for k in apps if not isinstance(meta.get(k), dict) or not meta[k].get("name")]
    else:
        pending = list(apps.keys())
    pending = pending[:MAX_SYNC_FILES]
    fetched_ok = 0
    failed: list[str] = []
    if pending:
        def job(key: str):
            try:
                text = _fetch_raw_text(f"apps/{key}/data.yml", timeout=6.0)
                parsed = parse_root_meta(text)
                if not parsed.get("name"):
                    parsed["name"] = _pretty_name(key)
                return key, parsed
            except Exception:  # noqa: BLE001
                return key, None

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = [pool.submit(job, key) for key in pending]
            for fut in as_completed(futures):
                try:
                    key, parsed = fut.result()
                except Exception:  # noqa: BLE001
                    continue
                if parsed is None:
                    failed.append(key)
                else:
                    meta[key] = parsed
                    fetched_ok += 1
        if not failed:
            cache["synced_at"] = time.time()
        elif not cache.get("synced_at"):
            cache["synced_at"] = time.time() - META_TTL / 2
        cache["apps"] = meta
        _write_json(META_FILE, cache)

    items: list[dict] = []
    loaded = 0
    for key in sorted(apps.keys()):
        info = apps[key]
        versions = sorted(info["versions"].keys(), key=_version_key)
        preferred = _preferred_version(versions)
        m = meta.get(key) if isinstance(meta.get(key), dict) else {}
        has_meta = bool(m.get("name"))
        if has_meta:
            loaded += 1
        name = m.get("name") or _pretty_name(key)
        tags = m.get("tags") or []
        items.append({
            "id": key,
            "key": key,
            "source": "onepanel",
            "name": name,
            "desc": m.get("short") or m.get("title") or "",
            "tags": tags,
            "category": tags[0] if tags else "其他",
            "version": preferred,
            "versions": versions,
            "github": m.get("github") or f"https://github.com/{REPO}/tree/{BRANCH}/apps/{key}",
            "website": m.get("website") or "",
            "document": m.get("document") or "",
            "has_meta": has_meta,
        })
    items.sort(key=lambda x: (0 if x["has_meta"] else 1, x["name"].lower()))
    return {
        "items": items,
        "total": len(items),
        "meta_loaded": loaded,
        "fetched": fetched_ok,
        "failed": len(failed),
        "cached": fetched_ok == 0,
        "elapsed_ms": round((time.perf_counter() - started) * 1000),
        "accel": net_accel.last_rank("github_raw"),
    }


# ---------------------------------------------------------------------------
# 应用模板与表单解析
# ---------------------------------------------------------------------------

def parse_form_fields(text: str) -> list[dict]:
    data = yaml_mini.load(text or "")
    ap = data.get("additionalProperties") if isinstance(data, dict) else None
    raw = ap.get("formFields") if isinstance(ap, dict) else None
    if not isinstance(raw, list):
        return []
    fields: list[dict] = []

    def add(entry: Any) -> None:
        if not isinstance(entry, dict):
            return
        env_key = str(entry.get("envKey") or "").strip()
        if not env_key:
            return
        values = []
        for v in entry.get("values") or []:
            if isinstance(v, dict):
                values.append({"label": str(v.get("label") or v.get("value") or ""), "value": str(v.get("value") or "")})
        # 保持 yaml 解析到的顶层标签，便于后续扩展
        values = [v for v in values if v["value"]]
        fields.append({
            "envKey": env_key,
            "label": str(entry.get("labelZh") or "").strip() or _field_label(entry.get("label"), env_key),
            "labelEn": str(entry.get("labelEn") or "").strip(),
            "type": str(entry.get("type") or "text").strip(),
            "default": "" if entry.get("default") is None else str(entry.get("default")).strip(),
            "required": yaml_mini.truthy(entry.get("required")),
            "random": yaml_mini.truthy(entry.get("random")),
            "rule": str(entry.get("rule") or ""),
            "values": values,
        })

    for item in raw:
        if not isinstance(item, dict):
            continue
        add(item)
        child = item.get("child")
        if isinstance(child, dict) and child.get("envKey"):
            # 联动子字段：继承 apps 选项，但不要和父字段共用 envKey
            add(child)
        child2 = item.get("child2")
        if isinstance(child2, dict) and child2.get("envKey"):
            add(child2)
    return fields


def _field_map(fields: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in fields:
        out.setdefault(f["envKey"], f)
    return out


def _template_vars(template: str) -> set[str]:
    text = template or ""
    names = set(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)", text))
    names |= set(re.findall(r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)", text))
    return names


def derive_secret(key: str, name: str, length: int = 16) -> str:
    """为随机密码类字段生成稳定口令：重装同一应用时沿用，避免破坏已有数据卷。"""
    digest = hashlib.sha256(f"1panel|{key}|{name}".encode("utf-8")).digest()
    return base64.b32encode(digest).decode("ascii").rstrip("=")[:length]


def _normalize_dialect(value: str) -> str:
    v = (value or "").strip().lower()
    if v in ("postgres", "postgresql", "pgsql"):
        return "postgresql"
    if v == "mariadb":
        return "mariadb"
    if v == "mysql":
        return "mysql"
    return ""


def _detect_dialect(template: str, fieldmap: dict[str, dict]) -> str:
    ftype = fieldmap.get("PANEL_DB_TYPE")
    if ftype:
        for cand in (ftype.get("default"),) + tuple(v.get("value", "") for v in ftype.get("values") or []):
            d = _normalize_dialect(cand)
            if d:
                return d
    if re.search(r"postgres(?:ql)?://", template or ""):
        return "postgresql"
    if re.search(r"mysql://", template or ""):
        return "mysql"
    m = re.search(
        r"(?:DB_TYPE|DB_CONNECTION|DB_DIALECT|database__type|DATABASE_TYPE|TYPE)\s*[:=]\s*['\"]?(mysql|mariadb|postgres(?:ql)?)\b",
        template or "", re.I,
    )
    if m:
        return _normalize_dialect(m.group(1)) or "mysql"
    return "mysql"


def _detect_host_net(template: str) -> bool:
    return bool(re.search(r"^\s+network_mode:\s*['\"]?host['\"]?\s*$", template or "", re.M))


def _target_port_for(template: str, env_key: str) -> int:
    pat = re.compile(r"\$\{" + re.escape(env_key) + r"(?::-[^}]*)?\}\s*:\s*(\d{2,5})")
    m = pat.search(template or "")
    return int(m.group(1)) if m else 0


def _unsupported_reason(template: str, fields: list[dict], fieldmap: dict[str, dict], refs: set[str]) -> str:
    if not template or "services:" not in template:
        return "未找到可用的 Compose 模板"
    if re.search(r"^\s+build:\s*(\S.*)?$", template, re.M):
        return "该应用需要本地 Dockerfile 构建镜像，暂不支持一键安装"
    if re.search(r"^\s+extends:\s*\S", template, re.M):
        return "该应用模板使用 extends 引用外部文件，暂不支持一键安装"
    for var in sorted(HARD_UNSUPPORTED_VARS & refs):
        if var not in fieldmap or not fieldmap[var].get("default"):
            return "该应用模板依赖 1Panel 运行环境变量，无法直接独立运行"
    if not re.search(r"^\s+image:\s*\S", template, re.M) and not re.search(r"^\s+build:", template, re.M):
        return "模板中未找到可用的镜像定义"
    return ""


def _port_fields(fields: list[dict]) -> list[dict]:
    ports = []
    for f in fields:
        if f["type"] == "number" and re.match(r"^PANEL_APP_PORT_[A-Z0-9_]+$", f["envKey"]):
            try:
                default = int(str(f["default"]).strip() or 0)
            except ValueError:
                default = 0
            if 1 <= default <= 65535:
                ports.append({
                    "envKey": f["envKey"],
                    "label": f["label"] or f["envKey"].replace("PANEL_APP_PORT_", ""),
                    "default": default,
                })
    return ports


def _primary_port_info(ports: list[dict], template: str) -> dict:
    if not ports:
        return {"envKey": "", "port": 0, "target": 0, "scheme": "http"}
    by_key = {p["envKey"]: p for p in ports}
    chosen = by_key.get("PANEL_APP_PORT_HTTP") or by_key.get("PANEL_APP_PORT_HTTPS") or ports[0]
    target = _target_port_for(template, chosen["envKey"])
    scheme = "https" if chosen["envKey"].endswith("_HTTPS") or target == 443 else "http"
    return {"envKey": chosen["envKey"], "port": chosen["default"], "target": target, "scheme": scheme}


def _readiness_for(primary: dict, template: str, host_net: bool) -> str:
    if not primary["port"]:
        return "none"
    key = primary["envKey"]
    if re.search(r"\$\{" + re.escape(key) + r"(?::-[^}]*)?\}[^\n]*/udp", template or ""):
        return "none"
    if primary["target"] in NON_HTTP_PORTS:
        return "tcp"
    if key.endswith("_HTTP") and not host_net:
        return "http"
    if key.endswith("_HTTPS"):
        return "tcp"
    if host_net:
        return "tcp"
    return "tcp"


def _secret_field(field: dict) -> bool:
    """随机密码类字段：可自动生成并保持稳定（重装不破坏既有数据卷）。"""
    if field.get("random"):
        return True
    if field.get("type") == "password":
        return True
    return "PASSWORD" in field["envKey"].upper()


def _input_secret_field(field: dict | None, env_key: str) -> bool:
    if field is not None:
        if field.get("type") == "password":
            return True
        env_key = field["envKey"]
    up = env_key.upper()
    return any(tok in up for tok in ("PASSWORD", "SECRET", "TOKEN", "API_KEY", "APIKEY", "PRIVATE_KEY"))


def _quote_dq(value: str) -> str:
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def _svc(name: str, props: list[str]) -> str:
    out = [f"  {name}:"]
    out.extend("    " + p for p in props)
    return "\n".join(out)


def _service_network_names(template: str) -> list[str]:
    """模板中服务级 networks 引用的网络名（去重保序，通常只有 1panel-network）。"""
    names: list[str] = []
    for m in re.finditer(r"^[ \t]+networks:\s*\n((?:[ \t]+-\s+[A-Za-z0-9_.-]+\s*\n?)+)",
                         template or "", re.M):
        for item in re.finditer(r"-\s+([A-Za-z0-9_.-]+)", m.group(1)):
            name = item.group(1)
            if name not in names:
                names.append(name)
    return names


def _plan_sidecars(key: str, template: str, fieldmap: dict[str, dict], refs: set[str]) -> dict:
    """规划随附的数据库 / Redis 容器，并返回对应的变量取值。"""
    plan: dict[str, Any] = {"vars": {}, "services": [], "notes": [], "list": [], "secrets": [], "deps": []}
    nets = _service_network_names(template)
    net_props: list[str] = []
    if nets:
        net_props = ["networks:"] + [f"  - {n}" for n in nets]

    def val(env_name: str, fallback: str) -> str:
        f = fieldmap.get(env_name)
        if f and f.get("default"):
            return f["default"]
        return fallback

    if refs & DB_VARS:
        dialect = _detect_dialect(template, fieldmap)
        ftype = fieldmap.get("PANEL_DB_TYPE")
        type_value = ""
        if ftype:
            type_value = (ftype.get("default") or "").strip()
            if not _normalize_dialect(type_value) and ftype.get("values"):
                type_value = ftype["values"][0].get("value", "")
        if not type_value:
            type_value = "postgresql" if dialect == "postgresql" else dialect
        port = 5432 if dialect == "postgresql" else 3306

        db_name = val("PANEL_DB_NAME", "appdb")
        db_user = val("PANEL_DB_USER", "appuser")
        f_pw = (fieldmap.get("PANEL_DB_USER_PASSWORD") or {}).get("default") or ""
        db_pass = f_pw or derive_secret(key, "PANEL_DB_USER_PASSWORD")
        if not f_pw:
            plan["secrets"].append({"envKey": "PANEL_DB_USER_PASSWORD", "label": "数据库密码", "value": db_pass})
        f_root = (fieldmap.get("PANEL_DB_ROOT_PASSWORD") or {}).get("default") or ""
        root_pass = f_root or derive_secret(key, "PANEL_DB_ROOT_PASSWORD")
        if not f_root:
            plan["secrets"].append({"envKey": "PANEL_DB_ROOT_PASSWORD", "label": "数据库 root 密码", "value": root_pass})
        root_user = val("PANEL_DB_ROOT_USER", "root" if dialect in ("mysql", "mariadb") else "postgres")
        plan["vars"].update({
            "PANEL_DB_HOST": "panel-db",
            "PANEL_DB_PORT": str(port),
            "PANEL_DB_TYPE": type_value,
            "PANEL_DB_NAME": db_name,
            "PANEL_DB_USER": db_user,
            "PANEL_DB_USER_PASSWORD": db_pass,
            # 少数应用（如 miniflux）模板使用 PANEL_DB_PASSWORD 指代同一数据库用户密码
            "PANEL_DB_PASSWORD": db_pass,
            "PANEL_DB_ROOT_USER": root_user,
            "PANEL_DB_ROOT_PASSWORD": root_pass,
        })
        if dialect in ("mysql", "mariadb"):
            if dialect == "mysql":
                image, prefix, label = "mysql:8.4", "MYSQL", "MySQL 8.4"
            else:
                image, prefix, label = "mariadb:11", "MARIADB", "MariaDB 11"
            props = [
                f"image: {image}",
                "container_name: {cname}-db",
                "restart: unless-stopped",
                "command: --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci",
                "environment:",
                f"  {prefix}_ROOT_PASSWORD: {_quote_dq(root_pass)}",
                f"  {prefix}_DATABASE: {_quote_dq(db_name)}",
                f"  {prefix}_USER: {_quote_dq(db_user)}",
                f"  {prefix}_PASSWORD: {_quote_dq(db_pass)}",
                "  TZ: Asia/Shanghai",
                "volumes:",
                "  - ./data/panel-db:/var/lib/mysql",
            ] + net_props
            plan["services"].append(_svc("panel-db", props))
            plan["list"].append(f"{label} · 随附数据库 panel-db")
            plan["deps"].append("panel-db")
        else:
            props = [
                "image: postgres:16-alpine",
                "container_name: {cname}-db",
                "restart: unless-stopped",
                "environment:",
                f"  POSTGRES_USER: {_quote_dq(db_user)}",
                f"  POSTGRES_PASSWORD: {_quote_dq(db_pass)}",
                f"  POSTGRES_DB: {_quote_dq(db_name)}",
                "  TZ: Asia/Shanghai",
                "volumes:",
                "  - ./data/panel-db:/var/lib/postgresql/data",
            ] + net_props
            plan["services"].append(_svc("panel-db", props))
            plan["list"].append("PostgreSQL 16 · 随附数据库 panel-db")
            plan["deps"].append("panel-db")

    if "PANEL_REDIS_HOST" in refs or "PANEL_REDIS_PORT" in refs:
        rf = fieldmap.get("PANEL_REDIS_ROOT_PASSWORD")
        auth = "PANEL_REDIS_ROOT_PASSWORD" in refs
        redis_pw = ""
        if auth:
            f_rp = (rf.get("default") if rf else "") or ""
            redis_pw = f_rp or derive_secret(key, "PANEL_REDIS_ROOT_PASSWORD")
            if not f_rp:
                plan["secrets"].append({"envKey": "PANEL_REDIS_ROOT_PASSWORD", "label": "Redis 密码", "value": redis_pw})
        rport = (fieldmap.get("PANEL_REDIS_PORT") or {}).get("default") or "6379"
        plan["vars"].update({
            "PANEL_REDIS_HOST": "panel-redis",
            "PANEL_REDIS_PORT": str(rport),
            "PANEL_REDIS_ROOT_PASSWORD": redis_pw,
        })
        cmd = '["redis-server", "--appendonly", "yes"'
        if auth and redis_pw:
            cmd += f', "--requirepass", "{redis_pw}"'
        cmd += "]"
        props = [
            "image: redis:7-alpine",
            "container_name: {cname}-redis",
            "restart: unless-stopped",
            f"command: {cmd}",
            "volumes:",
            "  - ./data/panel-redis:/data",
        ] + net_props
        plan["services"].append(_svc("panel-redis", props))
        plan["list"].append("Redis 7 · 随附缓存 panel-redis")
        plan["deps"].append("panel-redis")
    return plan


def _yaml_escape_dq(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


# ---------------------------------------------------------------------------
# 详情（供界面展示与收集参数）
# ---------------------------------------------------------------------------

def app_detail(key: str, version: str = "", force: bool = False) -> dict:
    """读取应用某个版本的模板与表单，返回界面所需的端口、必填参数、随附组件与不支持原因。"""
    key = (key or "").strip().lower()
    if not KEY_RE.fullmatch(key):
        raise DeployError(f"应用标识不合法：{key}")
    apps = _load_index()
    info = apps.get(key)
    if not info:
        raise DeployError(f"1Panel 应用商店中未找到应用：{key}")
    versions = sorted(info["versions"].keys(), key=_version_key)
    ver = (version or "").strip() or _preferred_version(versions)
    if ver not in info["versions"]:
        raise DeployError(f"应用 {key} 不存在版本 {ver}")
    vinfo = info["versions"][ver]

    cache_key = (key, ver)
    if force:
        _DETAIL_CACHE.pop(cache_key, None)
    if cache_key in _DETAIL_CACHE:
        return copy.deepcopy(_DETAIL_CACHE[cache_key])

    jobs = {"compose": f"apps/{key}/{ver}/docker-compose.yml"}
    if "data.yml" in vinfo["files"]:
        jobs["data"] = f"apps/{key}/{ver}/data.yml"
    fetched: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {name: pool.submit(_fetch_raw_text, path, 8.0) for name, path in jobs.items()}
        for name, fut in futs.items():
            try:
                fetched[name] = fut.result()
            except Exception:  # noqa: BLE001
                fetched[name] = ""
    template = fetched.get("compose", "")
    vdata_text = fetched.get("data", "")
    fields = parse_form_fields(vdata_text)
    fieldmap = _field_map(fields)
    refs = _template_vars(template)
    refs.discard("CONTAINER_NAME")
    ports = _port_fields(fields)
    primary = _primary_port_info(ports, template)
    host_net = _detect_host_net(template)
    reason = _unsupported_reason(template, fields, fieldmap, refs)

    sidecars = _plan_sidecars(key, template, fieldmap, refs)
    provided = set(sidecars["vars"].keys())

    required: list[dict] = []
    missing_labels: list[str] = []
    for var in sorted(refs):
        f = fieldmap.get(var)
        if var in provided or var in AUTO_VARS or var in ("HOST_IP", "PANEL_APP_URL"):
            continue
        if re.match(r"^PANEL_APP_PORT_", var):
            continue
        if f:
            if f["type"] in ("apps", "service"):
                # 非 DB/Redis 的联动字段：交由用户填写
                required.append({"envKey": var, "label": f["label"], "type": "text", "placeholder": "关联组件地址"})
                continue
            if f["default"]:
                continue
            if f["random"] or _secret_field(f):
                continue
            if not f["required"]:
                continue
            required.append({
                "envKey": var,
                "label": f["label"],
                "type": "password" if _input_secret_field(f, var) else "text",
                "placeholder": f["label"],
            })
            missing_labels.append(f["label"])
        else:
            if var in ("HOST_IP", "PANEL_APP_URL", "IMAGE", "IMAGE_NAME"):
                continue
            required.append({"envKey": var, "label": var, "type": "password" if _input_secret_field(None, var) else "text", "placeholder": var})
            missing_labels.append(var)

    image = ""
    m = re.search(r"^\s+image:\s*['\"]?([^\s'\"]+)", template, re.M)
    if m:
        image = m.group(1)

    secrets: list[dict] = list(sidecars.get("secrets") or [])
    seen_secret = {s["envKey"] for s in secrets}
    for f in fields:
        ek = f["envKey"]
        if ek in seen_secret or ek in provided or f["type"] in ("apps", "service"):
            continue
        if not f["default"] and _secret_field(f):
            secrets.append({"envKey": ek, "label": f["label"], "value": derive_secret(key, ek)})
            seen_secret.add(ek)

    notes: list[str] = []
    if host_net:
        notes.append("该应用使用 host 网络模式，直接占用宿主机端口，端口不可改")
    if vinfo.get("data"):
        notes.append(f"首次安装会同步 {len(vinfo['data'])} 个默认配置文件到安装目录")
    if not template.strip():
        reason = "模板为空"

    result = {
        "ok": True,
        "key": key,
        "version": ver,
        "versions": versions,
        "template_compose": template,
        "fields": fields,
        "ports": ports,
        "primary": primary,
        "primary_port": primary["port"],
        "port_editable": bool(primary["port"]) and not host_net,
        "required": required,
        "secrets": secrets,
        "sidecars": sidecars["list"],
        "sidecar_vars": sidecars["vars"],
        "sidecar_services": sidecars["services"],
        "host_net": host_net,
        "readiness": _readiness_for(primary, template, host_net),
        "unsupported": reason,
        "image": image,
        "notes": notes,
        "data_files": vinfo.get("data") or [],
        "all_files": sorted(vinfo["all_files"]),
    }
    if len(_DETAIL_CACHE) >= 64:
        _DETAIL_CACHE.clear()
    _DETAIL_CACHE[cache_key] = result
    return result


# ---------------------------------------------------------------------------
# Compose 渲染
# ---------------------------------------------------------------------------

def _needs_quote(value: str) -> bool:
    if value == "":
        return True
    if value != value.strip():
        return True
    if "\n" in value or "\t" in value:
        return True
    if value[0] in "-?:,[]{}#&*!|>'\"%@`":
        return True
    if ": " in value or " #" in value or value.endswith(":"):
        return True
    return False


def _quote_unquoted(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _find_expr_end(text: str, start: int) -> int:
    """text[start:start+2] == '${'，返回与之配对的 '}' 下标（支持嵌套 ${...}），找不到返回 -1。"""
    depth = 0
    i = start
    n = len(text)
    while i < n:
        if text.startswith("${", i):
            depth += 1
            i += 2
            continue
        if text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


_EXPR_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:(:-|:\?|:\+|-|\?|\+)(.*))?$", re.S)
_PLAIN_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)")


def _fmt_value(value: str, quote: str, auto_quote: bool) -> str:
    if quote == '"':
        return value.replace("\\", "\\\\").replace('"', '\\"')
    if quote == "'":
        return value.replace("'", "''")
    if auto_quote and _needs_quote(value):
        return _quote_unquoted(value)
    return value


def _expand_vars(text: str, values: dict[str, str], auto_quote: bool = True, depth: int = 0) -> str:
    """展开一行中的 ${VAR} / ${VAR:-默认} / ${VAR:?提示} / ${VAR:+替代} / $VAR，并处理引号上下文。"""
    if "$" not in text or depth > 5:
        return text
    out: list[str] = []
    quote = ""
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "$" and text.startswith("${", i):
            end = _find_expr_end(text, i)
            if end < 0:
                out.append(ch)
                i += 1
                continue
            raw = text[i:end + 1]
            m = _EXPR_RE.match(text[i + 2:end])
            if not m:
                out.append(raw)
                i = end + 1
                continue
            name, op, arg = m.group(1), m.group(2) or "", m.group(3) or ""
            defined = name in values
            val = values.get(name, "") if defined else ""
            nonempty = defined and val != ""
            if not op:
                if defined:
                    out.append(_fmt_value(val, quote, auto_quote))
                else:
                    out.append(raw)
            elif op in (":-", "-"):
                if nonempty if op == ":-" else defined:
                    out.append(_fmt_value(val, quote, auto_quote))
                else:
                    out.append(_expand_vars(arg, values, auto_quote=False, depth=depth + 1))
            elif op in (":?", "?"):
                # 缺失值已在上层校验为必填参数；这里按已定义处理，防止残留模板语法
                out.append(_fmt_value(val, quote, auto_quote) if (nonempty if op == ":?" else defined) else "")
            else:  # :+ / +
                if nonempty if op == ":+" else defined:
                    out.append(_expand_vars(arg, values, auto_quote=False, depth=depth + 1))
            i = end + 1
            continue
        if ch == "$" and not (i > 0 and text[i - 1] == "$"):
            pm = _PLAIN_RE.match(text[i:])
            if pm:
                name = pm.group(1)
                if name in values:
                    out.append(_fmt_value(values[name], quote, auto_quote))
                else:
                    out.append(pm.group(0))
                i += len(pm.group(0))
                continue
        if quote:
            if quote == '"' and ch == "\\" and i + 1 < n:
                out.append(text[i:i + 2])
                i += 2
                continue
            if ch == quote:
                quote = ""
            out.append(ch)
            i += 1
            continue
        if ch in "'\"":
            quote = ch
        out.append(ch)
        i += 1
    return "".join(out)


def _substitute_line(line: str, values: dict[str, str]) -> str:
    return _expand_vars(line, values, auto_quote=True)


def _strip_missing_env_files(template: str, available: set[str]) -> str:
    """移除指向仓库中不存在文件的 env_file 条目（1Panel 会把这类文件放在面板运行时目录）。"""
    lines = (template or "").splitlines()
    result: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.match(r"^(\s*)env_file:\s*(.*)$", line)
        if not m:
            result.append(line)
            i += 1
            continue
        indent, rest = m.group(1), m.group(2).strip()
        if rest and not rest.startswith(("[", "{")):
            path = rest.strip("'\"")
            if _rel_path_available(path, available):
                result.append(line)
            i += 1
            continue
        if rest:
            result.append(line)
            i += 1
            continue
        block = []
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or len(lines[j]) - len(lines[j].lstrip()) > len(indent)):
            block.append(lines[j])
            j += 1
        kept = []
        for b in block:
            bm = re.match(r"^\s*-\s*['\"]?([^\s'\"]+)['\"]?\s*$", b)
            if bm:
                if _rel_path_available(bm.group(1), available):
                    kept.append(b)
            else:
                kept.append(b)
        if any(k.strip().startswith("-") for k in kept):
            result.append(line)
            result.extend(kept)
        i = j
    return "\n".join(result) + ("\n" if template.endswith("\n") else "")


def _rel_path_available(path: str, available: set[str]) -> bool:
    p = path.strip().strip("'\"")
    if p.startswith("./"):
        p = p[2:]
    p = p.rstrip("/")
    return p in available or any(a == p or a.startswith(p + "/") for a in available)


def _drop_external_true(template: str) -> str:
    """把 1panel-network 的 external: true 改成项目内自动创建的 bridge 网络。"""
    lines = template.splitlines()
    out = []
    for line in lines:
        m = re.match(r"^(\s+)external:\s*true\s*$", line)
        if m:
            out.append(f"{m.group(1)}driver: bridge")
            continue
        out.append(line)
    return "\n".join(out) + ("\n" if template.endswith("\n") else "")


def _ensure_service_networks(template: str) -> str:
    """服务引用了但顶层未声明的网络（如 discourse/koishi）补齐为项目内 bridge 网络。"""
    lines = template.splitlines()
    nets = _service_network_names(template)
    if not nets:
        return template
    # 顶层已声明的网络（顶格 networks: 块下的二级键）
    start = None
    for idx, line in enumerate(lines):
        if re.match(r"^networks:\s*$", line):
            start = idx
            break
    defined: set[str] = set()
    if start is not None:
        for line in lines[start + 1:]:
            if line and not line[0].isspace() and not line.startswith("#"):
                break
            m = re.match(r"^  ([A-Za-z0-9_.-]+):\s*$", line)
            if m:
                defined.add(m.group(1))
    missing = [n for n in nets if n not in defined]
    if not missing:
        return template
    block = ["networks:"] + [f"  {n}:\n    driver: bridge" for n in missing]
    # 顶层完全没有 networks: 时直接追加；已有块则把缺失项插入块内
    if start is None:
        return template.rstrip("\n") + "\n" + "\n".join(block) + "\n"
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        if lines[idx] and not lines[idx][0].isspace() and not lines[idx].startswith("#"):
            end = idx
            break
    add: list[str] = []
    for n in missing:
        add.extend([f"  {n}:", "    driver: bridge"])
    lines[end:end] = add
    return "\n".join(lines) + ("\n" if template.endswith("\n") else "")


def _inject_depends_on(compose: str, deps: list[str]) -> str:
    """让模板里尚未声明 depends_on 的服务先等待随附的数据库 / Redis 就绪。"""
    if not deps:
        return compose
    lines = compose.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if re.match(r"^services:\s*$", line):
            start = idx
            break
    if start is None:
        return compose
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        line = lines[idx]
        if line and not line[0].isspace() and not line.startswith("#"):
            end = idx
            break
    headers = [idx for idx in range(start + 1, end) if re.match(r"^  [A-Za-z0-9_.-]+:\s*$", lines[idx])]
    if not headers:
        return compose
    out: list[str] = lines[:start + 1]
    for pos, h in enumerate(headers):
        block_end = headers[pos + 1] if pos + 1 < len(headers) else end
        block = lines[h:block_end]
        if any(re.match(r"^    depends_on:", ln) for ln in block):
            out.extend(block)
            continue
        # 去掉块尾部空行，在最后一个有效行之后插入 depends_on
        tail: list[str] = []
        while block and not block[-1].strip():
            tail.insert(0, block.pop())
        out.extend(block)
        out.append("    depends_on:")
        for dep in deps:
            out.append(f"      - {dep}")
        out.extend(tail)
    out.extend(lines[end:])
    return "\n".join(out) + "\n"


def _insert_sidecars(compose: str, sidecar_blocks: list[str]) -> str:
    if not sidecar_blocks:
        return compose
    block = "\n".join(sidecar_blocks).rstrip() + "\n"
    lines = compose.splitlines()
    insert_at = None
    seen_services = False
    for idx, line in enumerate(lines):
        if re.match(r"^services:\s*$", line):
            seen_services = True
            continue
        if seen_services and line and not line[0].isspace() and not line.startswith("#"):
            insert_at = idx
            break
    if insert_at is None:
        return compose.rstrip("\n") + "\n" + block
    head = lines[:insert_at]
    tail = lines[insert_at:]
    return "\n".join(head).rstrip("\n") + "\n" + block + "\n".join(tail) + "\n"


def _extra_repo_files(det: dict) -> list[str]:
    """模板中以 ./ 引用且仓库里真实存在的文件（如 env/docker.env、conf/my.cnf），安装时需一并同步。"""
    files = set(det.get("all_files") or [])
    refs: set[str] = set()
    for m in re.finditer(r"\./([A-Za-z0-9_./-]+)", det.get("template_compose") or ""):
        rel = m.group(1).rstrip("/.,")
        if rel in files and not rel.startswith("data/"):
            refs.add(rel)
    return sorted(refs)


def render_compose(key: str, version: str = "", *, container_name: str = "", custom_port: int | None = None,
                   overrides: dict[str, str] | None = None, host_ip: str = "127.0.0.1",
                   detail: dict | None = None) -> dict:
    """把 1Panel 应用模板渲染为可独立运行的 Compose（含随附数据库、端口与变量替换）。"""
    det = detail or app_detail(key, version)
    if det.get("unsupported"):
        raise DeployError(det["unsupported"])
    template: str = det["template_compose"]
    fieldmap = _field_map(det["fields"])
    refs = _template_vars(template)
    refs.discard("CONTAINER_NAME")
    sidecars = _plan_sidecars(key, template, fieldmap, refs)
    provided = dict(sidecars["vars"])
    overrides = {str(k): str(v) for k, v in (overrides or {}).items()}

    ports = det["ports"]
    primary = det["primary"]
    port = primary["port"]
    if custom_port is not None:
        try:
            port = int(custom_port)
        except (TypeError, ValueError):
            port = primary["port"]
        if port and not (1 <= port <= 65535):
            raise DeployError(f"访问端口不合法：{custom_port}")

    values: dict[str, str] = {}
    values["CONTAINER_NAME"] = container_name
    values.update(AUTO_VARS)
    values.update(provided)

    # 端口字段
    for p in ports:
        if p["envKey"] == primary["envKey"] and port:
            values[p["envKey"]] = str(port)
        else:
            values[p["envKey"]] = str(p["default"])

    # 表单字段默认值
    for f in det["fields"]:
        ek = f["envKey"]
        if ek in values or ek in overrides or ek in ("HOST_IP", "PANEL_APP_URL"):
            continue
        if f["type"] in ("apps", "service"):
            continue
        if f["default"]:
            values[ek] = f["default"]
        elif f["random"] or _secret_field(f):
            values[ek] = derive_secret(key, ek)
        elif f["required"]:
            values[ek] = ""
        else:
            values[ek] = ""

    # 自动推导的环境变量
    host_ip = (host_ip or "127.0.0.1").strip()
    if "HOST_IP" in refs and "HOST_IP" not in values:
        values["HOST_IP"] = host_ip
    if "PANEL_APP_URL" in refs and "PANEL_APP_URL" not in values:
        scheme = primary.get("scheme") or "http"
        values["PANEL_APP_URL"] = f"{scheme}://{host_ip}:{port}" if port else f"{scheme}://{host_ip}"
    for var in refs:
        if var not in values and re.match(r"^PANEL_APP_PORT_", var):
            values[var] = str(port or 0)

    # 用户补充参数
    for var, val in overrides.items():
        values[var] = val
    values.update(provided)  # 随附组件的端口/凭据不被误改

    missing = []
    for var in sorted(refs):
        f = fieldmap.get(var)
        if var in values:
            if values[var] == "" and f and f["required"] and f["type"] not in ("apps", "service") and var not in provided:
                missing.append(f["label"] or var)
            elif values[var] == "" and f is None and var in (overrides or {}):
                missing.append(var)
            continue
        if f is not None:
            missing.append(f["label"] or var)
        elif var not in ("HOST_IP", "PANEL_APP_URL"):
            missing.append(var)
    if missing:
        raise DeployError("请先填写以下参数：" + "、".join(dict.fromkeys(missing)))

    text = _strip_missing_env_files(template, set(det.get("all_files") or []))
    text = _drop_external_true(text)
    text = _ensure_service_networks(text)
    if re.search(r"^\s+env_file:\s*$", text, re.M):
        # 空的 env_file 块（全部被移除）清理掉
        text = re.sub(r"^\s+env_file:\s*\n(?=\s*(?:#|$))", "", text, flags=re.M)
    rendered_lines = [_substitute_line(line, values) for line in text.splitlines()]
    text = "\n".join(rendered_lines) + "\n"
    if sidecars["services"]:
        text = _inject_depends_on(text, sidecars.get("deps") or [])
        blocks = [b.replace("{cname}", container_name) for b in sidecars["services"]]
        text = _insert_sidecars(text, blocks)

    return {
        "compose": text,
        "primary_port": port,
        "readiness": det["readiness"],
        "scheme": primary.get("scheme") or "http",
        "sidecars": sidecars["list"],
        "values": values,
        "notes": det.get("notes") or [],
    }


# ---------------------------------------------------------------------------
# 安装
# ---------------------------------------------------------------------------

def install_onepanel_app(
    host: str, port: int, username: str, password: str, install_dir: str,
    key: str, version: str = "", *, custom_port: int | None = None,
    overrides: dict[str, str] | None = None, log: LogFn | None = None,
) -> dict:
    """一键安装 1Panel 应用商店中的应用：渲染适配 Compose → 同步默认配置 → 交给统一安装引擎。"""
    from app_store import install_app

    emit = log or (lambda msg, level="info": None)
    key = (key or "").strip().lower()
    det = app_detail(key, version)
    if det.get("unsupported"):
        raise DeployError(det["unsupported"])
    container = f"op-{re.sub(r'[^a-z0-9_-]', '-', key.lower())}"[:50].strip("-") or "op-app"
    rendered = render_compose(key, det["version"], container_name=container, custom_port=custom_port,
                              overrides=overrides, host_ip=host, detail=det)

    # 同步仓库中的默认配置文件（如 Caddyfile / masterkey.env / env/docker.env）
    extra_files: dict[str, bytes] = {}
    skipped = 0
    wanted = [(f"data/{rel}", rel) for rel, _size in (det.get("data_files") or [])]
    wanted += [(rel, rel) for rel in _extra_repo_files(det)]
    for repo_rel, target_rel in wanted:
        try:
            raw = _fetch_raw_bytes(f"apps/{key}/{det['version']}/{repo_rel}")
            extra_files[target_rel] = raw
        except Exception:  # noqa: BLE001 - 单个文件失败不阻断安装
            skipped += 1
    if extra_files:
        emit(f"已准备 {len(extra_files)} 个默认配置文件" + (f"（{skipped} 个读取失败已跳过）" if skipped else ""), "info")
    if skipped:
        rendered["notes"].append(f"有 {skipped} 个仓库默认配置文件未能读取，已跳过")

    cache = _read_json(META_FILE)
    meta = (cache.get("apps") or {}).get(key) if isinstance(cache.get("apps"), dict) else None
    meta = meta if isinstance(meta, dict) else {}
    display_name = meta.get("name") or _pretty_name(key)
    repo = meta.get("github") or f"https://github.com/{REPO}/tree/{BRANCH}/apps/{key}"

    emit(f"使用 1Panel 应用商店模板：{display_name} {det['version']}", "info")
    result = install_app(
        host, int(port), username, password, install_dir, container,
        custom_compose=rendered["compose"], compose_filename="compose.yaml",
        log=emit, readiness=rendered["readiness"], source_repo=repo,
        compose_source="1panel", display_name=f"{display_name}（1Panel 应用商店）",
        extra_files=extra_files or None,
    )
    result["store_source"] = "onepanel"
    result["name"] = display_name
    result["version"] = det["version"]
    result["sidecars"] = rendered["sidecars"]
    if rendered["notes"]:
        result["warnings"] = list(result.get("warnings") or []) + rendered["notes"]
    return result
