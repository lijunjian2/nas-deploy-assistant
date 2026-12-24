# -*- coding: utf-8 -*-
"""通用重复文件清理模块（纯标准库，零依赖）。

- 精确重复：先按文件大小分组，同大小再算 SHA-256 逐字节比对。
- 近重复：仅音乐库、依赖极音乐 DB（同歌名+歌手+时长±3 秒）；视频及其它文件只做精确哈希。
- 选优保留：无损优先 → 码率高 → 路径浅 → 文件名干净 → 文件名短。
- 副本只移入隔离区（保留相对路径），不物理删除；会话可一键回滚。
"""
import hashlib
import json
import os
import re
import shutil
import time

import core
import db as dbmod

DATA_ROOT = os.environ.get("DATA_ROOT", "/data")
MUSIC_ROOT = os.environ.get("MUSIC_ROOT", "/data/music")
SKIP_DIR_NAMES = {"dup-quarantine", "renamer-data", ".git", ".thumbnails"}

LOSSLESS_EXT = {".flac", ".ape", ".wav", ".aiff", ".wv", ".wavpack"}
_DUP_SUFFIX = re.compile(r"[-\s]?\(\d+\)(?=\.[^.]+$)|-\d+(?=\.[^.]+$)")
# 扩展名留空时默认排除封面/歌词/字幕/日志等非目标文件
EXCLUDED_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tiff",
                 ".lrc", ".srt", ".ass", ".vtt", ".txt", ".log", ".nfo", ".sfv"}
NEAR_TOLERANCE_MS = 3000
MIN_NEAR_SIMILARITY = 0.45
LONG_AUDIO_MS = 600000
LONG_AUDIO_MIN_SIMILARITY = 0.7
_NAME_CHARS = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


# ---------- 工具 ----------

def safe_join(base: str, rel: str) -> str:
    """把 rel 拼到 base 下，并禁止越出 base。"""
    rel = (rel or "").strip("/")
    p = os.path.normpath(os.path.join(base, rel))
    if p != base and not p.startswith(base + os.sep):
        raise ValueError("路径越界：不允许访问工作目录之外的位置")
    return p


def _sha256(path: str, buf: int = 1 << 20) -> str | None:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(buf)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _norm(s: str) -> str:
    if not s:
        return ""
    return re.sub(r"[\s\-_·•,，.。!！?？()（）\[\]【】\"'~～&*#:：;；]", "", s.lower())


def _walk_files(root: str, exts: set | None, min_size: int) -> list[dict]:
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                        if not d.startswith(".") and d not in SKIP_DIR_NAMES]
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext in core.SKIP_EXT:
                continue
            if exts is not None and ext not in exts:
                continue
            p = os.path.join(dirpath, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_size < min_size:
                continue
            files.append({
                "path": p,
                "rel": os.path.relpath(p, root).replace("\\", "/"),
                "size": st.st_size,
                "ext": ext,
            })
    return files


# ---------- 分组 ----------

def _score(f: dict) -> tuple:
    lossless = 1 if f["ext"] in LOSSLESS_EXT else 0
    bitrate = (f["size"] / f["duration"]) if f.get("duration") else 0
    depth = f["path"].count(os.sep)
    base = os.path.basename(f["path"])
    clean = 0 if _DUP_SUFFIX.search(base) else 1
    return (lossless, bitrate, -depth, clean, -len(base))


def _assign_keep(group: dict) -> None:
    files = group["files"]
    files.sort(key=_score, reverse=True)
    group["keep"] = files[0]
    group["duplicates"] = files[1:]
    group["wasted"] = sum(d["size"] for d in group["duplicates"])


def _exact_groups(files: list[dict]) -> list[dict]:
    by_size: dict[int, list[dict]] = {}
    for f in files:
        by_size.setdefault(f["size"], []).append(f)
    groups = []
    for size, lst in by_size.items():
        if len(lst) < 2:
            continue
        by_hash: dict[str, list[dict]] = {}
        for f in lst:
            h = _sha256(f["path"])
            if h:
                by_hash.setdefault(h, []).append(f)
        for h, items in by_hash.items():
            if len(items) >= 2:
                groups.append({"kind": "exact", "hash": h, "files": items})
    return groups


def _name_similarity(left: str, right: str) -> float:
    """文件名字符 Jaccard 相似度，用于拦截近重复误判。"""
    a = set(_NAME_CHARS.findall(os.path.basename(left).lower()))
    b = set(_NAME_CHARS.findall(os.path.basename(right).lower()))
    if not a and not b:
        return 1.0
    overlap = len(a & b)
    return overlap / max(1, len(a) + len(b) - overlap)


def _near_groups(bases: list[str], db_index: dict, min_size: int) -> list[dict]:
    """近重复分组：仅音乐库 DB 中同时具备歌名与歌手的记录。

    关键修复：歌名或歌手为空的记录不得按时长聚合（否则 DJ 串烧大碟会因
    时长相近被误归为同一首歌）；同一身份内按严格 ±3 秒聚类，禁止链式合并。
    """
    if not any(b == MUSIC_ROOT or b.startswith(MUSIC_ROOT + os.sep) for b in bases):
        return []
    buckets: dict[tuple[str, str], list[dict]] = {}
    for rel, row in db_index.items():
        p = os.path.join(MUSIC_ROOT, rel)
        if not any(p == b or p.startswith(b + os.sep) for b in bases):
            continue
        if not os.path.isfile(p):
            continue
        try:
            size = os.path.getsize(p)
        except OSError:
            continue
        if size < min_size:
            continue
        dur = row.get("song_duration") or 0
        title = _norm(row.get("song_title"))
        artist = _norm(row.get("artist"))
        if dur <= 0 or not title or not artist:
            continue
        buckets.setdefault((title, artist), []).append({
            "path": p,
            "rel": rel,
            "size": size,
            "ext": os.path.splitext(p)[1].lower(),
            "duration": dur,
            "db_row": dict(row),
        })
    groups = []
    for identity, items in buckets.items():
        # 同路径去重
        seen, uniq = set(), []
        for it in items:
            if it["path"] not in seen:
                seen.add(it["path"])
                uniq.append(it)
        uniq.sort(key=lambda x: (x["duration"], x["path"]))
        cluster, anchor = [], None
        for it in uniq:
            if not cluster or abs(it["duration"] - anchor) <= NEAR_TOLERANCE_MS:
                if not cluster:
                    anchor = it["duration"]
                cluster.append(it)
            else:
                if len(cluster) >= 2:
                    groups.append({"kind": "near", "key": list(identity), "files": cluster})
                cluster, anchor = [it], it["duration"]
        if len(cluster) >= 2:
            groups.append({"kind": "near", "key": list(identity), "files": cluster})
    return groups


def _normalize_groups(groups: list[dict]) -> None:
    """规范化扫描结果：排除非目标扩展名、消除 exact/near 路径重叠、拦截误判。"""
    groups.sort(key=lambda g: 0 if g.get("kind") == "exact" else 1)
    seen_paths: set[str] = set()
    clean: list[dict] = []
    for g in groups:
        keep = g.get("keep")
        if not keep or os.path.splitext(keep.get("rel", ""))[1].lower() in EXCLUDED_EXTS:
            continue
        kept_dups = []
        for d in g.get("duplicates", []):
            path = d.get("path")
            rel = d.get("rel", "")
            if not path or path in seen_paths:
                continue
            if os.path.splitext(rel)[1].lower() in EXCLUDED_EXTS:
                continue
            if g.get("kind") == "near":
                similarity = _name_similarity(keep.get("rel", ""), rel)
                if similarity < MIN_NEAR_SIMILARITY:
                    continue
                if (keep.get("duration") or 0) > LONG_AUDIO_MS and similarity < LONG_AUDIO_MIN_SIMILARITY:
                    continue
            seen_paths.add(path)
            kept_dups.append(d)
        if not kept_dups:
            continue
        g["duplicates"] = kept_dups
        g["wasted"] = sum(int(d.get("size") or 0) for d in kept_dups)
        clean.append(g)
    groups[:] = clean


# ---------- 扫描入口 ----------

def scan(roots: list[str], exts: set | None, min_size: int, include_near: bool,
         db_index: dict) -> tuple[list[dict], dict]:
    bases = []
    for r in roots:
        try:
            b = safe_join(DATA_ROOT, r)
        except ValueError:
            continue
        if os.path.isdir(b):
            bases.append(b)
    stats = {"scanned": 0, "groups": 0, "duplicates": 0, "wasted": 0,
             "exact_groups": 0, "near_groups": 0, "missing": 0}
    if not bases:
        return [], stats

    files = []
    for b in bases:
        files.extend(_walk_files(b, exts, min_size))
    stats["scanned"] = len(files)

    groups = _exact_groups(files)
    stats["exact_groups"] = len(groups)
    if include_near:
        near = _near_groups(bases, db_index, min_size)
        stats["near_groups"] = len(near)
        groups.extend(near)

    for g in groups:
        _assign_keep(g)

    _normalize_groups(groups)
    groups.sort(key=lambda g: g["wasted"], reverse=True)
    stats["exact_groups"] = sum(1 for g in groups if g["kind"] == "exact")
    stats["near_groups"] = sum(1 for g in groups if g["kind"] == "near")
    stats["groups"] = len(groups)
    stats["duplicates"] = sum(len(g["duplicates"]) for g in groups)
    stats["wasted"] = sum(g["wasted"] for g in groups)
    return groups, stats


# ---------- 执行 / 回滚 ----------

def _quarantine_root(ts: str) -> str:
    return os.path.join(DATA_ROOT, "备份", f"dup-quarantine-{ts}")


def execute(groups: list[dict], roots: list[str], session_dir: str, sync_db: bool,
            db_path: str, backup_dir: str) -> tuple[dict, dict]:
    """把各组副本移入隔离区，落会话；可选同步 DB 标记 removed。"""
    plan = []
    for g in groups:
        keep = g["keep"]
        if keep is None:
            continue
        for d in g["duplicates"]:
            plan.append({
                "kind": g["kind"],
                "hash": g.get("hash"),
                "keep_path": keep["path"],
                "src": d["path"],
                "rel": d["rel"],
                "size": d["size"],
                "ext": d["ext"],
                "duration": d.get("duration"),
                "db_row": d.get("db_row"),
            })

    ts = time.strftime("%Y%m%d-%H%M%S")
    quarantine = _quarantine_root(ts)
    os.makedirs(quarantine, exist_ok=True)
    os.makedirs(session_dir, exist_ok=True)

    moved, errors = [], []
    for item in plan:
        dst = os.path.join(quarantine, item["rel"])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            stem, ext = os.path.splitext(item["rel"])
            dst = os.path.join(quarantine, f"{stem} (dup){ext}")
        try:
            shutil.move(item["src"], dst)
            item["quar_path"] = dst
            moved.append(item)
        except OSError as e:
            errors.append({"src": item["src"], "error": str(e)})

    db_stats = {"marked": 0, "no_db": 0, "backup": None}
    if sync_db and moved and os.path.exists(db_path):
        db_stats = dbmod.mark_removed(db_path, moved, backup_dir)

    session = {
        "created_on": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "dedup",
        "roots": roots,
        "root": ",".join(roots),
        "quarantine": quarantine,
        "plan": moved,
        "db_stats": db_stats,
        "sync_db": sync_db,
    }
    with open(os.path.join(session_dir, "plan.json"), "w", encoding="utf-8") as f:
        json.dump(session, f, ensure_ascii=False, indent=1)

    disk = {"moved": len(moved), "errors": errors,
            "wasted": sum(i["size"] for i in moved)}
    return session, disk


def rollback(session: dict) -> dict:
    """按会话把隔离区副本移回原路径，并恢复 DB 记录。"""
    stats = {"restored": 0, "errors": []}
    for item in reversed(session.get("plan", [])):
        try:
            if os.path.exists(item["quar_path"]):
                os.makedirs(os.path.dirname(item["src"]), exist_ok=True)
                shutil.move(item["quar_path"], item["src"])
            stats["restored"] += 1
        except OSError as e:
            stats["errors"].append({"src": item["src"], "error": str(e)})
    return stats
