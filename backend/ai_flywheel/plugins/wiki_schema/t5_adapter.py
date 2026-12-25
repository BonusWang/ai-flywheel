"""The card adapters: the T5 practice card, the T5b lite card and the incident card.

A planner proposes a generic draft; the adapters rewrite it into the Wiki's own page
shape. A practice card gets the frontmatter the contract declares and a body whose
sections are filled from the draft's own level-2 sections, each kept whole: a fenced
code block and a table stay with the section they sit in, and no line is cut short.
An incident card keeps the draft's text under the standard section frame and completes
only the metadata the engine can know. Nothing is invented — a section the draft does
not carry says so in one word, never a made-up fact.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import yaml

from ai_flywheel.plugins.wiki_schema.schema import split_frontmatter
from ai_flywheel.plugins.wiki_schema.validator import (
    T5_V5_SECTIONS,
    T5B_MAX_BODY_LINES,
    T5B_SECTIONS,
    _body_lines,
)
from ai_flywheel.core.markdown_utils import (
    fence_closes as _fence_closes,
    fence_open as _fence_open,
    parse_frontmatter,
    trim_blank_lines,
)
from ai_flywheel.core.time_utils import compute_valid_until, shanghai_today_ymd
from ai_flywheel.models import INCIDENT_PAGE_TYPE

if TYPE_CHECKING:
    # Annotations only. `router` imports this module for the incident card, so this module
    # must not import `router` back at run time.
    from ai_flywheel.plugins.wiki_schema.router import RouteDecision

MAX_DESCRIPTION_CHARS = 120
_GENERIC_SUMMARY_RE = re.compile(r"^沉淀来自\s+\S+\s+的协作经验卡$")
_LIST_MARKER_RE = re.compile(r"^(?:[-*•+]|\d+[.、)])\s+")
_TABLE_RULE_RE = re.compile(r"^\|?[\s:|\-]+\|?$")
_HR_RE = re.compile(r"^([-*_=~])\1{2,}$")
_H_ANY_RE = re.compile(r"^#{1,6}\s+")
_H1_RE = re.compile(r"^#\s+(.+?)\s*$")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
# A line of a draft that states when the practice applies; it becomes the card's first summary line.
_TRIGGER_LINE_RE = re.compile(r"^(?:[-*+•]\s+|>\s+)?适用触发\s*[:：]\s*(.+?)\s*$")
_TRIGGER_FRONTMATTER_KEYS = ("applicable_trigger", "trigger", "适用触发")
# The two blockquote lines an older draft carries: its conclusion and its routing verdict.
_CONCLUSION_LINE_RE = re.compile(r"^(?:>\s*)?背景与结论\s*[:：]\s*(.+?)\s*$")
_VERDICT_LINE_RE = re.compile(r"^>\s*分流判定\s*[:：]\s*(.+?)\s*$")
# What a section of a card says when the draft brought nothing for it.
_EMPTY_SECTION_LINE = "- 无"
_FRESHNESS_TIERS = {"volatile", "evolving", "evergreen"}


@dataclass
class DraftLayout:
    """A draft's body as the card adapters read it.

    ``sections`` are the draft's level-2 sections — the heading text and the lines kept
    verbatim, code fences and tables included — and ``preamble`` is what stands before
    the first of them. ``trigger`` and ``conclusion`` are what the draft stated on a line
    of its own (``适用触发：…`` / ``背景与结论：…``): the card's summary reads them instead
    of repeating them in a section. ``verdict`` is the routing tail an older draft carried
    (``> 分流判定：…``), which stays in the card as plain text.
    """

    trigger: str = ""
    conclusion: str = ""
    verdict: str = ""
    preamble: list[str] = field(default_factory=list)
    sections: list[tuple[str, list[str]]] = field(default_factory=list)


def _split_draft_body(raw_body: str) -> DraftLayout:
    """Read a draft's body into its trigger, conclusion and verdict lines, its preamble and its H2 sections.

    Every other line is kept as the draft wrote it: a fenced code block and a table stay
    whole with the section they sit in, and no line is cut short. The draft's own level-1
    title is dropped (the card writes its own); a level-1 heading further down is demoted
    so that the page keeps exactly one H1.
    """
    layout = DraftLayout()
    preamble: list[str] = []
    current = preamble
    started = False  # the first line a draft writes is its own title
    fence_state: tuple[str, int] | None = None
    for raw in (raw_body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if fence_state is not None:
            if _fence_closes(raw.rstrip(), fence_state[0], fence_state[1]):
                fence_state = None
                current.append(raw.rstrip())
            else:
                current.append(raw)
            started = True
            continue
        line = raw.rstrip()
        opened = _fence_open(line)
        if opened is not None:
            fence_state = opened
            current.append(line)
            started = True
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            level, text = len(heading.group(1)), heading.group(2).strip()
            if level == 2:
                current = []
                layout.sections.append((text, current))
                started = True
                continue
            if level == 1:
                if not started:
                    started = True
                    continue
                line = f"### {text}"
        else:
            trigger = _TRIGGER_LINE_RE.match(line)
            if trigger:
                layout.trigger = layout.trigger or trigger.group(1).strip()
                started = True
                continue
            conclusion = _CONCLUSION_LINE_RE.match(line)
            if conclusion:
                layout.conclusion = layout.conclusion or conclusion.group(1).strip()
                started = True
                continue
            verdict = _VERDICT_LINE_RE.match(line)
            if verdict:
                layout.verdict = layout.verdict or verdict.group(1).strip()
                started = True
                continue
        if line.strip():
            started = True
        current.append(line)
    layout.preamble = trim_blank_lines(preamble)
    layout.sections = [(name, trim_blank_lines(lines)) for name, lines in layout.sections]
    return layout


def _section_name(heading: str) -> str:
    """A heading without its parenthetical, lower-cased: the name its bucket is read from."""
    return re.split(r"[（(]", heading, maxsplit=1)[0].strip().lower()


def _bucket_for_heading(heading: str, mapping: tuple[tuple[tuple[str, ...], str], ...]) -> str:
    for keywords, bucket in mapping:
        if any(keyword in _section_name(heading) for keyword in keywords):
            return bucket
    return ""


# The buckets of the v5 practice card, in the order of its sections. A draft section the
# mapping does not name belongs with the facts and boundaries, under its own heading.
_PRACTICE_BUCKETS = ("actions", "red_lines", "facts", "evidence")
# How a draft's level-2 heading names a bucket (keywords matched in order).
_PRACTICE_HEADINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("证据指针", "证据", "来源", "参考"), "evidence"),
    (("分歧与反例", "分歧", "反例"), "facts"),
    (("避坑红线", "错误示范", "异常与根因线索", "根因线索", "异常", "坑", "红线"), "red_lines"),
    (("适用前提与失效条件", "适用前提", "适用范围", "前提", "边界", "失效条件"), "facts"),
    (("可执行做法", "好流程", "复用建议", "复用", "建议", "做法", "步骤", "流程"), "actions"),
    (("关键事实与边界", "关键事项", "事实回顾", "事实", "遗留与待办", "遗留", "待办"), "facts"),
)
# The buckets of the lite card, in the order of its sections.
_LITE_BUCKETS = ("conclusion", "scope", "source")
_LITE_HEADINGS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("来源", "证据指针", "证据", "参考"), "source"),
    (("适用范围", "适用前提", "前提", "环境", "边界", "失效条件", "限制"), "scope"),
    (
        ("结论", "要点", "关键事实", "事实", "可执行做法", "好流程", "做法", "步骤", "命令", "复用建议", "建议"),
        "conclusion",
    ),
)


def _bucket_blocks(
    layout: DraftLayout,
    mapping: tuple[tuple[tuple[str, ...], str], ...],
    buckets: tuple[str, ...],
    default: str,
) -> dict[str, list[tuple[str, list[str]]]]:
    """The draft's blocks per bucket: ``(heading, lines)``, the preamble first under ``default``."""
    blocks: dict[str, list[tuple[str, list[str]]]] = {name: [] for name in buckets}
    if layout.preamble:
        blocks[default].append(("", layout.preamble))
    for heading, lines in layout.sections:
        if not lines:
            continue
        blocks[_bucket_for_heading(heading, mapping) or default].append((heading, lines))
    return blocks


def _squeeze_blank_lines(lines: list[str]) -> list[str]:
    squeezed: list[str] = []
    fence_state: tuple[str, int] | None = None
    for line in lines:
        if fence_state is not None:
            if _fence_closes(line.rstrip(), fence_state[0], fence_state[1]):
                fence_state = None
            squeezed.append(line)
            continue
        opened = _fence_open(line.rstrip())
        if opened is not None:
            fence_state = opened
            squeezed.append(line)
            continue
        if not line.strip() and squeezed and not squeezed[-1].strip():
            continue
        squeezed.append(line)
    return squeezed


def _render_blocks(blocks: list[tuple[str, list[str]]], section_name: str) -> list[str]:
    """The lines of one card section: every block whole, a block's own heading kept as H3
    when it is not the section's name, one blank line between blocks."""
    rendered: list[str] = []
    for heading, lines in blocks:
        if rendered:
            rendered.append("")
        if heading and _section_name(heading) != section_name.lower():
            rendered += [f"### {heading}", ""]
        rendered += _squeeze_blank_lines(lines)
    return rendered


def _render_lite_blocks(blocks: list[tuple[str, list[str]]]) -> list[str]:
    """The lines of one T5b section: every block whole, its heading left out.

    A lite card has a 20-line budget. A draft sub-heading stays out of the rendered
    body; the points it grouped are kept in order and one blank line separates blocks.
    """
    rendered: list[str] = []
    for _heading, lines in blocks:
        squeezed = _squeeze_blank_lines(lines)
        if not squeezed:
            continue
        if rendered:
            rendered.append("")
        rendered += squeezed
    return rendered


def _first_statement(layout: DraftLayout) -> str:
    """The first real sentence of the draft, in the order a reader looks for one: what went
    wrong, what was found, what to do."""
    blocks = _bucket_blocks(layout, _PRACTICE_HEADINGS, _PRACTICE_BUCKETS, "actions")
    for bucket in ("red_lines", "facts", "actions"):
        for _heading, lines in blocks[bucket]:
            for line in lines:
                stripped = line.strip()
                if not stripped or _H_ANY_RE.match(stripped) or _FENCE_RE.match(stripped):
                    continue
                if stripped.startswith("|") or _TABLE_RULE_RE.match(stripped) or _HR_RE.match(stripped):
                    continue
                text = _LIST_MARKER_RE.sub("", stripped.lstrip(">").strip()).strip()
                if text:
                    return text
    return ""


def _draft_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, list):
        return [str(t).strip() for t in raw_tags if str(t).strip()][:6]
    if isinstance(raw_tags, str) and raw_tags.strip():
        return [t.strip() for t in re.split(r"[,，\s]+", raw_tags) if t.strip()][:6]
    return []


def _card_description(summary: str, layout: DraftLayout, fallback: str) -> str:
    """Retrieval line of the card: a real draft statement, never the generic sediment stub."""
    text = re.sub(r"\s+", " ", summary or "").strip()
    if not text or _GENERIC_SUMMARY_RE.match(text):
        text = layout.conclusion or _first_statement(layout) or fallback
    return text[:MAX_DESCRIPTION_CHARS]


def _practice_card_body(clean_title: str, description: str, layout: DraftLayout, sources_list: list[str]) -> str:
    """T5 body: the draft's sections, each kept whole, under the four v5 sections. Nothing is invented."""
    blocks = _bucket_blocks(layout, _PRACTICE_HEADINGS, _PRACTICE_BUCKETS, "actions")
    parts = [f"# {clean_title}", ""]
    if layout.trigger:
        parts.append(f"> 适用触发：{layout.trigger}")
    parts += [f"> 一句话结论：{description}", ""]
    for bucket, name in zip(_PRACTICE_BUCKETS, T5_V5_SECTIONS):
        parts += [f"## {name}", ""]
        rendered = _render_blocks(blocks[bucket], name)
        if bucket == "evidence":
            if rendered:
                parts += [*rendered, ""]
            rendered_text = "\n".join(rendered)
            parts += [f"- `{source}`" for source in sources_list if source not in rendered_text]
        else:
            parts += rendered or [_EMPTY_SECTION_LINE]
        parts.append("")
    if layout.verdict:
        parts += [f"分流判定：{layout.verdict}", ""]
    return "\n".join(parts)


def _practice_lite_body(clean_title: str, description: str, layout: DraftLayout, sources_list: list[str]) -> str:
    """T5b body: one point in three short sections, with no background and no routing tail."""
    blocks = _bucket_blocks(layout, _LITE_HEADINGS, _LITE_BUCKETS, "conclusion")
    parts = [f"# {clean_title}", "", f"## {T5B_SECTIONS[0]}", ""]
    parts += _render_lite_blocks(blocks["conclusion"]) or [f"- {description}"]
    parts += ["", f"## {T5B_SECTIONS[1]}", ""]
    scope = _render_lite_blocks(blocks["scope"])
    if layout.trigger:
        scope = [f"- 适用触发：{layout.trigger}", *([""] if scope else []), *scope]
    parts += scope or [_EMPTY_SECTION_LINE]
    parts += ["", f"## {T5B_SECTIONS[2]}", ""]
    source = _render_lite_blocks(blocks["source"])
    if source:
        parts += [*source, ""]
    source_text = "\n".join(source)
    parts += [f"- `{item}`" for item in sources_list if item not in source_text]
    parts.append("")
    return "\n".join(parts)


# Landing profiles of the adapter: page type -> body mapper for a generic draft. A schema page
# type is offered to the planner only when it is declared here (and see `routable_page_types`).
# The order is the order of the offered types: the evidence fallback picks the first.
# The incident card is not registered here on purpose: registering it would offer the incident
# ledger for every Wiki that declares the page type, open sink prefixes or not. It is built by
# `build_incident_card` and offered only while the sink may write into the ledger.
_CARD_BODY_MAPPERS: dict[str, Any] = {
    "project-practice-note": _practice_card_body,
    "project-practice-lite": _practice_lite_body,
}


def normalize_planned_document(
    *,
    route: RouteDecision,
    relative_path: str,
    title: str,
    summary: str,
    content: str,
    projects_root_rel: str,
    source_sessions: list[str] | None = None,
) -> tuple[str, str] | None:
    """Adapt a generic P03 knowledge_doc into a schema-compliant Wiki page (a T5 practice card or a T5b lite card).

    When a T5b lite card (``project-practice-lite``) renders past ``T5B_MAX_BODY_LINES``
    using the validator's own body-line count, it is automatically promoted to a T5 v5
    practice card (``project-practice-note``) so P04 never fails on ``BODY_TOO_LONG``.

    Returns the ``(relative_path, markdown)`` to write, or ``None`` when the document is not
    routed: an unattributed or contradicted card is never written.
    """
    chosen = route.project
    mapper = _CARD_BODY_MAPPERS.get(route.page_type)
    if chosen is None or mapper is None:
        return None

    today_str = shanghai_today_ymd()
    clean_title = re.sub(r"[\r\n]+", " ", (title or "协作实战经验卡")).strip()[:64] or "协作实战经验卡"
    file_slug = re.sub(r"[^a-zA-Z0-9一-鿿]+", "-", clean_title).strip("-").lower()[:40] or "practice-note"
    rec_slug = re.sub(r"[^a-z0-9]+", "-", clean_title.lower()).strip("-")[:24]
    if len(rec_slug) < 6:
        # CJK-dominant titles collapse to a tiny ASCII slug; add a title digest to keep record_id unique
        digest = hashlib.sha1(clean_title.encode("utf-8")).hexdigest()[:8]
        rec_slug = f"{rec_slug}-{digest}" if rec_slug else f"card-{digest}"
    record_id = f"{today_str}-{rec_slug}"
    target_rel = f"{projects_root_rel}/{chosen['dir_name']}/实战笔记/{today_str}-{file_slug}.md"

    draft_fm, raw_body = parse_frontmatter(content or "")
    layout = _split_draft_body(raw_body)
    if not layout.trigger:
        layout.trigger = next(
            (
                str(draft_fm.get(key)).strip()
                for key in _TRIGGER_FRONTMATTER_KEYS
                if str(draft_fm.get(key) or "").strip()
            ),
            "",
        )
    description = _card_description(summary, layout, clean_title)
    sources_list = [f"ai-flywheel session: {sk}" for sk in (source_sessions or []) if sk][:5]
    if not sources_list:
        sources_list = [f"ai-flywheel batch {today_str}"]
    tier = str(draft_fm.get("freshness_tier") or "evolving").strip().lower()
    if tier not in _FRESHNESS_TIERS:
        tier = "evolving"

    page_type = route.page_type
    body = mapper(clean_title, description, layout, sources_list)
    if page_type == "project-practice-lite" and len(_body_lines(body)) > T5B_MAX_BODY_LINES:
        page_type = "project-practice-note"
        body = _practice_card_body(clean_title, description, layout, sources_list)

    fm_obj = {
        "title": clean_title,
        "description": description,
        "type": page_type,
        "project_id": chosen["project_id"],
        "record_id": record_id,
        "event_date": today_str,
        "load_policy": "on_demand",
        "default_load": False,
        "created": today_str,
        "updated": today_str,
        "status": "active",
        "freshness_tier": tier,
        "last_verified": today_str,
        "valid_until": compute_valid_until(tier, today_str),
        # The draft's own tags; with none the project is the one tag that means something.
        "tags": _draft_tags(draft_fm.get("tags")) or [str(chosen["project_id"])],
        "sources": sources_list,
    }
    fm_yaml = yaml.safe_dump(fm_obj, allow_unicode=True, sort_keys=False, width=1000).strip()
    return target_rel, f"---\n{fm_yaml}\n---\n\n{body}"


# ---------------- the incident card ----------------

# The sections of an incident card, in their canonical order: the standard section frame.
INCIDENT_SECTIONS: tuple[str, ...] = ("定性", "事实核验", "根因", "治本规则", "证据指针")
# The one line a section the draft left empty carries. It says that the draft recorded
# nothing here; it is a gap the next reader fills, never a statement about the incident.
INCIDENT_EMPTY_SECTION = "（本次审查未记录这一节，待补充。）"
INCIDENT_TITLE_LIMIT = 120  # characters kept in an incident card's title
INCIDENT_DESCRIPTION_LIMIT = 200  # the contract's comfort limit for a non-practice description
# Frontmatter an incident draft may state and the card keeps: what the incident was, how
# fresh the card is, and the rule it promoted.
INCIDENT_KEPT_FIELDS: tuple[str, ...] = (
    "severity",
    "tags",
    "freshness_tier",
    "last_verified",
    "valid_until",
    "promoted_rule_id",
)
# How a draft's level-2 heading names a section of the frame (keywords matched in order).
_INCIDENT_SECTION_KEYWORDS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("定性",), "定性"),
    (("事实核验", "事实", "核验"), "事实核验"),
    (("根因", "根本原因", "原因"), "根因"),
    (("治本规则", "治本", "修复规则", "改进规则"), "治本规则"),
    (("证据指针", "证据", "参考"), "证据指针"),
)


def _kept_field_value(name: str, value: Any) -> Any:
    """A kept frontmatter value in the shape a page is read with: tags as a list of strings,
    dates and identifiers as text, anything else as the draft wrote it."""
    if name == "tags":
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        return [item.strip() for item in re.split(r"[,，\s]+", str(value)) if item.strip()]
    if isinstance(value, str):
        return value.strip()
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)


def _incident_draft_layout(
    body: str,
) -> tuple[str, list[str], dict[str, list[str]], list[tuple[str, list[str]]]]:
    """``(title line, preamble, frame sections, other sections)`` of an incident draft's body.

    A level-2 heading opens a section: one of the frame's when its name says so (a
    parenthetical suffix is ignored), else a section of the draft's own, kept as it was
    named. The lines before the first heading are the preamble. A level-1 heading is
    dropped (the page has exactly one, and it is written from the title; the first one's
    text is returned as the title line), a code fence stays whole with the section it
    sits in, and every other line is kept as the draft wrote it.
    """
    title_line = ""
    preamble: list[str] = []
    sections: dict[str, list[str]] = {name: [] for name in INCIDENT_SECTIONS}
    others: list[tuple[str, list[str]]] = []
    current = preamble
    fenced = False
    for raw in (body or "").replace("\r\n", "\n").split("\n"):
        stripped = raw.strip()
        if stripped[:3] in {"```", "~~~"}:
            fenced = not fenced
            current.append(raw.rstrip())
            continue
        if not fenced:
            heading = _H1_RE.match(raw)
            if heading:
                title_line = title_line or heading.group(1).strip()
                continue
            heading = _H2_RE.match(raw)
            if heading:
                name = re.split(r"[（(]", heading.group(1), maxsplit=1)[0].strip()
                frame_section = next(
                    (
                        section
                        for keywords, section in _INCIDENT_SECTION_KEYWORDS
                        if any(keyword in name for keyword in keywords)
                    ),
                    None,
                )
                if frame_section is not None:
                    current = sections[frame_section]
                else:
                    current = []
                    others.append((heading.group(1).strip(), current))
                continue
        current.append(raw.rstrip())
    return (
        title_line,
        trim_blank_lines(preamble),
        {name: trim_blank_lines(lines) for name, lines in sections.items()},
        [(name, trim_blank_lines(lines)) for name, lines in others],
    )


def _incident_draft_frontmatter(fm_text: str | None) -> tuple[dict[str, Any], str]:
    """``(the draft's frontmatter, a problem)``: a mapping, or why it cannot be read."""
    if fm_text is None:
        return {}, ""
    try:
        loaded = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        return {}, f"草稿的 frontmatter 无法解析：{str(exc).splitlines()[0] if str(exc) else 'YAML 错误'}"
    if not isinstance(loaded, dict):
        return {}, "草稿的 frontmatter 不是一个映射"
    return {str(key).strip() or key: value for key, value in loaded.items()}, ""


def build_incident_card(
    *,
    title: str,
    summary: str,
    content: str,
    required_fields: list[str] | tuple[str, ...],
    allowed_status: list[str] | tuple[str, ...],
    load_policy: str,
    today: str,
    source_sessions: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Assemble a page of the Wiki's incident ledger from the planner's draft.

    The draft supplies everything the card says: its frontmatter values and its text. The
    engine supplies only what it can know — the page type, the title when the draft has
    none, the plan's summary as the description, the day, the sessions the card came from
    and what the contract prescribes for every such page (the status a new page starts
    with, the load policy the page type declares). A field the contract requires and
    neither the draft nor the engine can state is left out and reported: it is never
    invented here.

    The frontmatter the draft states is kept where the draft put it, ``INCIDENT_KEPT_FIELDS``
    included: only their shape is normalised (tags as a list of strings, dates and
    identifiers as text), never their value.

    The body is the draft's own text under the standard section frame: the five sections
    in their canonical order, a section the draft did not write carrying the one line that
    says so, and a section of the draft's own kept after them. Building a card again from
    a card this built changes nothing.

    Returns ``(page, problems)``; with problems the page is empty.
    """
    fm_text, raw_body = split_frontmatter(content or "")
    draft, problem = _incident_draft_frontmatter(fm_text)
    if problem:
        return "", [problem]
    title_line, preamble, sections, others = _incident_draft_layout(raw_body)
    named = next(
        (str(value) for value in (draft.get("title"), title_line, title) if str(value or "").strip()),
        "",
    )
    page_title = re.sub(r"[\r\n]+", " ", named).strip()[:INCIDENT_TITLE_LIMIT] or "协作事故卡"

    frontmatter: dict[str, Any] = dict(draft)
    for name in INCIDENT_KEPT_FIELDS:
        if name in frontmatter:
            frontmatter[name] = _kept_field_value(name, frontmatter[name])
    frontmatter["title"] = page_title
    frontmatter["type"] = INCIDENT_PAGE_TYPE
    if not str(frontmatter.get("description") or "").strip():
        frontmatter["description"] = " ".join(str(summary or "").split())[:INCIDENT_DESCRIPTION_LIMIT] or page_title
    if not frontmatter.get("created"):
        frontmatter["created"] = today
    if not frontmatter.get("updated"):
        frontmatter["updated"] = today
    statuses = [str(value) for value in (allowed_status or [])]
    if not frontmatter.get("status") and (not statuses or "active" in statuses):
        # `active` only when the contract lets a new incident page carry it.
        frontmatter["status"] = "active"
    if not frontmatter.get("load_policy") and load_policy:
        frontmatter["load_policy"] = load_policy
    session_markers = [f"ai-flywheel session: {key}" for key in (source_sessions or []) if str(key).strip()]
    raw_sources = frontmatter.get("sources")
    if isinstance(raw_sources, list):
        merged_sources = [s for s in raw_sources if str(s or "").strip()]
    elif raw_sources and str(raw_sources).strip():
        merged_sources = [str(raw_sources).strip()]
    else:
        merged_sources = []
    seen_markers = {re.sub(r"\s+", " ", str(item)).strip().lower() for item in merged_sources}
    for marker in session_markers:
        norm = re.sub(r"\s+", " ", marker).strip().lower()
        if norm not in seen_markers:
            merged_sources.append(marker)
            seen_markers.add(norm)
    if merged_sources:
        frontmatter["sources"] = merged_sources
    else:
        frontmatter["sources"] = [f"ai-flywheel batch {today}"]
    missing = [name for name in required_fields if frontmatter.get(name) in (None, "", [])]
    if missing:
        return "", [f"契约要求字段 {'、'.join(missing)}，草稿未给出，引擎不代填"]
    if not preamble and not others and not any(sections.values()):
        return "", ["草稿没有事故内容：标准小节均为空"]

    page_lines = [f"# {page_title}", ""]
    if preamble:
        page_lines += [*preamble, ""]
    for name in INCIDENT_SECTIONS:
        page_lines += [f"## {name}", "", *(sections[name] or [INCIDENT_EMPTY_SECTION]), ""]
    for name, lines in others:
        page_lines += [f"## {name}", "", *(lines or [INCIDENT_EMPTY_SECTION]), ""]
    fm_yaml = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False, width=1000).strip()
    return f"---\n{fm_yaml}\n---\n\n" + "\n".join(page_lines).rstrip("\n") + "\n", []
