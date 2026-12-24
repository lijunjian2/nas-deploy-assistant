"""NAS 文件整理工具后端关键修复模块（标准化实现）。

当前线上后端源码位于容器内，未挂载到可写目录；本模块提供与现网 API 契约
（/api/dedup/scan、/api/scan、/api/sessions 等）对齐的纯函数与处理器混入类，
可直接移植进原后端，或作为重建后端时的核心实现。

修复范围：
1. 音乐近重复分组：必须同时匹配歌名与歌手，禁止仅按时长分组；解析不出
   歌名/歌手的文件不参与近重复分组，从根本上消除 DJ 串烧大碟误判。
2. 去重结果规范化：按路径去重（消除 exact/near 交叉重复）、默认排除
   图片/歌词/字幕/日志、重算可释放体积、标记疑似误判。
3. 输入校验与统一错误响应：非法参数与内部异常一律返回 JSON 错误，
   不再直接断开连接或把错误 JSON 当成成功数据。
4. 会话记录：强制写入 root 字段，修复历史会话「目录」列为空。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable, Iterable, Sequence

# ── 常量 ────────────────────────────────────────────────────────────────────
DEFAULT_DURATION_TOLERANCE_MS = 3000
DEFAULT_SIMILARITY_THRESHOLD = 0.45
IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tiff"})
SKIP_EXTS = frozenset({".lrc", ".srt", ".ass", ".vtt", ".txt", ".log", ".nfo", ".sfv", ".broken"})
AUDIO_EXTS = frozenset({".mp3", ".flac", ".wav", ".m4a", ".aac", ".ape", ".wma", ".ogg", ".opus", ".wv"})

# 明确的「歌名 - 歌手」分隔符：要求两侧均非空，避免把描述性长文件名拆错
TITLE_SEPARATOR = re.compile(r"^\s*(?P<title>.{1,80}?)\s+[-–—]\s+(?P<artist>.{1,80}?)\s*$")
LEADING_INDEX = re.compile(r"^\s*\d{1,4}\s*[.\-_、]?\s*")
TAG_NOISE = re.compile(r"[_【】\[\]《》<>（）()]+")
NAME_CHARS = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")


@dataclass(frozen=True)
class MediaFile:
    """参与去重扫描的最小文件描述。"""

    path: str
    rel: str
    size: int
    duration: int | None = None
    title: str | None = None
    artist: str | None = None
    has_db: bool = False
    ext: str = ""

    def __post_init__(self) -> None:
        if not self.ext:
            dot = self.rel.rfind(".")
            object.__setattr__(self, "ext", self.rel[dot:].lower() if dot > 0 else "")


# ── 名称解析与相似度 ────────────────────────────────────────────────────────
def name_tokens(rel: str) -> set[str]:
    """提取文件名中的中英文与数字字符集合，用于标题相似度计算。"""
    leaf = rel.rsplit("/", 1)[-1].lower()
    return set(NAME_CHARS.findall(leaf))


def name_similarity(left: str, right: str) -> float:
    """计算两个文件名的字符 Jaccard 相似度（0~1）。"""
    a, b = name_tokens(left), name_tokens(right)
    if not a and not b:
        return 1.0
    overlap = len(a & b)
    return overlap / max(1, len(a) + len(b) - overlap)


def parse_title_artist(rel: str, db_title: str | None = None) -> tuple[str, str] | None:
    """解析歌名与歌手。

    优先使用数据库中的歌名（若可用）；否则仅在文件名符合明确
    「歌名 - 歌手」格式时解析。返回 None 表示无法可靠解析，
    该文件不得参与近重复分组。
    """
    stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    stem = LEADING_INDEX.sub("", stem)
    if db_title and db_title.strip():
        title = TAG_NOISE.sub("", db_title).strip()
        artist = ""
        match = TITLE_SEPARATOR.match(stem)
        if match and name_similarity(title, match.group("title")) > 0.3:
            artist = match.group("artist").strip()
        return (title.lower(), artist.lower()) if title else None
    match = TITLE_SEPARATOR.match(stem)
    if not match:
        return None
    title = TAG_NOISE.sub("", match.group("title")).strip()
    artist = TAG_NOISE.sub("", match.group("artist")).strip()
    if not title or not artist:
        return None
    return title.lower(), artist.lower()


# ── 近重复分组 ──────────────────────────────────────────────────────────────
def group_near_duplicates(
    files: Iterable[MediaFile],
    tolerance_ms: int = DEFAULT_DURATION_TOLERANCE_MS,
) -> list[dict[str, Any]]:
    """按「同歌名 + 同歌手 + 时长 ±3 秒」分组。

    关键修复：无法解析出歌名与歌手的文件直接跳过，绝不以空标题聚合成组。
    分组内以稳定规则选保留项：优先有数据库记录，其次路径较短、体积较大。
    """
    by_identity: dict[tuple[str, str], list[MediaFile]] = {}
    for item in files:
        if item.ext not in AUDIO_EXTS or item.duration is None:
            continue
        parsed = parse_title_artist(item.rel, item.title)
        if parsed is None:
            continue
        title, artist = parsed
        if not artist:
            # 只有歌名没有歌手时，不允许跨歌手聚合；用文件名作为保守区分
            artist = name_key(item.rel)
        by_identity.setdefault((title, artist), []).append(item)

    result: list[dict[str, Any]] = []

    def emit_cluster(cluster: list[MediaFile]) -> None:
        if len(cluster) < 2:
            return
        ordered = sorted(cluster, key=lambda f: (not f.has_db, len(f.path), -f.size, f.path))
        keep, duplicates = ordered[0], ordered[1:]
        result.append({
            "kind": "near",
            "keep": asdict(keep),
            "duplicates": [asdict(d) for d in duplicates],
            "wasted": sum(d.size for d in duplicates),
        })

    for members in by_identity.values():
        members.sort(key=lambda f: (f.duration or 0, f.path))
        cluster: list[MediaFile] = []
        anchor = 0
        for item in members:
            duration = item.duration or 0
            if not cluster or abs(duration - anchor) <= tolerance_ms:
                if not cluster:
                    anchor = duration
                cluster.append(item)
            else:
                emit_cluster(cluster)
                cluster = [item]
                anchor = duration
        emit_cluster(cluster)

    result.sort(key=lambda g: g["keep"]["path"])
    return result


def name_key(rel: str) -> str:
    """无法解析歌手时使用的保守区分键。"""
    return "".join(sorted(name_tokens(rel)))


# ── 去重结果规范化 ──────────────────────────────────────────────────────────
def normalize_dedup_groups(
    groups: Sequence[dict[str, Any]],
    include_images: bool = False,
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> list[dict[str, Any]]:
    """统一规范化扫描结果。

    - 按 path 全局去重（精确相同组优先，消除 exact/near 交叉重复）
    - 默认排除图片、歌词、字幕、日志
    - 重算 wasted，避免重复计数
    - 为近重复副本标记 suspect（标题字符相似度低于阈值）
    """
    seen: dict[str, bool] = {}
    normalized: list[dict[str, Any]] = []
    ordered_groups = sorted(groups, key=lambda g: 0 if g.get("kind") == "exact" else 1)

    for group in ordered_groups:
        keep = group.get("keep")
        dups = group.get("duplicates")
        if not isinstance(keep, dict) or not isinstance(dups, list):
            continue
        keep_rel = str(keep.get("rel") or "")
        if not include_images and is_excluded(keep_rel):
            continue
        kept_dups: list[dict[str, Any]] = []
        for dup in dups:
            if not isinstance(dup, dict):
                continue
            path = str(dup.get("path") or "")
            rel = str(dup.get("rel") or "")
            if not path or path in seen:
                continue
            if not include_images and is_excluded(rel):
                continue
            seen[path] = True
            item = dict(dup)
            similarity = (
                name_similarity(keep_rel, rel)
                if group.get("kind") == "near" else 1.0
            )
            item["similarity"] = round(similarity, 4)
            item["suspect"] = group.get("kind") == "near" and similarity < similarity_threshold
            kept_dups.append(item)
        if not kept_dups:
            continue
        clean = dict(group)
        clean["duplicates"] = kept_dups
        clean["wasted"] = sum(int(d.get("size") or 0) for d in kept_dups)
        clean["suspect_count"] = sum(1 for d in kept_dups if d["suspect"])
        normalized.append(clean)
    return normalized


def is_excluded(rel: str) -> bool:
    """判断是否为默认应排除的非目标文件。"""
    dot = rel.rfind(".")
    ext = rel[dot:].lower() if dot > 0 else ""
    return ext in IMAGE_EXTS or ext in SKIP_EXTS


# ── 输入校验与错误响应 ──────────────────────────────────────────────────────
def parse_min_size_mb(raw: Any) -> float:
    """严格解析最小文件大小（MB），非法值抛出 ValueError。"""
    if raw is None or str(raw).strip() == "":
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("最小文件大小必须是数字") from exc
    if value != value or value in (float("inf"), float("-inf")) or value < 0:
        raise ValueError("最小文件大小不能为负数或非有限数")
    return value


def error_payload(message: str, code: int = 400) -> dict[str, Any]:
    """统一的错误响应体。"""
    return {"error": message, "code": code}


class SafeJsonHandler(BaseHTTPRequestHandler):
    """HTTP 处理器混入：所有异常统一返回 JSON，不再断开连接。"""

    def send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def handle_safely(self, action: Callable[[], dict[str, Any]]) -> None:
        try:
            self.send_json(action(), 200)
        except ValueError as exc:
            self.send_json(error_payload(str(exc), 400), 400)
        except PermissionError:
            self.send_json(error_payload("路径越界或没有访问权限", 403), 403)
        except FileNotFoundError:
            self.send_json(error_payload("目标目录不存在", 404), 404)
        except Exception as exc:  # noqa: BLE001 - 保证任何异常都有 JSON 响应
            self.send_json(error_payload("服务内部错误：" + str(exc), 500), 500)


def session_record(
    session_id: str,
    mode: str,
    root: str | None,
    count: int,
    db_stats: dict[str, Any] | None = None,
    created_on: str | None = None,
) -> dict[str, Any]:
    """构造会话记录，确保 root 始终有值，修复历史会话「目录」列空白。"""
    from datetime import datetime

    return {
        "id": session_id,
        "mode": mode,
        "created_on": created_on or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "root": root or "未知目录",
        "count": int(count),
        "db_stats": db_stats or {},
    }
