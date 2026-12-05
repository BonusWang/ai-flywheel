"""Shared leaf Markdown frontmatter and line-trimming helpers.

One BOM-safe, line-accurate implementation shared across core engines, skills,
runner normalizers, and the Wiki gate. Zero dependencies on other project
modules so every layer can import it cleanly.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "fence_closes",
    "fence_open",
    "parse_frontmatter",
    "parse_frontmatter_file",
    "split_frontmatter",
    "trim_blank_lines",
]

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")


def fence_open(line: str) -> tuple[str, int] | None:
    """If ``line`` opens a CommonMark fenced code block, return ``(marker_char, length)``."""
    m = _FENCE_RE.match(line)
    if not m:
        return None
    marker, info = m.group(1), m.group(2)
    if marker[0] == "`" and "`" in info:
        return None
    return (marker[0], len(marker))


def fence_closes(line: str, marker_char: str, marker_len: int) -> bool:
    """CommonMark closing fence: >= opening length of the same fence char, trailing whitespace only."""
    m = _FENCE_RE.match(line)
    if not m:
        return False
    marker, rest = m.group(1), m.group(2)
    return marker[0] == marker_char and len(marker) >= marker_len and not rest.strip()


def split_frontmatter(content: str) -> tuple[str | None, str]:
    """Return ``(frontmatter_yaml_text, body)``. ``None`` means frontmatter is absent."""
    if content.startswith("\ufeff"):
        content = content[1:]
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return None, content
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "".join(lines[1:index]), "".join(lines[index + 1 :])
    return None, content


def parse_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """Parse leading YAML frontmatter into ``(mapping, body)``.

    Missing, malformed, or non-mapping frontmatter yields ``({}, body)`` without raising.
    A leading UTF-8 BOM is always stripped so callers receive a clean body.
    """
    text = (content or "").removeprefix("\ufeff")
    fm_text, body = split_frontmatter(text.lstrip())
    if fm_text is None:
        return {}, text
    try:
        loaded = yaml.safe_load(fm_text)
    except yaml.YAMLError:
        return {}, body
    return (loaded if isinstance(loaded, dict) else {}), body


def parse_frontmatter_file(path: Path) -> dict[str, Any]:
    """Read a Markdown file and return its top-level YAML frontmatter mapping, or ``{}``."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {}
    mapping, _ = parse_frontmatter(text)
    return mapping


def trim_blank_lines(lines: list[str]) -> list[str]:
    """Drop leading and trailing blank lines while preserving inner whitespace."""
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]
