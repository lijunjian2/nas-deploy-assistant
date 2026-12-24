"""Docker Hub / 镜像仓库登录、仓库 Token、多选镜像仓库与全量镜像搜索单元测试（全部离线打桩）。"""

from __future__ import annotations

import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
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
        dh._CATALOG_STATE.update({"running": False, "phase": "idle", "loaded": 0, "total": 0,
                                  "pages_done": 0, "error": "", "started_at": 0.0, "finished_at": 0.0})
        dh._CATALOG_INDEX_MEM.update({"key": None, "rows": None, "hay": None})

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


class CatalogIndexTests(_Isolated):
    """全量镜像索引：打开商店后自动读取第三方镜像仓库全部镜像列表（前 10000 条）成本机索引。"""

    ROWS = {
        1: [
            {"repository_name": "library/nginx", "description": "Official Nginx web server", "is_official": True,
             "pull_count": 20000000000, "star_count": 20000, "last_modified": "2026-12-01T10:00:00+08:00"},
            {"repository_name": "stakater/reloader", "description": "Reloader controller for Kubernetes",
             "is_official": False, "pull_count": 24219249637, "star_count": 13,
             "last_modified": "2024-10-16T21:48:34+08:00"},
        ],
        2: [
            {"repository_name": "alpha/app", "description": "", "is_official": False,
             "pull_count": 0, "star_count": 0, "last_modified": "2025-01-02T03:04:05+08:00"},
            {"repository_name": "_bad/name", "description": "非法镜像名", "is_official": False, "pull_count": 5},
        ],
        3: [
            {"repository_name": "library/redis", "description": "Official Redis", "is_official": True,
             "pull_count": 12000000000, "star_count": 12000, "last_modified": "2026-11-01T00:00:00"},
            {"repository_name": "zeta/tool", "description": "Zeta tool", "is_official": False, "pull_count": 0},
        ],
    }
    TOTAL = 250

    def setUp(self):
        super().setUp()
        self.requests: list[int] = []
        self.page_size_seen: list[int] = []

    def _fake_mirror_page(self, page=1, page_size=100, timeout=8.0):
        self.requests.append(page)
        self.page_size_seen.append(page_size)
        return list(self.ROWS.get(page, [])), self.TOTAL

    def _wait(self, timeout=10.0):
        deadline = time.time() + timeout
        st = dh.catalog_sync_state()
        while st["syncing"] and time.time() < deadline:
            time.sleep(0.01)
            st = dh.catalog_sync_state()
        return st

    def _sync(self, mirror=None):
        with mock.patch.object(dh, "_mirror_search_page", side_effect=mirror or self._fake_mirror_page):
            dh.catalog_sync_start(force=True)
            return self._wait()

    def test_sync_loads_full_index_sorted_with_metadata(self):
        st = self._sync()
        self.assertTrue(st["ready"])
        self.assertFalse(st["syncing"])
        self.assertEqual(st["phase"], "done")
        self.assertEqual(st["count"], 5)                 # "_bad/name" 不是合法镜像名，被过滤
        self.assertEqual(st["hosts"], ["1ms.run"])
        self.assertEqual(st["available_total"], 250)
        self.assertTrue(st["updated_at"])
        self.assertEqual(st["error"], "")
        self.assertEqual(st["missing_pages"], 0)
        # 按每页 100 条取前 3 页（ceil(250/100)）
        self.assertEqual(sorted(self.requests), [1, 2, 3])
        self.assertTrue(all(ps == 100 for ps in self.page_size_seen))
        self.assertTrue(dh.catalog_index_path().exists())
        self.assertTrue(dh.catalog_index_meta_path().exists())
        meta = json.loads(dh.catalog_index_meta_path().read_text(encoding="utf-8"))
        self.assertEqual(meta["count"], 5)
        self.assertEqual(meta["pages_total"], 3)

        res = dh.catalog_query("", 1, 50)
        self.assertTrue(res["online"])
        self.assertTrue(res["index"])
        self.assertEqual(res["source"], "1ms_index")
        self.assertEqual(res["total"], 5)
        self.assertFalse(res["has_more"])
        self.assertEqual(res["query"], "")
        repos = [x["repo"] for x in res["items"]]
        # 按拉取数降序，没有拉取数的按名称升序排在后面
        self.assertEqual(repos, ["stakater/reloader", "nginx", "redis", "alpha/app", "zeta/tool"])
        nginx = res["items"][1]
        self.assertEqual(nginx["name"], "nginx")
        self.assertTrue(nginx["official"])
        self.assertEqual(nginx["pulls"], 20000000000)
        self.assertEqual(nginx["stars"], 20000)
        self.assertEqual(nginx["updated"], "2026-12-01")
        self.assertEqual(nginx["tagline"], "Official Nginx web server")
        self.assertEqual(nginx["source"], "mirror_catalog")
        self.assertEqual(nginx["category"], "镜像目录")
        self.assertEqual(nginx["id"], "hubs-nginx")
        self.assertEqual(res["hosts"], ["1ms.run"])
        alpha = res["items"][3]
        self.assertFalse(alpha["official"])
        self.assertEqual(alpha["pulls"], 0)
        self.assertEqual(alpha["tagline"], "Docker Hub 镜像")
        self.assertEqual(alpha["updated"], "2025-01-02")

        meta2 = json.loads(dh.catalog_index_meta_path().read_text(encoding="utf-8"))
        meta2["updated_at"] = time.time() - 3 * 86400
        dh.catalog_index_meta_path().write_text(json.dumps(meta2), encoding="utf-8")
        self.assertTrue(dh.catalog_sync_state()["stale"])

    def test_query_filters_by_name_and_description_and_paginates(self):
        self._sync()
        res = dh.catalog_query("nginx", 1, 60)
        self.assertTrue(res["index"])
        self.assertEqual(res["total"], 1)
        self.assertEqual([x["repo"] for x in res["items"]], ["nginx"])
        self.assertEqual(res["query"], "nginx")
        # 简介里的关键词也能搜到
        res = dh.catalog_query("kubernetes", 1, 60)
        self.assertEqual([x["repo"] for x in res["items"]], ["stakater/reloader"])
        res = dh.catalog_query("OFFICIAL redis", 1, 60)
        self.assertEqual([x["repo"] for x in res["items"]], ["redis"])
        # 多个关键词需同时命中
        res = dh.catalog_query("nginx kubernetes", 1, 60)
        self.assertEqual(res["total"], 0)
        self.assertEqual(res["items"], [])
        self.assertFalse(res["has_more"])
        res = dh.catalog_query("zzz-none", 1, 60)
        self.assertTrue(res["online"])
        self.assertEqual(res["total"], 0)
        # 分页：每页 2 个
        p1 = dh.catalog_query("", 1, 2)
        p2 = dh.catalog_query("", 2, 2)
        p3 = dh.catalog_query("", 3, 2)
        self.assertEqual([x["repo"] for x in p1["items"]], ["stakater/reloader", "nginx"])
        self.assertEqual([x["repo"] for x in p2["items"]], ["redis", "alpha/app"])
        self.assertEqual([x["repo"] for x in p3["items"]], ["zeta/tool"])
        self.assertTrue(p1["has_more"])
        self.assertTrue(p2["has_more"])
        self.assertFalse(p3["has_more"])

    def test_sync_not_repeated_when_index_fresh_and_force_refreshes(self):
        self._sync()
        with mock.patch.object(dh, "_mirror_search_page", side_effect=AssertionError("索引新鲜时不应重新同步")):
            again = dh.catalog_sync_start()
        self.assertFalse(again["syncing"])
        self.assertTrue(again["ready"])
        self.assertEqual(again["count"], 5)
        forced = self._sync()
        self.assertTrue(forced["ready"])
        self.assertEqual(forced["count"], 5)

    def test_query_falls_back_to_paged_catalog_without_index(self):
        with mock.patch.object(dh, "mirror_catalog", return_value={
                "online": True, "items": [{"id": "hubs-a", "repo": "a"}], "total": 5, "page": 2,
                "page_size": 24, "has_more": True, "source": "1ms", "hosts": ["1ms.run"]}) as mc:
            res = dh.catalog_query("x", 2, 24)
        self.assertFalse(res["index"])
        self.assertTrue(res["online"])
        self.assertEqual(res["items"][0]["repo"], "a")
        mc.assert_called_once_with(2, 24)

    def test_sync_failure_keeps_previous_index_and_reports_error(self):
        self._sync()

        def boom(page=1, page_size=100, timeout=8.0):
            raise TimeoutError("index down")

        st = self._sync(mirror=boom)
        self.assertFalse(st["syncing"])
        self.assertEqual(st["phase"], "error")
        self.assertIn("1ms.run", st["error"])
        self.assertIn("index down", st["error"])
        self.assertTrue(st["ready"])
        self.assertEqual(st["count"], 5)
        res = dh.catalog_query("", 1, 50)
        self.assertEqual(res["total"], 5)

    def test_sync_keeps_partial_index_when_some_pages_fail(self):
        calls = {"n": 0}

        def flaky(page=1, page_size=100, timeout=8.0):
            if page == 2:
                calls["n"] += 1
                raise TimeoutError("page 2 down")
            return list(self.ROWS.get(page, [])), self.TOTAL

        st = self._sync(mirror=flaky)
        self.assertTrue(st["ready"])
        self.assertEqual(st["error"], "")
        self.assertEqual(st["missing_pages"], 1)
        self.assertEqual(st["count"], 4)                 # 第 2 页缺失：nginx、reloader、redis、zeta/tool
        self.assertEqual(calls["n"], 3)                  # 每页最多重试 3 次
        repos = [x["repo"] for x in dh.catalog_query("", 1, 50)["items"]]
        self.assertEqual(repos, ["stakater/reloader", "nginx", "redis", "zeta/tool"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
