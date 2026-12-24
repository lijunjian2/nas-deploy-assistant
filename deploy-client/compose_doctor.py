"""AI Compose 医生：Compose 源码诊断、规则修复、大模型修复与 NAS 架构适配镜像构建。

工作方式（默认全自动，规则引擎不依赖任何外部服务）：
1. 规则诊断：全角符号 / Tab / 缺空格 / 过时 version / 裸服务层 / 缺失 services 等语法问题自动归一化；
   端口冲突自动顺延；Docker Hub 镜像 tag 不存在时自动换成可用 tag。
2. 架构适配：检测 NAS CPU 架构（amd64 / arm64 / arm/v7 …），镜像清单不支持当前架构、或服务使用 build 源码构建时，
   在 NAS 上拉取源码并用 ``docker build --platform linux/<arch>`` 构建本机镜像，再回写 Compose 的 image。
3. AI 修复：配置了 OpenAI 兼容接口（DeepSeek / Kimi / 通义 / Ollama 等）时，把 Compose 与 ``docker compose config``
   报错交给大模型修复；未配置则完全使用规则引擎，不发起任何外部 AI 请求。
4. 失败兜底：``docker compose up`` 失败后按报错类型（清单/平台/端口/YAML）再修复一次并重试。
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import net_accel
from deploy_engine import DeployError, compose_command

LogFn = Callable[[str, str], None]

AI_DEFAULTS: dict = {
    "enabled": True,
    "auto_fix": True,
    "base_url": "https://api.deepseek.com/v1",
    "model": "deepseek-chat",
    "api_key": "",
}

ARCH_DOCKER = {
    "x86_64": "amd64",
    "amd64": "amd64",
    "aarch64": "arm64",
    "arm64": "arm64",
    "armv7l": "arm/v7",
    "armv6l": "arm/v6",
    "i386": "386",
    "i686": "386",
    "riscv64": "riscv64",
    "ppc64le": "ppc64le",
    "s390x": "s390x",
}

_KNOWN_KEYS = (
    "image|container_name|restart|ports|volumes|environment|command|build|platform|networks|"
    "depends_on|labels|user|hostname|privileged|stdin_open|tty|healthcheck|logging|deploy|"
    "profiles|cap_add|cap_drop|devices|extra_hosts|entrypoint|working_dir|expose|dns|env_file|"
    "mem_limit|shm_size|ulimits|sysctls|tmpfs|security_opt|network_mode|pid|ipc|read_only|init|"
    "stop_grace_period|stop_signal|pull_policy|cpus|runtime|configs|secrets|extends|external_links|links"
)
_MISSING_SPACE_RE = re.compile(rf"^(\s*)({_KNOWN_KEYS}):(\S.*)$")
_SERVICE_HEADER_RE = re.compile(r"^  ([A-Za-z0-9_.-]+):\s*(#.*)?$")


# --------------------------------------------------------------------------- #
# AI 配置读写（OpenAI 兼容接口）
# --------------------------------------------------------------------------- #

def ai_config_path() -> Path:
    return net_accel.cache_dir() / "ai.json"


def load_ai_config() -> dict:
    cfg = dict(AI_DEFAULTS)
    try:
        with open(ai_config_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            for key in AI_DEFAULTS:
                if key in data:
                    cfg[key] = data[key]
    except (OSError, ValueError):
        pass
    # 环境变量优先（便于自动化测试/无界面部署）
    if os.environ.get("NAS_DEPLOY_AI_KEY"):
        cfg["api_key"] = os.environ["NAS_DEPLOY_AI_KEY"]
    if os.environ.get("NAS_DEPLOY_AI_BASE_URL"):
        cfg["base_url"] = os.environ["NAS_DEPLOY_AI_BASE_URL"]
    if os.environ.get("NAS_DEPLOY_AI_MODEL"):
        cfg["model"] = os.environ["NAS_DEPLOY_AI_MODEL"]
    cfg["enabled"] = bool(cfg.get("enabled", True))
    cfg["auto_fix"] = bool(cfg.get("auto_fix", True))
    for key in ("base_url", "model", "api_key"):
        cfg[key] = str(cfg.get(key) or "").strip()
    return cfg


def public_ai_config(cfg: dict | None = None) -> dict:
    cfg = load_ai_config() if cfg is None else cfg
    key = str(cfg.get("api_key") or "")
    masked = ""
    if key:
        masked = (key[:4] + "…" + key[-4:]) if len(key) > 10 else "已配置"
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "auto_fix": bool(cfg.get("auto_fix", True)),
        "base_url": cfg.get("base_url", ""),
        "model": cfg.get("model", ""),
        "has_key": bool(key),
        "key_masked": masked,
        "ready": llm_ready(cfg),
    }


def save_ai_config(data: dict) -> dict:
    """保存 AI 配置；api_key 留空或含掩码字符时保留原 Key。"""
    current = load_ai_config()
    merged = dict(current)
    for key in ("enabled", "auto_fix"):
        if key in data:
            merged[key] = bool(data[key])
    for key in ("base_url", "model"):
        if key in data and str(data[key]).strip():
            merged[key] = str(data[key]).strip()
    if "api_key" in data:
        new_key = str(data["api_key"] or "").strip()
        if new_key and "…" not in new_key and "***" not in new_key:
            merged["api_key"] = new_key
    path = ai_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, ensure_ascii=False, indent=1)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return public_ai_config(merged)


def llm_ready(cfg: dict | None = None) -> bool:
    cfg = load_ai_config() if cfg is None else cfg
    return bool(cfg.get("enabled", True) and cfg.get("api_key") and cfg.get("base_url") and cfg.get("model"))


# --------------------------------------------------------------------------- #
# 架构与 Compose 文本解析
# --------------------------------------------------------------------------- #

def docker_arch(machine: str) -> str:
    """把 uname -m 的机器架构映射为 Docker 架构名（amd64 / arm64 / arm/v7 …）。"""
    raw = (machine or "").strip().lower()
    if raw in ARCH_DOCKER:
        return ARCH_DOCKER[raw]
    if raw.startswith("armv7"):
        return "arm/v7"
    if raw.startswith("armv6"):
        return "arm/v6"
    if raw.startswith("armv8") or raw.startswith("arm"):
        return "arm64"
    raise DeployError(f"无法识别的 NAS CPU 架构：{machine}")


def platform_tag(machine: str) -> str:
    """返回 Docker 平台标签，如 linux/amd64。"""
    return "linux/" + docker_arch(machine)


def _norm_platform(value: str) -> str:
    """规范化镜像清单里的平台字符串：arm64/v8 与 arm64 视为同一架构。"""
    p = (value or "").strip().lower()
    if p in ("linux/arm64/v8", "linux/arm64/v9", "linux/aarch64"):
        return "linux/arm64"
    if p == "linux/x86_64":
        return "linux/amd64"
    return p


def platform_supported(platforms, wanted: str) -> bool:
    """判断镜像声明的平台列表是否支持目标平台（兼容 arm64/v8 变体写法）。"""
    target = _norm_platform(wanted)
    return any(_norm_platform(p) == target for p in (platforms or []))


@dataclass
class ServiceInfo:
    name: str
    image: str = ""
    build: str = ""
    ports: list[str] = field(default_factory=list)
    platform: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "image": self.image, "build": self.build,
                "ports": list(self.ports), "platform": self.platform}


def _services_bounds(lines: list[str]) -> tuple[int, int] | None:
    """定位顶层 services: 段的起止行号（start 指向 services 行，end 为结束行不含）。"""
    start = None
    for idx, line in enumerate(lines):
        if re.match(r"^services\s*:\s*(#.*)?$", line):
            start = idx
            break
    if start is None:
        return None
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        line = lines[idx]
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            end = idx
            break
    return start, end


def _service_spans(lines: list[str]) -> dict[str, tuple[int, int]]:
    """返回每个 service 名称对应的行范围 [header, end)。"""
    bounds = _services_bounds(lines)
    if not bounds:
        return {}
    start, end = bounds
    headers: list[tuple[str, int]] = []
    for idx in range(start + 1, end):
        m = _SERVICE_HEADER_RE.match(lines[idx])
        if m:
            headers.append((m.group(1), idx))
    spans: dict[str, tuple[int, int]] = {}
    for pos, (name, idx) in enumerate(headers):
        stop = headers[pos + 1][1] if pos + 1 < len(headers) else end
        spans[name] = (idx, stop)
    return spans


def parse_services(text: str) -> dict[str, ServiceInfo]:
    """轻量解析 Compose 中的服务：镜像、build 上下文、端口、platform。"""
    lines = (text or "").splitlines()
    spans = _service_spans(lines)
    result: dict[str, ServiceInfo] = {}
    for name, (start, end) in spans.items():
        info = ServiceInfo(name=name)
        in_ports = False
        ports_indent = 0
        in_build = False
        build_indent = 0
        for idx in range(start + 1, end):
            raw = lines[idx]
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            stripped = raw.strip()
            if in_ports and indent > ports_indent and stripped.startswith("-"):
                item = stripped[1:].strip().strip('"').strip("'")
                if item:
                    info.ports.append(item)
                continue
            if indent <= ports_indent:
                in_ports = False
            if in_build and indent > build_indent:
                m_ctx = re.match(r"^context\s*:\s*(.+)$", stripped)
                if m_ctx and not info.build:
                    info.build = m_ctx.group(1).strip().strip('"').strip("'")
                continue
            if indent <= build_indent:
                in_build = False
            if indent != 4:
                if indent < 4:
                    break
                continue
            if stripped.startswith("image:"):
                info.image = stripped.split(":", 1)[1].strip().strip('"').strip("'")
            elif stripped.startswith("build:"):
                in_build = True
                build_indent = 4
                value = stripped.split(":", 1)[1].strip().strip('"').strip("'")
                if value:
                    info.build = value
            elif stripped.startswith("platform:"):
                info.platform = stripped.split(":", 1)[1].strip().strip('"').strip("'")
            elif stripped.startswith("ports:"):
                in_ports = True
                ports_indent = 4
        result[name] = info
    return result


def normalize_compose(text: str) -> tuple[str, list[str]]:
    """Compose 文本归一化：BOM/全角/Tab/缺空格/version/裸服务等常见语法问题。"""
    fixes: list[str] = []
    original = text or ""
    if original.startswith("\ufeff"):
        text = original.lstrip("\ufeff")
        fixes.append("去除文件 BOM 头")
    if "\r\n" in text or "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        fixes.append("统一换行符为 LF")
    if "\t" in text:
        text = text.expandtabs(2)
        fixes.append("Tab 缩进转换为空格")
    if "：" in text:
        text = text.replace("：", ":")
        fixes.append("全角冒号转换为半角冒号")
    lines = text.splitlines()
    kept: list[str] = []
    for line in lines:
        if re.match(r"^version\s*:\s*.*$", line):
            fixes.append("移除已过时的顶层 version 字段")
            continue
        m = _MISSING_SPACE_RE.match(line)
        if m and not m.group(3).startswith("//"):
            line = f"{m.group(1)}{m.group(2)}: {m.group(3)}"
            fixes.append(f"补全冒号后的空格：{m.group(2)}")
        kept.append(line)
    text = "\n".join(kept)
    if _services_bounds(text.splitlines()) is None and re.search(r"^\s*(image|build):", text, re.M):
        body = "\n".join(("  " + ln if ln.strip() else ln) for ln in text.splitlines())
        svc_header = "  app:"
        # 裸服务定义（直接写 image: 等字段）自动包一层 services.app
        first_field = next((ln for ln in body.splitlines() if ln.strip() and not ln.lstrip().startswith("#")), "")
        if first_field.startswith("  image:") or first_field.startswith("  build:"):
            text = "services:\n  app:\n" + "\n".join(("  " + ln) for ln in body.splitlines())
        else:
            text = "services:\n" + body
        fixes.append("补全缺失的 services 段")
    text = text.strip() + "\n"
    return text, fixes


def _quote_port(value: str, style: str) -> str:
    return f'"{value}"' if style == '"' else (f"'{value}'" if style == "'" else value)


def set_service_image(text: str, service: str, new_image: str) -> str:
    lines = text.splitlines()
    span = _service_spans(lines).get(service)
    if not span:
        return text
    start, end = span
    for idx in range(start + 1, end):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped.startswith("image:") and len(raw) - len(raw.lstrip(" ")) == 4:
            lines[idx] = f"    image: {new_image}"
            return "\n".join(lines) + "\n"
    # 没有 image 字段则在服务头后插入
    lines.insert(start + 1, f"    image: {new_image}")
    return "\n".join(lines) + "\n"


def remove_service_build(text: str, service: str) -> str:
    """删除服务内的 build: 块（构建改由客户端在 NAS 上显式完成并回写 image）。"""
    lines = text.splitlines()
    span = _service_spans(lines).get(service)
    if not span:
        return text
    start, end = span
    out: list[str] = []
    skipping = False
    for idx in range(len(lines)):
        if idx <= start or idx >= end:
            out.append(lines[idx])
            continue
        raw = lines[idx]
        indent = len(raw) - len(raw.lstrip(" "))
        if skipping:
            if not raw.strip():
                out.append(raw)
                continue
            if indent > 4:
                continue
            skipping = False
        if indent == 4 and raw.strip().startswith("build:"):
            skipping = True
            continue
        out.append(raw)
    return "\n".join(out).rstrip() + "\n"


def add_service_platform(text: str, service: str, platform: str) -> str:
    lines = text.splitlines()
    span = _service_spans(lines).get(service)
    if not span:
        return text
    start, end = span
    for idx in range(start + 1, end):
        raw = lines[idx]
        if len(raw) - len(raw.lstrip(" ")) == 4 and raw.strip().startswith("platform:"):
            lines[idx] = f"    platform: {platform}"
            return "\n".join(lines) + "\n"
    lines.insert(start + 1, f"    platform: {platform}")
    return "\n".join(lines) + "\n"


def shift_service_port(text: str, service: str, old_host: int, new_host: int) -> tuple[str, bool]:
    """把服务 ports 列表里的主机端口 old_host 改写为 new_host。"""
    lines = text.splitlines()
    span = _service_spans(lines).get(service)
    if not span:
        return text, False
    start, end = span
    changed = False
    in_ports = False
    ports_indent = 0
    for idx in range(start + 1, end):
        raw = lines[idx]
        stripped = raw.strip()
        indent = len(raw) - len(raw.lstrip(" "))
        if not in_ports:
            if stripped.startswith("ports:") and indent == 4:
                in_ports = True
                ports_indent = 4
            continue
        if stripped and indent <= ports_indent:
            break
        if not stripped.startswith("-"):
            continue
        m = re.match(r'^(\s*-\s*)(["\']?)(\d+):(\d+)(/(?:tcp|udp))?(["\']?)(\s*)$', raw)
        if m and int(m.group(3)) == old_host:
            new_item = f"{m.group(1)}{m.group(2)}{new_host}:{m.group(4)}{m.group(5) or ''}{m.group(6)}{m.group(7)}"
            lines[idx] = new_item
            changed = True
    return "\n".join(lines) + "\n", changed


def _parse_port_item(item: str) -> tuple[int, int, str] | None:
    """解析 '8080:80/tcp' 或 '80'，返回 (host_port, container_port, proto)。"""
    m = re.match(r"^(?:[\d.]+:)?(\d{1,5}):(\d{1,5})(?:/(tcp|udp))?$", item)
    if m:
        return int(m.group(1)), int(m.group(2)), m.group(3) or "tcp"
    m = re.match(r"^(\d{1,5})(?:/(tcp|udp))?$", item)
    if m:
        return int(m.group(1)), int(m.group(1)), m.group(2) or "tcp"
    return None


def host_ports(compose_text: str) -> list[int]:
    ports: list[int] = []
    for svc in parse_services(compose_text).values():
        for item in svc.ports:
            parsed = _parse_port_item(item)
            if parsed:
                ports.append(parsed[0])
    return sorted(set(ports))


# --------------------------------------------------------------------------- #
# 规则诊断与自动修复
# --------------------------------------------------------------------------- #

def diagnose_compose(
    text: str,
    *,
    nas_arch: str = "",
    occupied_ports: set[int] | None = None,
    check_remote: bool = False,
    project_name: str = "app",
    source_repo: str = "",
) -> dict:
    """规则引擎诊断 Compose 并返回自动修复结果。

    返回字段：compose（修复后的文本）、issues（问题清单）、changed、builds（需本地构建的服务名）。
    """
    issues: list[dict] = []
    fixed_text, norm_fixes = normalize_compose(text)
    for fix in norm_fixes:
        issues.append({"code": "normalize", "level": "info", "message": fix, "service": "", "fixed": True})
    changed = bool(norm_fixes)

    services = parse_services(fixed_text)
    if not services:
        issues.append({"code": "no_services", "level": "error", "service": "",
                       "message": "Compose 未解析到任何 services 定义", "fixed": False})
        return {"compose": fixed_text, "issues": issues, "changed": changed, "builds": [], "services": {}}

    try:
        wanted_platform = platform_tag(nas_arch) if nas_arch else ""
    except DeployError:
        wanted_platform = ""

    occupied = set(occupied_ports or set())
    used_ports: set[int] = set()
    builds: list[str] = []

    for svc in services.values():
        if svc.build and not svc.image:
            builds.append(svc.name)
        if svc.image.startswith("${"):
            continue

        # ---- 镜像 tag / 架构检查（仅 Docker Hub 镜像；网络失败不阻断部署） ----
        image = svc.image
        if check_remote and image:
            try:
                from dockerhub_store import image_platforms, parse_image_ref, rank_tags, remote_tags
                parsed = parse_image_ref(image)
                if parsed["registry"] in ("", "docker.io", "index.docker.io", "registry-1.docker.io"):
                    full_repo = parsed["full_repo"]
                    tag = parsed["tag"] or "latest"
                    tags = remote_tags(full_repo, timeout=6.0)
                    if tag and tag not in tags:
                        replacement = "latest" if "latest" in tags else rank_tags(tags, limit=20)[0]
                        reg = parsed["registry"]
                        prefix = f"{reg}/" if reg and reg not in ("docker.io", "index.docker.io", "registry-1.docker.io") else ""
                        new_image = f"{prefix}{parsed['repo']}:{replacement}"
                        fixed_text = set_service_image(fixed_text, svc.name, new_image)
                        issues.append({
                            "code": "tag_missing", "level": "warn", "service": svc.name,
                            "message": f"镜像标签不存在：{image}，已自动替换为 {new_image}",
                            "fixed": True,
                        })
                        svc.image = image = new_image
                        changed = True
                    if wanted_platform:
                        platforms = image_platforms(image, timeout=8.0)
                        if platforms and not platform_supported(platforms, wanted_platform):
                            issues.append({
                                "code": "arch_unsupported", "level": "warn", "service": svc.name,
                                "message": f"镜像 {image} 不支持当前 NAS 架构 {wanted_platform}（支持：{', '.join(platforms)}），将尝试从源码构建适配镜像",
                                "fixed": False,
                            })
                            if svc.name not in builds:
                                builds.append(svc.name)
            except DeployError:
                pass
            except Exception:  # noqa: BLE001 - 远程检查不阻断主流程
                pass

        # ---- 端口冲突自动顺延 ----
        for item in svc.ports:
            parsed_port = _parse_port_item(item)
            if not parsed_port:
                continue
            host_port, container_port, proto = parsed_port
            if host_port in occupied or host_port in used_ports:
                new_port = host_port
                limit = 0
                while (new_port in occupied or new_port in used_ports or new_port == host_port) and limit < 200:
                    new_port += 1
                    limit += 1
                if new_port > 65535:
                    continue
                fixed_text, did = shift_service_port(fixed_text, svc.name, host_port, new_port)
                if did:
                    issues.append({
                        "code": "port_conflict", "level": "warn", "service": svc.name,
                        "message": f"主机端口 {host_port} 已被占用，已自动顺延为 {new_port}:{container_port}",
                        "fixed": True,
                    })
                    used_ports.add(new_port)
                    changed = True
                    svc.ports = [p.replace(f"{host_port}:", f"{new_port}:", 1) if p.startswith(f"{host_port}:") else p
                                 for p in svc.ports]
            else:
                used_ports.add(host_port)

    return {"compose": fixed_text, "issues": issues, "changed": changed,
            "builds": builds, "services": {k: v.to_dict() for k, v in services.items()}}


# --------------------------------------------------------------------------- #
# 大模型修复（OpenAI 兼容 chat/completions）
# --------------------------------------------------------------------------- #

def call_llm(messages: list[dict], cfg: dict, timeout: float = 90.0) -> str:
    """调用 OpenAI 兼容接口，返回助手文本。"""
    if not llm_ready(cfg):
        raise DeployError("未配置 AI 接口（请在「部署工具 → AI 修复」中填写 Base URL、模型与 API Key）")
    base = cfg["base_url"].rstrip("/")
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    body = json.dumps({
        "model": cfg["model"],
        "messages": messages,
        "temperature": 0.1,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg['api_key']}",
        "User-Agent": "nas-deploy-assistant",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise DeployError(f"AI 接口返回错误 {exc.code}：{detail or exc.reason}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise DeployError(f"AI 接口请求失败：{exc}") from exc
    try:
        content = ((data.get("choices") or [])[0].get("message") or {}).get("content") or ""
    except (IndexError, AttributeError, TypeError) as exc:
        raise DeployError("AI 接口返回格式无法识别") from exc
    if not str(content).strip():
        raise DeployError("AI 接口返回内容为空")
    return str(content)


def extract_yaml_block(reply: str) -> str:
    """从大模型回复中提取 YAML 代码块（兼容 ```yaml 与纯文本回复）。"""
    text = (reply or "").strip()
    m = re.search(r"```(?:ya?ml)?\s*\n(.*?)```", text, re.S | re.I)
    if m:
        text = m.group(1).strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip() + ("\n" if text.strip() else "")


def ai_repair(compose_text: str, problem: str, cfg: dict | None = None, *, nas_arch: str = "",
              timeout: float = 90.0) -> tuple[str, str]:
    """让大模型修复 Compose；未配置或结果无效时返回 ("", 原因)，不抛出异常。"""
    cfg = load_ai_config() if cfg is None else cfg
    if not llm_ready(cfg):
        return "", "未配置 AI 接口"
    try:
        arch = platform_tag(nas_arch) if nas_arch else "linux/amd64"
    except DeployError:
        arch = "linux/amd64"
    system = (
        "你是 NAS 上的 Docker Compose 专家。用户给出有问题的 Compose 源码和报错信息，请修复并只输出修复后的完整 YAML，"
        "放在一个 ```yaml 代码块中，不要输出解释。要求：\n"
        f"1. 修复 YAML/Compose 语法错误、字段错误与端口冲突，目标 NAS 架构是 {arch}；\n"
        "2. 若镜像不支持当前架构，改用该软件官方支持多架构的镜像标签（不要编造不存在的镜像）；无法确定时在注释中说明；\n"
        "3. 保留原服务名、数据卷挂载与主要环境变量，不要随意改动端口；\n"
        "4. 必须包含顶层 services: 段，缩进使用空格，不要使用 Tab。"
    )
    user = (
        f"【目标 NAS 架构】{arch}\n"
        f"【报错/问题】\n{problem[:1500]}\n\n"
        f"【原始 Compose】\n{compose_text[:6000]}"
    )
    try:
        reply = call_llm([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ], cfg, timeout=timeout)
    except DeployError as exc:
        return "", str(exc)
    fixed = extract_yaml_block(reply)
    if "services:" not in fixed:
        return "", "AI 返回内容缺少 services: 段"
    try:
        fixed, _ = normalize_compose(fixed)
    except Exception:  # noqa: BLE001
        pass
    if parse_services(fixed) == {}:
        return "", "AI 返回内容未包含可解析的服务"
    return fixed, "AI 已修复 Compose"


def ping_ai(cfg: dict | None = None, timeout: float = 30.0) -> dict:
    """测试 AI 接口连通性（要求模型只回 OK）。"""
    cfg = load_ai_config() if cfg is None else cfg
    if not llm_ready(cfg):
        return {"ok": False, "error": "尚未配置可用的 AI 接口（需要 Base URL、模型与 API Key）"}
    started = time.perf_counter()
    try:
        reply = call_llm([{"role": "user", "content": "只回复两个字母 OK"}], cfg, timeout=timeout)
        return {"ok": True, "reply": reply.strip()[:60],
                "elapsed_ms": round((time.perf_counter() - started) * 1000)}
    except DeployError as exc:
        return {"ok": False, "error": str(exc)}


# --------------------------------------------------------------------------- #
# NAS 侧：Compose 校验、源码拉取、按架构构建镜像
# --------------------------------------------------------------------------- #

def _ssh_script(ssh, script: str, timeout: int = 60, check: bool = True):
    encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
    return ssh.run(
        f"sudo python3 -c \"import base64;exec(base64.b64decode('{encoded}'))\"",
        timeout=timeout, check=check, quiet=True,
    )


def occupied_ports(ssh) -> set[int]:
    code, out, _ = ssh.run("sudo docker ps --format '{{.Ports}}'", timeout=20, check=False, quiet=True)
    if code != 0:
        return set()
    ports: set[int] = set()
    for m in re.finditer(r"(?:0\.0\.0\.0|::):(\d+)->", out):
        ports.add(int(m.group(1)))
    return ports


def validate_compose_remote(ssh, compose_cmd: str | None, compose_text: str, timeout: int = 40) -> tuple[bool, str]:
    """在 NAS 上用 docker compose config 校验 Compose；无 Compose 插件时按通过处理。"""
    if not compose_cmd:
        return True, ""
    tmp = f"/tmp/nas-compose-check-{int(time.time() * 1000)}.yaml"
    script = (
        "import base64\n"
        f"data = base64.b64decode({base64.b64encode(compose_text.encode('utf-8')).decode('ascii')!r}).decode('utf-8')\n"
        f"open({tmp!r}, 'w', encoding='utf-8').write(data)\n"
    )
    try:
        _ssh_script(ssh, script, timeout=20)
        code, out, err = ssh.run(f"{compose_cmd} -f '{tmp}' config -q", timeout=timeout, check=False, quiet=True)
        return code == 0, (err or out or "").strip()[:600]
    finally:
        ssh.run(f"sudo rm -f '{tmp}'", timeout=15, check=False, quiet=True)


def fetch_source_to_nas(ssh, repo: str, dest: str, branch: str = "", timeout: int = 240) -> str:
    """把 GitHub 仓库源码下载并解压到 NAS 指定目录，返回实际使用的分支。"""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo or ""):
        raise DeployError(f"源码仓库格式不合法：{repo}")
    branches = [b for b in [branch, "main", "master"] if b]
    seen: set[str] = set()
    branches = [b for b in branches if not (b in seen or seen.add(b))]
    sources = [
        "https://ghproxy.net/https://github.com",
        "https://github.com",
    ]
    for br in branches:
        for base in sources:
            url = f"{base}/{repo}/archive/refs/heads/{br}.tar.gz"
            cmd = (
                f"sudo rm -rf '{dest}' && sudo mkdir -p '{dest}' && "
                f"curl -fsSL --max-time {timeout} '{url}' -o /tmp/nas-src-{os.getpid()}.tgz && "
                f"sudo tar -xzf /tmp/nas-src-{os.getpid()}.tgz -C '{dest}' --strip-components=1 && "
                f"sudo rm -f /tmp/nas-src-{os.getpid()}.tgz"
            )
            code, _, _ = ssh.run(cmd, timeout=timeout + 30, check=False, quiet=True)
            if code == 0:
                return br
    raise DeployError(f"拉取源码失败：{repo}（已尝试分支 {', '.join(branches)} 与加速线路）")


def docker_build_on_nas(ssh, context_dir: str, tag: str, platform: str, log: LogFn | None = None) -> None:
    """在 NAS 上构建适配架构的镜像；失败回退为不带 --platform 的构建。"""
    emit = log or (lambda msg, level="info": None)
    if not re.fullmatch(r"[a-z0-9][a-z0-9._/-]{0,120}(?::[A-Za-z0-9_.-]{1,64})?", tag):
        raise DeployError(f"本地构建镜像标签不合法：{tag}")
    # 不使用 DOCKER_BUILDKIT=1：飞牛等 NAS 的 Docker 常缺少 buildx 组件会导致构建失败；
    # 经典构建器默认就在 NAS 本机架构上构建，--platform 不可用时回退为不带该参数。
    attempts = [
        f"cd '{context_dir}' && sudo docker build --platform {platform} -t '{tag}' .",
        f"cd '{context_dir}' && sudo docker build -t '{tag}' .",
    ]
    last = ""
    for cmd in attempts:
        code, out, err = ssh.run(cmd, timeout=900, check=False, quiet=True)
        if code == 0:
            emit(f"已在 NAS 上构建适配 {platform} 的镜像：{tag}", "ok")
            return
        last = (err or out or "").strip()[-600:]
        emit("镜像构建失败，尝试兼容模式重试…" if "--platform" in cmd else "构建失败", "warn")
    raise DeployError(f"在 NAS 上构建镜像失败（{tag}）：{last}")


def build_service_image(ssh, service: str, *, project_dir: str, project_name: str, arch: str,
                        build_context: str = "", source_repo: str = "", branch: str = "",
                        log: LogFn | None = None) -> str:
    """构建某服务适配当前 NAS 架构的本地镜像，返回镜像标签。"""
    emit = log or (lambda msg, level="info": None)
    platform = "linux/" + arch
    safe_proj = re.sub(r"[^a-z0-9_-]", "-", (project_name or "app").lower())[:30] or "app"
    safe_svc = re.sub(r"[^a-z0-9_-]", "-", (service or "svc").lower())[:20] or "svc"
    tag = f"nasbuild/{safe_proj}-{safe_svc}:local"

    context_dir = ""
    if build_context:
        context_dir = build_context if build_context.startswith("/") else f"{project_dir}/{build_context.lstrip('./')}"
    if build_context and ssh.run(f"sudo test -f '{context_dir}/Dockerfile'", timeout=15, check=False, quiet=True)[0] == 0:
        emit(f"使用本地 build 上下文构建 {service}（{platform}）…", "stage")
    else:
        repo = source_repo
        if not repo and (build_context or "").startswith("https://github.com/"):
            m = re.match(r"https://github\.com/([^/]+/[^/]+)", build_context)
            repo = m.group(1).removesuffix(".git") if m else ""
        if not repo:
            raise DeployError(f"服务 {service} 需要本地构建适配 {platform} 的镜像，但未提供源码仓库（可在安装时指定 GitHub 仓库）")
        src_dir = f"{project_dir}/_src/{safe_svc}"
        emit(f"拉取 {repo} 源码到 NAS 用于构建 {platform} 镜像…", "stage")
        used_branch = fetch_source_to_nas(ssh, repo, src_dir, branch=branch)
        emit(f"源码已就绪（分支 {used_branch}），开始构建镜像…", "info")
        context_dir = src_dir
    docker_build_on_nas(ssh, context_dir, tag, platform, log=emit)
    return tag


# --------------------------------------------------------------------------- #
# 统一入口：安装前准备 / 失败后修复
# --------------------------------------------------------------------------- #

def _apply_builds(ssh, text: str, report: dict, *, project_name: str, project_dir: str,
                  nas_arch: str, source_repo: str, log: LogFn, fixes: list[dict],
                  builds_done: list[dict]) -> str:
    emit = log or (lambda msg, level="info": None)
    arch = docker_arch(nas_arch)
    services = parse_services(text)
    for svc_name in report.get("builds") or []:
        svc = services.get(svc_name)
        if not svc:
            continue
        emit(f"检测到服务 {svc_name} 需要适配架构 {arch} 的本地镜像，开始构建…", "stage")
        try:
            tag = build_service_image(
                ssh, svc_name, project_dir=project_dir, project_name=project_name,
                arch=arch, build_context=svc.build, source_repo=source_repo, log=log,
            )
        except DeployError as exc:
            if svc.image:
                emit(f"服务 {svc_name} 源码构建失败（{exc}）；保留原镜像继续尝试", "warn")
                fixes.append({"code": "build_skipped", "level": "warn", "service": svc_name,
                              "message": f"镜像 {svc.image} 不支持 {platform_tag(nas_arch)} 且源码构建失败：{exc}",
                              "fixed": False})
                continue
            raise
        text = set_service_image(text, svc_name, tag)
        text = remove_service_build(text, svc_name)
        text = add_service_platform(text, svc_name, f"linux/{arch}")
        builds_done.append({"service": svc_name, "image": tag, "platform": f"linux/{arch}"})
        fixes.append({"code": "local_build", "level": "info", "service": svc_name,
                      "message": f"已为服务 {svc_name} 构建适配 {platform_tag(nas_arch)} 的本地镜像 {tag}",
                      "fixed": True})
    return text


def prepare_compose(
    ssh,
    compose_text: str,
    *,
    log: LogFn | None = None,
    ai_config: dict | None = None,
    nas_arch: str = "",
    occupied: set[int] | None = None,
    project_name: str = "app",
    project_dir: str = "/tmp/app",
    source_repo: str = "",
    compose_source: str = "",
    allow_ai: bool = True,
) -> dict:
    """安装前处理 Compose：规则修复 → 架构适配构建 → NAS 校验 → AI 修复。

    compose_source: 'github' | 'dockerhub' | 'builtin' | ''，用于日志提示。
    返回 {compose, changed, fixes, builds, ai_used, arch}。
    """
    emit = log or (lambda msg, level="info": None)
    cfg = ai_config if ai_config is not None else load_ai_config()
    if not nas_arch:
        _, arch_out, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
        nas_arch = arch_out.strip()
    arch = docker_arch(nas_arch)
    if occupied is None:
        occupied = occupied_ports(ssh)
    compose_cmd = compose_command(ssh)

    fixes: list[dict] = []
    builds_done: list[dict] = []
    ai_used = False

    emit(f"AI Compose 医生检查源码（目标架构 linux/{arch}，{compose_source or 'generic'}）…", "stage")
    report = diagnose_compose(
        compose_text, nas_arch=nas_arch, occupied_ports=occupied,
        check_remote=True, project_name=project_name, source_repo=source_repo,
    )
    text = report["compose"]
    fixes.extend(report["issues"])
    changed = bool(report["changed"])

    if report.get("builds"):
        ssh.run(f"sudo mkdir -p '{project_dir}'", timeout=20, check=False, quiet=True)
        new_text = _apply_builds(
            ssh, text, report, project_name=project_name, project_dir=project_dir,
            nas_arch=nas_arch, source_repo=source_repo, log=emit, fixes=fixes, builds_done=builds_done,
        )
        if new_text != text:
            text = new_text
            changed = True

    # NAS 端 docker compose config 校验，不通过则交给 AI 修复（最多 2 轮）
    for attempt in range(1, 3):
        ok, err = validate_compose_remote(ssh, compose_cmd, text)
        if ok:
            break
        emit(f"Compose 校验未通过：{err[:300]}", "warn")
        fixes.append({"code": "config_invalid", "level": "error", "service": "",
                      "message": f"docker compose config 校验失败：{err[:300]}", "fixed": False})
        if not (allow_ai and llm_ready(cfg) and cfg.get("enabled", True)):
            raise DeployError(
                "Compose 校验失败：" + err[:400]
                + "（规则引擎无法自动修复，可在「部署工具 → AI 修复」配置 AI 接口后重试）"
            )
        emit("调用 AI 修复 Compose 源码…", "stage")
        fixed, note = ai_repair(text, f"docker compose config 校验失败：\n{err}", cfg, nas_arch=nas_arch)
        if not fixed:
            raise DeployError(f"Compose 校验失败且 AI 修复未成功：{note}；{err[:300]}")
        ai_used = True
        emit(f"{note}，重新校验…", "ok")
        text = fixed
        changed = True
        fixes.append({"code": "ai_fix", "level": "info", "service": "", "message": note, "fixed": True})
        # AI 可能引入新的端口/语法问题，再过一遍规则
        recheck = diagnose_compose(text, nas_arch=nas_arch, occupied_ports=occupied,
                                   check_remote=False, project_name=project_name)
        text = recheck["compose"]
        fixes.extend(recheck["issues"])
    else:
        ok, err = validate_compose_remote(ssh, compose_cmd, text)
        if not ok:
            raise DeployError(f"AI 修复后 Compose 仍未通过校验：{err[:400]}")

    return {
        "compose": text,
        "changed": changed,
        "fixes": fixes,
        "builds": builds_done,
        "ai_used": ai_used,
        "arch": f"linux/{arch}",
        "machine": nas_arch,
    }


def repair_after_failure(
    ssh,
    compose_text: str,
    error_text: str,
    *,
    log: LogFn | None = None,
    ai_config: dict | None = None,
    nas_arch: str = "",
    occupied: set[int] | None = None,
    project_name: str = "app",
    project_dir: str = "/tmp/app",
    source_repo: str = "",
) -> dict | None:
    """compose up 失败后按报错类型再修复一次；无需修复时返回 None。"""
    emit = log or (lambda msg, level="info": None)
    low = (error_text or "").lower()
    cfg = ai_config if ai_config is not None else load_ai_config()
    if not nas_arch:
        _, arch_out, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
        nas_arch = arch_out.strip()
    arch = docker_arch(nas_arch)
    fixes: list[dict] = []
    builds_done: list[dict] = []
    changed = False

    # 1) 平台不匹配：为对应服务从源码构建适配镜像
    if "no matching manifest" in low or "platform" in low and "not supported" in low:
        emit(f"检测到镜像架构与 NAS（linux/{arch}）不匹配，尝试构建适配镜像…", "warn")
        services = parse_services(compose_text)
        candidates = list(services.values())
        for svc in candidates:
            report = diagnose_compose(compose_text, nas_arch=nas_arch, occupied_ports=occupied,
                                      check_remote=False, project_name=project_name)
            report["builds"] = [svc.name]
            before = compose_text
            compose_text = _apply_builds(
                ssh, compose_text, report, project_name=project_name, project_dir=project_dir,
                nas_arch=nas_arch, source_repo=source_repo, log=emit, fixes=fixes, builds_done=builds_done,
            )
            if compose_text != before:
                changed = True
                return {"compose": compose_text, "fixes": fixes, "builds": builds_done, "ai_used": False}

    # 2) 镜像/标签不存在：规则修正 tag 后重试
    if any(k in low for k in ("manifest unknown", "not found", "pull access denied", "no such manifest")):
        report = diagnose_compose(compose_text, nas_arch=nas_arch, occupied_ports=occupied,
                                  check_remote=True, project_name=project_name)
        if report["changed"]:
            fixes.extend(report["issues"])
            return {"compose": report["compose"], "fixes": fixes, "builds": builds_done, "ai_used": False}

    # 3) 配置/语法/端口等其余错误：交给 AI（若可用）
    if llm_ready(cfg) and cfg.get("enabled", True):
        emit("Compose 启动失败，调用 AI 根据报错修复…", "stage")
        fixed, note = ai_repair(compose_text, f"docker compose up 失败：\n{error_text[:1800]}", cfg, nas_arch=nas_arch)
        if fixed:
            fixes.append({"code": "ai_fix", "level": "info", "service": "", "message": note, "fixed": True})
            changed = True
            compose_text = fixed
    if not changed:
        return None
    return {"compose": compose_text, "fixes": fixes, "builds": builds_done, "ai_used": any(f["code"] == "ai_fix" for f in fixes)}
