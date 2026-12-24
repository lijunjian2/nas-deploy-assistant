"""Docker Hub / 镜像仓库登录、仓库 Token、多选镜像仓库与全量镜像搜索单元测试（全部离线打桩）。"""

from __future__ import annotations

import io
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import dockerhub_auth as auth
import dockerhub_store as dh
import net_accel


class _Isolated(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="nas-hub-auth-")
        self._env = mock.patch.dict(os.environ, {"NAS_DEPLOY_HOME": self._tmp.name})
        self._env.start()
        net_accel.cache_clear()
        auth.logout()
        auth._LAST_TOKEN.clear()
        auth._TOKEN_CACHE.clear()
        dh._MIRROR_STATUS["data"] = None
        dh._MIRROR_STATUS["at"] = 0.0
        dh._TOKEN_CACHE.clear()
        dh._BAD_MIRRORS.clear()
        dh._BAD_TAG_MIRRORS.clear()
        dh._HUB_API_BAD_UNTIL = 0.0

    def tearDown(self):
        net_accel.cache_clear()
        self._env.stop()
        self._tmp.cleanup()


class DockerHubAuthTests(_Isolated):
    def test_requires_username_and_secret(self):
        self.assertIn("用户名", auth.login("mirror", "", "x")["error"])
        self.assertIn("密码", auth.login("mirror", "alice", "")["error"])
        self.assertFalse(auth.auth_status()["configured"])

    def test_mirror_login_success_caches_repo_token(self):
        with mock.patch.object(auth, "_mirror_token_request",
                               return_value={"token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payload.sig",
                                             "expires_in": 1500, "status": 200, "body": b"", "error": ""}) as req:
            res = auth.login("mirror", "alice", "docker-key-123456")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["provider"], "mirror")
        self.assertEqual(res["username"], "alice")
        self.assertTrue(res["has_token"])
        self.assertIn("毫秒镜像", res["message"])
        self.assertEqual(res["token_source"], "mirror")
        self.assertGreater(res["token_expires_in"], 1400)
        # 返回值与状态不泄露明文凭据或明文 Token
        text = repr(res)
        self.assertNotIn("docker-key-123456", text)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", text)
        # 凭据文件保存在本机缓存目录
        saved = Path(auth.auth_file_path())
        self.assertTrue(saved.exists())
        self.assertIn("alice", saved.read_text(encoding="utf-8"))
        self.assertEqual(req.call_args.args[0], "docker.1ms.run")
        self.assertEqual(req.call_args.args[1:3], ("alice", "docker-key-123456"))
        # 只对匹配的仓库 realm 附带 Basic 凭据
        self.assertTrue(auth.basic_auth_for_realm("https://docker.1ms.run/openapi/v1/auth/token").startswith("Basic "))
        self.assertEqual(auth.basic_auth_for_realm("https://evil.example/auth/token"), "")
        self.assertEqual(auth.basic_auth_for_realm("https://auth.docker.io/token"), "")
        # 退出登录清除凭据与 Token
        out = auth.logout()
        self.assertFalse(out["configured"])
        self.assertFalse(out["has_token"])
        self.assertFalse(saved.exists())

    def test_mirror_login_rejects_bad_credentials(self):
        body = "认证失败: 用户不存在".encode("utf-8")
        with mock.patch.object(auth, "_mirror_token_request",
                               return_value={"token": "", "expires_in": 0, "status": 401, "body": body, "error": ""}):
            res = auth.login("mirror", "alice", "wrong")
        self.assertFalse(res["ok"])
        self.assertIn("不正确", res["error"])
        self.assertFalse(auth.auth_status()["configured"])
        self.assertFalse(Path(auth.auth_file_path()).exists())

    def test_mirror_login_network_error(self):
        with mock.patch.object(auth, "_mirror_token_request",
                               return_value={"token": "", "expires_in": 0, "status": 0, "body": b"", "error": "timed out"}):
            res = auth.login("mirror", "alice", "key")
        self.assertFalse(res["ok"])
        self.assertIn("无法连接 docker.1ms.run", res["error"])

    def test_mirror_login_rejects_unsupported_host(self):
        res = auth.login("mirror", "alice", "key", host="evil.example.com")
        self.assertFalse(res["ok"])
        self.assertIn("不支持账号登录", res["error"])

    def test_dockerhub_login_success_and_realm_matching(self):
        with mock.patch.object(auth, "_dockerhub_login", return_value=(200, {"token": "jwt-hub"}, "")), \
                mock.patch.object(auth, "_dockerhub_token",
                                  return_value={"token": "eyJdocker.token.value", "expires_in": 300, "status": 200,
                                                "body": b"", "error": ""}):
            res = auth.login("dockerhub", "bob", "pat-123456")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["provider"], "dockerhub")
        self.assertTrue(res["has_token"])
        self.assertIn("Docker Hub", res["message"])
        hub_realm = auth.basic_auth_for_realm("https://auth.docker.io/token")
        self.assertTrue(hub_realm.startswith("Basic "))
        self.assertEqual(auth.basic_auth_for_realm("https://docker.1ms.run/openapi/v1/auth/token"), "")

    def test_dockerhub_login_bad_password(self):
        with mock.patch.object(auth, "_dockerhub_login", return_value=(401, {}, "")):
            res = auth.login("dockerhub", "bob", "wrong")
        self.assertFalse(res["ok"])
        self.assertIn("PAT", res["error"])
        self.assertFalse(auth.auth_status()["configured"])

    def test_dockerhub_login_network_blocked_gives_guidance(self):
        with mock.patch.object(auth, "_dockerhub_requests", return_value=(0, b"", "timed out")):
            res = auth.login("dockerhub", "bob", "pw")
        self.assertFalse(res["ok"])
        self.assertIn("无法连接 hub.docker.com", res["error"])
        self.assertIn("毫秒镜像", res["error"])

    def test_bearer_token_sends_basic_when_logged_in_to_mirror(self):
        with mock.patch.object(auth, "_mirror_token_request",
                               return_value={"token": "tok-xyz", "expires_in": 1500, "status": 200, "body": b"", "error": ""}):
            auth.login("mirror", "alice", "secret-key")
        dh._TOKEN_CACHE.clear()
        seen = []

        class FakeResp:
            def read(self, n=-1):
                return b'{"token":"pull-token-1-abcdefghijklmnop","expires_in":1500}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=0):
            seen.append((req.full_url, req.get_header("Authorization")))
            return FakeResp()

        challenge = ('Bearer realm="https://docker.1ms.run/openapi/v1/auth/token",'
                     'service="docker.1ms.run",scope="repository:library/nginx:pull"')
        with mock.patch("dockerhub_store.urllib.request.urlopen", side_effect=fake_urlopen):
            token = dh._bearer_token(challenge, 3.0)
        self.assertEqual(token, "pull-token-1-abcdefghijklmnop")
        self.assertEqual(len(seen), 1)
        self.assertIn("scope=repository%3Alibrary%2Fnginx%3Apull", seen[0][0])
        self.assertTrue(str(seen[0][1]).startswith("Basic "))
        self.assertTrue(auth.token_status()["has_token"])
        self.assertIn("pull-t", auth.token_status()["token_masked"])
        self.assertIn("…", auth.token_status()["token_masked"])
        self.assertNotIn("abcdefghijklmnop", auth.token_status()["token_masked"])

    def test_bearer_token_no_credentials_for_other_realm(self):
        with mock.patch.object(auth, "_mirror_token_request",
                               return_value={"token": "tok-xyz", "expires_in": 1500, "status": 200, "body": b"", "error": ""}):
            auth.login("mirror", "alice", "secret-key")
        seen = []

        class FakeResp:
            def read(self, n=-1):
                return b'{"token":"anon-token"}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=0):
            seen.append(req.get_header("Authorization"))
            return FakeResp()

        challenge = 'Bearer realm="https://auth.example.org/token",service="x",scope="repository:a/b:pull"'
        with mock.patch("dockerhub_store.urllib.request.urlopen", side_effect=fake_urlopen):
            self.assertEqual(dh._bearer_token(challenge, 3.0), "anon-token")
        self.assertIsNone(seen[0])


class EnabledMirrorTests(_Isolated):
    def test_enabled_mirrors_default_unset_and_persist(self):
        self.assertIsNone(dh.enabled_mirrors())
        res = dh.set_enabled_mirrors(["docker.1ms.run", "https://hub.rat.dev/", "bad.example", "docker.1ms.run"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["enabled_hosts"], ["docker.1ms.run", "hub.rat.dev"])
        self.assertEqual(dh.enabled_mirrors(), ["docker.1ms.run", "hub.rat.dev"])
        # 显式清空与“从未设置”不同：清空后不再自动回退到全部仓库
        dh.set_enabled_mirrors([])
        self.assertEqual(dh.enabled_mirrors(), [])

    def test_candidate_and_ordered_mirrors_respect_enabled(self):
        dh.set_enabled_mirrors(["hub.rat.dev", "docker.m.daocloud.io"])
        with mock.patch("net_accel.cache_get", side_effect=lambda key, ttl=0: (
                {"usable": ["https://docker.1ms.run", "https://hub.rat.dev", "https://docker.m.daocloud.io"]}
                if key == "hub:mirrors:v1" else ({"hosts": ["hub.rat.dev", "docker.m.daocloud.io"]}
                                                 if key == dh._ENABLED_MIRRORS_KEY else None))), \
                mock.patch.object(dh.net_accel, "ordered_bases", side_effect=lambda key, bases, **kw: list(bases)):
            self.assertEqual(dh._ordered_mirrors(), ["https://hub.rat.dev", "https://docker.m.daocloud.io"])
        dh.set_enabled_mirrors([])
        with mock.patch("net_accel.cache_get", side_effect=lambda key, ttl=0: (
                {"usable": ["https://docker.1ms.run"]} if key == "hub:mirrors:v1" else
                ({"hosts": []} if key == dh._ENABLED_MIRRORS_KEY else None))), \
                mock.patch.object(dh.net_accel, "ordered_bases", side_effect=lambda key, bases, **kw: list(bases)):
            self.assertEqual(dh._ordered_mirrors(), [])
            with self.assertRaises(Exception) as cm:
                dh.remote_tags("library/nginx")
            self.assertIn("未勾选任何可用", str(cm.exception))

    def test_mirror_status_exposes_enabled_fields(self):
        fake_items = [
            {"base": "https://docker.1ms.run", "host": "docker.1ms.run", "name": "毫秒镜像", "ms": 100.0,
             "reachable": True, "pullable": True, "detail": "", "tags": 0},
            {"base": "https://hub.rat.dev", "host": "hub.rat.dev", "name": "Rat", "ms": 200.0,
             "reachable": True, "pullable": True, "detail": "", "tags": 0},
        ]

        def fake_probe(site, timeout=4.0):
            return dict(next(x for x in fake_items if x["base"] == site["base"]))

        sites = tuple({"base": x["base"], "name": x["name"], "note": ""} for x in fake_items)
        with mock.patch.object(dh, "MIRROR_SITES", sites), \
                mock.patch.object(dh, "_probe_mirror", side_effect=fake_probe):
            r1 = dh.mirror_status(force=True)
            self.assertFalse(r1["enabled_set"])
            self.assertEqual(r1["enabled_hosts"], ["docker.1ms.run", "hub.rat.dev"])
            dh.set_enabled_mirrors(["hub.rat.dev"])
            r2 = dh.mirror_status(force=False)
            self.assertTrue(r2["enabled_set"])
            self.assertEqual(r2["enabled_hosts"], ["hub.rat.dev"])
            self.assertEqual(r2["search_hosts"], ["hub.rat.dev"])


class MirrorSearchTests(_Isolated):
    PAYLOAD = {
        "code": 0,
        "data": {
            "total": 4528, "page": 2, "page_size": 5,
            "list": [
                {"repository_name": "library/nginx", "description": "Official Nginx", "is_official": True,
                 "pull_count": 20000000000, "star_count": 20000, "last_modified": "2026-12-01T10:00:00+08:00"},
                {"repository_name": "bitnami/nginx", "description": "Bitnami Nginx", "is_official": False,
                 "pull_count": "9000000", "star_count": "1200", "last_modified": "2026-11-20T00:00:00Z"},
                {"repository_name": "", "description": "bad"},
                {"repository_name": "Bad Name!", "description": "bad"},
            ],
        },
    }

    def test_mirror_search_maps_rows_and_pagination(self):
        with mock.patch.object(dh, "_plain_get_json", return_value=self.PAYLOAD) as get:
            res = dh.mirror_search("nginx", page=2, page_size=5)
        url = get.call_args.args[0]
        self.assertTrue(url.startswith(dh.MIRROR_SEARCH_URL + "?"))
        self.assertIn("query=nginx", url)
        self.assertIn("page=2", url)
        self.assertIn("page_size=5", url)
        self.assertEqual(res["total"], 4528)
        self.assertEqual(res["page"], 2)
        self.assertEqual(res["source"], "1ms")
        self.assertEqual([x["repo"] for x in res["items"]], ["nginx", "bitnami/nginx"])
        first, second = res["items"]
        self.assertTrue(first["official"])
        self.assertEqual(first["name"], "nginx")
        self.assertEqual(first["pulls"], 20000000000)
        self.assertEqual(first["stars"], 20000)
        self.assertEqual(first["updated"], "2026-12-01")
        self.assertEqual(first["source"], "mirror_search")
        self.assertEqual(second["repo"], "bitnami/nginx")
        self.assertFalse(second["official"])
        self.assertEqual(second["pulls"], 9000000)
        self.assertEqual(second["stars"], 1200)
        # 同一查询走缓存，不重复请求
        with mock.patch.object(dh, "_plain_get_json", side_effect=AssertionError("should be cached")):
            again = dh.mirror_search("nginx", page=2, page_size=5)
        self.assertEqual(again["total"], 4528)

    def test_mirror_search_bad_code_raises(self):
        with mock.patch.object(dh, "_plain_get_json", return_value={"code": 1, "message": "boom"}):
            with self.assertRaises(ValueError):
                dh.mirror_search("nginx", page=1, page_size=5)

    def test_search_hub_falls_back_to_mirror_search_with_paging(self):
        with mock.patch.object(dh, "_official_search", side_effect=TimeoutError("timed out")) as official, \
                mock.patch.object(dh, "mirror_search", return_value={
                    "items": [{"id": "hubs-nginx", "repo": "nginx", "source": "mirror_search"}],
                    "total": 4528, "page": 3, "page_size": 25, "source": "1ms"}) as ms:
            res = dh.search_hub("nginx", page=3, page_size=25)
        self.assertTrue(res["online"])
        self.assertEqual(res["source"], "1ms")
        self.assertEqual(res["page"], 3)
        self.assertEqual(res["total"], 4528)
        self.assertTrue(res["fallback"])
        self.assertIn("全量镜像", res["hint"])
        self.assertEqual(ms.call_args.args[1], 3)
        official.assert_called_once()
        # 官方接口失败后 10 分钟内不再重试，直接走国内镜像搜索
        with mock.patch.object(dh, "mirror_search", return_value={
                "items": [], "total": 0, "page": 1, "page_size": 25, "source": "1ms"}):
            dh.search_hub("redis", page=2)
        self.assertEqual(official.call_count, 1)

    def test_search_hub_uses_public_mirror_search_even_when_1ms_unchecked(self):
        # 勾选只影响拉取/标签/清单；全量镜像搜索是公开服务，不需要登录或先勾选 docker.1ms.run
        dh.set_enabled_mirrors(["docker.m.daocloud.io"])
        with mock.patch.object(dh, "_official_search", side_effect=TimeoutError("blocked")), \
                mock.patch.object(dh, "mirror_search", return_value={
                    "items": [{"id": "hubs-nginx", "repo": "nginx", "source": "mirror_search"}],
                    "total": 4528, "page": 1, "page_size": 25, "source": "1ms"}) as ms:
            res = dh.search_hub("nginx")
        self.assertTrue(res["online"])
        self.assertEqual(res["source"], "1ms")
        self.assertTrue(res["fallback"])
        ms.assert_called_once()

    def test_search_hub_reports_error_when_both_sources_fail(self):
        with mock.patch.object(dh, "_official_search", side_effect=TimeoutError("blocked")), \
                mock.patch.object(dh, "mirror_search", side_effect=TimeoutError("1ms down")), \
                mock.patch.object(dh, "_mirror_search_item", return_value=None), \
                mock.patch.object(dh.net_accel, "hosts_block_hint", return_value=""):
            res = dh.search_hub("nginx")
        self.assertFalse(res["online"])
        self.assertIn("1ms down", res["error"])
        self.assertEqual(res["items"], [])

    def test_search_hub_ref_like_query_reads_single_image(self):
        fake_item = {"id": "hubs-nginx-1-27", "repo": "nginx", "image": "nginx:1.27", "tag": "1.27", "source": "mirror"}
        with mock.patch.object(dh, "_mirror_search_item", return_value=fake_item), \
                mock.patch.object(dh, "_official_search", side_effect=AssertionError("not reached")), \
                mock.patch.object(dh, "mirror_search", side_effect=AssertionError("not reached")):
            res = dh.search_hub("nginx:1.27")
        self.assertTrue(res["online"])
        self.assertTrue(res["fallback"])
        self.assertEqual(res["source"], "mirror")
        self.assertEqual(res["total"], 1)
        self.assertEqual(len(res["items"]), 1)


class MirrorCatalogTests(_Isolated):
    PAYLOAD = {
        "code": 0,
        "data": {
            "total": 205953, "page": 2, "page_size": 24,
            "list": [
                {"repository_name": "library/nginx", "description": "Official Nginx", "is_official": True,
                 "pull_count": 20000000000, "star_count": 20000, "last_modified": "2026-12-01T10:00:00+08:00"},
                {"repository_name": "stakater/reloader", "description": "Reloader", "is_official": False,
                 "pull_count": 24219249637, "star_count": 13, "last_modified": "2024-10-16T21:48:34+08:00"},
            ],
        },
    }

    def test_mirror_catalog_lists_full_catalog_without_login_or_mirror_checks(self):
        # 未登录任何仓库、只勾选了不支持目录的 DaoCloud，也照常展示全量镜像目录
        dh.set_enabled_mirrors(["docker.m.daocloud.io"])
        with mock.patch.object(dh, "_plain_get_json", return_value=self.PAYLOAD) as get:
            res = dh.mirror_catalog(page=2, page_size=24)
        url = get.call_args.args[0]
        self.assertIn("query=&", url)          # 空关键词 = 全量镜像目录
        self.assertIn("page=2", url)
        self.assertIn("page_size=24", url)
        self.assertTrue(res["online"])
        self.assertEqual(res["source"], "1ms")
        self.assertEqual(res["total"], 205953)
        self.assertEqual(res["page"], 2)
        self.assertEqual(res["hosts"], ["1ms.run"])
        self.assertEqual(res["mirror_hosts"][0], "docker.m.daocloud.io")
        self.assertIn("docker.1ms.run", res["mirror_hosts"])
        self.assertEqual(res["skipped"], [])
        self.assertTrue(res["has_more"])
        self.assertIn("无需登录", res["hint"])
        self.assertEqual([x["repo"] for x in res["items"]], ["nginx", "stakater/reloader"])
        self.assertTrue(all(x["category"] == "镜像目录" and x["source"] == "mirror_catalog" for x in res["items"]))
        first = res["items"][0]
        self.assertTrue(first["official"])
        self.assertEqual(first["tagline"], "Official Nginx")
        self.assertEqual(first["pulls"], 20000000000)
        # 全量目录复用搜索缓存，但缓存中的原条目不被打上目录标记
        cached = net_accel.cache_get("hub:msearch::2:24", ttl=600)
        self.assertEqual(cached["items"][0]["source"], "mirror_search")
        self.assertEqual(cached["items"][0]["category"], "Docker Hub 搜索")

    def test_mirror_catalog_has_more_flag_on_last_page(self):
        payload = {"code": 0, "data": {"total": 30, "page": 2, "page_size": 24, "list": self.PAYLOAD["data"]["list"]}}
        with mock.patch.object(dh, "_plain_get_json", return_value=payload):
            res = dh.mirror_catalog(page=2, page_size=24)
        self.assertFalse(res["has_more"])

    def test_mirror_catalog_works_when_no_mirror_checked(self):
        dh.set_enabled_mirrors([])
        with mock.patch.object(dh, "_plain_get_json", return_value=self.PAYLOAD):
            res = dh.mirror_catalog(page=1, page_size=24)
        self.assertTrue(res["online"])
        self.assertEqual(res["source"], "1ms")
        self.assertEqual([x["repo"] for x in res["items"]], ["nginx", "stakater/reloader"])
        # 未勾选任何仓库时候选仍覆盖全部公开镜像仓库
        self.assertIn("docker.1ms.run", res["mirror_hosts"])
        self.assertIn("docker.m.daocloud.io", res["mirror_hosts"])

    def test_mirror_catalog_falls_back_to_registry_catalog(self):
        dh.set_enabled_mirrors(["docker.m.daocloud.io"])
        calls = []

        class FakeResp:
            def __init__(self, body, link=""):
                self._body = body.encode("utf-8")
                self.headers = {"Link": link}

            def read(self, n=-1):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=0):
            calls.append(req.full_url)
            if "last=" in req.full_url:
                return FakeResp('{"repositories":["library/redis","bitnami/redis"]}')
            return FakeResp('{"repositories":["library/nginx","team/app"]}',
                            '</v2/_catalog?n=2&last=team%2Fapp>; rel="next"')

        with mock.patch.object(dh, "CATALOG_MIRROR_MAX", 1), \
                mock.patch.object(dh, "mirror_search", side_effect=TimeoutError("1ms down")), \
                mock.patch("dockerhub_store.urllib.request.urlopen", side_effect=fake_urlopen):
            r1 = dh.mirror_catalog(page=1, page_size=2)
            r2 = dh.mirror_catalog(page=2, page_size=2)
        self.assertTrue(r1["online"], r1)
        self.assertEqual(r1["source"], "catalog")
        self.assertEqual(r1["hosts"], ["docker.m.daocloud.io"])
        self.assertEqual([x["repo"] for x in r1["items"]], ["nginx", "team/app"])
        self.assertTrue(r1["items"][0]["official"])
        self.assertFalse(r1["items"][1]["official"])
        self.assertEqual(r1["items"][0]["category"], "镜像目录")
        self.assertTrue(r1["has_more"])
        self.assertEqual(r1["total"], 0)
        self.assertIn("/v2/_catalog?", calls[0])
        self.assertIn("n=2", calls[0])
        self.assertTrue(r2["online"], r2)
        self.assertEqual([x["repo"] for x in r2["items"]], ["redis", "bitnami/redis"])
        self.assertFalse(r2["has_more"])
        self.assertTrue(any("last=team%2Fapp" in u for u in calls))

    def test_mirror_catalog_fallback_probes_candidates_concurrently(self):
        dh.set_enabled_mirrors(["docker.m.daocloud.io"])
        probed = []

        def fake_catalog(host, page=1, page_size=24, timeout=8.0, force=False):
            probed.append(host)
            if host == "docker.m.daocloud.io":
                raise dh.DeployError(f"{host} 不支持列出镜像目录（HTTP 405）")
            return {"items": [{"id": "hubs-nginx", "repo": "nginx"}], "has_more": False, "next_cursor": ""}

        with mock.patch.object(dh, "mirror_search", side_effect=TimeoutError("1ms down")), \
                mock.patch.object(dh, "_registry_catalog_page", side_effect=fake_catalog):
            res = dh.mirror_catalog(page=1, page_size=24)
        self.assertTrue(res["online"])
        self.assertEqual(res["source"], "catalog")
        self.assertEqual(res["hosts"], ["docker.1ms.run"])
        self.assertEqual(probed[0], "docker.m.daocloud.io")       # 勾选的排第一
        self.assertEqual(len(probed), dh.CATALOG_MIRROR_MAX)

    def test_mirror_catalog_retries_with_bearer_on_401(self):
        dh.set_enabled_mirrors(["docker.m.daocloud.io"])
        seen = []

        class FakeResp:
            def __init__(self, body):
                self._body = body.encode("utf-8")
                self.headers = {}

            def read(self, n=-1):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        challenge = ('Bearer realm="https://docker.m.daocloud.io/auth/token",'
                     'service="x",scope="registry:catalog:*"')

        def fake_urlopen(req, timeout=0):
            seen.append((req.full_url, req.get_header("Authorization")))
            if req.full_url.startswith("https://docker.m.daocloud.io/auth/token"):
                return FakeResp('{"token":"cat-token-1234567890"}')
            if req.get_header("Authorization") is None:
                raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized",
                                             {"WWW-Authenticate": challenge}, io.BytesIO(b"{}"))
            return FakeResp('{"repositories":["library/nginx"]}')

        with mock.patch.object(dh, "CATALOG_MIRROR_MAX", 1), \
                mock.patch.object(dh, "mirror_search", side_effect=TimeoutError("1ms down")), \
                mock.patch("dockerhub_store.urllib.request.urlopen", side_effect=fake_urlopen):
            res = dh.mirror_catalog(1, page_size=24)
        self.assertTrue(res["online"], res)
        self.assertEqual([x["repo"] for x in res["items"]], ["nginx"])
        self.assertEqual(len(seen), 3)
        self.assertIn("registry%3Acatalog%3A%2A", seen[1][0])
        self.assertEqual(seen[2][1], "Bearer cat-token-1234567890")

    def test_mirror_catalog_reports_error_when_all_sources_fail(self):
        dh.set_enabled_mirrors(["docker.m.daocloud.io"])
        err = urllib.error.HTTPError("https://docker.m.daocloud.io/v2/_catalog?n=24", 405,
                                     "Method Not Allowed", {}, io.BytesIO(b"{}"))
        with mock.patch.object(dh, "CATALOG_MIRROR_MAX", 1), \
                mock.patch.object(dh, "mirror_search", side_effect=TimeoutError("1ms down")), \
                mock.patch("dockerhub_store.urllib.request.urlopen", side_effect=err):
            r = dh.mirror_catalog(1)
        self.assertFalse(r["online"])
        self.assertIn("1ms down", r["error"])
        self.assertIn("405", r["error"])
        self.assertEqual(r["skipped"], ["docker.m.daocloud.io"])
        self.assertEqual(r["items"], [])
        self.assertEqual(r["mirror_hosts"][0], "docker.m.daocloud.io")


if __name__ == "__main__":
    unittest.main(verbosity=2)
