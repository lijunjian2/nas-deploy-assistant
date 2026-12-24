"""Docker Hub / 国内镜像仓库账号登录与仓库 Token（Registry Bearer Token）管理。

支持两类账号：
- mirror：毫秒镜像（docker.1ms.run）账号，用户名 + 用户中心创建的 Docker 密钥；国内网络可直连，
  登录后换取该镜像仓库的仓库 Token（Bearer），拉取镜像时自动携带，享受登录通道/更高限流。
- dockerhub：Docker Hub 官方账号，用户名 + 密码或个人访问令牌（PAT）；需要本机能访问
  hub.docker.com 与 auth.docker.io，登录后换取 Docker Hub 仓库 Token（登录用户拉取配额更高、可访问私有仓库）。

安全约束：凭据只保存在本机用户缓存目录（权限 600），且只会发送给对应仓库的认证服务：
毫秒镜像凭据只发往该镜像仓库自己的 token 接口，Docker Hub 凭据只发往 hub.docker.com / auth.docker.io，
绝不发往其他第三方镜像站。
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import net_accel

AUTH_FILE = "dockerhub_auth.json"
DOCKER_LOGIN_URL = "https://hub.docker.com/v2/users/login"
DOCKER_TOKEN_URL = "https://auth.docker.io/token"
DEFAULT_MIRROR_HOST = "docker.1ms.run"
# 支持账号登录（换取仓库 Token）的国内镜像仓库
AUTH_MIRROR_HOSTS = ("docker.1ms.run", "hub.rat.dev")
DOCKERHUB_PROVIDERS = (
    {"id": "mirror", "name": "毫秒镜像账号（docker.1ms.run）", "host": DEFAULT_MIRROR_HOST,
     "hint": "用户名填 1ms 账号，密码填用户中心创建的 Docker 密钥；国内网络可直接登录，登录后获得镜像站仓库 Token"},
    {"id": "dockerhub", "name": "Docker Hub 官方账号", "host": "hub.docker.com",
     "hint": "用户名 + 密码或个人访问令牌（PAT，账号开启两步验证时必须用 PAT）；需要本机能访问 Docker Hub 官方接口"},
)
_UA = "nas-deploy-assistant"
_LAST_TOKEN: dict = {}
_TOKEN_CACHE: dict[str, tuple[float, str]] = {}


def auth_file_path() -> Path:
    return net_accel.cache_dir() / AUTH_FILE


def _mask_secret(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    if len(s) <= 4:
        return "****"
    return f"{s[:2]}…{s[-2:]}"


def _mask_token(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    if len(t) <= 14:
        return "已获取"
    return f"{t[:6]}…{t[-4:]}"


def load_auth() -> dict | None:
    try:
        data = json.loads(auth_file_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("username") or not data.get("secret"):
        return None
    return data


def _save_auth(provider: str, username: str, secret: str, host: str = "") -> None:
    path = auth_file_path()
    payload = {
        "provider": provider,
        "username": username,
        "secret": secret,
        "host": host if provider == "mirror" else "hub.docker.com",
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def logout() -> dict:
    try:
        auth_file_path().unlink()
    except OSError:
        pass
    _TOKEN_CACHE.clear()
    _LAST_TOKEN.clear()
    return auth_status()


def _basic(username: str, secret: str) -> str:
    raw = f"{username}:{secret}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def basic_auth_for_realm(realm: str) -> str:
    """仓库返回的 Bearer 认证挑战中，若 realm 属于已登录的仓库，返回 Basic 凭据头；否则返回空串。"""
    cfg = load_auth()
    if not cfg:
        return ""
    host = (urllib.parse.urlsplit(realm).hostname or "").lower()
    if cfg.get("provider") == "mirror":
        saved_host = str(cfg.get("host") or DEFAULT_MIRROR_HOST).lower()
        if host == saved_host or host in AUTH_MIRROR_HOSTS:
            return _basic(cfg["username"], cfg["secret"])
        return ""
    if cfg.get("provider") == "dockerhub":
        if host in ("auth.docker.io", "index.docker.io", "registry-1.docker.io"):
            return _basic(cfg["username"], cfg["secret"])
    return ""


def _record_token(token: str, expires_in: int, scope: str, host: str, source: str) -> None:
    _LAST_TOKEN.clear()
    _LAST_TOKEN.update({
        "at": time.time(),
        "expires_at": time.time() + max(60, int(expires_in or 300)),
        "masked": _mask_token(token),
        "scope": scope,
        "host": host,
        "source": source,
    })


def token_status() -> dict:
    """最近一次获取到的仓库 Token 状态（不含明文）。"""
    if not _LAST_TOKEN:
        return {"has_token": False, "token_masked": "", "token_expires_in": 0, "token_scope": "", "token_host": "", "token_source": ""}
    left = int(max(0, float(_LAST_TOKEN.get("expires_at") or 0) - time.time()))
    return {
        "has_token": left > 0,
        "token_masked": _LAST_TOKEN.get("masked", "") if left > 0 else "",
        "token_expires_in": left,
        "token_scope": _LAST_TOKEN.get("scope", ""),
        "token_host": _LAST_TOKEN.get("host", ""),
        "token_source": _LAST_TOKEN.get("source", ""),
    }


def auth_status() -> dict:
    cfg = load_auth()
    tok = token_status()
    if cfg:
        provider = str(cfg.get("provider") or "")
        host = str(cfg.get("host") or "")
        name = "毫秒镜像账号" if provider == "mirror" else "Docker Hub 账号"
        message = f"已登录 {name}：{cfg.get('username')}（{host}）"
    else:
        provider, host, message = "", "", "无需登录即可浏览、筛选并安装全部镜像；登录仅用于自动获取仓库 Token（更高拉取配额 / 私有仓库）"
    return {
        "ok": True,
        "configured": bool(cfg),
        "provider": provider,
        "username": str((cfg or {}).get("username") or ""),
        "host": host,
        "masked": _mask_secret(str((cfg or {}).get("secret") or "")),
        "saved_at": str((cfg or {}).get("saved_at") or ""),
        "message": message,
        "providers": [dict(p) for p in DOCKERHUB_PROVIDERS],
        "mirror_hosts": list(AUTH_MIRROR_HOSTS),
        **tok,
    }


def _parse_json(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _error_text(status: int, body: bytes, err: str, kind: str) -> str:
    text = body.decode("utf-8", "replace").strip()[:160] if body else ""
    if status in (401, 403):
        if kind == "mirror":
            return "登录失败：用户名或 Docker 密钥不正确，或该账号未开通登录通道（" + (text or f"HTTP {status}") + "）"
        return "登录失败：Docker Hub 用户名或密码/个人访问令牌（PAT）不正确（如已开启两步验证请使用 PAT）"
    if status == 429:
        return "登录失败：请求过于频繁（HTTP 429），请稍后再试"
    if status:
        return f"登录失败：仓库认证服务返回 HTTP {status}" + (f"（{text}）" if text else "")
    host = "docker.1ms.run" if kind == "mirror" else "hub.docker.com / auth.docker.io"
    return f"无法连接 {host}（{err or '网络不可达'}）；如果是 Docker Hub 官方账号，请确认当前网络能访问 Docker Hub 或改用毫秒镜像账号登录"


def _mirror_token_request(host: str, username: str, secret: str, full_repo: str, timeout: float = 10.0) -> dict:
    """向国内镜像仓库申请仓库 Token（Basic 认证）。返回 {token, expires_in, status, body, error}。"""
    host = (host or DEFAULT_MIRROR_HOST).strip().lower()
    url = f"https://{host}/openapi/v1/auth/token?" + urllib.parse.urlencode({
        "service": host, "scope": f"repository:{full_repo}:pull",
    })
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept": "application/json",
        "Authorization": _basic(username, secret),
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            body = resp.read(512 * 1024)
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read(64 * 1024)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return {"token": "", "expires_in": 0, "status": 0, "body": b"", "error": str(exc)}
    data = _parse_json(body)
    token = str(data.get("access_token") or data.get("token") or "")
    return {"token": token, "expires_in": int(data.get("expires_in") or 1500), "status": status, "body": body, "error": ""}


def _dockerhub_requests(method: str, url: str, body: bytes | None, headers: dict, timeout: float) -> tuple[int, bytes, str]:
    """访问 Docker Hub 官方接口：先 DoH 真实 IP 直连，再回退系统 DNS/代理。"""
    pinned_err = ""
    try:
        status, raw = net_accel.pinned_request(method, url, headers=headers, body=body, timeout=timeout)
        if status:
            return status, raw, ""
    except Exception as exc:  # noqa: BLE001
        pinned_err = str(exc)
    req = urllib.request.Request(url, data=body, method=method, headers={**headers, "User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200) or 200, resp.read(512 * 1024), ""
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(64 * 1024), ""
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return 0, b"", pinned_err or str(exc)


def _dockerhub_login(username: str, secret: str, timeout: float = 4.0) -> tuple[int, dict, str]:
    body = json.dumps({"username": username, "password": secret}).encode("utf-8")
    status, raw, err = _dockerhub_requests("POST", DOCKER_LOGIN_URL, body, {
        "Accept": "application/json", "Content-Type": "application/json",
    }, timeout)
    return status, _parse_json(raw), err


def _dockerhub_token(username: str, secret: str, full_repo: str, timeout: float = 4.0) -> dict:
    url = DOCKER_TOKEN_URL + "?" + urllib.parse.urlencode({
        "service": "registry.docker.io", "scope": f"repository:{full_repo}:pull",
    })
    status, raw, err = _dockerhub_requests("GET", url, None, {
        "Accept": "application/json", "Authorization": _basic(username, secret),
    }, timeout)
    data = _parse_json(raw)
    token = str(data.get("token") or data.get("access_token") or "")
    return {"token": token, "expires_in": int(data.get("expires_in") or 300), "status": status, "body": raw, "error": err}


def login(provider: str, username: str, secret: str, host: str = "", timeout: float = 8.0) -> dict:
    """登录仓库账号并立即换取一次仓库 Token 验证权限；成功后凭据保存在本机。"""
    provider = (provider or "mirror").strip().lower()
    username = (username or "").strip()
    secret = (secret or "").strip()
    if not username:
        return {"ok": False, "error": "请填写账号用户名"}
    if not secret:
        return {"ok": False, "error": "请填写密码 / Docker 密钥 / 个人访问令牌（PAT）"}
    if len(username) > 128 or len(secret) > 512:
        return {"ok": False, "error": "账号或密码长度超出限制"}

    if provider == "mirror":
        host = (host or DEFAULT_MIRROR_HOST).strip().lower()
        host = host.replace("https://", "").replace("http://", "").rstrip("/")
        if host == "hub.rat.dev":
            host = DEFAULT_MIRROR_HOST  # hub.rat.dev 与毫秒镜像共用同一认证服务
        if host not in AUTH_MIRROR_HOSTS:
            return {"ok": False, "error": f"该镜像仓库不支持账号登录：{host}（支持：{', '.join(AUTH_MIRROR_HOSTS)}）"}
        res = _mirror_token_request(host, username, secret, "library/alpine", timeout=max(3.0, timeout))
        if not res.get("token") or res.get("status") != 200:
            return {"ok": False, "error": _error_text(res.get("status", 0), res.get("body", b""), res.get("error", ""), "mirror")}
        try:
            _save_auth("mirror", username, secret, host)
        except OSError as exc:
            return {"ok": False, "error": f"登录成功但保存凭据失败：{exc}"}
        _record_token(res["token"], res.get("expires_in", 1500), "repository:library/alpine:pull", host, "mirror")
        return {"ok": True, "message": f"已登录毫秒镜像账号 {username}，已获得仓库 Token（登录通道已生效）", **auth_status()}

    if provider == "dockerhub":
        status, data, err = _dockerhub_login(username, secret, timeout=min(4.5, max(2.5, timeout)))
        if status == 0:
            return {"ok": False, "error": _error_text(0, b"", err, "dockerhub")}
        if status in (401, 403):
            return {"ok": False, "error": _error_text(status, b"", "", "dockerhub")}
        if status != 200 or not data.get("token"):
            return {"ok": False, "error": _error_text(status, b"", "", "dockerhub")}
        tok = _dockerhub_token(username, secret, "library/alpine", timeout=min(4.5, max(2.5, timeout)))
        try:
            _save_auth("dockerhub", username, secret, "hub.docker.com")
        except OSError as exc:
            return {"ok": False, "error": f"登录成功但保存凭据失败：{exc}"}
        msg = f"已登录 Docker Hub 账号 {username}"
        if tok.get("token"):
            _record_token(tok["token"], tok.get("expires_in", 300), "repository:library/alpine:pull", "auth.docker.io", "dockerhub")
            msg += "，已获得仓库 Token（登录用户拉取配额已生效）"
        else:
            msg += "；但获取仓库 Token 失败（auth.docker.io 不可达），拉取时可能仍按匿名配额计算"
        return {"ok": True, "message": msg, **auth_status()}

    return {"ok": False, "error": f"不支持的登录方式：{provider}"}
