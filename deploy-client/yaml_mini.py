"""极简 YAML 子集解析器（纯标准库），用于解析 1Panel 应用商店的 data.yml。"""
from __future__ import annotations

import re

_KEY_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.\-]*)\s*:(?:\s+(.*))?$")


def _strip_comment(s: str) -> str:
    out, quote = [], ""
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            out.append(ch)
            if ch == quote:
                if quote == "'" and i + 1 < len(s) and s[i + 1] == "'":
                    out.append("'")
                    i += 1
                else:
                    quote = ""
            elif ch == "\\" and quote == '"' and i + 1 < len(s):
                out.append(s[i + 1])
                i += 1
        else:
            if ch in "'\"":
                quote = ch
                out.append(ch)
            elif ch == "#" and (i == 0 or s[i - 1] in " \t"):
                break
            else:
                out.append(ch)
        i += 1
    return "".join(out).rstrip()


def _scalar(text: str):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        q = text[0]
        body = text[1:-1]
        if q == "'":
            return body.replace("''", "'")
        try:
            return bytes(body, "utf-8").decode("unicode_escape") if "\\" in body else body
        except Exception:
            return body
    return text


def _split_flow(text: str) -> list[str]:
    parts, cur, quote, depth = [], [], "", 0
    for ch in text:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in "[{":
            depth += 1
            cur.append(ch)
        elif ch in "]}":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _value(text: str):
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        return [_value(p) for p in _split_flow(text[1:-1])]
    if text.startswith("{") and text.endswith("}"):
        out = {}
        for p in _split_flow(text[1:-1]):
            k, sep, v = p.partition(":")
            if sep:
                out[_scalar(k)] = _value(v)
        return out
    return _scalar(text)


def load(text: str):
    lines = []
    for raw in (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.strip() in ("---", "..."):
            continue
        stripped = _strip_comment(raw)
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped.strip()))

    pos = 0

    def parse_block(indent: int):
        nonlocal pos
        if pos >= len(lines):
            return None
        first_indent, first = lines[pos]
        if first.startswith("- ") or first == "-":
            return parse_seq(first_indent)
        return parse_map(first_indent)

    def parse_block_scalar(indent: int, style: str):
        nonlocal pos
        buf = []
        while pos < len(lines) and lines[pos][0] > indent:
            buf.append(lines[pos][1] if style.startswith("|") else lines[pos][1] + " ")
            pos += 1
        return "\n".join(buf).rstrip()

    def parse_seq(indent: int):
        nonlocal pos
        result = []
        while pos < len(lines):
            cur_indent, text = lines[pos]
            if cur_indent != indent or not (text.startswith("- ") or text == "-"):
                break
            item = text[2:].strip() if text.startswith("- ") else ""
            pos += 1
            if not item:
                if pos < len(lines) and lines[pos][0] > indent:
                    result.append(parse_block(lines[pos][0]))
                else:
                    result.append(None)
                continue
            m = _KEY_RE.match(item)
            if m and not item.startswith(("'", '"')):
                # 紧凑映射：- key: value
                entry = {}
                item_indent = indent + 2
                key, val = m.group(1), (m.group(2) or "").strip()
                if val in ("|", "|-", ">", ">-"):
                    entry[key] = parse_block_scalar(item_indent, val)
                elif val:
                    entry[key] = _value(val)
                elif pos < len(lines) and lines[pos][0] > item_indent:
                    entry[key] = parse_block(lines[pos][0])
                else:
                    entry[key] = ""
                # 同一列表项里的后续键
                while pos < len(lines) and lines[pos][0] >= item_indent:
                    sub_indent = lines[pos][0]
                    sub = _KEY_RE.match(lines[pos][1])
                    if not sub or sub_indent != item_indent and sub_indent < item_indent:
                        break
                    if sub_indent != item_indent:
                        # 更深层属于上一个键的嵌套，跳过由 parse_block 处理；这里只处理同级键
                        break
                    skey, sval = sub.group(1), (sub.group(2) or "").strip()
                    pos += 1
                    if sval in ("|", "|-", ">", ">-"):
                        entry[skey] = parse_block_scalar(sub_indent, sval)
                    elif sval:
                        entry[skey] = _value(sval)
                    elif pos < len(lines) and lines[pos][0] > sub_indent:
                        entry[skey] = parse_block(lines[pos][0])
                    else:
                        entry[skey] = ""
                result.append(entry)
            else:
                result.append(_value(item))
        return result

    def parse_map(indent: int):
        nonlocal pos
        result = {}
        while pos < len(lines):
            cur_indent, text = lines[pos]
            if cur_indent != indent:
                if cur_indent < indent:
                    break
                pos += 1
                continue
            if text.startswith("- "):
                break
            m = _KEY_RE.match(text)
            if not m:
                pos += 1
                continue
            key, val = m.group(1), (m.group(2) or "").strip()
            pos += 1
            if val in ("|", "|-", "|+", ">", ">-", ">+"):
                result[key] = parse_block_scalar(indent, val)
            elif val:
                result[key] = _value(val)
            elif pos < len(lines) and lines[pos][0] > indent:
                result[key] = parse_block(lines[pos][0])
            elif pos < len(lines) and lines[pos][0] == indent and lines[pos][1].startswith("- "):
                result[key] = parse_seq(indent)
            else:
                result[key] = ""
        return result

    try:
        return parse_block(lines[0][0] if lines else 0)
    except Exception:
        return {}


def truthy(value) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes", "on")
