"""backend_fixes.py 单元测试（仅使用标准库）。"""

from __future__ import annotations

import json
import unittest

from backend_fixes import (
    MediaFile,
    SafeJsonHandler,
    error_payload,
    group_near_duplicates,
    name_similarity,
    normalize_dedup_groups,
    parse_min_size_mb,
    parse_title_artist,
    session_record,
)


def media(path: str, size: int = 1000, duration: int | None = None,
          title: str | None = None, has_db: bool = False) -> MediaFile:
    return MediaFile(path="/data/" + path, rel=path, size=size,
                     duration=duration, title=title, has_db=has_db)


class NearDuplicateTests(unittest.TestCase):
    def test_dj_mixups_with_same_duration_are_not_grouped(self) -> None:
        """不同内容的 DJ 串烧大碟仅因时长接近，不得被判为重复。"""
        files = [
            media("车载/全景8D伤感女声翻唱精选集.mp3", 150847646, 3769000),
            media("车载/藤县Dj小甘全中文粤语Club串烧.mp3", 150759962, 3767000),
            media("车载/火爆全网抖音热舞车载电音嗨曲.mp3", 150792058, 3768000),
        ]
        self.assertEqual(group_near_duplicates(files), [])

    def test_real_near_duplicates_are_grouped(self) -> None:
        """同歌名 + 同歌手 + 时长 ±3 秒，应正确成组。"""
        files = [
            media("A/偏爱 - 张芸京.mp3", 5000, 212000),
            media("B/偏爱 - 张芸京.mp3", 5100, 212000),
            media("C/偏爱 - 张芸京.mp3", 4900, 214000),
        ]
        groups = group_near_duplicates(files)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["kind"], "near")
        self.assertEqual(len(groups[0]["duplicates"]), 2)
        self.assertEqual(groups[0]["wasted"],
                         sum(d["size"] for d in groups[0]["duplicates"]))

    def test_chain_merge_is_prevented(self) -> None:
        """相邻差 <=3 秒但首尾差 >3 秒的文件不得链式合并为一组。"""
        files = [
            media("A/偏爱 - 张芸京.mp3", 1000, 212000),
            media("B/偏爱 - 张芸京.mp3", 1000, 214900),
            media("C/偏爱 - 张芸京.mp3", 1000, 217800),
        ]
        groups = group_near_duplicates(files)
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["duplicates"]), 1)

    def test_parse_title_artist_conservative(self) -> None:
        self.assertEqual(parse_title_artist("歌曲/偏爱 - 张芸京.mp3"), ("偏爱", "张芸京"))
        self.assertIsNone(parse_title_artist("歌曲/全景8D真丽音《伤感女声》极品车载连版大碟.mp3"))
        self.assertEqual(parse_title_artist("歌曲/2535 偏爱 - 张芸京.mp3", db_title="偏爱"),
                         ("偏爱", "张芸京"))

    def test_similarity(self) -> None:
        self.assertGreaterEqual(
            name_similarity("偏爱 - 张芸京.mp3", "偏爱 - 张芸京-1.mp3"), 0.85
        )
        self.assertLess(
            name_similarity("全景8D伤感女声翻唱精选集.mp3", "藤县Dj小甘全中文粤语Club串烧.mp3"),
            0.25,
        )


class NormalizationTests(unittest.TestCase):
    def test_path_dedup_image_exclusion_and_wasted(self) -> None:
        shared = {"path": "/data/music/a.mp3", "rel": "music/a.mp3", "size": 100}
        groups = [
            {"kind": "exact", "keep": {"path": "/data/music/k.mp3", "rel": "music/k.mp3", "size": 100},
             "duplicates": [shared, {"path": "/data/music/cover.jpg", "rel": "music/cover.jpg", "size": 50}]},
            {"kind": "near", "keep": {"path": "/data/music/k2.mp3", "rel": "music/k2.mp3", "size": 100},
             "duplicates": [shared, {"path": "/data/music/藤县Dj小甘全中文粤语串烧.mp3",
                                     "rel": "music/藤县Dj小甘全中文粤语串烧.mp3", "size": 200}]},
        ]
        out = normalize_dedup_groups(groups)
        self.assertEqual(len(out), 2)
        self.assertEqual(len(out[0]["duplicates"]), 1)
        self.assertEqual(len(out[1]["duplicates"]), 1)
        self.assertEqual(out[0]["wasted"], 100)
        self.assertEqual(out[1]["wasted"], 200)
        self.assertTrue(out[1]["duplicates"][0]["suspect"])
        self.assertEqual(sum(len(g["duplicates"]) for g in out), 2)

    def test_include_images_option(self) -> None:
        groups = [{"kind": "exact",
                   "keep": {"path": "/data/k.jpg", "rel": "k.jpg", "size": 10},
                   "duplicates": [{"path": "/data/d.jpg", "rel": "d.jpg", "size": 10}]}]
        self.assertEqual(normalize_dedup_groups(groups), [])
        self.assertEqual(len(normalize_dedup_groups(groups, include_images=True)), 1)


class ValidationAndErrorTests(unittest.TestCase):
    def test_parse_min_size_mb(self) -> None:
        self.assertEqual(parse_min_size_mb("0.5"), 0.5)
        self.assertEqual(parse_min_size_mb(None), 0.0)
        for bad in ["abc", "-1", "nan", "inf"]:
            with self.assertRaises(ValueError):
                parse_min_size_mb(bad)

    def test_session_record_has_root(self) -> None:
        record = session_record("20261224-123456", "rename", None, 10)
        self.assertEqual(record["root"], "未知目录")
        self.assertEqual(record["count"], 10)

    def test_error_payload(self) -> None:
        self.assertEqual(error_payload("路径越界", 400), {"error": "路径越界", "code": 400})

    def test_safe_handler_never_drops_connection(self) -> None:
        captured: list[tuple[dict, int]] = []

        class FakeHandler(SafeJsonHandler):
            def send_json(self, payload, status=200):
                captured.append((payload, status))

        handler = FakeHandler.__new__(FakeHandler)
        handler.handle_safely(lambda: (_ for _ in ()).throw(ValueError("最小文件大小必须是数字")))
        self.assertEqual(captured[-1][1], 400)
        self.assertEqual(json.loads(json.dumps(captured[-1][0]))["error"], "最小文件大小必须是数字")

        handler.handle_safely(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(captured[-1][1], 500)
        self.assertIn("服务内部错误", captured[-1][0]["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
