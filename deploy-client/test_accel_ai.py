"""自动加速（net_accel）与 AI Compose 医生（compose_doctor）单元测试。"""

from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from unittest import mock

import net_accel
import compose_doctor


class _TempHome:
    """把缓存与 AI 配置隔离到临时目录，避免污染用户真实配置。"""

    def __enter__(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("NAS_DEPLOY_HOME")
        os.environ["NAS_DEPLOY_HOME"] = self.tmp.name
        net_accel._MEM_CACHE.clear()
        net_accel._LAST_RANK.clear()
        return self.tmp.name

    def __exit__(self, *exc):
        if self.old is None:
            os.environ.pop("NAS_DEPLOY_HOME", None)
        else:
            os.environ["NAS_DEPLOY_HOME"] = self.old
        self.tmp.cleanup()


class NetAccelTests(unittest.TestCase):
    def test_cache_roundtrip_and_ttl(self):
        with _TempHome():
            self.assertIsNone(net_accel.cache_get("k", ttl=60))
            net_accel.cache_set("k", {"a": 1})
            self.assertEqual(net_accel.cache_get("k", ttl=60), {"a": 1})
            self.assertIsNone(net_accel.cache_get("k", ttl=-1))
            # 磁盘持久化
            net_accel._MEM_CACHE.clear()
            self.assertEqual(net_accel.cache_get("k", ttl=60), {"a": 1})
            net_accel.cache_clear()
            self.assertIsNone(net_accel.cache_get("k", ttl=60))

    def test_rank_bases_sorts_by_latency(self):
        with _TempHome():
            latency = {"https://slow.test/": 400.0, "https://fast.test/": 50.0, "https://down.test/": None}
            with mock.patch("net_accel.probe", side_effect=lambda url, timeout=2.5: latency.get(url)):
                ranked = net_accel.rank_bases("grp", ["https://slow.test", "https://down.test", "https://fast.test"])
            self.assertEqual([x["base"] for x in ranked],
                             ["https://fast.test", "https://slow.test", "https://down.test"])
            self.assertIsNone(ranked[2]["ms"])
            self.assertEqual(net_accel.best_base("grp", ["https://slow.test", "https://down.test", "https://fast.test"]),
                             "https://fast.test")

    def test_rank_bases_uses_cache_without_reprobe(self):
        with _TempHome():
            with mock.patch("net_accel.probe", return_value=100.0) as probe:
                net_accel.rank_bases("grp2", ["https://a.test", "https://b.test"])
                net_accel.rank_bases("grp2", ["https://a.test", "https://b.test"])
            self.assertEqual(probe.call_count, 2)  # 第二次全部命中缓存

    def test_race_get_returns_fastest_success(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/slow":
                    time.sleep(0.6)
                if self.path == "/fail":
                    self.send_response(500)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok-body")

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            started = time.perf_counter()
            data, used = net_accel.race_get([
                f"http://127.0.0.1:{port}/slow",
                f"http://127.0.0.1:{port}/fail",
                f"http://127.0.0.1:{port}/fast",
            ], timeout=3)
            elapsed = time.perf_counter() - started
            self.assertEqual(data, b"ok-body")
            self.assertTrue(used.endswith("/fast"))
            self.assertLess(elapsed, 0.5, "应返回最快成功线路而不等待慢线路")
        finally:
            server.shutdown()


class RuleDoctorTests(unittest.TestCase):
    def setUp(self):
        self.nl = chr(10)

    def test_normalize_fixes_common_syntax(self):
        text = self.nl.join([
            "\ufeffversion: '3.8'", "services:", "  web：", "    image:nginx:latest",
            "    ports:", "\t- \"8080:80\"",
        ]) + self.nl
        fixed, fixes = compose_doctor.normalize_compose(text)
        self.assertNotIn("version:", fixed)
        self.assertNotIn("\ufeff", fixed)
        self.assertNotIn("：", fixed)
        self.assertNotIn("\t", fixed)
        self.assertIn("    image: nginx:latest", fixed)
        self.assertIn("  web:", fixed)
        self.assertTrue(any("version" in f for f in fixes))

    def test_bare_service_gets_wrapped(self):
        text = "image: nginx:alpine" + self.nl + "ports:" + self.nl + '  - "8081:80"' + self.nl
        fixed, _ = compose_doctor.normalize_compose(text)
        self.assertIn("services:", fixed)
        self.assertIn("  app:", fixed)
        self.assertIn("    image: nginx:alpine", fixed)

    def test_port_conflict_shifted(self):
        text = self.nl.join(["services:", "  web:", "    image: nginx:latest", "    ports:", '      - "8080:80"']) + self.nl
        rep = compose_doctor.diagnose_compose(text, occupied_ports={8080}, check_remote=False)
        self.assertIn('"8081:80"', rep["compose"])
        self.assertTrue(any(i["code"] == "port_conflict" and i["fixed"] for i in rep["issues"]))
        self.assertEqual(compose_doctor.host_ports(rep["compose"]), [8081])

    def test_duplicate_host_ports_in_same_compose_also_shifted(self):
        text = self.nl.join([
            "services:", "  a:", "    image: x:1", "    ports:", '      - "9000:80"',
            "  b:", "    image: y:1", "    ports:", '      - "9000:80"',
        ]) + self.nl
        rep = compose_doctor.diagnose_compose(text, occupied_ports=set(), check_remote=False)
        self.assertEqual(compose_doctor.host_ports(rep["compose"]), [9000, 9001])

    def test_arch_mapping(self):
        self.assertEqual(compose_doctor.docker_arch("x86_64"), "amd64")
        self.assertEqual(compose_doctor.docker_arch("aarch64"), "arm64")
        self.assertEqual(compose_doctor.platform_tag("armv7l"), "linux/arm/v7")
        with self.assertRaises(Exception):
            compose_doctor.docker_arch("unknown-cpu")

    def test_set_image_and_remove_build(self):
        text = self.nl.join([
            "services:", "  app:", "    build:", "      context: .", "    image: old:1", "    ports:",
            '      - "80:80"',
        ]) + self.nl
        new = compose_doctor.set_service_image(text, "app", "nasbuild/app:local")
        self.assertIn("image: nasbuild/app:local", new)
        new = compose_doctor.remove_service_build(new, "app")
        self.assertNotIn("build:", new)
        self.assertIn("    image: nasbuild/app:local", new)
        self.assertIn("ports:", new)

    def test_missing_services_reported(self):
        rep = compose_doctor.diagnose_compose("hello: world" + self.nl, check_remote=False)
        self.assertTrue(any(i["code"] == "no_services" for i in rep["issues"]))

    def test_tag_missing_auto_replaced(self):
        text = self.nl.join(["services:", "  web:", "    image: nginx:not-a-real-tag", "    ports:", '      - "8080:80"']) + self.nl
        with mock.patch("dockerhub_store.remote_tags", return_value=["latest", "stable", "1.27"]), \
             mock.patch("dockerhub_store.image_platforms", return_value=["linux/amd64", "linux/arm64"]):
            rep = compose_doctor.diagnose_compose(text, nas_arch="x86_64", check_remote=True)
        self.assertIn("image: nginx:latest", rep["compose"])
        self.assertTrue(any(i["code"] == "tag_missing" and i["fixed"] for i in rep["issues"]))
        self.assertEqual(rep["builds"], [])

    def test_arm64_variant_platform_is_compatible(self):
        self.assertTrue(compose_doctor.platform_supported(["linux/arm64/v8", "linux/amd64"], "linux/arm64"))
        self.assertTrue(compose_doctor.platform_supported(["linux/arm64"], "linux/arm64"))
        self.assertFalse(compose_doctor.platform_supported(["linux/amd64"], "linux/arm64"))
        self.assertTrue(compose_doctor.platform_supported(["linux/arm/v7"], "linux/arm/v7"))

    def test_arch_mismatch_flags_build(self):
        text = self.nl.join(["services:", "  web:", "    image: nginx:stable", "    ports:", '      - "8080:80"']) + self.nl
        with mock.patch("dockerhub_store.remote_tags", return_value=["stable", "latest"]), \
             mock.patch("dockerhub_store.image_platforms", return_value=["linux/amd64"]):
            rep = compose_doctor.diagnose_compose(text, nas_arch="aarch64", check_remote=True)
        self.assertIn("web", rep["builds"])
        self.assertTrue(any(i["code"] == "arch_unsupported" for i in rep["issues"]))


class AIConfigTests(unittest.TestCase):
    def test_config_save_masks_key_and_keeps_old(self):
        with _TempHome():
            saved = compose_doctor.save_ai_config({
                "base_url": "https://api.example.com/v1", "model": "demo-model",
                "api_key": "sk-secret-1234567890", "auto_fix": True, "enabled": True,
            })
            self.assertTrue(saved["ready"])
            self.assertTrue(saved["has_key"])
            self.assertNotIn("secret", json.dumps(saved, ensure_ascii=False))
            # 留空 Key 保存不应覆盖原有 Key
            kept = compose_doctor.save_ai_config({"model": "demo-model-2", "api_key": ""})
            self.assertTrue(kept["has_key"])
            self.assertEqual(committed_key(), "sk-secret-1234567890")
            self.assertEqual(kept["model"], "demo-model-2")

    def test_ai_repair_without_key_returns_reason(self):
        with _TempHome():
            text, reason = compose_doctor.ai_repair("services:\n  a:\n    image: x\n", "坏掉了")
            self.assertEqual(text, "")
            self.assertIn("未配置", reason)


def committed_key() -> str:
    return compose_doctor.load_ai_config()["api_key"]


class _MockLLMHandler(BaseHTTPRequestHandler):
    reply = "```yaml\nservices:\n  web:\n    image: nginx:stable\n    ports:\n      - \"80:80\"\n```"
    last_request: dict = {}

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).last_request = {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
        payload = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": type(self).reply}}]
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def start_mock_llm():
    server = HTTPServer(("127.0.0.1", 0), _MockLLMHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/v1"


class AICallTests(unittest.TestCase):
    def test_call_llm_and_extract_yaml(self):
        server, base = start_mock_llm()
        try:
            cfg = {"enabled": True, "auto_fix": True, "base_url": base, "model": "mock-model", "api_key": "sk-test"}
            reply = compose_doctor.call_llm([{"role": "user", "content": "hi"}], cfg, timeout=5)
            self.assertIn("services:", reply)
            req = _MockLLMHandler.last_request
            self.assertEqual(req["path"], "/v1/chat/completions")
            self.assertEqual(req["auth"], "Bearer sk-test")
            self.assertEqual(req["body"]["model"], "mock-model")
            yaml_text = compose_doctor.extract_yaml_block(reply)
            self.assertTrue(yaml_text.startswith("services:"))
            self.assertEqual(compose_doctor.ping_ai(cfg, timeout=5)["ok"], True)
        finally:
            server.shutdown()

    def test_ai_repair_roundtrip(self):
        server, base = start_mock_llm()
        try:
            cfg = {"enabled": True, "auto_fix": True, "base_url": base, "model": "mock-model", "api_key": "sk-test"}
            fixed, note = compose_doctor.ai_repair("services:\n  web:\n    image: broken\n", "manifest unknown", cfg)
            self.assertIn("nginx:stable", fixed)
            self.assertEqual(note, "AI 已修复 Compose")
        finally:
            server.shutdown()

    def test_prepare_compose_uses_ai_when_validation_fails(self):
        server, base = start_mock_llm()
        try:
            with _TempHome():
                compose_doctor.save_ai_config({
                    "base_url": base, "model": "mock-model", "api_key": "sk-test",
                    "auto_fix": True, "enabled": True,
                })
                cfg = compose_doctor.load_ai_config()

                class FakeSSH:
                    def __init__(self):
                        self.cmds: list[str] = []

                    def run(self, cmd, timeout=30, check=True, quiet=False):
                        self.cmds.append(cmd)
                        if cmd == "uname -m":
                            return 0, "x86_64", ""
                        return 0, "", ""

                ssh = FakeSSH()
                broken = "services:\n  web:\n    image: nginx:stable\n    ports:\n      - \"80:80\"\n"
                with mock.patch("compose_doctor.compose_command", return_value="sudo docker compose"), \
                     mock.patch("compose_doctor.occupied_ports", return_value=set()), \
                     mock.patch("compose_doctor.validate_compose_remote", side_effect=[(False, "yaml: line 3: mapping values"), (True, "")]), \
                     mock.patch("dockerhub_store.remote_tags", return_value=["stable", "latest"]), \
                     mock.patch("dockerhub_store.image_platforms", return_value=["linux/amd64", "linux/arm64"]):
                    prepared = compose_doctor.prepare_compose(
                        ssh, broken, log=lambda m, l="info": None, ai_config=cfg,
                        nas_arch="x86_64", occupied=set(), project_name="t", project_dir="/tmp/t",
                    )
                self.assertTrue(prepared["ai_used"])
                self.assertIn("nginx:stable", prepared["compose"])
                self.assertEqual(prepared["arch"], "linux/amd64")
        finally:
            server.shutdown()

    def test_prepare_compose_without_ai_raises_on_invalid(self):
        with _TempHome():
            class FakeSSH:
                def run(self, cmd, timeout=30, check=True, quiet=False):
                    if cmd == "uname -m":
                        return 0, "x86_64", ""
                    return 0, "", ""

            broken = "services:\n  web:\n    image: nginx:stable\n"
            with mock.patch("compose_doctor.compose_command", return_value="sudo docker compose"), \
                 mock.patch("compose_doctor.validate_compose_remote", return_value=(False, "bad yaml")), \
                 mock.patch("dockerhub_store.remote_tags", return_value=["stable", "latest"]), \
                 mock.patch("dockerhub_store.image_platforms", return_value=["linux/amd64"]):
                with self.assertRaises(compose_doctor.DeployError) as ctx:
                    compose_doctor.prepare_compose(
                        FakeSSH(), broken, log=lambda m, l="info": None, ai_config=compose_doctor.load_ai_config(),
                        nas_arch="x86_64", occupied=set(), project_name="t", project_dir="/tmp/t",
                    )
            self.assertIn("校验失败", str(ctx.exception))


class GitHubTokenAndFallbackTests(unittest.TestCase):
    """GitHub Token 校验/保存 与 403/401 自动降级（加速站透传、不泄露 Token）。"""

    def setUp(self):
        self.home = _TempHome()
        self.home.__enter__()
        self._env = {k: os.environ.pop(k, None) for k in ("GITHUB_TOKEN", "GH_TOKEN")}
        import app_store
        self.old_auth = dict(app_store._GH_AUTH)
        app_store._GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})

    def tearDown(self):
        import app_store
        for k, v in self._env.items():
            if v is not None:
                os.environ[k] = v
        app_store._GH_AUTH.clear()
        app_store._GH_AUTH.update(self.old_auth)
        net_accel.cache_clear()
        self.home.__exit__(None, None, None)

    def test_save_invalid_token_rejected_and_not_persisted(self):
        import app_store
        with mock.patch.object(app_store, "_github_request", return_value=(401, None, "Bad credentials")):
            res = app_store.save_github_token("ghp_" + "a" * 36)
        self.assertFalse(res["ok"])
        self.assertIn("401", res["error"])
        self.assertFalse(app_store.github_token_path().exists())
        self.assertEqual(app_store.github_token(), "")

    def test_save_valid_token_persists_and_masks(self):
        import app_store
        token = "ghp_" + "b" * 36
        with mock.patch.object(app_store, "_github_request", return_value=(200, {"resources": {}}, "")):
            res = app_store.save_github_token(token)
        self.assertTrue(res["ok"])
        self.assertTrue(res["configured"])
        self.assertTrue(app_store.github_token_path().exists())
        self.assertEqual(app_store.github_token(), token)
        info = app_store.github_token_info()
        self.assertTrue(info["configured"])
        self.assertNotIn(token, info["masked"])
        self.assertTrue(info["masked"].startswith("ghp_"))
        with mock.patch.object(app_store, "_github_request", return_value=(200, {}, "")):
            cleared = app_store.save_github_token("")
        self.assertTrue(cleared["ok"])
        self.assertFalse(cleared["configured"])
        self.assertFalse(app_store.github_token_path().exists())

    def test_api_rate_limited_falls_back_to_accelerated_without_token_leak(self):
        import app_store
        os.environ["GITHUB_TOKEN"] = "ghp_" + "c" * 36
        seen = []

        def fake(url, token="", timeout=8.0):
            seen.append((url, token))
            if "gh-proxy.com" in url:
                return 200, {"full_name": "demo/repo"}, ""
            return 403, None, "API rate limit exceeded"

        with mock.patch.object(app_store, "_github_request", side_effect=fake):
            data = app_store._github_get("/repos/demo/repo", force=True)
        self.assertEqual(data["full_name"], "demo/repo")
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[0][0], "https://api.github.com/repos/demo/repo")
        self.assertEqual(seen[0][1], "ghp_" + "c" * 36)
        self.assertEqual(seen[1][1], "")
        self.assertTrue(seen[2][0].startswith("https://gh-proxy.com/https://api.github.com/"))
        self.assertEqual(seen[2][1], "")  # 不把用户 Token 发给第三方加速站
        self.assertEqual(app_store._GH_AUTH["last"]["route"], "加速站 gh-proxy.com")

    def test_api_all_routes_rate_limited_raises_actionable_error(self):
        import app_store
        with mock.patch.object(app_store, "_github_request", return_value=(403, None, "API rate limit exceeded")):
            with self.assertRaises(app_store.DeployError) as ctx:
                app_store._github_get("/repos/demo/repo", force=True)
        msg = str(ctx.exception)
        self.assertIn("403", msg)
        self.assertIn("Token", msg)

    def test_invalid_token_401_falls_back_to_anonymous(self):
        import app_store
        os.environ["GITHUB_TOKEN"] = "ghp_" + "d" * 36
        seen = []

        def fake(url, token="", timeout=8.0):
            seen.append(token)
            if token:
                return 401, None, "Bad credentials"
            return 200, {"full_name": "demo/ok"}, ""

        with mock.patch.object(app_store, "_github_request", side_effect=fake):
            data = app_store._github_get("/repos/demo/ok", force=True)
        self.assertEqual(data["full_name"], "demo/ok")
        self.assertEqual(seen, ["ghp_" + "d" * 36, ""])
        self.assertFalse(app_store._GH_AUTH["valid"])


if __name__ == "__main__":
    unittest.main()
