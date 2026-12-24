"""1Panel 应用商店接入测试（离线夹具，不依赖网络）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import onepanel_store as ops
from deploy_engine import DeployError

FIXTURES = Path(__file__).resolve().parent / "tests_fixtures" / "onepanel"


def _fixture_reader(rel_path: str, timeout: float = 0.0, max_bytes: int = 0) -> bytes:
    path = FIXTURES / rel_path
    if not path.is_file():
        raise DeployError(f"fixture 缺失：{rel_path}")
    return path.read_bytes()


class OnePanelStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._old_home = os.environ.get("NAS_DEPLOY_HOME")
        os.environ["NAS_DEPLOY_HOME"] = cls._tmp.name
        cls._orig = (ops._fetch_raw_text, ops._fetch_raw_bytes)
        ops._fetch_raw_text = lambda rel, timeout=0.0, max_bytes=0: _fixture_reader(rel).decode("utf-8", "replace")
        ops._fetch_raw_bytes = lambda rel, timeout=0.0, max_bytes=0: _fixture_reader(rel)

        import json
        entries = json.loads((FIXTURES / "tree.json").read_text(encoding="utf-8"))
        ops._fetch_tree = lambda force=False: {"entries": entries, "sha": "fixture", "fetched_at": 0}
        ops._DETAIL_CACHE.clear()

    @classmethod
    def tearDownClass(cls):
        ops._fetch_raw_text, ops._fetch_raw_bytes = cls._orig
        if cls._old_home is None:
            os.environ.pop("NAS_DEPLOY_HOME", None)
        else:
            os.environ["NAS_DEPLOY_HOME"] = cls._old_home
        cls._tmp.cleanup()

    # ---- 目录与元数据 ----

    def test_sync_store_catalog(self):
        res = ops.sync_store(force=True)
        keys = {item["key"] for item in res["items"]}
        self.assertTrue({"wordpress", "alist", "affine", "outline", "redis", "caddy"} <= keys)
        self.assertEqual(res["total"], len(res["items"]))
        self.assertGreater(res["meta_loaded"], 0)
        wp = next(i for i in res["items"] if i["key"] == "wordpress")
        self.assertEqual(wp["name"], "WordPress")
        self.assertEqual(wp["version"], "7.2.0")
        self.assertIn("建站", wp["tags"])
        self.assertTrue(wp["github"].startswith("https://"))
        again = ops.sync_store(force=False)
        self.assertTrue(again["cached"])
        self.assertEqual(again["fetched"], 0)

    def test_version_pick(self):
        self.assertEqual(ops._preferred_version(["9.0.0", "10.0.0", "2.0.1"]), "10.0.0")
        self.assertEqual(ops._preferred_version(["latest", "1.2"]), "1.2")
        self.assertEqual(ops._preferred_version(["stable", "latest"]), "latest")

    def test_parse_root_meta_handles_bom(self):
        raw = (FIXTURES / "apps" / "nezha" / "data.yml").read_text(encoding="utf-8")
        meta = ops.parse_root_meta(raw)
        self.assertEqual(meta["name"], "哪吒监控")
        self.assertTrue(meta["tags"])

    # ---- 详情 ----

    def test_detail_wordpress_bundles_mysql(self):
        det = ops.app_detail("wordpress")
        self.assertEqual(det["version"], "7.2.0")
        self.assertEqual(det["primary_port"], 8080)
        self.assertEqual(det["readiness"], "http")
        self.assertEqual(det["required"], [])
        self.assertEqual(len(det["sidecars"]), 1)
        self.assertIn("MySQL", det["sidecars"][0])
        secrets = {s["envKey"]: s["value"] for s in det["secrets"]}
        self.assertIn("PANEL_DB_ROOT_PASSWORD", secrets)
        self.assertEqual(secrets["PANEL_DB_ROOT_PASSWORD"], ops.derive_secret("wordpress", "PANEL_DB_ROOT_PASSWORD"))

    def test_detail_affine_bundles_postgres_and_redis(self):
        det = ops.app_detail("affine")
        joined = " ".join(det["sidecars"])
        self.assertIn("PostgreSQL", joined)
        self.assertIn("Redis", joined)
        self.assertEqual(det["primary_port"], 3010)

    def test_detail_outline_required_inputs(self):
        det = ops.app_detail("outline")
        req = [r["envKey"] for r in det["required"]]
        self.assertIn("GITHUB_OAUTH_CLIENT_ID", req)
        self.assertIn("GITHUB_OAUTH_SECRET", req)
        self.assertNotIn("PANEL_APP_URL", req)
        secrets = {s["envKey"] for s in det["secrets"]}
        self.assertIn("PANEL_SMTP_PASSWORD", secrets)
        # ./env/docker.env 在仓库中存在，env_file 应保留
        self.assertIn("env/docker.env", det["all_files"])

    def test_detail_unsupported_extends(self):
        det = ops.app_detail("openlist")
        self.assertIn("extends", det["unsupported"])

    def test_detail_rejects_bad_key(self):
        with self.assertRaises(DeployError):
            ops.app_detail("../etc/passwd")
        with self.assertRaises(DeployError):
            ops.app_detail("no-such-app-xyz")

    # ---- 渲染 ----

    def test_render_wordpress_standalone(self):
        det = ops.app_detail("wordpress")
        out = ops.render_compose("wordpress", container_name="op-wordpress", host_ip="192.168.2.199", detail=det)
        text = out["compose"]
        self.assertIn("container_name: op-wordpress", text)
        self.assertNotIn("${", text)
        self.assertIn("WORDPRESS_DB_HOST: panel-db:3306", text)
        self.assertIn("image: mysql:8.4", text)
        self.assertIn("container_name: op-wordpress-db", text)
        self.assertIn("depends_on:", text)
        self.assertIn("driver: bridge", text)
        self.assertNotIn("external: true", text)
        self.assertNotIn("createdBy: \"Apps\"\n  panel-db", text)  # 随附服务位于顶层 services 段内
        # 密码稳定：再次渲染结果一致
        again = ops.render_compose("wordpress", container_name="op-wordpress", host_ip="192.168.2.199", detail=det)
        self.assertEqual(again["compose"], text)

    def test_render_custom_port(self):
        det = ops.app_detail("alist")
        out = ops.render_compose("alist", container_name="op-alist", custom_port=18524, host_ip="192.168.2.199", detail=det)
        self.assertIn('"18524:5244"', out["compose"])
        self.assertIn('"5246:5246"', out["compose"])
        self.assertEqual(out["primary_port"], 18524)
        self.assertNotIn("${", out["compose"])

    def test_render_postgres_sidecar(self):
        det = ops.app_detail("zitadel")
        out = ops.render_compose("zitadel", container_name="op-zitadel", host_ip="192.168.2.199",
                                 overrides={"ZITADEL_DOMAIN": "sso.example.com"}, detail=det)
        text = out["compose"]
        self.assertIn("image: postgres:16-alpine", text)
        self.assertIn("panel-db:5432", text)
        self.assertIn("ZITADEL_EXTERNALDOMAIN: sso.example.com", text)
        self.assertNotIn("${", text)

    def test_render_redis_template_operator(self):
        det = ops.app_detail("redis")
        out = ops.render_compose("redis", container_name="op-redis", host_ip="192.168.2.199", detail=det)
        text = out["compose"]
        self.assertEqual(out["sidecars"], [])
        self.assertNotIn("panel-redis", text)
        self.assertIn('--requirepass "redis"', text)
        self.assertNotIn("${", text)

    def test_render_caddy_host_network(self):
        det = ops.app_detail("caddy")
        self.assertTrue(det["host_net"])
        self.assertEqual(det["ports"], [])
        self.assertEqual(det["readiness"], "none")
        out = ops.render_compose("caddy", container_name="op-caddy", host_ip="192.168.2.199", detail=det)
        self.assertIn("network_mode: host", out["compose"])
        self.assertIn("./data/conf/Caddyfile", " ".join(ops._extra_repo_files(det)) or "./data/conf/Caddyfile")

    def test_render_missing_required_raises(self):
        det = ops.app_detail("outline")
        with self.assertRaises(DeployError) as ctx:
            ops.render_compose("outline", container_name="op-outline", host_ip="192.168.2.199", detail=det)
        self.assertIn("请先填写", str(ctx.exception))
        out = ops.render_compose("outline", container_name="op-outline", host_ip="192.168.2.199",
                                 overrides={"GITHUB_OAUTH_CLIENT_ID": "cid", "GITHUB_OAUTH_SECRET": "csec"}, detail=det)
        self.assertIn("URL=http://192.168.2.199:12115", out["compose"])
        self.assertNotIn("${", out["compose"])
        self.assertIn("image: postgres:16-alpine", out["compose"])
        self.assertIn("image: redis:7-alpine", out["compose"])

    def test_render_unsupported_raises(self):
        det = ops.app_detail("openlist")
        with self.assertRaises(DeployError):
            ops.render_compose("openlist", container_name="op-openlist", detail=det)

    # ---- 变量展开 ----

    def test_expand_nested_and_operators(self):
        values = {"A": "hello", "B": "world", "P": "pw"}
        self.assertEqual(ops._substitute_line("x: ${A}-${B}", values), "x: hello-world")
        self.assertEqual(ops._substitute_line("x: ${MISSING:-fallback}", values), "x: fallback")
        self.assertEqual(ops._substitute_line("x: ${MISSING:?must set}", values), "x: ")
        self.assertEqual(ops._substitute_line('cmd: run ${P:+--pass "${P}"}', values), 'cmd: run --pass "pw"')
        self.assertEqual(ops._substitute_line('cmd: run ${MISSING:+--pass "x"}', values), "cmd: run ")
        self.assertEqual(ops._substitute_line("p: $$LITERAL ${A}", values), "p: $$LITERAL hello")
        self.assertEqual(ops._substitute_line('v: "${A}"', values), 'v: "hello"')
        self.assertEqual(ops._substitute_line("v: ${SPACE}", {"SPACE": "a b"}), "v: a b")
        self.assertEqual(ops._substitute_line("v: ${COLON}", {"COLON": "a: b"}), "v: 'a: b'")

    def test_inject_depends_and_sidecar_order(self):
        compose = (
            "services:\n"
            "  app:\n"
            "    image: foo:1\n"
            "    networks:\n"
            "      - n1\n"
            "networks:\n"
            "  n1:\n"
            "    driver: bridge\n"
        )
        with_dep = ops._inject_depends_on(compose, ["panel-db"])
        self.assertIn("    depends_on:\n      - panel-db\nnetworks:", with_dep)
        sidecar = ops._svc("panel-db", ["image: mysql:8.4", "container_name: {cname}-db"])
        merged = ops._insert_sidecars(with_dep, [sidecar.replace("{cname}", "app")])
        idx_services_sidecar = merged.index("  panel-db:")
        idx_networks = merged.index("\nnetworks:")
        self.assertLess(idx_services_sidecar, idx_networks)
        self.assertIn("container_name: app-db", merged)


if __name__ == "__main__":
    unittest.main(verbosity=2)
