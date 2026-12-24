"""Docker Hub 仓库商店单元测试（离线结构校验 + 可选在线校验）。"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from app_store import parse_host_ports
from deploy_engine import DeployError
from dockerhub_store import (
    HUB_CATALOG,
    HUB_CATEGORIES,
    build_image_spec,
    default_container_name,
    hub_catalog,
    install_hub_image,
    parse_env_lines,
    parse_image_ref,
    parse_volume_lines,
    rank_tags,
    render_hub_compose,
    search_hub,
)


class HubCatalogTests(unittest.TestCase):
    def test_catalog_integrity(self):
        items = hub_catalog()
        self.assertEqual(len(items), 16)
        self.assertEqual(len(HUB_CATALOG), 16)
        ids = [x["id"] for x in items]
        self.assertEqual(len(ids), len(set(ids)), "镜像 id 不能重复")
        repos = [x["repo"] for x in items]
        self.assertEqual(len(repos), len(set(repos)), "仓库不能重复")
        for item in items:
            self.assertIn(item["category"], HUB_CATEGORIES)
            self.assertGreater(len(item["intro"]), 40, f"{item['id']} 缺少介绍")
            self.assertTrue(item["tagline"])
            self.assertTrue(item["highlights"])
            self.assertTrue(item["official"])
            self.assertTrue(item["docs"].startswith("https://hub.docker.com/"))
            self.assertGreater(item["pulls"], 100000, f"{item['id']} 拉取数异常")
            self.assertGreater(item["stars"], 100, f"{item['id']} 星标数异常")
            self.assertRegex(item["updated"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertIn(item["readiness"], ("http", "tcp", "none"))
            self.assertIn(item["port"], item["ports"])
            self.assertTrue(1 <= item["port"] <= 65535)
            for vol in item["volumes"]:
                self.assertEqual(len(parse_volume_lines(vol)), 1, f"{item['id']} 数据卷不合法：{vol}")
            parsed = parse_image_ref(item["repo"])
            self.assertEqual(parsed["repo"], item["repo"])
            # 内置默认标签必须能生成为合法 Compose
            spec = build_image_spec(
                item["image"], host_port=item["port"], container_port=item["port"],
                volumes_text="\n".join(item["volumes"]),
                env_text="\n".join(f"{k}={v}" for k, v in item["env"].items()),
                command=item["command"], user=item["user"], readiness=item["readiness"],
            )
            text = render_hub_compose(spec)
            self.assertIn("services:", text)
            self.assertIn(f"image: {item['repo']}:{item['tag']}", text)
            self.assertIn(f"container_name: {spec['container']}", text)
            self.assertEqual(parse_host_ports(text), [item["port"]])


class ImageRefTests(unittest.TestCase):
    def test_parse_official_short_name(self):
        p = parse_image_ref("nginx")
        self.assertEqual(p["repo"], "nginx")
        self.assertEqual(p["full_repo"], "library/nginx")
        self.assertEqual(p["tag"], "")

    def test_parse_tag_and_namespace(self):
        p = parse_image_ref("linuxserver/plex:1.40.2")
        self.assertEqual(p["repo"], "linuxserver/plex")
        self.assertEqual(p["full_repo"], "linuxserver/plex")
        self.assertEqual(p["tag"], "1.40.2")
        self.assertEqual(p["canonical"], "linuxserver/plex:1.40.2")

    def test_parse_custom_registry(self):
        p = parse_image_ref("registry.example.com:5000/team/app:2.1")
        self.assertEqual(p["registry"], "registry.example.com:5000")
        self.assertEqual(p["repo"], "team/app")
        self.assertEqual(p["tag"], "2.1")

    def test_parse_rejects_bad_refs(self):
        for bad in ("", "Nginx", "nginx:", "../etc/passwd", "nginx:1.0; rm -rf /",
                    "nginx 1.0", "a/b/c:d@sha256:abc", "library/nginx:latest", "nginx\nredis"):
            with self.subTest(bad=bad):
                with self.assertRaises(DeployError):
                    parse_image_ref(bad)


class TagRankingTests(unittest.TestCase):
    def test_rank_prefers_special_then_newest(self):
        tags = [
            "1.25", "1.25-alpine", "1.26", "1.26-alpine", "1.27", "1.27-alpine",
            "latest", "stable", "stable-alpine", "alpine", "old-rc", "1.27.3",
        ]
        ranked = rank_tags(tags, limit=12)
        self.assertEqual(ranked[:4], ["latest", "stable", "stable-alpine", "alpine"])
        self.assertIn("1.27.3", ranked)
        self.assertIn("1.27-alpine", ranked)
        self.assertLess(ranked.index("1.27"), ranked.index("1.25"))
        self.assertEqual(len(ranked), len(set(ranked)))

    def test_rank_keeps_unknown_tags_when_room(self):
        ranked = rank_tags(["latest", "lts", "custom-weird-tag"], limit=10)
        self.assertEqual(ranked[:2], ["latest", "lts"])
        self.assertIn("custom-weird-tag", ranked)

    def test_rank_limit(self):
        tags = [f"1.{i}" for i in range(0, 60)]
        self.assertEqual(len(rank_tags(tags, limit=20)), 20)


class SpecAndComposeTests(unittest.TestCase):
    def test_default_container_name(self):
        self.assertEqual(default_container_name("nginx"), "dh-nginx")
        self.assertEqual(default_container_name("linuxserver/plex"), "dh-plex")
        self.assertEqual(default_container_name("clickhouse/clickhouse-server"), "dh-clickhouse-server")

    def test_build_spec_defaults(self):
        spec = build_image_spec("redis", host_port="16379", container_port="6379",
                                volumes_text="./data:/data", env_text="REDIS_ARGS=--requirepass secret")
        self.assertEqual(spec["image"], "redis:latest")
        self.assertEqual(spec["container"], "dh-redis")
        self.assertEqual(spec["ports"], [{"host": 16379, "container": 6379}])
        self.assertEqual(spec["volumes"], ["./data:/data"])
        self.assertEqual(spec["env"], {"TZ": "Asia/Shanghai", "REDIS_ARGS": "--requirepass secret"})
        self.assertEqual(spec["readiness"], "tcp")

    def test_build_spec_without_port_downgrades_readiness(self):
        spec = build_image_spec("alpine:3.20", readiness="http", env_text="")
        self.assertEqual(spec["ports"], [])
        self.assertEqual(spec["readiness"], "none")

    def test_build_spec_rejects_bad_inputs(self):
        cases = [
            dict(image="redis", host_port="70000", container_port="6379"),
            dict(image="redis", host_port="6379", container_port=""),
            dict(image="redis", host_port="abc", container_port="6379"),
            dict(image="redis", host_port="6379", container_port="6379", volumes_text="data:/data"),
            dict(image="redis", host_port="6379", container_port="6379", volumes_text="./a/../b:/data"),
            dict(image="redis", host_port="6379", container_port="6379", env_text="BAD KEY=1"),
            dict(image="redis", host_port="6379", container_port="6379", env_text="NOEQUAL"),
            dict(image="redis", host_port="6379", container_port="6379", container="Bad Name"),
            dict(image="redis", host_port="6379", container_port="6379", readiness="ping"),
            dict(image="redis", host_port="6379", container_port="6379", command="a\nb"),
            dict(image="redis", host_port="6379", container_port="6379", user="root; rm -rf /"),
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(DeployError):
                    build_image_spec(**kwargs)

    def test_volume_and_env_parsing(self):
        self.assertEqual(parse_volume_lines("./data:/data:ro\n# c\n\n"),
                         ["./data:/data:ro"])
        self.assertEqual(parse_env_lines("A=1\n# x\nB=hello world\nC="),
                         {"A": "1", "B": "hello world", "C": ""})

    def test_render_compose_full(self):
        spec = build_image_spec(
            "jenkins/jenkins:lts", host_port="18080", container_port="8080",
            volumes_text="./data:/var/jenkins_home",
            env_text="JAVA_OPTS=-Duser.timezone=Asia/Shanghai",
            command="--httpPort=8080", user="root", readiness="http",
        )
        text = render_hub_compose(spec)
        self.assertIn("  dh-jenkins:", text)
        self.assertIn("    image: jenkins/jenkins:lts", text)
        self.assertIn('      - "18080:8080"', text)
        self.assertIn('      - "./data:/var/jenkins_home"', text)
        self.assertIn('      TZ: "Asia/Shanghai"', text)
        self.assertIn('      JAVA_OPTS: "-Duser.timezone=Asia/Shanghai"', text)
        self.assertIn('    command: "--httpPort=8080"', text)
        self.assertIn('    user: "root"', text)
        self.assertEqual(parse_host_ports(text), [18080])

    def test_render_rejects_bad_spec(self):
        spec = build_image_spec("redis")
        spec["container"] = "Bad;Name"
        with self.assertRaises(DeployError):
            render_hub_compose(spec)

    def test_install_hub_image_uses_engine_readiness(self):
        spec = build_image_spec("redis:alpine", host_port="16379", container_port="6379",
                                volumes_text="./data:/data", readiness="tcp")
        with mock.patch("dockerhub_store.install_app") as fake:
            fake.return_value = {"ok": True, "container": "dh-redis"}
            res = install_hub_image("192.168.2.199", 10000, "u", "p", "/data/apps", spec)
        self.assertEqual(res["source"], "dockerhub")
        self.assertEqual(res["image"], "redis:alpine")
        args, kwargs = fake.call_args
        self.assertEqual(args[4], "/data/apps")
        self.assertEqual(args[5], "dh-redis")
        self.assertEqual(kwargs["readiness"], "tcp")
        self.assertIn("image: redis:alpine", kwargs["custom_compose"])
        self.assertIn('container_name: dh-redis', kwargs["custom_compose"])


class MirrorSiteTests(unittest.TestCase):
    def test_mirror_sites_cover_domestic_registries(self):
        import dockerhub_store as dh
        bases = [s["base"] for s in dh.MIRROR_SITES]
        self.assertEqual(len(bases), len(set(bases)), "镜像仓库地址不能重复")
        for must in ("https://docker.1ms.run", "https://docker.1panel.live", "https://hub.rat.dev",
                     "https://docker.m.daocloud.io", "https://dockerproxy.net", "https://docker.xuanyuan.me"):
            self.assertIn(must, bases)
        self.assertGreaterEqual(len(bases), 10)
        self.assertEqual(list(dh.TAG_MIRRORS), bases)
        self.assertEqual(list(dh.BLOB_MIRRORS), bases)
        for site in dh.MIRROR_SITES:
            self.assertTrue(site["base"].startswith("https://"))
            self.assertTrue(site["name"])
            self.assertTrue(site["note"])

    def test_build_spec_with_mirror_prefix(self):
        import dockerhub_store as dh
        spec = dh.build_image_spec("nginx:1.27", host_port="18080", container_port="80",
                                   mirror="https://docker.1ms.run/")
        self.assertEqual(spec["mirror"], "docker.1ms.run")
        self.assertEqual(spec["pull_image"], "docker.1ms.run/library/nginx:1.27")
        self.assertEqual(spec["image"], "nginx:1.27")
        text = dh.render_hub_compose(spec)
        self.assertIn("image: docker.1ms.run/library/nginx:1.27", text)
        self.assertEqual(parse_host_ports(text), [18080])

    def test_build_spec_mirror_with_namespace_image(self):
        spec = build_image_spec("linuxserver/plex:latest", mirror="hub.rat.dev")
        self.assertEqual(spec["pull_image"], "hub.rat.dev/linuxserver/plex:latest")
        self.assertIn("image: hub.rat.dev/linuxserver/plex:latest", render_hub_compose(spec))

    def test_build_spec_without_mirror_unchanged(self):
        spec = build_image_spec("nginx:1.27")
        self.assertEqual(spec["mirror"], "")
        self.assertEqual(spec["pull_image"], "nginx:1.27")
        self.assertIn("image: nginx:1.27", render_hub_compose(spec))

    def test_build_spec_rejects_bad_mirror(self):
        import dockerhub_store as dh
        for bad in ("docker.1ms.run/path", "http://bad host", "ftp://x"):
            with self.assertRaises(DeployError):
                dh.build_image_spec("nginx:1.27", mirror=bad)

    def test_parse_mirror_prefixed_ref(self):
        p = parse_image_ref("docker.1ms.run/library/nginx:1.27")
        self.assertEqual(p["registry"], "docker.1ms.run")
        self.assertEqual(p["repo"], "library/nginx")
        self.assertEqual(p["tag"], "1.27")
        with self.assertRaises(DeployError):
            parse_image_ref("library/nginx:1.27")

    def test_render_rejects_mismatched_pull_image(self):
        spec = build_image_spec("nginx:1.27", mirror="docker.1ms.run")
        spec["pull_image"] = "docker.1ms.run/library/redis:1.27"
        with self.assertRaises(DeployError):
            render_hub_compose(spec)

    def test_install_hub_image_reports_mirror_image(self):
        spec = build_image_spec("nginx:1.27", host_port="18080", container_port="80", mirror="docker.1ms.run")
        with mock.patch("dockerhub_store.install_app") as fake:
            fake.return_value = {"ok": True}
            res = install_hub_image("192.168.2.199", 10000, "u", "p", "/data/apps", spec)
        self.assertEqual(res["image"], "docker.1ms.run/library/nginx:1.27")
        self.assertEqual(res["mirror"], "docker.1ms.run")
        text = fake.call_args.kwargs["custom_compose"]
        self.assertIn("image: docker.1ms.run/library/nginx:1.27", text)


class _FakeResp:
    def __init__(self, body):
        self._body = body

    def read(self, n=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class MirrorStatusAndAuthTests(unittest.TestCase):
    def setUp(self):
        import dockerhub_store as dh
        self.dh = dh
        dh._MIRROR_STATUS["data"] = None
        dh._MIRROR_STATUS["at"] = 0.0
        dh._TOKEN_CACHE.clear()
        dh._BAD_MIRRORS.clear()
        dh._BAD_TAG_MIRRORS.clear()

    def tearDown(self):
        self.dh._MIRROR_STATUS["data"] = None
        self.dh._MIRROR_STATUS["at"] = 0.0
        self.dh._TOKEN_CACHE.clear()

    def test_mirror_status_orders_usable_first(self):
        dh = self.dh
        fake = [
            {"base": "https://a.example", "host": "a.example", "name": "A", "ms": None,
             "reachable": False, "pullable": False, "detail": "timeout", "tags": 0},
            {"base": "https://b.example", "host": "b.example", "name": "B", "ms": 500.0,
             "reachable": True, "pullable": True, "detail": "", "tags": 0},
            {"base": "https://c.example", "host": "c.example", "name": "C", "ms": 120.0,
             "reachable": True, "pullable": True, "detail": "", "tags": 0},
            {"base": "https://d.example", "host": "d.example", "name": "D", "ms": 80.0,
             "reachable": True, "pullable": False, "detail": "HTTP 401", "tags": 0},
        ]
        by_base = {x["base"]: x for x in fake}
        with mock.patch("dockerhub_store._probe_mirror",
                        side_effect=lambda site, timeout=4.0: dict(by_base[site["base"]])), \
             mock.patch.object(dh, "MIRROR_SITES", tuple({"base": x["base"], "name": x["name"], "note": ""} for x in fake)), \
             mock.patch("net_accel.cache_set"):
            r = dh.mirror_status(force=True)
        self.assertTrue(r["ok"])
        self.assertEqual(r["fastest"], "https://c.example")
        self.assertEqual(r["fastest_ms"], 120.0)
        self.assertEqual(r["usable"], ["https://c.example", "https://b.example"])
        self.assertEqual([x["base"] for x in r["items"]],
                         ["https://c.example", "https://b.example", "https://d.example", "https://a.example"])
        self.assertEqual(r["addresses"], ["https://c.example", "https://b.example"])
        self.assertIn('"registry-mirrors"', r["daemon_json"])
        self.assertIn("https://c.example", r["daemon_json"])
        self.assertNotIn("https://d.example", r["daemon_json"])

    def test_http_get_retries_with_bearer_token(self):
        import io
        import urllib.error
        dh = self.dh
        seen = []

        def fake_urlopen(req, timeout=0):
            url = req.full_url
            auth = req.get_header("Authorization")
            seen.append((url, auth))
            if url.startswith("https://mirror.example/v2/"):
                if not auth:
                    hdrs = {"WWW-Authenticate": 'Bearer realm="https://auth.example/token",'
                                               'service="mirror.example",scope="repository:library/alpine:pull"'}
                    raise urllib.error.HTTPError(url, 401, "Unauthorized", hdrs, io.BytesIO(b""))
                return _FakeResp(b'{"tags":["latest"]}')
            if url.startswith("https://auth.example/token"):
                return _FakeResp(b'{"token":"tok-123"}')
            raise AssertionError("unexpected url " + url)

        with mock.patch("dockerhub_store.urllib.request.urlopen", side_effect=fake_urlopen):
            body = dh._http_get("https://mirror.example/v2/library/alpine/tags/list", timeout=3.0)
        self.assertIn(b"latest", body)
        self.assertEqual(len(seen), 3)
        self.assertIn("service=mirror.example", seen[1][0])
        self.assertEqual(seen[2][1], "Bearer tok-123")

    def test_bad_mirror_moves_to_back(self):
        dh = self.dh
        bases = ("https://x.example", "https://y.example")
        dh._mark_mirror("https://x.example", False)
        with mock.patch("net_accel.ordered_bases", return_value=list(bases)):
            self.assertEqual(dh._ordered_mirrors(tags=False), ["https://y.example", "https://x.example"])
            # 标签接口单独记录：清单失败不影响标签排序
            self.assertEqual(dh._ordered_mirrors(tags=True), ["https://x.example", "https://y.example"])
        dh._mark_mirror("https://x.example", False, tags_only=True)
        with mock.patch("net_accel.ordered_bases", return_value=list(bases)):
            self.assertEqual(dh._ordered_mirrors(tags=True), ["https://y.example", "https://x.example"])

    def test_resolve_mirror_prefixed_ref_uses_hub_metadata(self):
        dh = self.dh
        calls = {}

        def fake_tags(full_repo, timeout=10.0):
            calls["tags_repo"] = full_repo
            return ["1.27", "latest"]

        def fake_meta(image, timeout=0):
            calls["meta"] = image
            return {"ports": [80], "volumes": [], "description": "Nginx", "created": "2026-01-01"}

        with mock.patch("dockerhub_store._cached_tags", side_effect=fake_tags), \
             mock.patch("dockerhub_store.image_metadata", side_effect=fake_meta):
            info = dh.resolve_image("docker.1ms.run/library/nginx:1.27")
        self.assertEqual(calls["tags_repo"], "library/nginx")
        self.assertEqual(calls["meta"], "nginx:1.27")
        self.assertEqual(info["image"], "docker.1ms.run/library/nginx:1.27")
        self.assertEqual(info["repo"], "docker.1ms.run/library/nginx")
        self.assertEqual(info["tag"], "1.27")
        self.assertIn("1.27", info["tags"])


class HubNetworkTests(unittest.TestCase):
    def test_resolve_rejects_bad_ref(self):
        from dockerhub_store import resolve_image
        with self.assertRaises(DeployError):
            resolve_image("not a valid ref")

    def test_search_returns_contract_when_offline(self):
        res = search_hub("nginx", timeout=1.0)
        self.assertIn("online", res)
        self.assertIn("items", res)
        self.assertIsInstance(res["items"], list)

    def test_search_falls_back_to_mirror_resolve(self):
        from unittest import mock
        fake_info = {
            "repo": "nginx", "image": "nginx:1.27", "tag": "1.27", "official": True,
            "tags": ["1.27", "latest"],
            "meta": {"ports": [80], "volumes": [], "description": "Official Nginx", "created": "2026-12-01"},
        }
        with mock.patch("dockerhub_store._http_get", side_effect=TimeoutError("timed out")), \
             mock.patch("dockerhub_store.resolve_image", return_value=fake_info):
            res = search_hub("nginx:1.27", timeout=1.0)
        self.assertTrue(res["online"])
        self.assertTrue(res.get("fallback"))
        self.assertEqual(len(res["items"]), 1)
        item = res["items"][0]
        self.assertEqual(item["source"], "mirror")
        self.assertEqual(item["repo"], "nginx")
        self.assertEqual(item["port"], 80)
        self.assertEqual(item["ports"], [80])

    def test_live_resolve_nginx(self):
        if os.environ.get("SKIP_HUB_LIVE") == "1":
            self.skipTest("已跳过在线校验")
        from dockerhub_store import resolve_image
        info = resolve_image("nginx:stable-alpine", timeout=12)
        self.assertEqual(info["repo"], "nginx")
        self.assertIn("stable-alpine", info["tags"])
        self.assertGreater(len(info["tags"]), 5)
        self.assertIn(80, info["meta"]["ports"])

    def test_live_resolve_namespace_image(self):
        if os.environ.get("SKIP_HUB_LIVE") == "1":
            self.skipTest("已跳过在线校验")
        from dockerhub_store import resolve_image
        info = resolve_image("redis:alpine", timeout=12)
        self.assertIn("alpine", info["tags"])
        self.assertIn(6379, info["meta"]["ports"])

    def test_live_resolve_unknown_image(self):
        if os.environ.get("SKIP_HUB_LIVE") == "1":
            self.skipTest("已跳过在线校验")
        from dockerhub_store import resolve_image
        with self.assertRaises(DeployError):
            resolve_image("library/definitely-not-a-real-image-xyz:latest", timeout=8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
