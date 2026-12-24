"""网络自动加速与本地缓存：线路并发测速、最快镜像源选择、失败自动切换。

商店（GitHub / Docker Hub）首次访问慢的主因是逐条串行请求 + 每次重试都从第一个线路开始。
本模块提供：
- probe()：单条线路延迟探测（HTTP 401/404 也视为可达）；
- rank_bases()：并发探测一组镜像源并按延迟排序，结果写入磁盘缓存（默认 10 分钟）；
- race_get()：多线路并发请求，取最先成功返回的一条；
- cache_get()/cache_set()/cache_clear()：统一的本地 JSON 缓存（原子写入，线程安全）。
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

CACHE_TTL = 600.0
RANK_TTL = 1800.0
_LOCK = threading.RLock()
_MEM_CACHE: dict[str, tuple[float, object]] = {}
_LAST_RANK: dict[str, dict] = {}
_HOST_HINT: dict[str, str] = {}


def cache_dir() -> Path:
    override = os.environ.get("NAS_DEPLOY_HOME", "").strip()
    base = Path(override) if override else (Path.home() / ".nas-deploy-assistant")
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return base


def cache_file() -> Path:
    return cache_dir() / "cache.json"


def _read_disk() -> dict:
    try:
        with open(cache_file(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_disk(data: dict) -> None:
    try:
        path = cache_file()
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def cache_get(key: str, ttl: float = CACHE_TTL):
    """按 TTL 读取缓存，过期或不存在返回 None。"""
    now = time.time()
    with _LOCK:
        hit = _MEM_CACHE.get(key)
        if hit and now - hit[0] <= ttl:
            return hit[1]
    entry = _read_disk().get(key)
    if isinstance(entry, dict) and "v" in entry and now - float(entry.get("t", 0)) <= ttl:
        with _LOCK:
            _MEM_CACHE[key] = (float(entry.get("t", now)), entry["v"])
        return entry["v"]
    return None


def cache_set(key: str, value) -> None:
    now = time.time()
    with _LOCK:
        _MEM_CACHE[key] = (now, value)
        data = _read_disk()
        data[key] = {"t": now, "v": value}
        # 控制缓存体积：超过 400 条时丢弃最旧的一半
        if len(data) > 400:
            ordered = sorted(data.items(), key=lambda kv: float((kv[1] or {}).get("t", 0)))
            data = dict(ordered[len(ordered) // 2:])
        _write_disk(data)


def cache_clear() -> None:
    with _LOCK:
        _MEM_CACHE.clear()
        _LAST_RANK.clear()
        try:
            cache_file().unlink()
        except OSError:
            pass


def hosts_block_hint(host: str) -> str:
    """检测本机 hosts 是否把域名指向 127.0.0.1/0.0.0.0（第三方屏蔽列表常见），返回可操作提示或空串。"""
    if host in _HOST_HINT:
        return _HOST_HINT[host]
    hint = ""
    windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    paths = [os.path.join(windir, "System32", "drivers", "etc", "hosts"), "/etc/hosts"]
    pattern = re.compile(
        r"^\s*(127\.0\.0\.1|0\.0\.0\.0|::1)\s+" + re.escape(host) + r"\s*(?:#.*)?$", re.I
    )
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    m = pattern.match(line)
                    if m:
                        hint = (f"检测到本机 hosts 把 {host} 指向 {m.group(1)}（屏蔽列表），"
                                "这会导致直连失败；以管理员身份编辑 hosts 移除该行即可恢复")
                        break
        except OSError:
            continue
        if hint:
            break
    _HOST_HINT[host] = hint
    return hint


def probe(url: str, timeout: float = 2.5) -> float | None:
    """探测线路延迟（毫秒）；返回 None 表示不可达。HTTP 错误码 <500 仍表示线路可达。"""
    req = urllib.request.Request(url, headers={"User-Agent": "nas-deploy-assistant"})
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read(64)
        return round((time.perf_counter() - started) * 1000, 1)
    except urllib.error.HTTPError as exc:
        if exc.code < 500:
            return round((time.perf_counter() - started) * 1000, 1)
        return None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def rank_bases(group: str, bases, probe_path: str = "/", timeout: float = 2.5,
               ttl: float = RANK_TTL, force: bool = False) -> list[dict]:
    """并发测速一组镜像源并按延迟升序返回 [{"base","ms"}, ...]，不可达线路排最后。"""
    bases = tuple(bases)
    key = f"rank::{group}::{'|'.join(bases)}::{probe_path}"
    if not force:
        cached = cache_get(key, ttl=ttl)
        if isinstance(cached, list) and cached:
            _LAST_RANK[group] = {"items": cached, "at": time.time(), "cached": True}
            return cached

    with ThreadPoolExecutor(max_workers=max(1, len(bases))) as pool:
        futures = {
            pool.submit(probe, b.rstrip("/") + probe_path, timeout): b for b in bases
        }
        measured: list[dict] = []
        for fut in as_completed(futures):
            base = futures[fut]
            try:
                ms = fut.result()
            except Exception:
                ms = None
            measured.append({"base": base, "ms": ms})

    reachable = sorted((m for m in measured if m["ms"] is not None), key=lambda x: x["ms"])
    unreachable = [m for m in measured if m["ms"] is None]
    ranked = reachable + unreachable
    if not ranked:
        ranked = [{"base": b, "ms": None} for b in bases]
    cache_set(key, ranked)
    _LAST_RANK[group] = {"items": ranked, "at": time.time(), "cached": False}
    return ranked


def ordered_bases(group: str, bases, probe_path: str = "/", timeout: float = 2.5,
                  ttl: float = RANK_TTL, force: bool = False) -> list[str]:
    return [str(item["base"]) for item in rank_bases(
        group, bases, probe_path=probe_path, timeout=timeout, ttl=ttl, force=force
    )]


def best_base(group: str, bases, probe_path: str = "/", timeout: float = 2.5,
              force: bool = False) -> str:
    ranked = rank_bases(group, bases, probe_path=probe_path, timeout=timeout, force=force)
    for item in ranked:
        if item.get("ms") is not None:
            return str(item["base"])
    return str(ranked[0]["base"]) if ranked else ""


def last_rank(group: str) -> dict:
    """返回最近一次测速结果（供界面展示最快线路与延迟）。"""
    info = _LAST_RANK.get(group)
    if not info:
        return {"group": group, "fastest": "", "ms": None, "items": [], "cached": False}
    items = info.get("items") or []
    fastest = next((i for i in items if i.get("ms") is not None), items[0] if items else None)
    return {
        "group": group,
        "fastest": fastest["base"] if fastest else "",
        "ms": fastest.get("ms") if fastest else None,
        "items": items,
        "cached": bool(info.get("cached")),
    }


def race_get(urls, timeout: float = 8.0, headers: dict | None = None,
             max_bytes: int = 2 * 1024 * 1024) -> tuple[bytes, str]:
    """并发请求多个等价 URL，返回最先成功的一条 (内容, 使用的 URL)。全部失败抛最后异常。"""
    urls = [u for u in urls if u]
    if not urls:
        raise ValueError("没有可用的请求地址")
    last_err: Exception | None = None
    pool = ThreadPoolExecutor(max_workers=min(4, len(urls)))
    try:
        futures = {pool.submit(_fetch_one, u, timeout, headers, max_bytes): u for u in urls}
        for fut in as_completed(futures):
            try:
                data, used = fut.result()
                if data:
                    return data, used
            except Exception as exc:  # noqa: BLE001 - 逐线路收集错误
                last_err = exc
    finally:
        # 不等待仍在慢线路上的请求，避免整体耗时被最慢线路拖住
        pool.shutdown(wait=False, cancel_futures=True)
    raise last_err or RuntimeError("所有请求线路均失败")


def _fetch_one(url: str, timeout: float, headers: dict | None, max_bytes: int) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "nas-deploy-assistant", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes)
    if not data:
        raise ValueError("空响应")
    return data, url


# ---------------------------------------------------------------------------
# 绕过 hosts 屏蔽：DoH 解析真实 IP + 固定 IP 直连（仍校验证书与 SNI）
# ---------------------------------------------------------------------------

_DNS_CACHE: dict[str, tuple[float, list[str]]] = {}
DNS_TTL = 600.0
DOH_ENDPOINTS = (
    "https://dns.alidns.com/resolve?name={}&type=A",
    "https://doh.pub/dns-query?name={}&type=A",
    "https://cloudflare-dns.com/dns-query?name={}&type=A",
)


def doh_lookup(name: str, timeout: float = 4.0) -> list[str]:
    """通过多个 DoH 服务查询域名真实 A 记录（只保留公网 IP，合并去重），失败返回空列表。

    不同 DoH 服务对同一域名会给出不同 CDN/入口 IP；合并多家结果可以避免只拿到一个
    不可达 IP 导致后续连接反复超时。
    """
    ips: list[str] = []
    q = urllib.parse.quote(name)
    for tpl in DOH_ENDPOINTS:
        try:
            req = urllib.request.Request(tpl.format(q), headers={
                "Accept": "application/dns-json",
                "User-Agent": "nas-deploy-assistant",
            })
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read(262144).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - 换下一个 DoH 服务
            continue
        for ans in (data.get("Answer") or []):
            if ans.get("type") != 1:
                continue
            ip = str(ans.get("data") or "").strip()
            try:
                addr = ipaddress.ip_address(ip)
            except ValueError:
                continue
            if addr.version == 4 and addr.is_global and ip not in ips:
                ips.append(ip)
    return ips


def resolve_public_ips(host: str, timeout: float = 4.0, force: bool = False) -> list[str]:
    """返回域名公网 IP 列表（内存 + 磁盘缓存 10 分钟），用于绕过被 hosts 污染的解析。"""
    now = time.time()
    if not force:
        hit = _DNS_CACHE.get(host)
        if hit and now - hit[0] <= DNS_TTL:
            return list(hit[1])
        cached = cache_get(f"dns:a:{host}", ttl=DNS_TTL)
        if isinstance(cached, list) and cached:
            _DNS_CACHE[host] = (now, list(cached))
            return list(cached)
    ips = doh_lookup(host, timeout=timeout)
    if ips:
        _DNS_CACHE[host] = (now, list(ips))
        cache_set(f"dns:a:{host}", ips)
    return ips


def pinned_request(method: str, url: str, headers: dict | None = None, body: bytes | None = None,
                   timeout: float = 8.0) -> tuple[int, bytes]:
    """按 DoH 真实 IP 建立 TLS 连接（SNI 与证书校验仍用原域名），返回 (状态码, 响应体)。

    GitHub 的真实 IP 会随时间轮换且部分 IP 不可达：首轮按缓存/DoH 结果逐个尝试（每次连接
    超时不超过 3.5 秒），全部失败时强制刷新 DoH 再试一轮新 IP，避免单个坏 IP 让请求白白超时。
    """
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not host:
        raise ValueError("仅支持 https 地址")
    port = parts.port or 443
    ips = resolve_public_ips(host, timeout=min(4.0, timeout))
    if not ips:
        ips = resolve_public_ips(host, timeout=min(4.0, timeout), force=True)
    if not ips:
        raise OSError(f"DoH 解析 {host} 失败")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    req_headers = {"User-Agent": "nas-deploy-assistant", **(headers or {}), "Host": host, "Connection": "close"}
    last_err: Exception | None = None
    tried: set[str] = set()
    for round_no in range(2):
        candidates = [ip for ip in ips if ip not in tried][:4]
        if not candidates:
            break
        for ip in candidates:
            tried.add(ip)
            raw = None
            try:
                ctx = ssl.create_default_context()
                connect_timeout = min(max(1.0, timeout), 3.5)
                raw = socket.create_connection((ip, port), timeout=connect_timeout)
                raw.settimeout(max(1.0, timeout))
                sock = ctx.wrap_socket(raw, server_hostname=host)
                conn = http.client.HTTPSConnection(ip, port, timeout=max(1.0, timeout), context=ctx)
                conn.sock = sock
                conn.request(method, path, body=body, headers=req_headers)
                resp = conn.getresponse()
                data = resp.read()
                status = resp.status
                conn.close()
                return status, data
            except Exception as exc:  # noqa: BLE001 - 换下一个 IP / 刷新 DNS 重试
                last_err = exc
                try:
                    if raw is not None:
                        raw.close()
                except OSError:
                    pass
        if round_no == 0:
            fresh = resolve_public_ips(host, timeout=min(4.0, timeout), force=True)
            ips = fresh or ips
    raise last_err or OSError(f"连接 {host} 失败")


def pinned_json(method: str, url: str, headers: dict | None = None, body: bytes | None = None,
                timeout: float = 8.0) -> tuple[int, dict | None, str]:
    """固定 IP 直连并解析 JSON，返回 (状态码, JSON 字典, 错误说明)；网络失败状态码为 0。"""
    try:
        status, raw = pinned_request(method, url, headers=headers, body=body, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return 0, None, str(exc)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        data = None
    if isinstance(data, dict):
        if status >= 400:
            return status, None, str(data.get("message") or data.get("error_description") or data.get("error") or f"HTTP {status}")
        return status, data, ""
    if status >= 400:
        return status, None, f"HTTP {status}"
    return status, {}, ""
