# -*- coding: utf-8 -*-
"""扫描磁盘、生成改名计划、执行磁盘改名、落回滚会话。"""
import json
import os
import time

import core
import db as dbmod


def scan(roots: list[str], sub: str, db_index: dict, apply_lrc: bool,
         exts: set | None = None) -> dict:
    """扫描 roots 下 sub 子目录，生成预览计划。

    roots 为绝对路径列表；exts 限定扩展名集合，None 时用默认音频+歌词。
    返回 {entries: [...], stats: {...}}
    """
    if exts is None:
        exts = core.SUPPORTED_EXT
    entries = []
    stats = {"total": 0, "to_rename": 0, "skipped": 0, "no_db": 0, "lrc": 0}

    for root in roots:
        base = os.path.join(root, sub) if sub else root
        if not os.path.isdir(base):
            continue

        for dirpath, dirnames, filenames in os.walk(base):
            rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
            if rel_dir == ".":
                rel_dir = ""
            siblings = [f for f in filenames if os.path.splitext(f)[1].lower() in exts]
            dir_name = os.path.basename(dirpath)

            # 目录内现有文件集合，用于重名解析
            existing = set(siblings)

            # 待改名对象排除歌词（lrc 仅作跟随处理）
            target_exts = exts - core.LYRIC_EXT
            audio_files = [f for f in filenames if os.path.splitext(f)[1].lower() in target_exts]
            for old_name in sorted(audio_files):
                stats["total"] += 1
                new_name, reason = core.classify(old_name, dir_name, siblings)
                rel_old = f"{rel_dir}/{old_name}" if rel_dir else old_name
                row = db_index.get(rel_old)

                entry = {
                    "root": root,
                    "rel_old": rel_old,
                    "old_name": old_name,
                    "new_name": None,
                    "rel_new": None,
                    "reason": reason,
                    "status": "skip",
                    "db_row": None,
                    "old_title": None,
                    "new_title": None,
                    "lrc_old": None,
                    "lrc_new": None,
                }
                if row:
                    entry["db_row"] = row
                    entry["old_title"] = row["song_title"]
                else:
                    stats["no_db"] += 1

                if new_name is None:
                    entry["reason"] = reason
                    entries.append(entry)
                    stats["skipped"] += 1
                    continue

                # 同名 lrc 跟随
                stem_old = os.path.splitext(old_name)[0]
                stem_new = os.path.splitext(new_name)[0]
                lrc_old = None
                if apply_lrc:
                    lrc_candidate = stem_old + ".lrc"
                    if lrc_candidate in siblings:
                        lrc_old = lrc_candidate
                        entry["lrc_old"] = f"{rel_dir}/{lrc_candidate}" if rel_dir else lrc_candidate
                        stats["lrc"] += 1

                # 重名解析（含本批已占用名）
                final_name = core.resolve_collision(new_name, existing)
                existing.add(final_name)
                rel_new = f"{rel_dir}/{final_name}" if rel_dir else final_name

                # title 同步：旧 title 与旧 stem 一致（来自文件名）则跟随更新
                new_title = None
                if row:
                    old_stem = os.path.splitext(old_name)[0]
                    if row["song_title"] and row["song_title"].strip() == old_stem.strip():
                        new_title = stem_new

                entry.update({
                    "new_name": final_name,
                    "rel_new": rel_new,
                    "status": "ready",
                    "new_title": new_title,
                })
                if lrc_old:
                    entry["lrc_new"] = f"{rel_dir}/{os.path.splitext(final_name)[0]}.lrc" if rel_dir \
                        else os.path.splitext(final_name)[0] + ".lrc"
                entries.append(entry)
                stats["to_rename"] += 1

    return {"entries": entries, "stats": stats}


def execute_plan(entries: list[dict], session_dir: str) -> dict:
    """执行磁盘改名（仅 status=ready 且无 DB 冲突预判）。返回磁盘操作统计。"""
    os.makedirs(session_dir, exist_ok=True)
    disk = {"renamed": 0, "lrc": 0, "errors": []}
    executed = []

    for item in entries:
        if item["status"] != "ready":
            continue
        root = item["root"]
        old_path = os.path.join(root, item["rel_old"])
        new_path = os.path.join(root, item["rel_new"])
        try:
            os.rename(old_path, new_path)
            disk["renamed"] += 1
            if item["lrc_old"]:
                lrc_old_path = os.path.join(root, item["lrc_old"])
                lrc_new_path = os.path.join(root, item["lrc_new"])
                if os.path.exists(lrc_old_path):
                    os.rename(lrc_old_path, lrc_new_path)
                    disk["lrc"] += 1
            executed.append(item)
        except OSError as e:
            disk["errors"].append({"rel_old": item["rel_old"], "error": str(e)})

    session = {
        "created_on": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "rename",
        "roots": sorted({i["root"] for i in executed}),
        "root": ",".join(sorted({i["root"] for i in executed})),
        "plan": executed,
    }
    with open(os.path.join(session_dir, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(session, f, ensure_ascii=False, indent=1)
    return disk, session


def rollback_disk(roots: list[str], session: dict) -> dict:
    """按会话 plan 还原磁盘文件名；roots 为兼容旧会话的兜底根列表。"""
    fallback = roots[0] if roots else ""
    stats = {"restored": 0, "errors": []}
    for item in reversed(session["plan"]):
        root = item.get("root") or fallback
        try:
            new_path = os.path.join(root, item["rel_new"])
            old_path = os.path.join(root, item["rel_old"])
            if os.path.exists(new_path):
                os.rename(new_path, old_path)
            if item.get("lrc_new"):
                lrc_new = os.path.join(root, item["lrc_new"])
                lrc_old = os.path.join(root, item["lrc_old"])
                if os.path.exists(lrc_new):
                    os.rename(lrc_new, lrc_old)
            stats["restored"] += 1
        except OSError as e:
            stats["errors"].append({"rel_new": item["rel_new"], "error": str(e)})
    return stats
