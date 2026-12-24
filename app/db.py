# -*- coding: utf-8 -*-
"""极音乐 DB（sqlite3）读写封装：索引、备份、改名同步、回滚。"""
import hashlib
import os
import shutil
import sqlite3
import time

DB_PREFIX = "/tmp/zfsv3/nvme11/18688850462/data/music"
NAME_LIMIT = 48
TITLE_LIMIT = 48


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=120)
    conn.execute("pragma busy_timeout=120000")
    conn.row_factory = sqlite3.Row
    return conn


def load_index(db_path: str) -> dict:
    """返回 {rel_path: row_dict}，rel_path 相对 music 根。"""
    if not os.path.exists(db_path):
        return {}
    conn = connect(db_path)
    rows = conn.execute(
        "SELECT id, user_name, song_name, song_title, artist, song_path, "
        "song_path_hash, song_size, song_duration "
        "FROM song WHERE removed=0"
    ).fetchall()
    conn.close()
    idx = {}
    prefix = DB_PREFIX + "/"
    for r in rows:
        p = r["song_path"]
        if p.startswith(prefix):
            idx[p[len(prefix):]] = dict(r)
    return idx


def backup_db(db_path: str, backup_dir: str) -> str:
    os.makedirs(backup_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    dst = os.path.join(backup_dir, f"zmusic-{ts}.sqlite3")
    shutil.copy2(db_path, dst)
    return dst


def _truncate(v: str, limit: int) -> str:
    if v is None:
        return v
    return v if len(v) <= limit else v[:limit]


def apply_plan(db_path: str, plan: list[dict], backup_dir: str) -> dict:
    """按 plan 同步 DB。plan 条目字段：
    rel_old, rel_new, old_name, new_name, old_title, new_title,
    db_row (索引行 dict 或 None), lrc_rel_old, lrc_rel_new
    返回统计 {updated, skipped, no_db, conflicts}。
    """
    backup = backup_db(db_path, backup_dir)
    stats = {"updated": 0, "skipped": 0, "no_db": 0, "conflicts": [], "backup": backup}
    conn = connect(db_path)
    try:
        for item in plan:
            row = item["db_row"]
            if row is None:
                stats["no_db"] += 1
                continue
            new_path = DB_PREFIX + "/" + item["rel_new"]
            new_hash = md5(new_path)
            # 冲突：新 hash 被其他记录占用
            clash = conn.execute(
                "SELECT id FROM song WHERE user_name=? AND song_path_hash=? AND id<>?",
                (row["user_name"], new_hash, row["id"]),
            ).fetchone()
            if clash:
                stats["conflicts"].append(item["rel_old"])
                stats["skipped"] += 1
                continue

            new_title = item["new_title"] if item["new_title"] else row["song_title"]
            conn.execute(
                "UPDATE song SET song_path=?, song_path_hash=?, song_name=?, song_title=?, "
                "updated_on=? WHERE id=?",
                (
                    new_path,
                    new_hash,
                    _truncate(item["new_name"], NAME_LIMIT),
                    _truncate(new_title, TITLE_LIMIT),
                    int(time.time()),
                    row["id"],
                ),
            )
            stats["updated"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats


def mark_removed(db_path: str, plan: list[dict], backup_dir: str) -> dict:
    """去重副本隔离后，把对应 DB 记录标记为 removed=1（执行前自动备份）。

    plan 条目字段：db_row（索引行 dict 或 None）。
    """
    backup = backup_db(db_path, backup_dir)
    stats = {"marked": 0, "no_db": 0, "errors": [], "backup": backup}
    conn = connect(db_path)
    try:
        for item in plan:
            row = item.get("db_row")
            if row is None:
                stats["no_db"] += 1
                continue
            conn.execute(
                "UPDATE song SET removed=1, updated_on=? WHERE id=?",
                (int(time.time()), row["id"]),
            )
            stats["marked"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats


def restore_removed(db_path: str, session: dict) -> dict:
    """去重回滚：把会话中被标记 removed 的记录恢复为 removed=0。"""
    stats = {"restored": 0, "no_db": 0}
    conn = connect(db_path)
    try:
        for item in session.get("plan", []):
            row = item.get("db_row")
            if row is None:
                stats["no_db"] += 1
                continue
            conn.execute(
                "UPDATE song SET removed=0, updated_on=? WHERE id=?",
                (int(time.time()), row["id"]),
            )
            stats["restored"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats


def rollback(db_path: str, session: dict) -> dict:
    """按会话 plan 还原 DB 记录。"""
    stats = {"restored": 0, "skipped": 0}
    conn = connect(db_path)
    try:
        for item in session["plan"]:
            row = item["db_row"]
            if row is None:
                continue
            conn.execute(
                "UPDATE song SET song_path=?, song_path_hash=?, song_name=?, song_title=?, "
                "updated_on=? WHERE id=?",
                (
                    row["song_path"],
                    row["song_path_hash"],
                    row["song_name"],
                    row["song_title"],
                    int(time.time()),
                    row["id"],
                ),
            )
            stats["restored"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats
