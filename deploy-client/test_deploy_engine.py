"""部署引擎单元测试：部署代码解析、项目包校验、环境变量生成。"""

from __future__ import annotations

import io
import json
import unittest
import zipfile

from deploy_engine import (
    DEFAULT_DEPLOY_CODE,
    DeployConfig,
    DeployError,
    make_project_zip,
    norm_remote_path,
    parse_deploy_code,
    safe_dir_name,
)
from package_b64 import PACKAGE_B64


class DeployEngineTests(unittest.TestCase):
    def test_parse_default_code(self) -> None:
        cfg = parse_deploy_code(DEFAULT_DEPLOY_CODE)
        self.assertEqual(cfg.image, "nas-file-tool:1.0.0")
        self.assertEqual(cfg.container, "nas-file-tool")
        self.assertEqual(cfg.port, "58094")
        self.assertTrue(cfg.install_dir.startswith("/"))

    def test_parse_json_code(self) -> None:
        code = json.dumps({"container": "demo", "port": "58099", "image": "demo:2"})
        cfg = parse_deploy_code(code)
        self.assertEqual((cfg.container, cfg.port, cfg.image), ("demo", "58099", "demo:2"))
        self.assertEqual(cfg.install_dir, DeployConfig().install_dir)

    def test_parse_single_line_code(self) -> None:
        code = "demo:2|demo|58099|/data|/data/app|/db"
        cfg = parse_deploy_code(code)
        self.assertEqual((cfg.image, cfg.container, cfg.port), ("demo:2", "demo", "58099"))
        self.assertEqual((cfg.data_root, cfg.app_data, cfg.db_host), ("/data", "/data/app", "/db"))

    def test_alias_and_env_text(self) -> None:
        cfg = parse_deploy_code("TOOL_IMAGE=x:1\nCONTAINER_NAME=c\nHOST_PORT=1234\nDATA_HOST=/tmp/d")
        self.assertEqual((cfg.image, cfg.container, cfg.port, cfg.data_root), ("x:1", "c", "1234", "/tmp/d"))
        self.assertIn("DATA_HOST=/tmp/d", cfg.env_text())

    def test_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            parse_deploy_code("")
        with self.assertRaises(ValueError):
            parse_deploy_code("port=abc")
        with self.assertRaises(ValueError):
            parse_deploy_code("container=bad name!")
        with self.assertRaises(ValueError):
            parse_deploy_code("install_dir=relative/path")

    def test_remote_path_helpers(self) -> None:
        self.assertEqual(norm_remote_path("/tmp/zfsv3/nvme11//data/"), "/tmp/zfsv3/nvme11/data")
        self.assertEqual(safe_dir_name(" 我的文件夹 "), "我的文件夹")
        with self.assertRaises(DeployError):
            norm_remote_path("relative/path")
        with self.assertRaises(DeployError):
            norm_remote_path("/data/../etc")
        for bad in ("", ".", "..", ".hidden", "a/b", "a\\b", "x" * 81):
            with self.assertRaises(DeployError):
                safe_dir_name(bad)

    def test_embedded_project_package(self) -> None:
        data = make_project_zip(PACKAGE_B64)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
        self.assertTrue({"Dockerfile", "compose.yaml", "app/main.py", "app/web/index.html"}.issubset(names))
        self.assertGreater(len(data), 20000)


if __name__ == "__main__":
    unittest.main()
