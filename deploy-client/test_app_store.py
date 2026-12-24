"""GitHub Docker 镜像商店单元测试。"""

from __future__ import annotations

import unittest

from app_store import (
    CATEGORIES,
    STORE_APPS,
    catalog,
    github_repo_info,
    parse_host_ports,
    render_compose,
)
from deploy_engine import DeployError


class AppStoreTests(unittest.TestCase):
    def test_catalog_complete(self):
        items = catalog()
        self.assertGreaterEqual(len(items), 18)
        ids = [x["id"] for x in items]
        self.assertEqual(len(ids), len(set(ids)), "项目 id 不能重复")
        for item in items:
            self.assertIn(item["category"], CATEGORIES)
            self.assertTrue(item["intro"] and len(item["intro"]) > 30, f"{item['id']} 缺少项目介绍")
            self.assertTrue(item["tagline"])
            self.assertTrue(item["highlights"])
            self.assertTrue(item["image"] and ":" in item["image"])
            self.assertTrue(item["docs"].startswith("https://"))
            self.assertTrue(1 <= item["port"] <= 65535)
            self.assertEqual(len(item["volumes"]), len(set(item["volumes"])), f"{item['id']} 卷重复")

    def test_render_compose_for_all_apps(self):
        for app in STORE_APPS:
            text = render_compose(app)
            self.assertIn("services:", text)
            self.assertIn(f"image: {app.image}", text)
            self.assertIn(f"container_name: {app.id}", text)
            self.assertIn("restart: unless-stopped", text)
            ports = parse_host_ports(text)
            self.assertEqual(set(ports), set(app.ports), f"{app.id} 端口解析不一致")
            self.assertEqual(len(ports), len(app.ports), f"{app.id} 主机端口有重复")

    def test_custom_port_offset(self):
        app = next(a for a in STORE_APPS if a.id == "nginx-proxy-manager")
        text = render_compose(app, port_offset=1000)
        self.assertEqual(set(parse_host_ports(text)), {1080, 1081, 1443})

    def test_multi_container_dependencies(self):
        for aid in ("immich", "paperless"):
            app = next(a for a in STORE_APPS if a.id == aid)
            text = render_compose(app)
            self.assertIn("depends_on:", text)
            self.assertGreaterEqual(text.count("image: "), 3)

    def test_parse_host_ports_ignores_container_only(self):
        text = "services:\n  a:\n    ports:\n      - \"8080:80\"\n      - \"127.0.0.1:8081:81\"\n"
        ports = parse_host_ports(text)
        self.assertIn(8080, ports)

    def test_parse_host_ports_keeps_template_order(self):
        # 1Panel 模板把主访问端口写在第一条映射（即使数值比附带端口大），健康探测必须按此顺序取主端口
        text = "services:\n  app:\n    ports:\n      - \"18524:5244\"\n      - \"5246:5246\"\n"
        self.assertEqual(parse_host_ports(text), [18524, 5246])

    def test_invalid_container_name(self):
        app = STORE_APPS[0]
        with self.assertRaises(DeployError):
            render_compose(app, container_name="Bad Name; rm -rf /")

    def test_github_repo_validation(self):
        with self.assertRaises(DeployError):
            github_repo_info("../../../etc/passwd")
        with self.assertRaises(DeployError):
            github_repo_info("not-a-repo")

    def test_github_live_sync(self):
        """真实调用 GitHub API 校验目录数据（网络不可用时跳过）。"""
        import os
        if os.environ.get("SKIP_GITHUB_LIVE") == "1":
            self.skipTest("已跳过在线校验")
        from app_store import sync_github_info
        sample = [x for x in catalog() if x["id"] in ("jellyfin", "navidrome")]
        res = sync_github_info(sample, timeout=8)
        self.assertEqual(res["updated"], 2, f"同步失败：{res['failed']}")
        self.assertGreater(res["items"][0]["stars"], 10000)

    def test_github_search_maps_items_and_builds_query(self):
        import app_store as store

        captured = {}

        def fake_get(path, timeout=8.0, force=False):
            captured.update(path=path, timeout=timeout, force=force)
            return {
                "total_count": 321,
                "incomplete_results": False,
                "items": [
                    {"full_name": "louislam/dockge", "name": "dockge", "owner": {"login": "louislam"},
                     "description": "A fancy self-hosted docker compose manager",
                     "stargazers_count": 25043, "language": "TypeScript",
                     "license": {"spdx_id": "MIT"}, "pushed_at": "2026-12-01T00:00:00Z",
                     "topics": ["docker", "compose"], "archived": False,
                     "html_url": "https://github.com/louislam/dockge"},
                    {"full_name": "bad repo name", "stargazers_count": 1},
                ],
            }

        original = store._github_get
        store._github_get = fake_get
        try:
            res = store.search_github_repos("docker compose")
            self.assertIn("q=docker%20compose%20in%3Aname%2Cdescription%2Creadme", captured["path"])
            self.assertIn("sort=stars", captured["path"])
            self.assertIn("per_page=12", captured["path"])
            self.assertEqual(res["total"], 321)
            self.assertEqual(len(res["items"]), 1)
            it = res["items"][0]
            self.assertEqual(it["repo"], "louislam/dockge")
            self.assertEqual(it["stars"], 25043)
            self.assertEqual(it["license"], "MIT")
            self.assertEqual(it["pushed_at"], "2026-12-01")
            self.assertEqual(it["topics"], ["docker", "compose"])
            # 带 GitHub 限定符时原样保留，不追加 in:name,description,readme
            captured.clear()
            store.search_github_repos("topic:docker-compose stars:>500", force=True)
            self.assertIn("q=topic%3Adocker-compose%20stars%3A%3E500", captured["path"])
            self.assertTrue(captured["force"])
        finally:
            store._github_get = original
        with self.assertRaises(DeployError):
            store.search_github_repos("   ")

    def test_github_repo_info_live(self):
        import os
        if os.environ.get("SKIP_GITHUB_LIVE") == "1":
            self.skipTest("已跳过在线校验")
        info = github_repo_info("https://github.com/jellyfin/jellyfin", timeout=10)
        self.assertEqual(info["repo"], "jellyfin/jellyfin")
        self.assertGreater(info["stars"], 10000)
        self.assertTrue(info["description"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
