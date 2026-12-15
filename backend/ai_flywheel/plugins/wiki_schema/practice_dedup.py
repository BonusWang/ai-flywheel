"""Proto C Hybrid Two-Stage Ingress Near-Duplicate & Same-Session Guard for practice cards.

Pure, deterministic, zero-network deduplication guard shared by the Wiki router:
  - Stage 1: schema entity-slot guard (distinct ``ddl`` / ``service-card`` stems never collide)
             + same-``session_key`` shortlist + optional FTS5 BM25 Top-K shortlist.
  - Stage 2: normalized char 4-gram Jaccard & containment + strong entity overlap.
    * Same-session guard: blocks when shared ``session_key`` AND char 4-gram Jaccard >= 0.06
      (preserving legitimate multi-topic sessions whose cards have Jaccard < 0.06).
    * Cross-session guard: blocks when dual lexical gate (Jaccard >= 0.22 AND containment >= 0.40)
      OR hybrid score >= 0.50.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ai_flywheel.core.markdown_utils import parse_frontmatter

ENTITY_KEYED_KINDS: frozenset[str] = frozenset({"ddl", "service-card"})
PRACTICE_CARD_TYPES: frozenset[str] = frozenset({"project-practice-note", "project-practice-lite"})

SAME_SESSION_JACCARD_MIN = 0.06
CROSS_SESSION_HYBRID_THRESHOLD = 0.50
CROSS_SESSION_DUAL_JACCARD = 0.22
CROSS_SESSION_DUAL_OVERLAP = 0.40

_EXCLUDED_DISK_STATUSES: frozenset[str] = frozenset(
    {"archived", "deprecated", "retired", "superseded", "placeholder", "redirect", "snapshot"}
)

_SESSION_KEY_RE = re.compile(
    r"\b((?:codex|claude-code|claude|antigravity|cursor|opencode|kimi|grok):[A-Za-z0-9][A-Za-z0-9._-]{4,})\b",
    re.IGNORECASE,
)
_UUID_LIKE_RE = re.compile(r"\b[0-9a-f]{4,8}(?:-[0-9a-f]{4}){2,}-[0-9a-f]{12}\b", re.IGNORECASE)
_TICKET_ID_RE = re.compile(r"\b[A-Z]{2,8}(?:-[A-Z]{2,6})?-\d{2,8}\b")
_CN_ISSUE_RE = re.compile(r"(?:问题|任务|缺陷)\s*#?(\d{2,6})")
_IDENT_RE = re.compile(r"\b[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+\b", re.IGNORECASE)
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_ASCII_TERM_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]{1,}")
_BOILERPLATE_HEADING_RE = re.compile(
    r"(?m)^##\s*(?:可执行做法|避坑红线|关键事实与边界|证据指针|好流程|错误示范|关键事项|遗留与待办|结论|适用范围|来源|相关页面)[^\n]*$"
)
_BOILERPLATE_QUOTE_RE = re.compile(
    r"(?m)^>\s*(?:适用触发|一句话结论|背景与结论|分流判定)[：:]\s*"
)
_ADAPTER_SESSION_REF_RE = re.compile(r"(?i)ai-flywheel\s+session\s*[:：]\s*\S*")
_EMPTY_PLACEHOLDER_LINE_RE = re.compile(r"(?m)^\s*(?:[-*+]\s*)?无\s*$")
_PUNCT_WS_RE = re.compile(r"[\s`*_#>\|\-\[\]\(\)\{\},，。；;：:、！？!?'\"“”‘’/\\~+=·•]+")

_GENERIC_IDENT_STOPWORDS: frozenset[str] = frozenset(
    {
        "project-practice-note",
        "project-practice-lite",
        "project-practice-index",
        "project-algorithm",
        "project-architecture",
        "project-hub",
        "project-config",
        "project-status",
        "project-decision",
        "project-developer-guide",
        "index_then_on_demand",
        "on_demand",
        "explicit_or_task_required",
        "claude-code",
        "ai-flywheel",
        "utf-8",
        "no-commit",
        "non-ssot",
        "fail-closed",
        "dry-run",
        "cherry-pick",
        "pre-commit",
        "pre-push",
        "commit-msg",
        "sha-256",
        "sha256",
        "read-only",
        "write-set",
        "auto-distill",
        "hand_distilled",
        "default_load",
        "load_policy",
        "freshness_tier",
        "last_verified",
        "valid_until",
        "knowledge_kind",
        "project_id",
        "record_id",
        "event_date",
        "service-card",
        "service_id",
    }
)

_FTS_STOP_CJK: frozenset[str] = frozenset(
    {
        "什么", "怎么", "如何", "问题", "结果", "情况", "内容", "方案", "建议",
        "已经", "还是", "或者", "以及", "关于", "进行", "完成", "使用", "实现",
        "修改", "调整", "优化", "分析", "整理", "总结", "主要", "具体", "详细",
        "实战", "笔记", "口径", "排查", "修复", "交付", "验证", "复测", "记录",
        "需要", "必须", "应该", "可以", "没有", "不是", "是否", "因为", "所以",
    }
)
_FTS_STOP_ASCII: frozenset[str] = frozenset(
    {
        "md", "the", "and", "for", "with", "this", "that", "from", "into", "about",
        "true", "false", "active", "none", "project", "practice", "note", "wiki",
        "http", "https", "session", "ai-flywheel",
    }
)


def normalize_practice_text(title: str, summary: str, content: str) -> str:
    """Normalize card text for char 4-gram Jaccard while excluding boilerplate & session IDs."""
    fm, body = parse_frontmatter(content or "")
    desc = str(fm.get("description") or summary or "").strip()
    effective_title = str(fm.get("title") or title or "").strip()
    raw = f"{effective_title}\n{desc}\n{body}"
    raw = re.sub(r"(?ms)^##\s*相关页面\b.*$", "", raw)
    raw = _BOILERPLATE_HEADING_RE.sub("", raw)
    raw = _BOILERPLATE_QUOTE_RE.sub("", raw)
    raw = _ADAPTER_SESSION_REF_RE.sub(" ", raw)
    raw = _EMPTY_PLACEHOLDER_LINE_RE.sub("", raw)
    raw = _SESSION_KEY_RE.sub(" ", raw)
    raw = _UUID_LIKE_RE.sub(" ", raw)
    return _PUNCT_WS_RE.sub("", raw).lower()


def char_shingles(norm_text: str, k: int = 4) -> frozenset[str]:
    if not norm_text:
        return frozenset()
    if len(norm_text) < k:
        return frozenset({norm_text})
    return frozenset(norm_text[i : i + k] for i in range(len(norm_text) - k + 1))


def jaccard_similarity(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / (len(a) + len(b) - inter)


def containment_overlap(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    denom = min(len(a), len(b))
    return len(a & b) / denom if denom else 0.0


def extract_session_keys(content: str, explicit_sessions: list[str] | None = None) -> set[str]:
    """Deduplicated lowercased session keys from explicit metadata, frontmatter sources, and body."""
    found: set[str] = {str(s).strip().lower() for s in (explicit_sessions or []) if str(s).strip()}
    fm, body = parse_frontmatter(content or "")
    raw_sources = fm.get("sources") if isinstance(fm, dict) else []
    sources = raw_sources if isinstance(raw_sources, list) else ([raw_sources] if raw_sources else [])
    for src in sources:
        for match in _SESSION_KEY_RE.finditer(str(src)):
            found.add(match.group(1).lower())
    for match in _SESSION_KEY_RE.finditer(body):
        found.add(match.group(1).lower())
    return found


def extract_strong_entities(title: str, summary: str, content: str) -> set[str]:
    """Extract strong domain identifiers (ticket/issue IDs and snake/kebab code identifiers)."""
    fm, body = parse_frontmatter(content or "")
    desc = str(fm.get("description") or summary or "").strip()
    effective_title = str(fm.get("title") or title or "").strip()
    text = _SESSION_KEY_RE.sub(" ", f"{effective_title}\n{desc}\n{body}")
    text = _UUID_LIKE_RE.sub(" ", text)

    entities: set[str] = set()
    for match in _TICKET_ID_RE.findall(text):
        entities.add(match.upper())
    for match in _CN_ISSUE_RE.finditer(text):
        prefix = match.group(0)[:2]
        entities.add(f"{prefix}{match.group(1)}")
    for match in _IDENT_RE.findall(text):
        low = match.lower()
        if len(low) < 5 or low in _GENERIC_IDENT_STOPWORDS:
            continue
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", low) or re.fullmatch(r"l\d+-\d+", low):
            continue
        if low.upper() in entities:
            continue
        entities.add(low)
    return entities


def split_entity_types(shared_entities: set[str]) -> tuple[set[str], set[str]]:
    issue_ents = {
        e
        for e in shared_entities
        if _TICKET_ID_RE.fullmatch(e) or e.startswith(("问题", "任务", "缺陷"))
    }
    return issue_ents, shared_entities - issue_ents


def build_fts_shortlist_terms(title: str, summary: str, content: str, *, max_terms: int = 24) -> list[str]:
    """Extract distinctive ASCII tokens & CJK bigrams for FTS5 Top-K candidate shortlisting."""
    fm, body = parse_frontmatter(content or "")
    desc = str(fm.get("description") or summary or "").strip()
    effective_title = str(fm.get("title") or title or "").strip()
    head = _SESSION_KEY_RE.sub(" ", f"{effective_title} {desc} {body[:450]}")
    terms: list[str] = []
    seen: set[str] = set()
    for match in _ASCII_TERM_RE.finditer(head):
        tok = match.group(0).casefold()
        if len(tok) < 3 or tok in _FTS_STOP_ASCII or tok.isdigit() or re.fullmatch(r"20\d{2}-\d{2}-\d{2}", tok):
            continue
        if tok not in seen:
            seen.add(tok)
            terms.append(tok)
    for run in _CJK_RUN_RE.findall(head):
        if len(run) < 2:
            continue
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg in _FTS_STOP_CJK or bg in seen:
                continue
            seen.add(bg)
            terms.append(bg)
    return terms[:max_terms]


def build_practice_fingerprint(
    *,
    path: str,
    title: str,
    summary: str,
    content: str,
    source_sessions: list[str] | None = None,
    knowledge_kind: str = "",
    entity_id: str = "",
    scope: str = "on_disk",
) -> dict[str, Any]:
    """Compute a reusable Proto C fingerprint for one practice or entity-keyed card."""
    fm, _body = parse_frontmatter(content or "")
    norm_path = str(path or "").replace("\\", "/").lstrip("/")
    stem = Path(norm_path).stem.lower() if norm_path else ""
    resolved_kind = str(knowledge_kind or fm.get("knowledge_kind") or "").strip().lower()
    resolved_entity_id = str(entity_id or fm.get("service_id") or stem).strip().lower()
    norm_text = normalize_practice_text(title, summary, content)
    return {
        "path": norm_path,
        "title": str(fm.get("title") or title or stem).strip(),
        "sessions": extract_session_keys(content, source_sessions),
        "sh4": char_shingles(norm_text, 4),
        "entities": extract_strong_entities(title, summary, content),
        "knowledge_kind": resolved_kind,
        "entity_id": resolved_entity_id,
        "scope": scope,
    }


def is_distinct_entity_keyed_slot(cand: dict[str, Any], other: dict[str, Any]) -> bool:
    """Stage-1 entity-slot guard: distinct ``ddl`` / ``service-card`` stems never collide."""
    ka = str(cand.get("knowledge_kind") or "").strip().lower()
    kb = str(other.get("knowledge_kind") or "").strip().lower()
    if ka in ENTITY_KEYED_KINDS and ka == kb:
        ida = str(cand.get("entity_id") or "").strip().lower()
        idb = str(other.get("entity_id") or "").strip().lower()
        if ida and idb and ida != idb:
            return True
    return False


def scan_project_practice_cards(
    wiki_root: Path,
    projects_root_rel: str,
    project_dir: str,
) -> list[dict[str, Any]]:
    """Read-only scan of active non-sensitive practice cards in one project directory."""
    proj_root = wiki_root / projects_root_rel / project_dir
    if not proj_root.is_dir():
        return []
    cards: list[dict[str, Any]] = []
    for subdir_name in ("实战笔记", "practice"):
        practice_dir = proj_root / subdir_name
        if not practice_dir.is_dir():
            continue
        for md in sorted(practice_dir.glob("*.md")):
            if md.name in {"笔记索引.md", "index.md"} or md.name.startswith(".") or md.name.startswith("archive-"):
                continue
            try:
                text = md.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            fm, _body = parse_frontmatter(text)
            if not isinstance(fm, dict):
                continue
            sensitivity = str(fm.get("sensitivity") or "").strip().lower()
            creds = fm.get("contains_credentials")
            if sensitivity == "private_sensitive" or creds is True or str(creds or "").strip().lower() in {"1", "true", "yes", "on"}:
                continue
            status = str(fm.get("status") or "").strip().lower()
            if status in _EXCLUDED_DISK_STATUSES:
                continue
            page_type = str(fm.get("type") or "").strip().lower()
            if page_type and page_type not in PRACTICE_CARD_TYPES:
                continue
            try:
                rel = md.relative_to(wiki_root).as_posix()
            except ValueError:
                rel = f"{projects_root_rel}/{project_dir}/{subdir_name}/{md.name}"
            cards.append(
                build_practice_fingerprint(
                    path=rel,
                    title=str(fm.get("title") or md.stem),
                    summary=str(fm.get("description") or ""),
                    content=text,
                    scope="on_disk",
                )
            )
    return cards


def check_practice_duplicate(
    candidate: dict[str, Any],
    existing_cards: list[dict[str, Any]],
    *,
    fts_shortlist: dict[str, tuple[int, float]] | None = None,
) -> dict[str, Any] | None:
    """Proto C Hybrid Two-Stage ingress guard.

    Returns a structured block record (with ``reason_code`` in
    ``{"practice_duplicate_session", "practice_near_duplicate"}`` and ``matched_target``)
    when the candidate should be blocked, or ``None`` when it is distinct and allowed.
    """
    cand_path = str(candidate.get("path") or "")
    cand_sessions = set(candidate.get("sessions") or ())
    cand_sh4 = candidate.get("sh4") or frozenset()
    cand_entities = set(candidate.get("entities") or ())
    shortlist = fts_shortlist or {}

    best_block: dict[str, Any] | None = None
    best_rank_score = -1.0

    for other in existing_cards:
        other_path = str(other.get("path") or "")
        if cand_path and other_path == cand_path:
            continue
        if is_distinct_entity_keyed_slot(candidate, other):
            continue

        other_sessions = set(other.get("sessions") or ())
        other_sh4 = other.get("sh4") or frozenset()
        other_entities = set(other.get("entities") or ())

        shared_sessions = sorted(cand_sessions & other_sessions)
        j4 = round(jaccard_similarity(cand_sh4, other_sh4), 4)
        c4 = round(containment_overlap(cand_sh4, other_sh4), 4)
        shared_ents = cand_entities & other_entities
        issue_ents, ident_ents = split_entity_types(shared_ents)

        if shared_sessions:
            if j4 < SAME_SESSION_JACCARD_MIN:
                # Legitimate multi-topic session: same session_key, orthogonal subjects.
                continue
            rank_score = 2.0 + j4 + c4
            if rank_score > best_rank_score:
                best_rank_score = rank_score
                best_block = {
                    "reason_code": "practice_duplicate_session",
                    "matched_target": other_path,
                    "matched_title": str(other.get("title") or ""),
                    "match_scope": str(other.get("scope") or "on_disk"),
                    "shared_session_keys": shared_sessions,
                    "jaccard_4gram": j4,
                    "containment_4gram": c4,
                    "shared_entities": sorted(shared_ents),
                    "hybrid_score": round(max(0.85, j4), 4),
                    "detail": (
                        f"同会话近重复经验卡拦截（已保留 {other_path}，shared_sessions={shared_sessions}，"
                        f"jaccard_4gram={j4:.2f}，overlap={c4:.2f}）"
                    ),
                }
            continue

        # Cross-session near-duplicate check
        dual_gate = j4 >= CROSS_SESSION_DUAL_JACCARD and c4 >= CROSS_SESSION_DUAL_OVERLAP
        fts_hit = shortlist.get(other_path)
        jk_norm = min(j4 / CROSS_SESSION_DUAL_JACCARD, 1.0)
        ck_norm = min(c4 / CROSS_SESSION_DUAL_OVERLAP, 1.0)
        ent_norm = min((len(ident_ents) + (2 if issue_ents else 0)) / 5.0, 1.0)
        if fts_hit is not None:
            fts_rank, fts_bm25 = fts_hit
            bm25_norm = min(fts_bm25 / 120.0, 1.0)
            rank_bonus = 1.0 if fts_rank <= 2 else (0.5 if fts_rank <= 5 else 0.0)
            hybrid_score = (
                round(0.30 * jk_norm + 0.25 * ck_norm + 0.20 * ent_norm + 0.15 * bm25_norm + 0.10 * rank_bonus, 4)
                if (j4 >= 0.06 or c4 >= 0.15)
                else 0.0
            )
        else:
            hybrid_score = (
                round(0.45 * jk_norm + 0.30 * ck_norm + 0.25 * ent_norm, 4)
                if j4 >= 0.08
                else 0.0
            )

        if dual_gate or hybrid_score >= CROSS_SESSION_HYBRID_THRESHOLD:
            rank_score = hybrid_score + j4 + c4
            if rank_score > best_rank_score:
                best_rank_score = rank_score
                best_block = {
                    "reason_code": "practice_near_duplicate",
                    "matched_target": other_path,
                    "matched_title": str(other.get("title") or ""),
                    "match_scope": str(other.get("scope") or "on_disk"),
                    "shared_session_keys": [],
                    "jaccard_4gram": j4,
                    "containment_4gram": c4,
                    "shared_entities": sorted(shared_ents),
                    "hybrid_score": hybrid_score,
                    "detail": (
                        f"跨会话近重复经验卡拦截（已有规范卡 {other_path}，"
                        f"jaccard_4gram={j4:.2f}，overlap={c4:.2f}，score={hybrid_score:.2f}）"
                    ),
                }

    return best_block
