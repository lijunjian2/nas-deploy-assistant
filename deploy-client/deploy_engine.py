"""NAS部署助手 · Docker Compose 自动部署引擎。

仅依赖 paramiko（SSH/SFTP）与 Python 标准库，供 Windows 客户端调用，
也可独立作为命令行部署脚本使用。
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import zipfile
from dataclasses import dataclass, field
from typing import Callable

import paramiko

DEFAULT_DEPLOY_CODE = """# NAS部署助手 · 部署代码 v1
# 复制整段粘贴到客户端「部署代码」输入框，安装目录可在界面中修改
NASTOOL-DEPLOY-V1
image=nas-file-tool:1.0.0
container=nas-file-tool
port=58094
data_root=/tmp/zfsv3/nvme11/18688850462/data
app_data=/tmp/zfsv3/nvme11/18688850462/data/renamer-data
db_host=/zspace/zsrp/sqlite/zmusicv2
install_dir=/tmp/zfsv3/nvme11/18688850462/data/nas-file-tool-compose
"""

DEFAULTS: dict[str, str] = {
    "image": "nas-file-tool:1.0.0",
    "container": "nas-file-tool",
    "port": "58094",
    "data_root": "/tmp/zfsv3/nvme11/18688850462/data",
    "app_data": "/tmp/zfsv3/nvme11/18688850462/data/renamer-data",
    "db_host": "/zspace/zsrp/sqlite/zmusicv2",
    "install_dir": "/tmp/zfsv3/nvme11/18688850462/data/nas-file-tool-compose",
}

ALIASES: dict[str, str] = {
    "TOOL_IMAGE": "image",
    "CONTAINER_NAME": "container",
    "HOST_PORT": "port",
    "DATA_HOST": "data_root",
    "APP_DATA_HOST": "app_data",
    "DB_HOST": "db_host",
    "DATA_ROOT": "data_root",
    "MUSIC_ROOT": "music_root",
    "DB_PATH": "db_path",
    "DATA_DIR": "data_dir",
}

COMPOSE_PLUGIN_PATH = "/usr/local/lib/docker/cli-plugins/docker-compose"
ARCH_MAP = {"aarch64": "aarch64", "arm64": "aarch64", "x86_64": "amd64", "amd64": "amd64"}
LogFn = Callable[[str, str], None]


@dataclass
class DeployConfig:
    image: str = DEFAULTS["image"]
    container: str = DEFAULTS["container"]
    port: str = DEFAULTS["port"]
    data_root: str = DEFAULTS["data_root"]
    app_data: str = DEFAULTS["app_data"]
    db_host: str = DEFAULTS["db_host"]
    install_dir: str = DEFAULTS["install_dir"]
    music_root: str = "/data/music"
    db_path: str = "/db/zmusic.sqlite3"
    data_dir: str = "/app/data"
    extra: dict[str, str] = field(default_factory=dict)

    def env_text(self) -> str:
        pairs = [
            ("TOOL_IMAGE", self.image),
            ("CONTAINER_NAME", self.container),
            ("HOST_PORT", self.port),
            ("DATA_ROOT", "/data"),
            ("MUSIC_ROOT", self.music_root),
            ("DB_PATH", self.db_path),
            ("DATA_DIR", self.data_dir),
            ("DATA_HOST", self.data_root),
            ("APP_DATA_HOST", self.app_data),
            ("DB_HOST", self.db_host),
        ]
        return "\n".join(f"{k}={v}" for k, v in pairs) + "\n"


def parse_deploy_code(text: str) -> DeployConfig:
    """解析部署代码：支持 KEY=VALUE 文本块、JSON 对象、单行 | 分隔格式。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("部署代码不能为空")

    parsed: dict[str, str] = {}
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if not isinstance(obj, dict):
                raise ValueError("部署代码 JSON 必须是对象")
            for k, v in obj.items():
                parsed[str(k).strip().upper()] = str(v).strip()
        except json.JSONDecodeError as exc:
            raise ValueError(f"部署代码 JSON 格式错误：{exc}") from exc
    elif "\n" not in raw and "|" in raw:
        parts = [p.strip() for p in raw.split("|")]
        order = ["image", "container", "port", "data_root", "app_data", "db_host", "install_dir"]
        for idx, value in enumerate(parts):
            if idx < len(order) and value:
                parsed[order[idx].upper()] = value
    else:
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("NASTOOL-DEPLOY"):
                continue
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip().upper()
            value = value.strip().strip('"').strip("'")
            if key and value:
                parsed[key] = value

    cfg = DeployConfig()
    for key, value in parsed.items():
        name = ALIASES.get(key, key.lower())
        if name in ("image", "container", "port", "data_root", "app_data", "db_host",
                    "install_dir", "music_root", "db_path", "data_dir"):
            setattr(cfg, name, value)
        else:
            cfg.extra[key] = value

    if not re.fullmatch(r"\d{2,5}", cfg.port):
        raise ValueError(f"端口号无效：{cfg.port}")
    if not cfg.container or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", cfg.container):
        raise ValueError(f"容器名无效：{cfg.container}")
    for field_name in ("data_root", "app_data", "db_host", "install_dir"):
        value = getattr(cfg, field_name)
        if not value.startswith("/"):
            raise ValueError(f"{field_name} 必须是 NAS 上的绝对路径：{value}")
    return cfg


def make_project_zip(package_b64: str) -> bytes:
    """将内置 compose 项目包（base64 zip）解码并校验。"""
    data = base64.b64decode(package_b64.encode("ascii"))
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        for required in ("Dockerfile", "compose.yaml", "app/main.py", "app/web/index.html"):
            if required not in names:
                raise ValueError(f"内置部署包缺少文件：{required}")
    return data


class DeployError(RuntimeError):
    pass


class SSHClientWrapper:
    def __init__(self, host: str, port: int, username: str, password: str,
                 log: LogFn | None = None, timeout: float = 20.0):
        self.host = host
        self.port = port
        self.username = username
        self.log = log or (lambda msg, level="info": None)
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.log(f"连接 NAS SSH：{username}@{host}:{port}", "info")
        try:
            self.client.connect(host, port=port, username=username, password=password,
                                timeout=timeout, allow_agent=False, look_for_keys=False)
        except Exception as exc:
            raise DeployError(f"SSH 登录失败：{exc}") from exc

    def close(self) -> None:
        self.client.close()

    def run(self, cmd: str, timeout: int = 180, check: bool = True, quiet: bool = False) -> tuple[int, str, str]:
        if not quiet:
            self.log(f"$ {cmd}", "cmd")
        stdin, stdout, stderr = self.client.exec_command(cmd, timeout=timeout, get_pty=False)
        out_chunks: list[str] = []
        err_chunks: list[str] = []
        # 逐行读取，避免大输出卡死
        channel = stdout.channel
        while True:
            ready = False
            if channel.recv_ready():
                data = channel.recv(8192).decode("utf-8", "replace")
                out_chunks.append(data)
                ready = True
            if channel.recv_stderr_ready():
                data = channel.recv_stderr(8192).decode("utf-8", "replace")
                err_chunks.append(data)
                ready = True
            if channel.exit_status_ready() and not ready:
                break
            if not ready:
                time.sleep(0.05)
        code = channel.recv_exit_status()
        out = "".join(out_chunks).strip()
        err = "".join(err_chunks).strip()
        if not quiet and out:
            for line in out.splitlines()[-40:]:
                self.log(line, "out")
        if not quiet and err:
            for line in err.splitlines()[-20:]:
                self.log(line, "warn")
        if check and code != 0:
            raise DeployError(f"命令执行失败（退出码 {code}）：{cmd}\n{err or out}")
        return code, out, err

    def sftp(self) -> paramiko.SFTPClient:
        return self.client.open_sftp()


def compose_command(ssh: SSHClientWrapper) -> str | None:
    """探测或安装 Docker Compose CLI 插件；不可用时返回 None 以降级为 docker build/run。"""
    code, _, _ = ssh.run("sudo docker compose version", timeout=30, check=False, quiet=True)
    if code == 0:
        return "sudo docker compose"
    code, _, _ = ssh.run("sudo docker-compose version", timeout=30, check=False, quiet=True)
    if code == 0:
        return "sudo docker-compose"

    ssh.log("未检测到 Docker Compose，尝试自动安装 CLI 插件…", "info")
    _, arch, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
    arch_key = arch.strip().lower()
    if arch_key not in ARCH_MAP:
        ssh.log(f"不支持的 CPU 架构 {arch.strip()}，改用 docker build/run 等价部署", "warn")
        return None
    dl = ARCH_MAP[arch_key]
    urls = [
        f"https://ghproxy.net/https://github.com/docker/compose/releases/latest/download/docker-compose-linux-{dl}",
        f"https://github.com/docker/compose/releases/latest/download/docker-compose-linux-{dl}",
    ]
    for url in urls:
        cmd = (
            f"sudo mkdir -p /usr/local/lib/docker/cli-plugins && "
            f"sudo curl -fL --max-time 90 -o {COMPOSE_PLUGIN_PATH} '{url}' && "
            f"sudo chmod +x {COMPOSE_PLUGIN_PATH} && sudo docker compose version"
        )
        code, _, _ = ssh.run(cmd, timeout=120, check=False, quiet=True)
        if code == 0:
            ssh.log("Docker Compose CLI 插件安装成功", "ok")
            return "sudo docker compose"
    ssh.log("NAS 无法下载 Compose 插件，改用 docker build/run 等价部署（compose.yaml 仍保留）", "warn")
    return None


def norm_remote_path(path: str) -> str:
    """规范化 NAS 绝对路径，拒绝 .. 穿越。"""
    if not path or not path.startswith("/"):
        raise DeployError("路径必须是 NAS 上的绝对路径（以 / 开头）")
    parts: list[str] = []
    for seg in path.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            raise DeployError("路径不能包含 ..")
        parts.append(seg)
    return "/" + "/".join(parts)


def safe_dir_name(name: str) -> str:
    """校验待新建的文件夹名称。"""
    name = (name or "").strip()
    if not name or "/" in name or "\\" in name or name in (".", "..") or name.startswith(".") or len(name) > 80:
        raise DeployError("文件夹名称不合法：不能为空、含斜杠或以 . 开头，长度不超过 80")
    return name


def _remote_python(ssh: SSHClientWrapper, script: str, timeout: int = 30):
    """在 NAS 上以 sudo python3 执行脚本并返回 JSON 结果，避免 shell 引号与中文编码问题。"""
    encoded = base64.b64encode(script.encode("utf-8")).decode("ascii")
    code, out, err = ssh.run(
        f"sudo python3 -c \"import base64;exec(base64.b64decode('{encoded}'))\"",
        timeout=timeout, check=False, quiet=True,
    )
    if code != 0 or not out.strip():
        raise DeployError(f"读取 NAS 目录失败：{(err or out).strip()[:300]}")
    try:
        return json.loads(out.strip().splitlines()[-1])
    except json.JSONDecodeError as exc:
        raise DeployError(f"解析 NAS 目录响应失败：{exc}") from exc


_STORAGE_SPACES_SCRIPT = r"""
import glob, json, os
items, seen, zfs_roots = [], set(), []

def add(path, name, desc):
    if path in seen or not os.path.isdir(path):
        return
    seen.add(path)
    items.append({"name": name, "path": path, "desc": desc})

# 飞牛 OS 存储池的用户数据根：/tmp/zfsv3/<pool>/<uid>/data
for p in sorted(glob.glob('/tmp/zfsv3/*/*/data')):
    parts = p.split('/')
    pool, uid = parts[3], parts[4]
    zfs_roots.append(p)
    add(p, '存储空间 · ' + pool, uid + '/data')

# 飞牛团队空间（共享目录合并视图，仅保留一项）
for p in sorted(glob.glob('/tmp/zfsv3/share_merge/*')):
    if os.path.isdir(p):
        add(p, '团队空间', os.path.basename(p))
        break

# 未发现飞牛存储池时，回退到常见 NAS 挂载点（兼容其他 NAS 与外接存储）
if not zfs_roots:
    for p in ['/data_n001', '/data_n002', '/data', '/volume1', '/volume2', '/mnt/udisk', '/mnt/sdcard']:
        if os.path.isdir(p):
            try:
                if os.listdir(p):
                    add(p, os.path.basename(p), p)
            except OSError:
                pass

print(json.dumps(items, ensure_ascii=False))
"""


def list_storage_spaces(host: str, port: int, username: str, password: str) -> list[dict]:
    """枚举 NAS 存储空间根，用于客户端「选择存储位置」左侧列表。"""
    ssh = SSHClientWrapper(host, port, username, password, timeout=15)
    try:
        result = _remote_python(ssh, _STORAGE_SPACES_SCRIPT)
        return result if isinstance(result, list) else []
    finally:
        ssh.close()


def browse_remote_dirs(host: str, port: int, username: str, password: str, path: str = "/") -> list[dict]:
    """列出 NAS 指定路径下的直接子目录（含修改时间），用于存储空间逐级浏览。"""
    base = norm_remote_path(path)
    script = (
        "import json, os, time\n"
        f"base = {json.dumps(base, ensure_ascii=False)}\n"
        "out = []\n"
        "try:\n"
        "    names = sorted(os.listdir(base), key=lambda s: s.lower())\n"
        "except OSError:\n"
        "    names = []\n"
        "for name in names:\n"
        "    if name.startswith('.'):\n"
        "        continue\n"
        "    p = os.path.join(base, name)\n"
        "    try:\n"
        "        st = os.stat(p)\n"
        "        if os.path.isdir(p):\n"
        "            out.append({'name': name, 'path': p, 'mtime': "
        "time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime)), 'size': '-'})\n"
        "    except OSError:\n"
        "        pass\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    ssh = SSHClientWrapper(host, port, username, password, timeout=15)
    try:
        result = _remote_python(ssh, script)
        return result if isinstance(result, list) else []
    finally:
        ssh.close()


def list_remote_dirs(host: str, port: int, username: str, password: str, path: str = "/") -> list[dict]:
    """兼容旧调用名：等同于 browse_remote_dirs。"""
    return browse_remote_dirs(host, port, username, password, path)


def create_remote_dir(host: str, port: int, username: str, password: str,
                      parent: str, name: str) -> dict:
    """在 NAS 指定目录下新建文件夹，返回新目录信息。"""
    base = norm_remote_path(parent)
    child = safe_dir_name(name)
    target = norm_remote_path(base + "/" + child)
    script = (
        "import json, os, time\n"
        f"target = {json.dumps(target, ensure_ascii=False)}\n"
        "os.makedirs(target, exist_ok=True)\n"
        "st = os.stat(target)\n"
        "print(json.dumps({'name': os.path.basename(target), 'path': target, "
        "'mtime': time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime)), 'size': '-'}, ensure_ascii=False))\n"
    )
    ssh = SSHClientWrapper(host, port, username, password, timeout=15)
    try:
        return _remote_python(ssh, script)
    finally:
        ssh.close()


def test_connection(host: str, port: int, username: str, password: str) -> dict:
    ssh = SSHClientWrapper(host, port, username, password, timeout=15)
    try:
        _, uname, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
        _, dver, _ = ssh.run("sudo docker version --format '{{.Server.Version}}'", timeout=20, check=False, quiet=True)
        _, cname, _ = ssh.run("sudo docker ps --format '{{.Names}}'", timeout=20, check=False, quiet=True)
        return {
            "ok": True,
            "arch": uname.strip(),
            "docker_version": dver.strip(),
            "containers": [x.strip() for x in cname.splitlines() if x.strip()],
        }
    finally:
        ssh.close()


def deploy(
    host: str,
    port: int,
    username: str,
    password: str,
    install_dir: str,
    deploy_code: str,
    package_b64: str,
    log: LogFn | None = None,
) -> dict:
    """完整自动部署流程：SSH 登录 -> 上传 compose 项目 -> 构建镜像 -> 启动容器 -> 健康检查。"""
    emit = log or (lambda msg, level="info": None)
    cfg = parse_deploy_code(deploy_code)
    if install_dir.strip():
        cfg.install_dir = install_dir.strip()
    if not cfg.install_dir.startswith("/"):
        raise DeployError("安装目录必须是 NAS 上的绝对路径，例如 /tmp/.../nas-file-tool-compose")

    zip_bytes = make_project_zip(package_b64)
    ssh = SSHClientWrapper(host, port, username, password, log=emit)
    try:
        emit("校验 NAS 环境…", "stage")
        _, arch, _ = ssh.run("uname -m", timeout=15, check=False, quiet=True)
        _, dver, _ = ssh.run("sudo docker version --format '{{.Server.Version}}'", timeout=20, check=False, quiet=True)
        if not dver.strip():
            raise DeployError("NAS 上未检测到可用的 Docker 服务")
        emit(f"架构 {arch.strip()} / Docker {dver.strip()}", "ok")

        compose = compose_command(ssh)
        emit("Docker Compose 就绪" if compose else "使用 Docker 原生命令部署（与 compose.yaml 等价）", "ok")

        ts = time.strftime("%Y%m%d-%H%M%S")
        tmp_dir = f"/home/{username}/.nas-file-tool-upload-{ts}"
        zip_path = f"{tmp_dir}/project.zip"
        env_path = f"{tmp_dir}/.env"
        ssh.run(f"mkdir -p '{tmp_dir}'", timeout=20, check=True, quiet=True)
        sftp = ssh.sftp()
        try:
            emit(f"上传 Compose 项目包（{len(zip_bytes)} 字节）…", "stage")
            with sftp.file(zip_path, "wb") as fh:
                fh.write(zip_bytes)
            with sftp.file(env_path, "w") as fh:
                fh.write(cfg.env_text())
        finally:
            sftp.close()

        emit(f"解压项目至安装目录：{cfg.install_dir}", "stage")
        extract = (
            "import zipfile, os; "
            f"zipfile.ZipFile('{zip_path}').extractall('{cfg.install_dir}')"
        )
        ssh.run(
            f"sudo mkdir -p '{cfg.install_dir}' && "
            f"sudo python3 -c \"{extract}\" && "
            f"sudo cp '{env_path}' '{cfg.install_dir}/.env' && "
            f"sudo chown -R root:root '{cfg.install_dir}'",
            timeout=60,
        )

        # 处理同名旧容器：仅属于当前安装目录的 Compose 项目才原地更新，其余保留为 legacy 备份
        code, existing, _ = ssh.run(
            f"sudo docker inspect '{cfg.container}' --format '{{{{index .Config.Labels \"com.docker.compose.project.working_dir\"}}}}'",
            timeout=20, check=False, quiet=True,
        )
        workdir = existing.strip()
        is_same_project = (
            code == 0
            and workdir not in ("", "<no value>", "<nil>", "None")
            and workdir == cfg.install_dir.rstrip("/")
        )
        if code == 0:
            if is_same_project:
                emit(f"检测到当前 Compose 项目容器 {cfg.container}，将原地更新", "info")
            else:
                legacy = f"{cfg.container}-legacy-{ts}"
                emit(f"检测到旧版容器 {cfg.container}，重命名保留为 {legacy}（不删数据）", "stage")
                ssh.run(
                    f"sudo docker stop '{cfg.container}' && sudo docker rename '{cfg.container}' '{legacy}'",
                    timeout=60,
                )

        # AI Compose 医生：部署前诊断/修复内置 Compose 源码（架构适配、语法、校验）
        fixes: list[dict] = []
        builds_done: list[dict] = []
        ai_used = False
        compose_text = ""
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            if "compose.yaml" in zf.namelist():
                compose_text = zf.read("compose.yaml").decode("utf-8", "replace")
        if compose_text:
            from compose_doctor import prepare_compose, repair_after_failure
            prepared = prepare_compose(
                ssh, compose_text, log=emit, nas_arch=arch.strip(), occupied=set(),
                project_name=cfg.container, project_dir=cfg.install_dir, compose_source="builtin",
            )
            compose_text = prepared["compose"]
            fixes = list(prepared.get("fixes") or [])
            builds_done = list(prepared.get("builds") or [])
            ai_used = bool(prepared.get("ai_used"))
            for issue in fixes:
                if issue.get("level") == "fail" or issue.get("code") == "config_invalid":
                    continue
                if issue.get("fixed"):
                    emit(issue.get("message", ""), "info" if issue.get("level") != "warn" else "warn")
            if prepared["changed"] or compose:
                script = (
                    "import base64\n"
                    f"open({(cfg.install_dir + '/compose.yaml')!r}, 'w', encoding='utf-8')"
                    f".write(base64.b64decode({base64.b64encode(compose_text.encode('utf-8')).decode('ascii')!r}).decode('utf-8'))\n"
                )
                enc = base64.b64encode(script.encode("utf-8")).decode("ascii")
                ssh.run(
                    f"sudo python3 -c \"import base64;exec(base64.b64decode('{enc}'))\"",
                    timeout=30, check=False, quiet=True,
                )

        emit("构建镜像并启动容器…", "stage")
        if compose:

            def _compose_up() -> None:
                ssh.run(
                    f"cd '{cfg.install_dir}' && {compose} up -d --build --remove-orphans",
                    timeout=600,
                )

            try:
                _compose_up()
            except Exception as exc:
                err_text = str(exc)
                low_err = err_text.lower()
                if any(k in low_err for k in ("timeout", "timed out", "deadline", "i/o", "connection reset", "tls", "no such host")):
                    raise
                emit("Compose 启动失败，尝试自动诊断修复后重试…", "warn")
                repaired = repair_after_failure(
                    ssh, compose_text, err_text, log=emit, nas_arch=arch.strip(), occupied=set(),
                    project_name=cfg.container, project_dir=cfg.install_dir,
                )
                if not repaired:
                    raise
                compose_text = repaired["compose"]
                fixes.extend(repaired.get("fixes") or [])
                builds_done.extend(repaired.get("builds") or [])
                ai_used = ai_used or bool(repaired.get("ai_used"))
                script = (
                    "import base64\n"
                    f"open({(cfg.install_dir + '/compose.yaml')!r}, 'w', encoding='utf-8')"
                    f".write(base64.b64decode({base64.b64encode(compose_text.encode('utf-8')).decode('ascii')!r}).decode('utf-8'))\n"
                )
                enc = base64.b64encode(script.encode("utf-8")).decode("ascii")
                ssh.run(
                    f"sudo python3 -c \"import base64;exec(base64.b64decode('{enc}'))\"",
                    timeout=30, check=False, quiet=True,
                )
                emit("已应用修复，重新构建并启动容器…", "stage")
                _compose_up()
        else:
            run_args = (
                f"--name '{cfg.container}' --restart unless-stopped "
                f"-p '{cfg.port}:8000' "
                f"-e DATA_ROOT=/data -e MUSIC_ROOT={cfg.music_root} "
                f"-e DB_PATH={cfg.db_path} -e DATA_DIR={cfg.data_dir} -e PORT=8000 "
                f"-v '{cfg.data_root}:/data' -v '{cfg.app_data}:/app/data' "
                f"-v '{cfg.db_host}:/db' '{cfg.image}'"
            )
            ssh.run(f"cd '{cfg.install_dir}' && sudo docker build -t '{cfg.image}' .", timeout=600)
            ssh.run(f"sudo docker run -d {run_args}", timeout=120)

        emit("等待服务健康检查…", "stage")
        url = f"http://127.0.0.1:{cfg.port}/"
        healthy = False
        for attempt in range(30):
            code, out, _ = ssh.run(
                f"curl -s -o /dev/null -w '%{{http_code}}' --max-time 3 '{url}'",
                timeout=10, check=False, quiet=True,
            )
            if out.strip() == "200":
                healthy = True
                break
            time.sleep(2)
        if not healthy:
            raise DeployError(f"容器已启动，但 {url} 在 60 秒内未返回 HTTP 200，请查看容器日志")

        ssh.run(f"sudo docker ps --filter name='^{cfg.container}$' --format '{{{{.Status}}}} | {{{{.Ports}}}}'",
                timeout=20, check=False, quiet=True)
        emit("部署完成", "ok")
        return {
            "ok": True,
            "url": f"http://{host}:{cfg.port}/",
            "container": cfg.container,
            "image": cfg.image,
            "install_dir": cfg.install_dir,
            "port": cfg.port,
            "fixes": fixes,
            "builds": builds_done,
            "ai_used": ai_used,
        }
    finally:
        ssh.close()
