"""本地 HTTPS 隧道代理（仅允许 GitHub 域名）：绕过 hosts 屏蔽打开 GitHub 授权页。

背景：第三方 hosts 屏蔽列表会把 github.com 指向 127.0.0.1，系统默认浏览器因此打不开
GitHub 授权页。客户端自身可以通过 DoH 解析真实 IP 直连 GitHub，但浏览器不会。
本模块在 127.0.0.1 上临时开启一个只接受 CONNECT 的隧道代理：
  - 只允许 GitHub 相关域名（github.com / githubassets.com / githubusercontent.com 等），
    其它域名一律 403，避免变成通用代理；
  - 域名解析走 net_accel.resolve_public_ips（DoH 真实 IP），不走被污染的本地 hosts；
  - 只在调用方启动期间监听本机回环地址，随机端口。
随后用「独立配置目录 + --proxy-server」启动 Edge/Chrome，让授权页在不受 hosts 影响的
浏览器窗口里打开；登录 Cookie 保存在客户端缓存目录，下次直接复用。
"""

from __future__ import annotations

import os
import select
import socket
import subprocess
import threading
import time

import net_accel

ALLOWED_SUFFIXES = (
    "github.com",
    "githubassets.com",
    "githubusercontent.com",
    "github.io",
    "githubapp.com",
)
_CONNECT_TIMEOUT = 3.5
_RELAY_IDLE = 90.0
_HEAD_LIMIT = 16384


def host_allowed(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    if not h:
        return False
    return any(h == s or h.endswith("." + s) for s in ALLOWED_SUFFIXES)


def _recv_head(sock: socket.socket) -> bytes:
    buf = b""
    while b"\r\n\r\n" not in buf:
        if len(buf) > _HEAD_LIMIT:
            raise ValueError("header too large")
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    return buf


def _relay(a: socket.socket, b: socket.socket) -> None:
    socks = [a, b]
    last = time.time()
    while True:
        try:
            r, _, _ = select.select(socks, [], [], 5.0)
        except (OSError, ValueError):
            return
        if not r:
            if time.time() - last > _RELAY_IDLE:
                return
            continue
        last = time.time()
        for s in r:
            try:
                data = s.recv(65536)
            except OSError:
                return
            if not data:
                return
            other = b if s is a else a
            try:
                other.sendall(data)
            except OSError:
                return


class ConnectProxy:
    """只允许 GitHub 域名的本地 CONNECT 隧道代理。"""

    def __init__(self) -> None:
        self._srv: socket.socket | None = None
        self._conns: list[socket.socket] = []
        self._lock = threading.Lock()
        self._closed = False
        self.port = 0

    def start(self) -> int:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(64)
        self._srv = srv
        self.port = int(srv.getsockname()[1])
        threading.Thread(target=self._accept_loop, args=(srv,), daemon=True, name="gh-connect-proxy").start()
        return self.port

    def _accept_loop(self, srv: socket.socket) -> None:
        while not self._closed:
            try:
                client, _ = srv.accept()
            except OSError:
                return
            if self._closed:
                try:
                    client.close()
                except OSError:
                    pass
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _track(self, sock: socket.socket) -> None:
        with self._lock:
            if self._closed:
                try:
                    sock.close()
                except OSError:
                    pass
                return
            self._conns.append(sock)

    def _untrack(self, sock: socket.socket) -> None:
        with self._lock:
            if sock in self._conns:
                self._conns.remove(sock)

    @staticmethod
    def _dial(ips: list[str]) -> socket.socket | None:
        for ip in list(ips)[:4]:
            try:
                return socket.create_connection((ip, 443), timeout=_CONNECT_TIMEOUT)
            except OSError:
                continue
        return None

    def _reply(self, client: socket.socket, status: str) -> None:
        try:
            client.sendall(("HTTP/1.1 " + status + "\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").encode("ascii"))
        except OSError:
            pass

    def _handle(self, client: socket.socket) -> None:
        upstream = None
        try:
            client.settimeout(10.0)
            head = _recv_head(client)
            if not head:
                return
            first_line = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
            parts = first_line.split()
            if len(parts) < 2 or parts[0].upper() != "CONNECT":
                self._reply(client, "405 Only CONNECT Allowed")
                return
            authority = parts[1]
            if authority.startswith("["):
                host, _, port_text = authority[1:].partition("]:")
            else:
                host, _, port_text = authority.rpartition(":")
            port = int(port_text or 443)
            if port != 443 or not host_allowed(host):
                self._reply(client, "403 Forbidden")
                return
            ips = net_accel.resolve_public_ips(host, timeout=4.0)
            upstream = self._dial(ips)
            if upstream is None:
                # 缓存 IP 全部不可达时强制刷新 DoH 再试一轮（GitHub 入口 IP 会轮换）
                ips2 = net_accel.resolve_public_ips(host, timeout=4.0, force=True)
                upstream = self._dial([ip for ip in ips2 if ip not in ips])
            if upstream is None:
                self._reply(client, "502 Bad Gateway")
                return
            self._track(client)
            self._track(upstream)
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            client.settimeout(None)
            upstream.settimeout(None)
            rest = head.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in head else b""
            if rest:
                upstream.sendall(rest)
            _relay(client, upstream)
        except Exception:  # noqa: BLE001 - 单个连接失败不影响代理整体
            pass
        finally:
            for s in (client, upstream):
                if s is not None:
                    self._untrack(s)
                    try:
                        s.close()
                    except OSError:
                        pass

    def stop(self) -> None:
        self._closed = True
        srv, self._srv = self._srv, None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        with self._lock:
            conns, self._conns = self._conns, []
        for s in conns:
            try:
                s.close()
            except OSError:
                pass


_PROXY_LOCK = threading.Lock()
_PROXY: ConnectProxy | None = None


def ensure_proxy() -> int:
    """启动（或复用）本地隧道代理，返回端口；失败返回 0。"""
    global _PROXY
    with _PROXY_LOCK:
        if _PROXY is not None and _PROXY.port and not _PROXY._closed:  # noqa: SLF001
            return _PROXY.port
        try:
            proxy = ConnectProxy()
            proxy.start()
        except OSError:
            _PROXY = None
            return 0
        _PROXY = proxy
        return proxy.port


def stop_proxy() -> None:
    global _PROXY
    with _PROXY_LOCK:
        proxy, _PROXY = _PROXY, None
    if proxy is not None:
        proxy.stop()


def active_port() -> int:
    with _PROXY_LOCK:
        if _PROXY is not None and not _PROXY._closed:  # noqa: SLF001
            return _PROXY.port
    return 0


def find_browser() -> str:
    """查找可用的 Chromium 内核浏览器（Edge 优先，其次 Chrome）。"""
    env = os.environ
    pf = env.get("ProgramFiles", r"C:\Program Files")
    pf86 = env.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = env.get("LOCALAPPDATA", "")
    candidates = [
        os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(local, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


def browser_args(port: int, profile_dir: str, url: str) -> list[str]:
    return [
        f"--proxy-server=http://127.0.0.1:{int(port)}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--disable-background-networking",
        "--disable-features=Translate,msEdgeFirstRunExperience",
        "--new-window",
        url,
    ]


def open_in_proxy_browser(url: str) -> dict:
    """通过本地隧道代理 + 独立配置目录的浏览器打开页面（不受 hosts 屏蔽影响）。"""
    exe = find_browser()
    if not exe:
        return {"ok": False, "error": "未找到 Edge 或 Chrome 浏览器"}
    port = ensure_proxy()
    if not port:
        return {"ok": False, "error": "本地加速隧道启动失败"}
    profile = str(net_accel.cache_dir() / "oauth_browser_profile")
    try:
        os.makedirs(profile, exist_ok=True)
    except OSError:
        pass
    args = browser_args(port, profile, url)
    try:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([exe] + args, close_fds=True, creationflags=flags)  # noqa: S603 - 固定参数启动本机浏览器
    except OSError as exc:
        return {"ok": False, "error": f"启动浏览器失败：{exc}"}
    return {"ok": True, "browser": os.path.basename(exe), "port": port, "profile": profile}
