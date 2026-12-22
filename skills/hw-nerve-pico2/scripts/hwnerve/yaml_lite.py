# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Minimal YAML subset parser for plan.yaml (no third-party dependency).

Supported: block mappings/sequences, flow lists/dicts, quoted/unquoted scalars
(null/bool/int/float/str), comments. Not supported: anchors, tags, multi-line
block scalars, multi-document streams.
"""
from __future__ import annotations

import json
import re


class YamlError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    out, quote, i = [], None, 0
    while i < len(line):
        ch = line[i]
        if quote:
            out.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            out.append(ch)
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out).rstrip()


def _split_top(text: str, sep: str = ",") -> list[str]:
    parts, cur, depth, quote, i = [], [], 0, None, 0
    while i < len(text):
        ch = text[i]
        if quote:
            cur.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < len(text):
                cur.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in "[{":
            depth += 1
            cur.append(ch)
        elif ch in "]}":
            depth -= 1
            cur.append(ch)
        elif ch == sep and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _find_colon(text: str, flow: bool = False) -> int:
    quote, depth, i = None, 0, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if quote == '"' and ch == "\\" and i + 1 < len(text):
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == ":" and depth == 0:
            if flow or i + 1 == len(text) or text[i + 1] in " \t":
                return i
        i += 1
    return -1


_INT_RE = re.compile(r"^[+-]?(?:0|[1-9][0-9_]*|0x[0-9a-fA-F_]+|0b[01_]+|0o[0-7_]+)$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")


def _unquote(text: str) -> str:
    if len(text) >= 2 and text[0] == text[-1] and text[0] == "'":
        return text[1:-1].replace("''", "'")
    if len(text) >= 2 and text[0] == text[-1] and text[0] == '"':
        try:
            return json.loads(text)
        except Exception:
            return text[1:-1]
    return text


def _scalar(text: str):
    s = text.strip()
    if not s:
        return None
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return _unquote(s)
    low = s.lower()
    if low in ("null", "~", "none"):
        return None
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if _INT_RE.match(s):
        try:
            return int(s.replace("_", ""), 0)
        except ValueError:
            pass
    if _FLOAT_RE.match(s):
        try:
            return float(s)
        except ValueError:
            pass
    return s


def _value(text: str):
    s = text.strip()
    if s.startswith("["):
        if not s.endswith("]"):
            raise YamlError(f"unterminated flow list: {s}")
        inner = s[1:-1].strip()
        return [] if not inner else [_value(p) for p in _split_top(inner)]
    if s.startswith("{"):
        if not s.endswith("}"):
            raise YamlError(f"unterminated flow mapping: {s}")
        inner = s[1:-1].strip()
        if not inner:
            return {}
        out = {}
        for part in _split_top(inner):
            if not part:
                continue
            idx = _find_colon(part, flow=True)
            if idx < 0:
                raise YamlError(f"invalid flow mapping entry: {part!r}")
            out[str(_scalar(part[:idx]))] = _value(part[idx + 1:]) if part[idx + 1:].strip() else None
        return out
    return _scalar(s)


def _tokenize(text: str) -> list[tuple[int, int, str]]:
    tokens = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if not line.strip() or line.strip() in ("---", "..."):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if "\t" in line[:indent]:
            raise YamlError(f"line {lineno}: tabs are not allowed for indentation")
        tokens.append((lineno, indent, line.strip()))
    return tokens


def loads(text: str):
    tokens = _tokenize(text)
    if not tokens:
        return None
    pos = 0

    def parse_node(indent: int):
        return parse_seq(indent) if (tokens[pos][2] == "-" or tokens[pos][2].startswith("- ")) else parse_map(indent)

    def parse_map(indent: int):
        nonlocal pos
        out = {}
        while pos < len(tokens):
            lineno, ind, text = tokens[pos]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(f"line {lineno}: unexpected indentation")
            if text == "-" or text.startswith("- "):
                break
            idx = _find_colon(text)
            if idx < 0:
                raise YamlError(f"line {lineno}: expected 'key: value', got {text!r}")
            key_raw, rest = text[:idx].strip(), text[idx + 1:].strip()
            key = _unquote(key_raw) if key_raw[:1] in ("'", '"') else str(_scalar(key_raw))
            if key in out:
                raise YamlError(f"line {lineno}: duplicate key {key!r}")
            pos += 1
            if rest:
                val = _value(rest)
            elif pos < len(tokens) and (
                    tokens[pos][1] > indent or
                    (tokens[pos][1] == indent and (tokens[pos][2] == "-" or tokens[pos][2].startswith("- ")))):
                val = parse_node(tokens[pos][1])
            else:
                val = None
            out[key] = val
        return out

    def parse_seq(indent: int):
        nonlocal pos
        out = []
        while pos < len(tokens):
            lineno, ind, text = tokens[pos]
            if ind < indent:
                break
            if ind > indent:
                raise YamlError(f"line {lineno}: unexpected indentation in sequence")
            if not (text == "-" or text.startswith("- ")):
                break
            rest = text[1:].strip()
            if not rest:
                pos += 1
                out.append(parse_node(tokens[pos][1])
                           if pos < len(tokens) and tokens[pos][1] > indent else None)
            elif _find_colon(rest) >= 0:
                tokens[pos] = (lineno, indent + 2, rest)
                out.append(parse_map(indent + 2))
            else:
                out.append(_value(rest))
                pos += 1
        return out

    value = parse_node(tokens[0][1])
    if pos < len(tokens):
        raise YamlError(f"line {tokens[pos][0]}: unexpected content {tokens[pos][2]!r}")
    return value


def load_file(path: str):
    with open(path, "r", encoding="utf-8-sig") as f:
        text = f.read()
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            return json.loads(text)
        except Exception as e:
            raise YamlError(f"invalid JSON: {e}") from e
    return loads(text)
