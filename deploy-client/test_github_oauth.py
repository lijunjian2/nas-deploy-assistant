"""GitHub OAuth 授权登录与 hosts 解除逻辑单元测试（网络全部打桩）。"""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

_TMP = tempfile.TemporaryDirectory()
os.environ["NAS_DEPLOY_HOME"] = _TMP.name

import app_store  # noqa: E402
import github_oauth as g  # noqa: E402
import net_accel  # noqa: E402


def tearDownModule():
    _TMP.cleanup()


class _Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="nas-oauth-")
        os.environ["NAS_DEPLOY_HOME"] = self.home
        for f in Path(self.home).glob("*"):
            try:
                f.unlink()
            except OSError:
                pass
        g.oauth_cancel()
        g.clear_profile()
        app_store._GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})
        g.save_client_id("")
        os.environ.pop("GITHUB_OAUTH_CLIENT_ID", None)
        os.environ.pop("GITHUB_TOKEN", None)
        os.environ.pop("GH_TOKEN", None)


class ClientIdTests(_Base):
    def test_save_validate_and_clear(self):
        bad = g.save_client_id("abc")
        self.assertFalse(bad["ok"])
        self.assertIn("格式不正确", bad["error"])
        ok = g.save_client_id("Iv1.0a1b2c3d4e5f6071")
        self.assertTrue(ok["ok"])
        self.assertEqual(g.oauth_client_id(), "Iv1.0a1b2c3d4e5f6071")
        self.assertEqual(g.client_id_source(), "file")
        cleared = g.save_client_id("")
        self.assertTrue(cleared["ok"])
        self.assertEqual(g.oauth_client_id(), "")

    def test_placeholder_client_id_is_rejected_and_ignored(self):
        bad = g.save_client_id("Iv1.0123456789abcdef")
        self.assertFalse(bad["ok"])
        self.assertIn("示例占位值", bad["error"])
        self.assertEqual(g.oauth_client_id(), "")
        # 历史遗留的占位值文件：读取时忽略并清理，避免被当成真实 Client ID 提交给 GitHub
        g.client_id_path().write_text("Iv1.0123456789abcdef", encoding="utf-8")
        self.assertEqual(g.oauth_client_id(), "")
        self.assertFalse(g.client_id_path().exists())

    def test_builtin_default_client_id(self):
        with mock.patch.object(g, "DEFAULT_CLIENT_ID", "Ov23liBuiltinDefault0001"):
            self.assertEqual(g.oauth_client_id(), "Ov23liBuiltinDefault0001")
            self.assertEqual(g.client_id_source(), "builtin")
            self.assertTrue(g.oauth_status()["client_builtin"])
            self.assertTrue(g.oauth_status()["client_ready"])
            # 本地配置优先于内置默认值
            g.save_client_id("Iv1.0a1b2c3d4e5f6071")
            self.assertEqual(g.oauth_client_id(), "Iv1.0a1b2c3d4e5f6071")
            self.assertEqual(g.client_id_source(), "file")
            self.assertFalse(g.oauth_status()["client_builtin"])
            g.save_client_id("")
            # 环境变量优先于内置默认值
            os.environ["GITHUB_OAUTH_CLIENT_ID"] = "Ov23liEnvClientId0001"
            try:
                self.assertEqual(g.client_id_source(), "env")
            finally:
                os.environ.pop("GITHUB_OAUTH_CLIENT_ID", None)
        # 默认空值时没有可用的 Client ID
        self.assertEqual(g.oauth_client_id(), "")
        self.assertFalse(g.oauth_status()["client_ready"])

    def test_env_overrides_file(self):
        g.save_client_id("Iv1.fileclientid0001")
        os.environ["GITHUB_OAUTH_CLIENT_ID"] = "Ov23liEnvClientId0001"
        try:
            self.assertEqual(g.oauth_client_id(), "Ov23liEnvClientId0001")
            self.assertEqual(g.client_id_source(), "env")
        finally:
            os.environ.pop("GITHUB_OAUTH_CLIENT_ID", None)


class DeviceFlowTests(_Base):
    def _fake_token_success(self, calls):
        def fake_post(url, form, timeout=10.0):
            calls.append((url, dict(form)))
            if url == g.DEVICE_CODE_URL:
                return 200, {"device_code": "dev-1", "user_code": "ABCD-1234",
                             "verification_uri": "https://github.com/login/device",
                             "expires_in": 900, "interval": 5}, ""
            if url == g.ACCESS_TOKEN_URL:
                return 200, {"access_token": "gho_testtoken_0123456789abcdef", "token_type": "bearer",
                             "scope": "read:user"}, ""
            return 404, None, "not found"

        return fake_post

    def test_start_requires_client_id(self):
        res = g.oauth_start("")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("need_client_id"))

    def test_start_and_poll_success_saves_token_and_profile(self):
        calls = []

        def fake_request(url, token="", timeout=8.0):
            self.assertEqual(token, "gho_testtoken_0123456789abcdef")
            if url.endswith("/rate_limit"):
                return 200, {"rate": {"remaining": 4999}}, ""
            if url.endswith("/user"):
                return 200, {"login": "alice", "name": "Alice", "avatar_url": "https://avatars/a.png",
                             "html_url": "https://github.com/alice", "id": 42}, ""
            return 404, None, "not found"

        with mock.patch.object(g, "_oauth_post", side_effect=self._fake_token_success(calls)), \
                mock.patch.object(app_store, "_github_request", side_effect=fake_request):
            start = g.oauth_start("Iv1.0a1b2c3d4e5f6071")
            self.assertTrue(start["ok"], start)
            self.assertEqual(start["user_code"], "ABCD-1234")
            self.assertEqual(start["verification_uri"], "https://github.com/login/device")
            self.assertEqual(calls[0][1]["client_id"], "Iv1.0a1b2c3d4e5f6071")
            self.assertEqual(calls[0][1]["scope"], "read:user")

            # 未到轮询间隔时直接返回 pending，不发请求
            early = g.oauth_poll()
            self.assertEqual(early["status"], "pending")
            self.assertEqual(len(calls), 1)

            g._FLOW["next_poll"] = 0
            done = g.oauth_poll()
            self.assertTrue(done["ok"], done)
            self.assertEqual(done["status"], "success")
            self.assertEqual(done["user"]["login"], "alice")
            self.assertEqual(calls[-1][1]["grant_type"], g.DEVICE_GRANT)

        self.assertEqual(app_store.github_token(), "gho_testtoken_0123456789abcdef")
        st = g.oauth_status()
        self.assertEqual(st["mode"], "oauth")
        self.assertEqual(st["user"]["login"], "alice")
        self.assertEqual(st["masked"], "gho_…cdef")
        self.assertTrue(g.user_profile_path().exists())
        # profile 文件中不能出现明文 Token
        self.assertNotIn("gho_testtoken", g.user_profile_path().read_text(encoding="utf-8"))

        # 退出登录：清除 Token 与账号信息
        out = g.oauth_logout()
        self.assertFalse(out["configured"])
        self.assertIsNone(out["user"])
        self.assertEqual(out["mode"], "")
        self.assertEqual(app_store.github_token(), "")

    def test_poll_pending_slow_down_and_denied(self):
        steps = [
            (200, {"error": "authorization_pending"}, ""),
            (200, {"error": "slow_down"}, ""),
            (200, {"error": "access_denied"}, ""),
        ]

        def fake_post(url, form, timeout=10.0):
            if url == g.DEVICE_CODE_URL:
                return 200, {"device_code": "dev-2", "user_code": "WXYZ-9999",
                             "verification_uri": "https://github.com/login/device",
                             "expires_in": 900, "interval": 5}, ""
            return steps.pop(0)

        with mock.patch.object(g, "_oauth_post", side_effect=fake_post):
            g.oauth_start("Iv1.0a1b2c3d4e5f6071")
            g._FLOW["next_poll"] = 0
            r1 = g.oauth_poll()
            self.assertEqual(r1["status"], "pending")
            self.assertIn("等待", r1["message"])
            g._FLOW["next_poll"] = 0
            r2 = g.oauth_poll()
            self.assertEqual(r2["status"], "pending")
            self.assertEqual(r2["interval"], 10)
            g._FLOW["next_poll"] = 0
            r3 = g.oauth_poll()
            self.assertEqual(r3["status"], "denied")
            self.assertFalse(r3["ok"])
            self.assertIn("取消", r3["error"])

    def test_poll_expired_by_time_and_expired_token(self):
        def fake_post(url, form, timeout=10.0):
            if url == g.DEVICE_CODE_URL:
                return 200, {"device_code": "dev-3", "user_code": "AAAA-0000",
                             "verification_uri": "https://github.com/login/device",
                             "expires_in": 900, "interval": 5}, ""
            return 400, {"error": "expired_token"}, ""

        with mock.patch.object(g, "_oauth_post", side_effect=fake_post):
            g.oauth_start("Iv1.0a1b2c3d4e5f6071")
            g._FLOW["expires_at"] = time.time() - 1
            r = g.oauth_poll()
            self.assertEqual(r["status"], "expired")
            self.assertIn("过期", r["error"])

            g.oauth_start("Iv1.0a1b2c3d4e5f6071")
            g._FLOW["next_poll"] = 0
            r2 = g.oauth_poll()
            self.assertEqual(r2["status"], "expired")
            self.assertFalse(r2["ok"])

    def test_invalid_client_id_friendly_error(self):
        with mock.patch.object(g, "_oauth_post", return_value=(404, {"error": "Not Found"}, "")):
            r = g.oauth_start("Iv1.0a1b2c3d4e5f6071")
        self.assertFalse(r["ok"])
        self.assertIn("Client ID 无效或不存在", r["error"])
        self.assertEqual(r["status"], "error")

    def test_device_flow_disabled_message(self):
        with mock.patch.object(g, "_oauth_post", return_value=(200, {"error": "device_flow_disabled"}, "")):
            r = g.oauth_start("Iv1.0a1b2c3d4e5f6071")
        self.assertFalse(r["ok"])
        self.assertIn("Enable Device Flow", r["error"])

    def test_transient_network_error_keeps_pending(self):
        def fake_post(url, form, timeout=10.0):
            if url == g.DEVICE_CODE_URL:
                return 200, {"device_code": "dev-4", "user_code": "BBBB-1111",
                             "verification_uri": "https://github.com/login/device",
                             "expires_in": 900, "interval": 5}, ""
            return 0, None, "timed out"

        with mock.patch.object(g, "_oauth_post", side_effect=fake_post):
            g.oauth_start("Iv1.0a1b2c3d4e5f6071")
            g._FLOW["next_poll"] = 0
            r = g.oauth_poll()
        self.assertTrue(r["ok"])
        self.assertEqual(r["status"], "pending")
        self.assertIn("网络暂时不可用", r["message"])

    def test_manual_token_not_treated_as_oauth(self):
        with mock.patch.object(app_store, "_github_request",
                               return_value=(200, {"rate": {"remaining": 4999}}, "")):
            saved = app_store.save_github_token("ghp_manualtoken_0123456789abcdef")
        self.assertTrue(saved["ok"])
        st = g.oauth_status()
        self.assertTrue(st["configured"])
        self.assertEqual(st["mode"], "token")
        self.assertIsNone(st["user"])


class HostsFilterTests(unittest.TestCase):
    SAMPLE = (
        "127.0.0.1 localhost\n"
        "127.0.0.1 github.com\n"
        "127.0.0.1 api.github.com\r\n"
        "127.0.0.1 raw.githubusercontent.com avatars.githubusercontent.com\r\n"
        "127.0.0.1 hub.docker.com\n"
        "127.0.0.1 github.com example.com\n"
        "20.205.243.166 github.com\n"
        "0.0.0.0 github.githubassets.com\n"
        "::1 gist.github.com\n"
    )

    def test_filter_only_github_loopback_entries(self):
        new_text, removed = g.filter_hosts_text(self.SAMPLE)
        self.assertEqual(len(removed), 6)
        lines = new_text.splitlines()
        # 非 GitHub 与真实 IP 条目原样保留
        self.assertIn("127.0.0.1 localhost", lines)
        self.assertIn("127.0.0.1 hub.docker.com", lines)
        self.assertIn("20.205.243.166 github.com", lines)
        # GitHub 回环条目被注释
        self.assertIn("# [已解除屏蔽] 127.0.0.1 github.com", lines)
        self.assertIn("# [已解除屏蔽] 127.0.0.1 api.github.com", new_text)
        # 混合行只去掉 GitHub 域名，保留 example.com
        self.assertIn("127.0.0.1 example.com", lines)
        # 未被注释的行里不应再有回环地址指向 GitHub
        for line in lines:
            code = line.split("#", 1)[0].split()
            if code and code[0] in ("127.0.0.1", "0.0.0.0", "::1"):
                for host in code[1:]:
                    self.assertFalse(g._is_github_host(host), line)

    def test_filter_is_idempotent(self):
        once, removed = g.filter_hosts_text(self.SAMPLE)
        twice, removed2 = g.filter_hosts_text(once)
        self.assertEqual(twice, once)
        self.assertEqual(removed2, [])
        self.assertGreater(len(removed), 0)


class PinnedTransportTests(unittest.TestCase):
    def test_github_request_prefers_pinned_real_ip(self):
        with mock.patch.object(net_accel, "pinned_json", return_value=(200, {"ok": True}, "")) as pinned, \
                mock.patch.object(app_store.urllib.request, "urlopen") as urlopen:
            status, data, err = app_store._github_request("https://api.github.com/rate_limit")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True})
        pinned.assert_called_once()
        urlopen.assert_not_called()

    def test_github_request_falls_back_to_urllib(self):
        with mock.patch.object(net_accel, "pinned_json", return_value=(0, None, "doh failed")), \
                mock.patch.object(app_store.urllib.request, "urlopen", side_effect=OSError("net down")):
            status, data, err = app_store._github_request("https://api.github.com/rate_limit")
        self.assertEqual(status, 0)
        self.assertIsNone(data)

    def test_pinned_json_error_message(self):
        with mock.patch.object(net_accel, "pinned_request", return_value=(401, b'{"message":"Bad credentials"}')):
            status, data, err = net_accel.pinned_json("GET", "https://api.github.com/rate_limit")
        self.assertEqual(status, 401)
        self.assertIsNone(data)
        self.assertEqual(err, "Bad credentials")


if __name__ == "__main__":
    unittest.main(verbosity=2)
