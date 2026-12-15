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
    "ADAPTER_SESSION_REF_RE",
    "BOILERPLATE_HEADING_RE",
    "BOILERPLATE_QUOTE_RE",
    "EMPTY_PLACEHOLDER_LINE_RE",
    "PUNCT_WS_RE",
    "SESSION_KEY_RE",
    "UUID_LIKE_RE",
    "char_4grams",
    "char_shingles",
    "containment_overlap",
    "extract_session_keys_from_markdown",
    "fence_closes",
    "fence_open",
    "jaccard_similarity",
    "parse_frontmatter",
    "parse_frontmatter_file",
    "read_frontmatter_only",
    "shingle_jaccard_and_containment",
    "split_frontmatter",
    "strip_markdown_boilerplate",
    "trim_blank_lines",
]

_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")

# Canonical Markdown card boilerplate & shingling patterns shared by
# `plugins/wiki_schema/practice_dedup.py` and `core/dream.py`.
SESSION_KEY_RE = re.compile(
    r"\b((?:codex|claude-code|claude|antigravity|cursor|opencode|kimi|grok):[A-Za-z0-9][A-Za-z0-9._-]{4,})\b",
    re.IGNORECASE,
)
UUID_LIKE_RE = re.compile(r"\b[0-9a-f]{4,8}(?:-[0-9a-f]{4}){2,}-[0-9a-f]{12}\b", re.IGNORECASE)
BOILERPLATE_HEADING_RE = re.compile(
    r"(?m)^##\s*(?:可执行做法|避坑红线|关键事实与边界|证据指针|好流程|错误示范|关键事项|遗留与待办|结论|适用范围|来源|相关页面)[^\n]*$"
)
BOILERPLATE_QUOTE_RE = re.compile(
    r"(?m)^>\s*(?:适用触发|一句话结论|背景与结论|分流判定)[：:]\s*"
)
ADAPTER_SESSION_REF_RE = re.compile(r"(?i)ai-flywheel\s+session\s*[:：]\s*\S*")
EMPTY_PLACEHOLDER_LINE_RE = re.compile(r"(?m)^\s*(?:[-*+]\s*)?无\s*$")
PUNCT_WS_RE = re.compile(r"[\s`*_#>\|\-\[\]\(\)\{\},，。；;：:、！？!?'\"“”‘’/\\~+=·•]+")
_RELATED_SECTION_RE = re.compile(r"(?ms)^##\s*相关页面\b.*$")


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


def read_frontmatter_only(path: Path, *, max_lines: int = 400) -> tuple[dict[str, Any], bool]:
    """Read ONLY leading YAML frontmatter lines without loading sensitive bodies.

    Returns ``(mapping, has_frontmatter)``. ``has_frontmatter`` is True whenever
    the file starts with a YAML frontmatter block and parsed cleanly.
    """
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
            if first.lstrip("\ufeff").strip() != "---":
                return {}, False
            fm_lines: list[str] = []
            for line in fh:
                if line.strip() == "---":
                    break
                fm_lines.append(line)
                if len(fm_lines) > max_lines:
                    break
        loaded = yaml.safe_load("".join(fm_lines))
        return (loaded if isinstance(loaded, dict) else {}), True
    except (OSError, yaml.YAMLError):
        return {}, False


def strip_markdown_boilerplate(
    text: str,
    *,
    strip_related_section: bool = False,
    strip_uuids: bool = False,
) -> str:
    """Normalize Markdown text for shingling by removing boilerplate headings/quotes,
    session keys, and punctuation/whitespace."""
    cleaned = text or ""
    if strip_related_section:
        cleaned = _RELATED_SECTION_RE.sub("", cleaned)
    cleaned = BOILERPLATE_HEADING_RE.sub("", cleaned)
    cleaned = BOILERPLATE_QUOTE_RE.sub("", cleaned)
    cleaned = ADAPTER_SESSION_REF_RE.sub(" ", cleaned)
    cleaned = EMPTY_PLACEHOLDER_LINE_RE.sub("", cleaned)
    cleaned = SESSION_KEY_RE.sub(" ", cleaned)
    if strip_uuids:
        cleaned = UUID_LIKE_RE.sub(" ", cleaned)
    return PUNCT_WS_RE.sub("", cleaned).lower()


def char_shingles(norm_text: str, k: int = 4) -> frozenset[str]:
    """Character k-shingles over an already-normalized string."""
    if not norm_text:
        return frozenset()
    if len(norm_text) < k:
        return frozenset({norm_text})
    return frozenset(norm_text[i : i + k] for i in range(len(norm_text) - k + 1))


def char_4grams(
    text: str,
    *,
    strip_related_section: bool = False,
    strip_uuids: bool = False,
) -> frozenset[str]:
    """Normalized boilerplate-stripped character 4-grams of ``text``."""
    norm = strip_markdown_boilerplate(
        text,
        strip_related_section=strip_related_section,
        strip_uuids=strip_uuids,
    )
    return char_shingles(norm, 4)


def jaccard_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard similarity between two shingle sets."""
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / (len(a) + len(b) - inter)


def containment_overlap(a: frozenset[str], b: frozenset[str]) -> float:
    """Containment overlap ``|a & b| / min(|a|, |b|)`` between two shingle sets."""
    if not a or not b:
        return 0.0
    denom = min(len(a), len(b))
    return len(a & b) / denom if denom else 0.0


def shingle_jaccard_and_containment(
    a: frozenset[str], b: frozenset[str]
) -> tuple[float, float]:
    """Compute ``(jaccard, containment)`` between two shingle sets in one pass."""
    if not a or not b:
        return 0.0, 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0, 0.0
    union = len(a) + len(b) - inter
    return inter / union, inter / min(len(a), len(b))


def extract_session_keys_from_markdown(
    fm: dict[str, Any] | None,
    body: str,
    explicit_sessions: list[str] | None = None,
) -> set[str]:
    """Deduplicated lowercased session keys from explicit metadata, frontmatter sources, and body."""
    found: set[str] = {str(s).strip().lower() for s in (explicit_sessions or []) if str(s).strip()}
    raw_sources = fm.get("sources") if isinstance(fm, dict) else []
    sources = raw_sources if isinstance(raw_sources, list) else ([raw_sources] if raw_sources else [])
    for src in sources:
        for match in SESSION_KEY_RE.finditer(str(src)):
            found.add(match.group(1).lower())
    for match in SESSION_KEY_RE.finditer(body or ""):
        found.add(match.group(1).lower())
    return found


def trim_blank_lines(lines: list[str]) -> list[str]:
    """Drop leading and trailing blank lines while preserving inner whitespace."""
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]
