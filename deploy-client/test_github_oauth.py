"""GitHub OAuth 授权登录与 hosts 解除逻辑单元测试（网络全部打桩）。"""

from __future__ import annotations

import json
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
        g._VERIFY_STATE["at"] = 0.0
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
        # 清除本地配置后回落到安装包内置默认值
        self.assertEqual(g.oauth_client_id(), g.DEFAULT_CLIENT_ID)

    def test_placeholder_client_id_is_rejected_and_ignored(self):
        bad = g.save_client_id("Iv1.0123456789abcdef")
        self.assertFalse(bad["ok"])
        self.assertIn("示例占位值", bad["error"])
        self.assertEqual(g.oauth_client_id(), g.DEFAULT_CLIENT_ID)
        # 历史遗留的占位值文件：读取时忽略并清理，避免被当成真实 Client ID 提交给 GitHub
        g.client_id_path().write_text("Iv1.0123456789abcdef", encoding="utf-8")
        self.assertEqual(g.oauth_client_id(), g.DEFAULT_CLIENT_ID)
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
        with mock.patch.object(g, "DEFAULT_CLIENT_ID", ""):
            self.assertEqual(g.oauth_client_id(), "")
            self.assertFalse(g.oauth_status()["client_ready"])
        # 发布用内置 Client ID 已填入且格式合法（安装包零配置登录）
        self.assertTrue(g.client_id_valid(g.DEFAULT_CLIENT_ID))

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
        with mock.patch.object(g, "DEFAULT_CLIENT_ID", ""):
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


class AutoTokenPersistTests(_Base):
    """授权登录后自动获取、保存、验证访问令牌，并自动用于商店/内置精选请求。"""

    def _login(self, fake_request):
        calls = []

        def fake_post(url, form, timeout=10.0):
            calls.append((url, dict(form)))
            if url == g.DEVICE_CODE_URL:
                return 200, {"device_code": "dev-auto", "user_code": "AUTO-0001",
                             "verification_uri": "https://github.com/login/device",
                             "expires_in": 900, "interval": 5}, ""
            return 200, {"access_token": "gho_autotoken_0123456789abcdef", "scope": "read:user"}, ""

        with mock.patch.object(g, "_oauth_post", side_effect=fake_post), \
                mock.patch.object(app_store, "_github_request", side_effect=fake_request):
            g.oauth_start("Iv1.0a1b2c3d4e5f6071")
            g._FLOW["next_poll"] = 0
            return g.oauth_poll()

    def test_oauth_token_saved_even_when_online_verify_times_out(self):
        # 授权服务器已签发令牌；/user 校验网络超时也不能丢令牌，令牌仍应写盘并可后续自动验证
        def fake_request(url, token="", timeout=8.0):
            return 0, None, "timed out"

        done = self._login(fake_request)
        self.assertTrue(done["ok"], done)
        self.assertEqual(done["status"], "success")
        self.assertTrue(done["token_saved"])
        self.assertEqual(app_store.github_token(), "gho_autotoken_0123456789abcdef")
        token_file = app_store.github_token_path()
        self.assertTrue(token_file.exists())
        meta = json.loads(app_store.github_token_meta_path().read_text(encoding="utf-8"))
        self.assertEqual(meta["source"], "oauth")
        self.assertEqual(meta["masked"], "gho_…cdef")
        self.assertIsNone(app_store._GH_AUTH["valid"])

        # 网络恢复后，刷新登录状态会自动完成验证（无需用户再手动填 Token）
        def fake_ok(url, token="", timeout=8.0):
            self.assertEqual(token, "gho_autotoken_0123456789abcdef")
            return 200, {"resources": {"core": {"limit": 5000, "remaining": 4987}}}, ""

        with mock.patch.object(app_store, "_github_request", side_effect=fake_ok):
            st = g.oauth_status()
        self.assertTrue(st["configured"])
        self.assertEqual(st["mode"], "oauth")
        self.assertTrue(st["token_valid"])
        self.assertIn("4987/5000", st["token_message"])
        self.assertEqual(st["kind"], "oauth")
        self.assertTrue(st["saved_at"])

    def test_oauth_token_verified_immediately_via_user_profile(self):
        seen = []

        def fake_request(url, token="", timeout=8.0):
            seen.append((url, token))
            if url.endswith("/user"):
                return 200, {"login": "alice", "name": "Alice", "avatar_url": "", "html_url": "https://github.com/alice", "id": 7}, ""
            return 200, {"resources": {"core": {"limit": 5000, "remaining": 4999}}}, ""

        done = self._login(fake_request)
        self.assertTrue(done["ok"], done)
        self.assertIn("已自动获取并保存访问令牌", done["message"])
        self.assertIn("gho_…cdef", done["message"])
        st = g.oauth_status()
        self.assertTrue(st["token_valid"])
        self.assertIn("通过验证", st["token_message"])
        # 登录已确认有效：本次状态刷新不再额外请求 /rate_limit
        self.assertEqual(len(seen), 1)

    def test_saved_oauth_token_is_used_automatically_for_store_requests(self):
        app_store.save_github_token("gho_autotoken_0123456789abcdef", verify=False, source="oauth")
        app_store._GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})
        seen = []

        def fake_request(url, token="", timeout=8.0):
            seen.append((url, token))
            return 200, {"full_name": "jellyfin/jellyfin", "stargazers_count": 30000}, ""

        with mock.patch.object(app_store, "_github_request", side_effect=fake_request):
            data = app_store._github_get("/repos/jellyfin/jellyfin", force=True)
        self.assertEqual(data["full_name"], "jellyfin/jellyfin")
        self.assertEqual(seen[0][1], "gho_autotoken_0123456789abcdef")  # 自动携带已保存令牌
        self.assertTrue(app_store._GH_AUTH["valid"])
        info = app_store.github_token_info()
        self.assertTrue(info["configured"])
        self.assertEqual(info["kind"], "oauth")

    def test_invalid_env_token_falls_back_to_saved_oauth_token(self):
        os.environ["GITHUB_TOKEN"] = "ghp_" + "x" * 36
        app_store.save_github_token("gho_autotoken_0123456789abcdef", verify=False, source="oauth")
        app_store._GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})
        seen = []

        def fake_request(url, token="", timeout=8.0):
            seen.append(token)
            if token.startswith("ghp_"):
                return 401, None, "Bad credentials"
            if token.startswith("gho_"):
                return 200, {"full_name": "demo/repo"}, ""
            return 403, None, "API rate limit exceeded"

        with mock.patch.object(app_store, "_github_request", side_effect=fake_request):
            data = app_store._github_get("/repos/demo/repo", force=True)
        self.assertEqual(data["full_name"], "demo/repo")
        self.assertEqual(seen[:2], ["ghp_" + "x" * 36, "gho_autotoken_0123456789abcdef"])
        self.assertTrue(app_store._GH_AUTH["valid"])

    def test_rate_limited_with_saved_token_does_not_ask_for_manual_token(self):
        app_store.save_github_token("gho_autotoken_0123456789abcdef", verify=False, source="oauth")
        app_store._GH_AUTH.update({"valid": True, "invalid_at": 0.0, "last": {}})
        with mock.patch.object(app_store, "_github_request", return_value=(429, None, "secondary rate limit")):
            with self.assertRaises(app_store.DeployError) as ctx:
                app_store._github_get("/repos/demo/rate-limited-only", force=True)
        msg = str(ctx.exception)
        self.assertIn("已登录账号的 Token", msg)
        self.assertIn("429", msg)
        self.assertNotIn("匿名 API", msg)
        self.assertNotIn("填入有效", msg)

    def test_verify_token_network_failure_keeps_token_and_401_marks_invalid(self):
        app_store.save_github_token("gho_autotoken_0123456789abcdef", verify=False, source="oauth")
        app_store._GH_AUTH.update({"valid": None, "invalid_at": 0.0, "last": {}})
        with mock.patch.object(app_store, "_github_request", return_value=(0, None, "timed out")):
            info = app_store.verify_github_token()
        self.assertTrue(info["configured"])
        self.assertIsNone(info["valid"])            # 网络失败不判失效
        self.assertEqual(app_store.github_token(), "gho_autotoken_0123456789abcdef")
        with mock.patch.object(app_store, "_github_request", return_value=(401, None, "Bad credentials")):
            info = app_store.verify_github_token()
        self.assertFalse(info["valid"])
        self.assertIn("重新", info["message"])
        self.assertEqual(app_store.github_token(), "gho_autotoken_0123456789abcdef")  # 令牌保留，重新登录后覆盖

    def test_legacy_oauth_token_without_meta_reports_kind_oauth(self):
        token = "gho_legacytoken_0123456789abcdef"
        app_store.github_token_path().write_text(token, encoding="utf-8")
        g._save_profile({"login": "bob", "html_url": "https://github.com/bob"}, token)
        app_store.mark_token_valid("访问令牌已通过 GitHub 验证")
        st = g.oauth_status()
        self.assertEqual(st["mode"], "oauth")
        self.assertEqual(st["kind"], "oauth")
        self.assertTrue(st["saved_at"])
        self.assertTrue(st["token_valid"])

    def test_oauth_logout_clears_token_meta(self):
        app_store.save_github_token("gho_autotoken_0123456789abcdef", verify=False, source="oauth")
        out = g.oauth_logout()
        self.assertFalse(out["configured"])
        self.assertEqual(app_store.github_token(), "")
        self.assertFalse(app_store.github_token_meta_path().exists())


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


class ProxyOpenTests(unittest.TestCase):
    """hosts 被屏蔽时，授权页改用本地加速隧道 + 独立浏览器窗口打开。"""

    def test_host_allowlist_only_github(self):
        lp = g.login_proxy
        for ok in ("github.com", "api.github.com", "github.githubassets.com",
                   "avatars.githubusercontent.com", "objects.githubusercontent.com",
                   "my.github.io", "GITHUB.COM.", "uploads.github.com"):
            self.assertTrue(lp.host_allowed(ok), ok)
        for bad in ("", "example.com", "github.com.evil.com", "notgithub.com",
                    "evilgithub.com", "github.com.cn", "127.0.0.1", "docker.1ms.run"):
            self.assertFalse(lp.host_allowed(bad), bad)

    def test_browser_args_carry_proxy_and_profile(self):
        args = g.login_proxy.browser_args(51234, r"C:\tmp\profile", "https://github.com/login/device")
        self.assertIn("--proxy-server=http://127.0.0.1:51234", args)
        self.assertIn(r"--user-data-dir=C:\tmp\profile", args)
        self.assertEqual(args[-1], "https://github.com/login/device")
        self.assertIn("--no-first-run", args)

    def test_blocked_hosts_uses_proxy_browser(self):
        with mock.patch.object(net_accel, "hosts_block_hint", return_value="blocked"), \
                mock.patch.object(g.login_proxy, "open_in_proxy_browser",
                                  return_value={"ok": True, "browser": "msedge.exe", "port": 51234}) as proxy, \
                mock.patch.object(g.webbrowser, "open") as default_open:
            res = g.oauth_open_verify()
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "proxy")
        self.assertEqual(res["browser"], "msedge.exe")
        self.assertIn("加速通道", res["message"])
        proxy.assert_called_once_with(g.DEVICE_VERIFY_URL)
        default_open.assert_not_called()

    def test_proxy_failure_falls_back_to_default_browser(self):
        with mock.patch.object(net_accel, "hosts_block_hint", return_value="blocked"), \
                mock.patch.object(g.login_proxy, "open_in_proxy_browser",
                                  return_value={"ok": False, "error": "未找到 Edge 或 Chrome 浏览器"}), \
                mock.patch.object(g.webbrowser, "open", return_value=True) as default_open:
            res = g.oauth_open_verify()
        self.assertEqual(res["mode"], "default")
        self.assertTrue(res["opened"])
        self.assertIn("加速窗口打开失败", res["message"])
        default_open.assert_called_once_with(g.DEVICE_VERIFY_URL)

    def test_unblocked_hosts_uses_default_browser(self):
        with mock.patch.object(net_accel, "hosts_block_hint", return_value=""), \
                mock.patch.object(g.login_proxy, "open_in_proxy_browser") as proxy, \
                mock.patch.object(g.webbrowser, "open", return_value=True) as default_open:
            res = g.oauth_open_verify()
        self.assertEqual(res["mode"], "default")
        self.assertIn("默认浏览器", res["message"])
        proxy.assert_not_called()
        default_open.assert_called_once_with(g.DEVICE_VERIFY_URL)

    def test_prefer_proxy_forces_proxy_even_when_unblocked(self):
        with mock.patch.object(net_accel, "hosts_block_hint", return_value=""), \
                mock.patch.object(g.login_proxy, "open_in_proxy_browser",
                                  return_value={"ok": True, "browser": "chrome.exe", "port": 1}) as proxy, \
                mock.patch.object(g.webbrowser, "open") as default_open:
            res = g.oauth_open_verify(prefer_proxy=True)
        self.assertEqual(res["mode"], "proxy")
        proxy.assert_called_once()
        default_open.assert_not_called()

    def test_open_in_proxy_browser_launches_edge_with_proxy_and_profile(self):
        lp = g.login_proxy
        with mock.patch.object(lp, "find_browser", return_value=r"C:\Edge\msedge.exe"), \
                mock.patch.object(lp, "ensure_proxy", return_value=52345), \
                mock.patch.object(lp.subprocess, "Popen") as popen:
            res = lp.open_in_proxy_browser("https://github.com/login/device")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["port"], 52345)
        self.assertEqual(res["browser"], "msedge.exe")
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[0], r"C:\Edge\msedge.exe")
        self.assertIn("--proxy-server=http://127.0.0.1:52345", cmd)
        self.assertTrue(any(a.startswith("--user-data-dir=") and "oauth_browser_profile" in a for a in cmd), cmd)
        self.assertEqual(cmd[-1], "https://github.com/login/device")

    def test_open_in_proxy_browser_reports_missing_browser_and_proxy(self):
        lp = g.login_proxy
        with mock.patch.object(lp, "find_browser", return_value=""), mock.patch.object(lp.subprocess, "Popen") as popen:
            res = lp.open_in_proxy_browser("https://github.com/login/device")
        self.assertFalse(res["ok"])
        self.assertIn("未找到", res["error"])
        popen.assert_not_called()
        with mock.patch.object(lp, "find_browser", return_value=r"C:\Edge\msedge.exe"), \
                mock.patch.object(lp, "ensure_proxy", return_value=0):
            res2 = lp.open_in_proxy_browser("https://github.com/login/device")
        self.assertFalse(res2["ok"])
        self.assertIn("隧道", res2["error"])

    def test_doh_lookup_merges_answers_from_all_providers(self):
        class FakeResp:
            def __init__(self, payload):
                self.payload = payload

            def read(self, n=-1):
                return self.payload

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        import json as _json

        payloads = [
            _json.dumps({"Answer": [{"type": 1, "data": "20.247.166.64"}]}).encode(),
            _json.dumps({"Answer": [{"type": 1, "data": "20.6.7.17"}, {"type": 1, "data": "20.247.166.64"}]}).encode(),
            RuntimeError("cloudflare unreachable"),
        ]

        def fake_urlopen(req, timeout=0):
            item = payloads.pop(0)
            if isinstance(item, Exception):
                raise item
            return FakeResp(item)

        with mock.patch.object(net_accel.urllib.request, "urlopen", side_effect=fake_urlopen):
            ips = net_accel.doh_lookup("github.com")
        self.assertEqual(ips, ["20.247.166.64", "20.6.7.17"])

    def test_proxy_dial_skips_unreachable_ip(self):
        lp = g.login_proxy
        fake = mock.MagicMock()
        with mock.patch.object(lp.socket, "create_connection", side_effect=[OSError("timeout"), fake]) as dial:
            got = lp.ConnectProxy._dial(["10.0.0.1", "20.6.7.17"])
        self.assertIs(got, fake)
        self.assertEqual(dial.call_count, 2)

    def test_create_app_page_also_uses_proxy_when_blocked(self):
        with mock.patch.object(net_accel, "hosts_block_hint", return_value="blocked"), \
                mock.patch.object(g.login_proxy, "open_in_proxy_browser",
                                  return_value={"ok": True, "browser": "msedge.exe", "port": 1}) as proxy:
            res = g.oauth_open_create_app()
        self.assertEqual(res["mode"], "proxy")
        proxy.assert_called_once_with(g.CREATE_APP_URL)

    def test_local_proxy_rejects_non_connect_and_foreign_hosts(self):
        import socket

        proxy = g.login_proxy.ConnectProxy()
        port = proxy.start()
        try:
            def raw_request(payload: bytes) -> str:
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall(payload)
                    return s.recv(4096).decode("latin1", "replace")

            resp_get = raw_request(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
            self.assertIn("405", resp_get.splitlines()[0])
            resp_foreign = raw_request(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
            self.assertIn("403", resp_foreign.splitlines()[0])
            resp_port = raw_request(b"CONNECT github.com:80 HTTP/1.1\r\nHost: github.com:80\r\n\r\n")
            self.assertIn("403", resp_port.splitlines()[0])
        finally:
            proxy.stop()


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
