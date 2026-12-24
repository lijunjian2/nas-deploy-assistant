"""生成内置 Compose 项目包并打包 Windows 单文件客户端 exe。"""

from __future__ import annotations

import base64
import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = Path(__file__).resolve().parent


def make_package_b64() -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in ("Dockerfile", "compose.yaml", ".env.example", "deploy-code.txt"):
            p = ROOT / name
            if p.exists():
                zf.write(p, name)
        for p in sorted((ROOT / "app").rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                zf.write(p, p.relative_to(ROOT).as_posix())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def main() -> None:
    dist_dir = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else CLIENT / "dist"
    b64 = make_package_b64()
    (CLIENT / "package_b64.py").write_text(
        '"""自动生成的内置 Compose 项目包（base64 zip）。"""\n\n'
        f'PACKAGE_B64 = "{b64}"\n',
        encoding="utf-8",
    )
    print(f"package_b64.py 已生成：{len(b64)} 字符")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "NAS部署助手",
        "--distpath", str(dist_dir),
        "--workpath", str(CLIENT / "build"),
        "--specpath", str(CLIENT / "build"),
        "--hidden-import", "paramiko",
        "--hidden-import", "webview",
        "--collect-all", "webview",
        str(CLIENT / "deploy_client.py"),
    ]
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    print("执行打包：", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(CLIENT), env=env)
    exe = dist_dir / "NAS部署助手.exe"
    print("打包完成：", exe, exe.stat().st_size, "字节")


if __name__ == "__main__":
    main()
