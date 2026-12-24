# -*- coding: utf-8 -*-
"""去数字前缀规则引擎（纯标准库，零依赖）。

规则沉淀自 2026-12 轮次实战踩坑（年份/艺人名/量词/目录密度/无分隔符保护）。
"""
import os
import re

AUDIO_EXT = {
    ".mp3", ".flac", ".wav", ".ape", ".dts", ".m4a", ".ogg", ".wma",
    ".aac", ".opus", ".mp4", ".m4p", ".wv", ".mp2", ".mka", ".ac3",
}
LYRIC_EXT = {".lrc"}
SUPPORTED_EXT = AUDIO_EXT | LYRIC_EXT

# —— 通用文件类型预设（去重模块用）——
VIDEO_EXT = {
    ".mp4", ".mkv", ".avi", ".flv", ".mov", ".wmv", ".ts", ".m2ts",
    ".mpg", ".mpeg", ".rmvb", ".rm", ".3gp", ".webm", ".m4v",
}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".heic"}
DOC_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".epub", ".azw3"}
ARCH_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"}
APP_EXT = {".apk", ".exe", ".msi", ".deb"}

EXT_PRESETS = {
    "音频": sorted(AUDIO_EXT),
    "视频": sorted(VIDEO_EXT),
    "图片": sorted(IMAGE_EXT),
    "文档": sorted(DOC_EXT),
    "压缩包": sorted(ARCH_EXT),
    "安装包": sorted(APP_EXT),
}

# 去重时一律跳过的附属/临时文件（字幕、日志、种子、索引、临时下载片段）
SKIP_EXT = {
    ".lrc", ".ass", ".srt", ".sub", ".ssa", ".torrent", ".log", ".uglog",
    ".qkdownloading", ".xltd", ".db", ".db-wal", ".db-shm", ".cat",
    ".dll", ".jar", ".ini", ".cfg", ".svg", ".nfo",
}


def split_paths(text: str) -> list[str]:
    """把逗号/分号分隔的多路径文本拆成相对路径列表，去空去首尾斜杠。"""
    if not text:
        return []
    return [p.strip().strip("/") for p in re.split(r"[,，;；]", text) if p.strip()]


def parse_exts(text: str) -> set | None:
    """解析扩展名输入，返回小写扩展名集合；留空返回 None（表示全部类型）。"""
    if not text or not text.strip():
        return None
    out = set()
    for part in re.split(r"[,，;；\s]+", text):
        p = part.strip().lower()
        if p:
            if not p.startswith("."):
                p = "." + p
            out.add(p)
    return out or None

QUANTIFIER = set("年月天日分钟首分秒时节集周年岁的")
# 人称量词：新名以「数字+个」开头视为艺人名（1个球），回退保护
PERSON_QUANTIFIER = set("个")
YEAR_LO, YEAR_HI = 1900, 2099

LEAD = re.compile(r"^\s*(\d+)\s*([.\-_、．:：]?)\s*(.*)$", re.S)
TRIM_CHARS = " .-_、．:：　"


def _is_latin(ch: str) -> bool:
    return bool(ch) and ch.isascii() and ch.isalpha()


def _is_cjk(ch: str) -> bool:
    return bool(ch) and "一" <= ch <= "鿿"


def _lead_digits(name: str):
    return LEAD.match(name)


def _dense_dir(siblings: list[str]) -> bool:
    lead = [s for s in siblings if (_lead_digits(s) and _lead_digits(s).group(2))]
    nums = {_lead_digits(s).group(1) for s in lead}
    return len(lead) >= 3 and len(nums) >= 3


def _strip_once(stem: str, dense: bool):
    """剥离一层前导编号。返回 (new_stem, reason)；不剥离时 new_stem=None。"""
    m = _lead_digits(stem)
    if not m:
        return None, "非数字开头"
    num, sep, rest = m.group(1), m.group(2), m.group(3).strip()
    n = int(num)

    if not rest:
        return None, "纯数字名"

    # 保护 1：无分隔符且数字紧跟量词/时间单位（09年… / 12月…）
    if not sep and rest[0] in QUANTIFIER:
        return None, "数字+量词（真实内容）"

    # 保护 2：1-2 位数字 + 拉丁开头（50 Cent / 4 IN LOVE / 2 unlimited）
    if len(num) <= 2 and _is_latin(rest[0]):
        return None, "短数字+拉丁（艺人名）"

    # 保护 3：4 位年份，且不在编号目录
    if len(num) == 4 and YEAR_LO <= n <= YEAR_HI and not dense:
        return None, "年份"

    is_numbered = False
    # 0 开头 ≥3 位：0002. / 0000010…
    if num.startswith("0") and len(num) >= 3:
        is_numbered = True
    # 有分隔符：2-4 位 + 分隔符 + 有效标题
    elif sep and len(num) in (2, 3, 4) and len(rest) >= 2:
        is_numbered = True
    # 无分隔符：仅前导零编号（06三寸天堂 / 0000010…）判编号；
    # 123我爱你 / 999朵玫瑰 这类无分隔纯数字名一律放过
    elif sep == "" and num.startswith("0") and len(num) >= 2:
        is_numbered = True
    # 编号目录内：带分隔符的编号一律放开（无分隔的数字歌名不在此列）
    elif dense and sep:
        is_numbered = True

    if not is_numbered:
        return None, "不符合编号规则"

    return rest.strip(TRIM_CHARS), "去除编号前缀"


def classify(basename: str, dir_name: str, siblings: list[str]):
    """判定单个文件是否应去除前导数字。

    返回 (new_basename_or_None, reason)
    """
    stem, ext = os.path.splitext(basename)
    dense = _dense_dir(siblings)

    cur = stem
    peeled = 0
    last_new = None
    last_reason = "不符合编号规则"
    for _ in range(4):
        new_stem, reason = _strip_once(cur, dense)
        if new_stem is None:
            last_reason = reason
            break
        peeled += 1
        last_new = new_stem
        cur = new_stem
        if not _lead_digits(cur):
            break

    if peeled == 0:
        return None, last_reason

    # 目录名编号 == 文件名编号：01. xxx/01. yyy.mp3
    dm = _lead_digits(dir_name)

    # 新名以「数字+个人量词」开头视为艺人名（1个球），整条回退
    m = _lead_digits(last_new)
    if m and m.group(3).strip() and m.group(3).strip()[0] in PERSON_QUANTIFIER:
        return None, "数字+人称量词（艺人名）"

    if not last_new:
        return None, "去前缀后为空"
    return last_new + ext, "去除编号前缀"


def resolve_collision(target: str, existing: set[str]) -> str:
    """目标名若与 existing 冲突，插入 (2) (3)… 直到不冲突。"""
    if target not in existing:
        return target
    stem, ext = os.path.splitext(target)
    i = 2
    while True:
        cand = f"{stem} ({i}){ext}"
        if cand not in existing:
            return cand
        i += 1
