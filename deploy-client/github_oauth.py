"""GitHub OAuth 授权登录（Device Flow，无需 Client Secret）。

用户在 GitHub 授权页输入一次性授权码后，客户端轮询换取 access_token 并保存到
本地（与手动 Token 共用同一存储，商店的 GitHub API 请求自动使用该登录态）。
公开仓库只需只读权限，因此申请的 scope 仅为 read:user。

另有 hosts 屏蔽检测与一键解除：部分第三方 hosts 会把 github.com / api.github.com
指向 127.0.0.1，导致浏览器打不开 GitHub 授权页；解除操作需用户点击并经过系统
管理员授权（UAC），只注释掉 GitHub 相关回环条目，并先备份原 hosts。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

import net_accel
import login_proxy

GITHUB_WEB = "https://github.com"
GITHUB_API = "https://api.github.com"
DEVICE_CODE_URL = GITHUB_WEB + "/login/device/code"
ACCESS_TOKEN_URL = GITHUB_WEB + "/login/oauth/access_token"
DEVICE_VERIFY_URL = GITHUB_WEB + "/login/device"
CREATE_APP_URL = "https://github.com/settings/applications/new"
OAUTH_SCOPES = "read:user"
CLIENT_ID_FILE = "github_oauth_client.txt"
USER_FILE = "github_oauth_user.json"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{6,80}$")
# 内置 OAuth App Client ID：发布者按「创建 OAuth App 页面 → 勾选 Enable Device Flow」创建一次后
# 把 Client ID 填在这里即可随安装包发布，所有用户安装后直接点「登录 GitHub」就能授权，
# 不需要各自创建 OAuth App。Client ID 不是密钥，可以公开；Device Flow 不使用也不保存 Client Secret。
DEFAULT_CLIENT_ID = "Ov23linbTM9x6J5HXpr1"
# 界面/文档里的示例占位值：绝不能当作真实 Client ID 提交给 GitHub（否则 GitHub 返回 404）
PLACEHOLDER_CLIENT_IDS = {"iv1.0123456789abcdef", "iv1.xxxxxxxx", "ov23li..."}
_UA = "nas-deploy-assistant"

_LOCK = threading.RLock()
_FLOW: dict = {
    "id": 0, "status": "idle", "user_code": "", "verification_uri": "",
    "device_code": "", "expires_at": 0.0, "interval": 5, "next_poll": 0.0,
    "error": "", "message": "", "client_id": "", "slow_down": 0,
}
_FLOW_SEQ = 0
# 保存的令牌自动校验节流：同一分钟内只在线校验一次，避免网络慢时每次刷新状态都卡住
_VERIFY_STATE: dict = {"at": 0.0}


def client_id_path():
    return net_accel.cache_dir() / CLIENT_ID_FILE


def user_profile_path():
    return net_accel.cache_dir() / USER_FILE


def client_id_valid(cid: str) -> bool:
    """Client ID 是否像真实值：格式合规且不是文档示例占位值。"""
    cid = (cid or "").strip()
    return bool(CLIENT_ID_RE.fullmatch(cid)) and cid.lower() not in PLACEHOLDER_CLIENT_IDS


def _clean_client_id(value: str) -> str:
    cid = (value or "").strip()
    if not cid or cid.lower() in PLACEHOLDER_CLIENT_IDS:
        return ""
    return cid


def _file_client_id() -> str:
    """读取本地保存的 Client ID；历史遗留的示例占位值会被忽略并清除。"""
    try:
        raw = client_id_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if not raw:
        return ""
    cid = _clean_client_id(raw)
    if not cid:
        try:
            client_id_path().unlink()
        except OSError:
            pass
        return ""
    return cid if client_id_valid(cid) else ""


def oauth_client_id() -> str:
    """OAuth App Client ID：环境变量 > 本地配置 > 安装包内置默认值。"""
    env = _clean_client_id(os.environ.get("GITHUB_OAUTH_CLIENT_ID") or "")
    if env and client_id_valid(env):
        return env
    file_cid = _file_client_id()
    if file_cid:
        return file_cid
    dft = _clean_client_id(DEFAULT_CLIENT_ID)
    return dft if client_id_valid(dft) else ""


def client_id_source() -> str:
    env = _clean_client_id(os.environ.get("GITHUB_OAUTH_CLIENT_ID") or "")
    if env and client_id_valid(env):
        return "env"
    if _file_client_id():
        return "file"
    dft = _clean_client_id(DEFAULT_CLIENT_ID)
    if dft and client_id_valid(dft):
        return "builtin"
    return ""


def save_client_id(client_id: str) -> dict:
    """校验并保存 OAuth App Client ID（Client ID 不是密钥，可明文保存）。"""
    cid = (client_id or "").strip()
    if not cid:
        try:
            client_id_path().unlink()
        except OSError:
            pass
        return {"ok": True, "client_id": "", "message": "已清除 OAuth Client ID"}
    if cid.lower() in PLACEHOLDER_CLIENT_IDS:
        return {"ok": False, "error": "这是界面示例占位值，不是真实 Client ID：请填写 GitHub OAuth App 页面上的 Client ID（形如 Iv1.xxxxxxxxxxxxxxxx 或 Ov23li…）"}
    if not CLIENT_ID_RE.fullmatch(cid):
        return {"ok": False, "error": "Client ID 格式不正确：应为 GitHub OAuth App 页面显示的 Client ID（如 Iv1.xxxxxxxx 或 Ov23li…）"}
    try:
        path = client_id_path()
        path.write_text(cid, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError as exc:
        return {"ok": False, "error": f"写入 OAuth Client ID 失败：{exc}"}
    return {"ok": True, "client_id": cid, "message": "OAuth Client ID 已保存"}


def _token_fingerprint(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()[:16]


def clear_profile() -> None:
    try:
        user_profile_path().unlink()
    except OSError:
        pass


def load_profile() -> dict | None:
    """返回当前 Token 对应的 GitHub 账号信息；手动粘贴的 Token 或已退出登录时返回 None。"""
    try:
        from app_store import github_token
        token = github_token()
        if not token:
            return None
        data = json.loads(user_profile_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("token_fp") != _token_fingerprint(token):
        return None
    if not data.get("login"):
        return None
    return {k: data.get(k) for k in ("login", "name", "avatar_url", "html_url", "id", "saved_at")}


def _save_profile(user: dict, token: str) -> dict:
    profile = {
        "login": str(user.get("login") or ""),
        "name": str(user.get("name") or ""),
        "avatar_url": str(user.get("avatar_url") or ""),
        "html_url": str(user.get("html_url") or ""),
        "id": user.get("id"),
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "token_fp": _token_fingerprint(token),
    }
    try:
        path = user_profile_path()
        path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass
    return {k: profile.get(k) for k in ("login", "name", "avatar_url", "html_url", "id", "saved_at")}


def _public_flow() -> dict:
    with _LOCK:
        f = dict(_FLOW)
    now = time.time()
    flow = {
        "status": f["status"],
        "user_code": f["user_code"] if f["status"] == "pending" else "",
        "verification_uri": f["verification_uri"] if f["status"] == "pending" else "",
        "error": f["error"],
        "message": f["message"],
        "interval": f["interval"],
        "expires_in": max(0, int(f["expires_at"] - now)) if f["status"] == "pending" else 0,
        "client_id": f["client_id"],
    }
    return flow


def refresh_token_status(force: bool = False, timeout: float = 6.0) -> dict:
    """校验本机保存的访问令牌（OAuth 登录或手动 Token），返回最新 Token 状态。

    节流：60 秒内只在线校验一次；网络失败不会清除令牌或判为失效。
    """
    from app_store import github_token_info, verify_github_token

    info = github_token_info()
    if not info.get("configured"):
        return info
    if info.get("valid") is None or force:
        now = time.time()
        if force or now - float(_VERIFY_STATE.get("at") or 0.0) > 60.0:
            _VERIFY_STATE["at"] = now
            info = verify_github_token(timeout=timeout)
    return info


def oauth_status() -> dict:
    """登录态总览：账号信息、Token 脱敏与自动校验状态、OAuth Client ID 配置与 hosts 屏蔽提示。"""
    from app_store import github_token_info

    info = refresh_token_status()
    profile = load_profile() if info.get("configured") else None
    kind = info.get("kind", "")
    saved_at = info.get("saved_at", "")
    if profile and kind != "oauth":
        # 兼容旧版本（升级前已授权登录、当时未写入来源元数据）：以账号档案判定为授权登录令牌
        kind = "oauth"
        saved_at = saved_at or str(profile.get("saved_at") or "")
    cid = oauth_client_id()
    src = client_id_source()
    token_valid = info.get("valid")
    token_hint = ""
    if info.get("configured"):
        if token_valid is True:
            token_hint = str(info.get("message") or "访问令牌已验证")
        elif token_valid is False:
            token_hint = str(info.get("message") or "访问令牌已失效，请重新授权登录")
        else:
            token_hint = str(info.get("message") or "访问令牌已自动保存，正在验证…")
    return {
        "ok": True,
        "configured": bool(info.get("configured")),
        "masked": info.get("masked", ""),
        "valid": token_valid,
        "message": info.get("message", ""),
        "source": info.get("source", ""),
        "kind": kind,
        "saved_at": saved_at,
        "token_valid": token_valid,
        "token_message": token_hint,
        "mode": "oauth" if profile else ("token" if info.get("configured") else ""),
        "user": profile,
        "client_id": cid,
        "client_id_source": src,
        "client_builtin": src == "builtin",
        "client_ready": bool(cid),
        "hosts_block": net_accel.hosts_block_hint("github.com"),
        "hosts_block_api": net_accel.hosts_block_hint("api.github.com"),
        "flow": _public_flow(),
    }


# ---------------------------------------------------------------------------
# OAuth 请求：优先真实 IP 直连（绕过 hosts 屏蔽），失败再走系统代理/DNS
# ---------------------------------------------------------------------------

def _urllib_post_form(url: str, form: dict, timeout: float) -> tuple[int, dict | None, str]:
    body = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": _UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read()
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return 0, None, str(exc)
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        data = None
    if isinstance(data, dict):
        return status, data, ""
    return status, None, f"HTTP {status}"


def _oauth_post(url: str, form: dict, timeout: float = 10.0) -> tuple[int, dict | None, str]:
    body = urllib.parse.urlencode(form).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": _UA,
    }
    proxies = urllib.request.getproxies()
    use_proxy_first = bool(proxies.get("https") or proxies.get("http"))
    order = ("proxy", "pinned") if use_proxy_first else ("pinned", "proxy")
    last = (0, None, "")
    for route in order:
        if route == "pinned":
            try:
                status, raw = net_accel.pinned_request("POST", url, headers=headers, body=body, timeout=timeout)
            except Exception as exc:  # noqa: BLE001 - 线路失败，尝试下一条
                status, raw, err = 0, b"", str(exc)
            else:
                try:
                    parsed = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict):
                    return status, parsed, ""
                if status >= 400:
                    return status, None, f"HTTP {status}"
                return status, {}, ""
        else:
            status, data, err = _urllib_post_form(url, form, timeout)
        if status:
            return status, data, err
        last = (status, data, err)
    return last


def _friendly_error(status: int, data: dict | None, err: str) -> str:
    data = data or {}
    code = str(data.get("error") or "").strip()
    desc = str(data.get("error_description") or "").strip()
    if code == "device_flow_disabled":
        return "该 OAuth App 没有开启 Device Flow：请到 GitHub → Settings → Developer settings → OAuth Apps → 你的应用，勾选 Enable Device Flow 后重试"
    if code == "unauthorized_client" or code == "incorrect_client_credentials":
        return "Client ID 无效或与该 OAuth App 不匹配，请检查是否复制了完整的 Client ID"
    if code == "unsupported_grant_type":
        return "该 OAuth App 不支持 Device Flow，请勾选 Enable Device Flow 后重试"
    if status == 404 or code == "Not Found":
        return "Client ID 无效或不存在（GitHub 返回 404），请确认复制的是 OAuth App 的 Client ID"
    if code == "slow_down":
        return "请求过于频繁，已自动放慢轮询速度"
    if code == "authorization_pending":
        return "等待在 GitHub 页面确认授权…"
    if code == "expired_token":
        return "授权码已过期，请重新获取"
    if code == "access_denied":
        return "你已取消 GitHub 授权"
    if status == 403 or status == 429:
        return f"GitHub 暂时限制了请求（HTTP {status}），请稍后再试"
    if desc:
        return f"GitHub 返回错误：{desc}（{code or status}）"
    if code:
        return f"GitHub 返回错误：{code}（HTTP {status}）"
    if err:
        return f"无法连接 GitHub 授权服务：{err}"
    return f"GitHub 授权服务返回异常（HTTP {status}）"


def oauth_start(client_id: str = "", timeout: float = 12.0) -> dict:
    """第一步：用 Client ID 申请设备授权码（user_code + 验证地址）。"""
    global _FLOW_SEQ
    cid = (client_id or "").strip()
    if cid:
        dft = _clean_client_id(DEFAULT_CLIENT_ID)
        if not (dft and cid == dft):
            saved = save_client_id(cid)
            if not saved.get("ok"):
                return {"ok": False, "error": saved.get("error", "Client ID 无效")}
    else:
        cid = oauth_client_id()
    if not cid:
        return {"ok": False, "need_client_id": True,
                "error": "尚未配置 GitHub OAuth App：请按提示创建一次 OAuth App 并填写 Client ID（只需发布者创建一次，可内置到安装包，之后所有用户点「获取授权码」即可登录）"}
    if (os.environ.get("GITHUB_OAUTH_CLIENT_ID") or "").strip() and cid == os.environ.get("GITHUB_OAUTH_CLIENT_ID", "").strip():
        cid = cid.strip()
    status, data, err = _oauth_post(DEVICE_CODE_URL, {"client_id": cid, "scope": OAUTH_SCOPES}, timeout=timeout)
    if status != 200 or not isinstance(data, dict) or not data.get("device_code"):
        msg = _friendly_error(status, data, err)
        with _LOCK:
            _FLOW.update({"status": "error", "error": msg, "message": msg, "user_code": "", "device_code": ""})
        return {"ok": False, "error": msg, "status": "error", "client_id": cid}
    now = time.time()
    interval = max(5, int(data.get("interval") or 5))
    with _LOCK:
        _FLOW_SEQ += 1
        _FLOW.update({
            "id": _FLOW_SEQ,
            "status": "pending",
            "user_code": str(data.get("user_code") or ""),
            "verification_uri": str(data.get("verification_uri") or DEVICE_VERIFY_URL),
            "device_code": str(data.get("device_code") or ""),
            "expires_at": now + max(60, int(data.get("expires_in") or 900)),
            "interval": interval,
            "next_poll": now + interval,
            "error": "",
            "message": "已获取授权码，请在 GitHub 授权页输入下方授权码",
            "client_id": cid,
            "slow_down": 0,
        })
    return {"ok": True, "status": "pending", **{k: v for k, v in _public_flow().items() if k != "status"},
            "client_id": cid}


def oauth_poll(timeout: float = 8.0) -> dict:
    """轮询换取 access_token。授权成功后自动保存 Token 并读取 GitHub 账号信息。"""
    with _LOCK:
        if _FLOW["status"] != "pending":
            status = _FLOW["status"]
            flow = _public_flow()
        else:
            status = "pending"
            flow = None
            now = time.time()
            if now >= float(_FLOW["expires_at"]):
                _FLOW.update({"status": "expired", "error": "授权码已过期，请重新获取",
                              "message": "授权码已过期", "user_code": "", "device_code": ""})
                status, flow = "expired", _public_flow()
            elif now < float(_FLOW["next_poll"]):
                return {"ok": True, "status": "pending", **_public_flow(), "user": None}
            else:
                device_code = _FLOW["device_code"]
                cid = _FLOW["client_id"]
                interval = int(_FLOW["interval"])
                _FLOW["next_poll"] = now + interval
    if status != "pending" or flow is not None:
        return {"ok": status in ("success",), "status": status, **flow,
                "user": load_profile() if status == "success" else None,
                "error": flow.get("error", "")}

    http_status, data, err = _oauth_post(ACCESS_TOKEN_URL, {
        "client_id": cid,
        "device_code": device_code,
        "grant_type": DEVICE_GRANT,
    }, timeout=timeout)
    data = data or {}
    token = str(data.get("access_token") or "").strip()
    if http_status == 200 and token:
        from app_store import _github_request, github_token_info, mark_token_valid, save_github_token

        # GitHub 授权服务器已签发的令牌：先立即写入本机凭据文件，避免在线校验偶发超时把已授权令牌误判为保存失败
        saved = save_github_token(token, verify=False, source="oauth")
        if not saved.get("ok"):
            msg = str(saved.get("error") or "GitHub 登录凭据保存失败")
            with _LOCK:
                _FLOW.update({"status": "error", "error": msg, "message": msg, "device_code": "", "user_code": ""})
            return {"ok": False, "status": "error", "error": msg, **_public_flow(), "user": None}
        profile = None
        u_status, u_data, u_err = _github_request(GITHUB_API + "/user", token=token, timeout=timeout)
        if u_status == 200 and isinstance(u_data, dict) and u_data.get("login"):
            profile = _save_profile(u_data, token)
            login = str(u_data.get("login") or "")
            mark_token_valid("访问令牌已随 GitHub 授权自动保存并通过验证（配额 5000 次/小时）")
            _VERIFY_STATE["at"] = time.time()
        else:
            # 拿不到资料也不影响登录态（Token 已落盘生效）；用占位信息提示，后台自动复核
            login = "GitHub 用户"
            profile = _save_profile({"login": login, "html_url": "https://github.com"}, token)
            _VERIFY_STATE["at"] = 0.0
        masked = str(github_token_info().get("masked") or saved.get("masked") or "")
        msg = f"GitHub 授权登录成功，已自动获取并保存访问令牌" + (f"（{masked}）" if masked else "")
        with _LOCK:
            _FLOW.update({"status": "success", "error": "", "message": msg,
                          "device_code": "", "user_code": "", "verification_uri": ""})
        return {"ok": True, "status": "success", "message": msg, "user": profile,
                "token_saved": True, "token_masked": masked, "flow": _public_flow()}

    code = str(data.get("error") or "")
    now = time.time()
    if code == "authorization_pending" or (http_status == 200 and not code and not token):
        with _LOCK:
            if _FLOW["status"] == "pending":
                _FLOW["message"] = "等待在 GitHub 授权页确认授权…"
            return {"ok": True, "status": "pending", **_public_flow(), "user": None}
    if code == "slow_down":
        with _LOCK:
            if _FLOW["status"] == "pending":
                _FLOW["interval"] = int(_FLOW["interval"]) + 5
                _FLOW["next_poll"] = now + _FLOW["interval"]
                _FLOW["slow_down"] = int(_FLOW.get("slow_down") or 0) + 1
                _FLOW["message"] = "GitHub 要求放慢轮询，已自动调整间隔…"
            return {"ok": True, "status": "pending", **_public_flow(), "user": None}
    if code == "expired_token":
        with _LOCK:
            _FLOW.update({"status": "expired", "error": "授权码已过期，请重新获取",
                          "message": "授权码已过期", "user_code": "", "device_code": ""})
        return {"ok": False, "status": "expired", "error": _FLOW["error"], **_public_flow(), "user": None}
    if code == "access_denied":
        msg = "你已取消 GitHub 授权"
        with _LOCK:
            _FLOW.update({"status": "denied", "error": msg, "message": msg, "user_code": "", "device_code": ""})
        return {"ok": False, "status": "denied", "error": msg, **_public_flow(), "user": None}
    if http_status == 0:
        # 临时网络失败：保留 pending，下一轮继续轮询
        with _LOCK:
            if _FLOW["status"] == "pending":
                _FLOW["message"] = f"网络暂时不可用，正在重试：{err or '连接失败'}"
            return {"ok": True, "status": "pending", **_public_flow(), "user": None}
    msg = _friendly_error(http_status, data, err)
    with _LOCK:
        _FLOW.update({"status": "error", "error": msg, "message": msg, "user_code": "", "device_code": ""})
    return {"ok": False, "status": "error", "error": msg, **_public_flow(), "user": None}


def _verify_url() -> str:
    with _LOCK:
        return _FLOW.get("verification_uri") or DEVICE_VERIFY_URL


def open_github_page(url: str, prefer_proxy: bool = False) -> dict:
    """打开 GitHub 页面（授权页 / 创建 OAuth App 页）。

    hosts 被屏蔽（github.com 指向 127.0.0.1）时，系统默认浏览器打不开 GitHub：
    改用 login_proxy 的本地加速隧道 + 独立配置目录的 Edge/Chrome 窗口打开，绕开 hosts。
    hosts 未被屏蔽时直接用系统默认浏览器打开（可复用已有登录状态）。
    """
    blocked = bool(net_accel.hosts_block_hint("github.com"))
    if prefer_proxy or blocked:
        try:
            res = login_proxy.open_in_proxy_browser(url)
        except Exception as exc:  # noqa: BLE001 - 加速通道失败时退回默认浏览器
            res = {"ok": False, "error": str(exc)}
        if res.get("ok"):
            return {
                "ok": True, "url": url, "opened": True, "mode": "proxy",
                "browser": res.get("browser", ""), "port": res.get("port", 0),
                "message": "已通过内置加速通道在独立浏览器窗口打开 GitHub 授权页（不受 hosts 屏蔽影响；首次使用需在该窗口登录 GitHub 账号）",
            }
        try:
            opened = bool(webbrowser.open(url))
        except Exception:  # noqa: BLE001
            opened = False
        return {
            "ok": True, "url": url, "opened": opened, "mode": "default",
            "proxy_error": res.get("error", ""),
            "message": f"加速窗口打开失败（{res.get('error') or '未知原因'}），已改用默认浏览器打开；若页面打不开请点「一键解除 hosts 屏蔽」或用手机访问 github.com/login/device",
        }
    try:
        opened = bool(webbrowser.open(url))
    except Exception:  # noqa: BLE001
        opened = False
    return {
        "ok": True, "url": url, "opened": opened, "mode": "default",
        "message": "已在默认浏览器打开 GitHub 授权页",
    }


def oauth_open_verify(prefer_proxy: bool = False) -> dict:
    """用浏览器打开 GitHub 授权页面（hosts 被屏蔽时自动走内置加速通道）。"""
    return open_github_page(_verify_url(), prefer_proxy=prefer_proxy)


def oauth_open_create_app(prefer_proxy: bool = False) -> dict:
    return open_github_page(CREATE_APP_URL, prefer_proxy=prefer_proxy)


def oauth_cancel() -> dict:
    with _LOCK:
        _FLOW.update({"status": "idle", "user_code": "", "device_code": "", "verification_uri": "",
                      "error": "", "message": ""})
    return {"ok": True, **_public_flow()}


def oauth_logout() -> dict:
    """退出 GitHub 授权登录：清除本地 Token 与账号信息。"""
    from app_store import save_github_token

    save_github_token("")
    clear_profile()
    oauth_cancel()
    _VERIFY_STATE["at"] = 0.0
    return oauth_status()


# ---------------------------------------------------------------------------
# hosts 屏蔽检测与一键解除（需管理员授权）
# ---------------------------------------------------------------------------

_GITHUB_HOSTS = {"github.com", "api.github.com", "raw.githubusercontent.com",
                 "github.dev", "gist.github.com", "github.io"}
_GITHUB_HOST_SUFFIXES = (".githubusercontent.com", ".githubassets.com")
_LOOPBACK = {"127.0.0.1", "0.0.0.0", "::1"}
_UNBLOCK_MARK = "# [已解除屏蔽] "


def _is_github_host(host: str) -> bool:
    h = host.strip().lower().rstrip(".")
    return h in _GITHUB_HOSTS or h == "githubusercontent.com" or h.endswith(_GITHUB_HOST_SUFFIXES)


def filter_hosts_text(text: str) -> tuple[str, list[str]]:
    """注释掉 hosts 中把 GitHub 相关域名指向回环地址的条目，返回 (新内容, 被解除的条目)。"""
    out: list[str] = []
    removed: list[str] = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        eol = line[len(body):]
        code, sep, comment = body.partition("#")
        parts = code.split()
        if len(parts) >= 2 and parts[0].lower() in _LOOPBACK:
            hosts = parts[1:]
            gh = [h for h in hosts if _is_github_host(h)]
            if gh:
                removed.append(body.strip())
                rest = [h for h in hosts if not _is_github_host(h)]
                if rest:
                    prefix = body[:len(body) - len(body.lstrip())]
                    rebuilt = prefix + parts[0] + " " + " ".join(rest)
                    if sep:
                        rebuilt += " #" + comment
                    out.append(rebuilt + eol)
                else:
                    out.append(_UNBLOCK_MARK + body.strip() + eol)
                continue
        out.append(line)
    return "".join(out), removed


def hosts_path() -> str:
    windir = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    return os.path.join(windir, "System32", "drivers", "etc", "hosts")


def unblock_github_hosts() -> dict:
    """移除（注释）hosts 中屏蔽 GitHub 的条目。会弹出 UAC 管理员授权，修改前自动备份。"""
    if os.name != "nt":
        return {"ok": False, "error": "自动解除 hosts 屏蔽仅支持 Windows，请手动编辑 /etc/hosts 删除 GitHub 相关条目"}
    path = hosts_path()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            original = fh.read()
    except OSError as exc:
        return {"ok": False, "error": f"读取 hosts 失败：{exc}"}
    new_text, removed = filter_hosts_text(original)
    if not removed:
        net_accel._HOST_HINT.clear()  # noqa: SLF001 - 刷新缓存提示
        return {"ok": True, "removed": 0, "message": "hosts 中没有发现屏蔽 GitHub 的条目"}
    cache = net_accel.cache_dir()
    backup = cache / f"hosts.backup.{int(time.time())}.txt"
    new_file = cache / "hosts.unblocked.txt"
    script = cache / "hosts_unblock.ps1"
    try:
        with open(backup, "w", encoding="utf-8", newline="") as fh:
            fh.write(original)
        with open(new_file, "w", encoding="utf-8", newline="") as fh:
            fh.write(new_text)
        ps = (
            "$ErrorActionPreference = 'Stop'\n"
            f"Copy-Item -LiteralPath {json.dumps(path)} -Destination {json.dumps(str(backup))} -Force\n"
            f"Copy-Item -LiteralPath {json.dumps(str(new_file))} -Destination {json.dumps(path)} -Force\n"
            "& ipconfig /flushdns | Out-Null\n"
        )
        script.write_text(ps, encoding="utf-8-sig")
    except OSError as exc:
        return {"ok": False, "error": f"准备 hosts 修复文件失败：{exc}"}
    cmd = (
        "Start-Process -FilePath 'powershell.exe' -Verb RunAs -Wait -WindowStyle Hidden "
        "-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',"
        + "'\"" + str(script) + "\"'"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
            capture_output=True, text=True, timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "等待管理员授权超时，请重试"}
    except OSError as exc:
        return {"ok": False, "error": f"无法启动管理员授权：{exc}"}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            after = fh.read()
    except OSError as exc:
        return {"ok": False, "error": f"修复后读取 hosts 失败：{exc}"}
    remaining, _ = filter_hosts_text(after)
    if remaining != after:
        err_out = (proc.stdout or "") + (proc.stderr or "")
        tip = "已取消管理员授权或权限不足" if proc.returncode != 0 or err_out.strip() else "写入 hosts 未生效"
        return {"ok": False, "error": f"解除屏蔽失败：{tip}。可手动用管理员记事本编辑 {path}", "backup": str(backup)}
    net_accel._HOST_HINT.clear()  # noqa: SLF001 - 让屏蔽检测重新读取
    net_accel.resolve_public_ips("github.com", force=True)
    net_accel.resolve_public_ips("api.github.com", force=True)
    return {
        "ok": True,
        "removed": len(removed),
        "backup": str(backup),
        "message": f"已解除 {len(removed)} 条 GitHub hosts 屏蔽（原文件已备份到 {backup}）",
    }
