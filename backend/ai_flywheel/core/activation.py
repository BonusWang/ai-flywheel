from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.runners.contracts import (
    concrete_check_items,
    observation_promotion_missing_fields,
)
from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.experience_feedback import shadow_ranking
from ai_flywheel.core.markdown_utils import parse_frontmatter_file
from ai_flywheel.core.policies import PolicyEngine
from ai_flywheel.core.privacy import sanitize_and_check_secrets
from ai_flywheel.models import (
    CreateRuleRequest,
    OutcomeOrigin,
    OutcomeRecord,
    PreflightRequest,
    PreflightResponse,
    RuleRecord,
    RuleStatus,
)
from ai_flywheel.storage.db import FlywheelDB
from ai_flywheel.storage.db.schema import extract_preflight_signal_terms
from ai_flywheel.storage.fs_store import ImmutableFileStore, canonical_hash

#: The one prefix a promoted rule title carries.
RULE_TITLE_PREFIX = "避坑规则："
_RULE_TITLE_PREFIX_RE = re.compile(r"^(?:避坑规则\s*[:：]\s*)+")

#: Punctuation, whitespace and hyphens: the structural breaks of a title.
_PHRASE_BREAK_RE = re.compile(
    r"[\s,，。.;；:：、/\\|()（）\[\]【】<>《》\"'“”‘’!?！？·~`@#$%^&*+=\-]+"
)
#: Connectors that glue two clauses together. Splitting on them (longest first)
#: yields phrases a task text can actually contain, never fixed-width slices.
_PHRASE_CONNECTOR_RE = re.compile(
    "导致|引发|禁止|必须|但|而|却|的|与|和|或|及|被|把|将|未|不|须"
)
_PHRASE_STOPWORDS = frozenset(
    {
        "导致", "引发", "禁止", "必须", "但", "而", "却", "的", "与", "和",
        "或", "及", "被", "把", "将", "未", "不", "须",
    }
)
_CJK_RE = re.compile(r"[一-鿿]")
_LATIN_TOKEN_RE = re.compile(r"[a-z0-9]+")
_PHRASE_MIN_LEN = 2
_PHRASE_MAX_LEN = 12
_PHRASE_MAX_COUNT = 5


def derive_phrase_triggers(title: str, *, limit: int = _PHRASE_MAX_COUNT) -> list[str]:
    """Split a title into clean trigger phrases.

    Breaks on punctuation / whitespace / hyphens and on clause connectors, then
    drops fragments shorter than 2 or longer than 12 characters, pure digits and
    bare connectors. What survives is de-duplicated and the most specific
    (longest) phrases win, so a rule is triggered by a phrase a task can really
    contain instead of a fixed-width slice of a sentence.
    """
    text = _RULE_TITLE_PREFIX_RE.sub("", str(title or "").strip()).lower()
    phrases: list[str] = []
    for chunk in _PHRASE_BREAK_RE.split(text):
        for piece in _PHRASE_CONNECTOR_RE.split(chunk):
            phrase = piece.strip("-_")
            if not phrase or phrase in _PHRASE_STOPWORDS or phrase.isdigit():
                continue
            if not (_PHRASE_MIN_LEN <= len(phrase) <= _PHRASE_MAX_LEN):
                continue
            if _CJK_RE.search(phrase) is None and _LATIN_TOKEN_RE.fullmatch(phrase) is None:
                continue
            if phrase not in phrases:
                phrases.append(phrase)
    # ``sorted`` is stable: equal-length phrases keep their first-seen order.
    return sorted(phrases, key=len, reverse=True)[:limit]


#: How much of a newly injected rule the compact context spells out. A receipt records
#: exactly these lists: a later review judges a session against what it was shown.
SHOWN_CHECK_LIMIT = 3
SHOWN_FORBIDDEN_ROUTE_LIMIT = 2

#: The parts of a rule a session is told about, and so the parts a review judges it on.
_RULE_CONTENT_FIELDS = ("title", "checklist", "forbidden_routes")


def rule_content_version(rule: RuleRecord | dict[str, Any]) -> str:
    """A short fingerprint of what a rule says: its title, must-checks and forbidden routes.

    Two rules with the same fingerprint read the same to a session. A rule revised in
    any of the three gets another one, whatever its integer ``version`` says: that one is
    bumped by a revision through the engine, not by every write to the record. A
    preflight receipt stores it for each rule it injects, so a later review can tell
    whether the session saw the rule as it reads now.
    """
    if isinstance(rule, RuleRecord):
        content = {field: getattr(rule, field) for field in _RULE_CONTENT_FIELDS}
    else:
        content = {
            field: (
                [str(item) for item in rule.get(field)]  # type: ignore[union-attr]
                if isinstance(rule.get(field), list)
                else str(rule.get(field) or "")
            )
            for field in _RULE_CONTENT_FIELDS
        }
    return canonical_hash(content)[:12]


class ObservationPromotionError(ValueError):
    """An observation that has not established enough to become a rule.

    ``missing_fields`` names what is missing, in this order: ``truth`` when the
    observation states no check that can be run, ``thinking_root_cause`` when its root
    cause is still to be investigated or only a generic sentence. The observation stays
    ``observing`` and no rule is registered.
    """

    code = "observation_not_promotable"

    def __init__(self, obs_id: str, missing_fields: list[str]) -> None:
        self.obs_id = obs_id
        self.missing_fields = list(missing_fields)
        labels = {
            "truth": "可核对的检查项（事实沉淀）",
            "thinking_root_cause": "具体的根因",
        }
        super().__init__(
            "错题观察还没有沉淀到可以升级为规则的程度，缺少："
            + "、".join(labels.get(field, field) for field in self.missing_fields)
            + "。请先补全观察：根因待查或只有通用表述的观察不会生成规则"
        )


#: How long the rules `match_rules` read may serve the calls that follow without going back
#: to the store. A write made through this store drops them at once (`FlywheelDB.rules_generation`).
#: A write made by another process on the same SQLite file — a stdio MCP server next to the
#: serve process — is picked up within this bound, where a fresh read on every call picked it
#: up at once.
ACTIVE_RULES_CACHE_TTL_SECONDS = 5.0


#: High-frequency generic tokens that must not trigger speculative skill suggestions on their own.
_SKILL_DESC_STOPWORDS: frozenset[str] = frozenset(
    {
        "agent", "agents", "skill", "skills", "cli", "mcp", "git", "use", "used", "using",
        "when", "where", "what", "which", "that", "this", "these", "those", "from", "into",
        "about", "over", "under", "before", "after", "while", "until", "only", "also", "just",
        "more", "most", "some", "each", "every", "other", "same", "such", "than", "then",
        "them", "they", "their", "there", "here", "your", "you", "our", "own", "its",
        "can", "may", "will", "should", "must", "need", "needs", "want", "wants", "asks",
        "ask", "make", "makes", "made", "take", "takes", "give", "gives", "work", "works",
        "start", "starting", "done", "keep", "help", "helps", "new", "good", "best", "all",
        "any", "not", "but", "are", "was", "were", "has", "have", "had", "been", "does",
        "did", "how", "why", "who", "the", "for", "and", "with", "user", "task", "code",
        "file", "files", "data", "json", "html", "api", "run", "check", "read", "write",
        "tool", "tools", "document", "documents", "writing", "creating", "editing",
        "modifying", "update", "updating", "change", "changes", "request", "confirm",
        "understanding", "acting", "words", "goals", "scope", "intent", "align", "guide",
        "reference", "system", "project", "based", "local", "default", "output", "input",
        "value", "list", "info", "report", "status", "result", "results", "state", "mode",
        "type", "name", "path", "line", "lines", "text", "step", "steps",
        "执行", "验证", "确认", "任务", "问题", "输出", "处理", "分析", "查看", "检查",
        "修改", "优化", "配置", "开发", "测试", "项目", "仓库", "文件", "目录", "内容",
        "信息", "结果", "方案", "流程", "规范", "工具", "默认", "必须", "用于", "使用",
        "支持", "通过", "复测", "验收", "独立", "需要", "进行", "或者", "以及", "所有",
        "相关", "对应", "当前", "目标", "实际", "真实", "本地", "普通", "日常", "通用",
        "触发", "场景", "适用于", "适用", "操作", "方式", "说明", "功能", "阶段", "步骤",
        "服务", "环境", "数据", "异常", "版本", "原因", "明确", "授权", "核验", "页面",
    }
)
_SKILL_DESC_SENTENCE_SPLIT_RE = re.compile(r"[。！？!\n]+|(?<=[a-z0-9])\.\s+", re.IGNORECASE)
_SKILL_DESC_NEGATIVE_RE = re.compile(
    r"(?:^|[\s;；,，])(?:不触发(?:场景)?|不适用于|不用于|勿用于|不要用于|非适用|"
    r"do\s+not\s+use|don['’]t\s+use|not\s+for\b|skip\s+(?:when|for|ordinary))",
    re.IGNORECASE,
)
_SKILL_DESC_TRIGGER_CLAUSE_RE = re.compile(
    r"(?:触发(?:词|场景)?|适用(?:于|场景)?|use\s+when|trigger(?:s|ed)?\s*(?:on|by)?)\s*[:：]\s*([^。；;\n]+)",
    re.IGNORECASE,
)
_SKILL_DESC_SPLIT_RE = re.compile(
    r"[\s,，。;；:：、/\\|()（）\[\]【】<>《》\"'“”‘’·•—–]+"
)
_SKILL_CJK_CONNECTOR_RE = re.compile(
    "的|与|和|或|及|等|并|在|对|为|按|从|将|把|被|由|于|中|内|里|时|仅|只|可|已|未|须|需|含|带|先|再|当|该|本|此|各|每|是|作|成|到|向|给|前|后|用"
)
_DOTTED_OR_HYPHEN_ID_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)+")
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_RUN_RE = re.compile(r"[a-z0-9]+(?:[._-][a-z0-9]+)*")
#: Explicit cues that a fast-tier prompt actually wants knowledge/precedent retrieval.
_EXPLICIT_KNOWLEDGE_RE = re.compile(
    r"(?:wiki|知识库|先例|复盘|沉淀|事故|规范|约定|口径|状态机|表结构|拓扑|服务卡|历史记录|我们之前|有没有记录)",
    re.IGNORECASE,
)
#: Concrete code/schema/ticket identifiers that warrant read-only FTS5 lookup
#: even in fast mode when scoped to a concrete (non-generic) project.
#: Uses explicit ASCII boundaries instead of ``\b`` because Python treats CJK
#: characters as ``\w``, which would otherwise miss CJK-adjacent identifiers
#: like ``查一下batch_queue状态`` or ``MANAGE降级READONLY``.
_STRUCTURED_LOOKUP_RE = re.compile(
    r"(?:"
    r"(?<![A-Za-z0-9_])[a-zA-Z][a-zA-Z0-9]*_[a-zA-Z0-9_]+(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_-])[a-zA-Z][a-zA-Z0-9]*-[a-zA-Z0-9-]+(?![A-Za-z0-9_-])"
    r"|(?<![A-Za-z0-9_])(?:[a-z]+[A-Z][a-zA-Z0-9]*|[A-Z][a-z]+[A-Z][a-zA-Z0-9]*)(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_-])[A-Z]{2,}-[A-Z0-9]+(?:-[A-Z0-9]+)*(?![A-Za-z0-9_-])"
    r"|(?:问题|任务|缺陷|需求|工单)\s*#?\d{2,}"
    r"|(?<![A-Za-z0-9_])(?:issue|ticket|bug|pr)\s*#\d+(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9_])P\d{2}(?![A-Za-z0-9_])"
    r")"
)
_TECH_ASCII_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]{3,}(?![A-Za-z0-9_])")
_ASCII_WORD_RE = re.compile(r"^[a-z0-9._-]+$")
#: Continuation prompts at or below this length with no rules/knowledge cue stay silent.
_SHORT_FOLLOWUP_MAX_CHARS = 30


_REPLY_OPEN = "<send_user_message_question_reply>"
_REPLY_CLOSE = "</send_user_message_question_reply>"
_REVIEW_ROLE = re.compile(r"独立审[核查]|审核员|审查员|盲审|\bread[ -]only reviewer\b", re.I)
_REVIEW_TASK = re.compile(r"复审|复核|审[查核阅计]|评审|\bre-?review\b", re.I)
_READ_ONLY = re.compile(r"只读|不(?:得|要)?(?:改动|修改|写入)|\bread[ -]only\b", re.I)
_REVIEW_LOOKUP = re.compile(
    r"(?:查阅|检索|查找|调取|参考|查一下|读取|查询|(?<![审检排])查|对照|根据|依据|look up|search|consult|read)"
    r".{0,16}(?:wiki|知识|先例|历史记录|文档|规范|约定|口径|资料|复盘|案例|precedent)"
    r"|(?:wiki|知识库|先例|历史记录).{0,8}(?:检索|查询|查找|有没有)"
    r"|(?:有没有|是否有|有无).{0,8}(?:先例|历史记录)",
    re.I,
)


def _selection_text(task: str) -> str:
    """Only a client reply envelope can replace a prompt with selected answers."""
    value = task.strip()
    if not value.startswith(_REPLY_OPEN):
        return task
    body = value[len(_REPLY_OPEN):].lstrip()
    try:
        items, end = json.JSONDecoder().raw_decode(body)
    except (ValueError, RecursionError):
        return task
    tail = body[end:].lstrip()
    if not tail.startswith(_REPLY_CLOSE) or not isinstance(items, list) or not items:
        return task
    answers = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("answer"), str):
            return task
        answers.append(item["answer"].strip())
    answers.append(tail[len(_REPLY_CLOSE):].strip())
    return "\n".join(filter(None, answers))


def _focused_review(task: str) -> bool:
    """A review role can request knowledge explicitly, even in a follow-up."""
    return bool(_REVIEW_ROLE.search(task) or (_READ_ONLY.search(task) and _REVIEW_TASK.search(task)))


def _review_requests_knowledge(task: str) -> bool:
    """A quoted instruction in the material under review is not a lookup request."""
    fence = ""
    for line in task.splitlines():
        line = line.strip()
        if fence:
            if line.startswith(fence):
                fence = ""
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
            continue
        if line.startswith((">", "|")) or re.match(r"^L?\d+\s*[:|]", line):
            continue
        if re.search(r"(?:原文|引文|示例|文档提到|材料提到)\s*[：:]", line):
            continue
        for clause in re.split(r"[，。；！？,;!?]|但是?", line):
            match = _REVIEW_LOOKUP.search(clause)
            if not match or re.search(r"(?:查阅|参考|读取)过的", match.group()):
                continue
            if re.search(r"不要|不用|无需|不必|不得|不$|禁止|严禁|跳过|排除|do not|don't|without",
                         clause[:match.start()], re.I):
                continue
            return True
    return False


def _has_project_lookup_signal(task: str, project: str) -> bool:
    """Return True when a fast-tier prompt under a concrete project carries
    structured technical identifiers (table/service/class/ticket IDs) rather
    than generic conversational chatter.
    """
    proj = (project or "").strip().lower()
    if not proj or proj == "generic":
        return False
    if _STRUCTURED_LOOKUP_RE.search(task):
        return True
    tech_tokens = {
        tok.lower()
        for tok in _TECH_ASCII_TOKEN_RE.findall(task)
        if tok.lower() not in _SKILL_DESC_STOPWORDS
    }
    return len(tech_tokens) >= 2


def _token_matches_task(token: str, lower_task: str) -> bool:
    if not token:
        return False
    if _ASCII_WORD_RE.fullmatch(token):
        return re.search(rf"(?<![a-z0-9_]){re.escape(token)}(?![a-z0-9_])", lower_task) is not None
    return token in lower_task


def _tokenize_skill_span(span: str, *, limit: int) -> list[str]:
    """Extract clean ASCII and CJK tokens from a positive skill description span."""
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        if not tok or tok in seen or tok in _SKILL_DESC_STOPWORDS or tok.isdigit():
            return
        if _ASCII_WORD_RE.fullmatch(tok) and len(tok) < 3:
            return
        if len(tok) < 2:
            return
        seen.add(tok)
        tokens.append(tok)

    # 1. Preserve dotted/hyphenated identifiers (e.g. `skill.md`, `agents.md`, `write-set`)
    for ident in _DOTTED_OR_HYPHEN_ID_RE.findall(span):
        if len(ident) >= 4:
            _add(ident)
            if len(tokens) >= limit:
                return tokens

    # 2. Split on punctuation/whitespace and separate ASCII & CJK runs
    for piece in _SKILL_DESC_SPLIT_RE.split(span):
        if not piece:
            continue
        for asc in _ASCII_RUN_RE.findall(piece):
            if len(asc) >= 3:
                _add(asc)
                if len(tokens) >= limit:
                    return tokens
        for cjk in _CJK_RUN_RE.findall(piece):
            for sub in _SKILL_CJK_CONNECTOR_RE.split(cjk):
                if not sub:
                    continue
                if 2 <= len(sub) <= 10:
                    _add(sub)
                    if len(tokens) >= limit:
                        return tokens
                # Gentle prefix/suffix 2-char extraction for longer unspaced CJK compounds
                if len(sub) >= 4:
                    _add(sub[:2])
                    if len(tokens) >= limit:
                        return tokens
                    _add(sub[-2:])
                    if len(tokens) >= limit:
                        return tokens
    return tokens


def _extract_skill_desc_signals(description: str) -> tuple[list[str], list[str]]:
    """Return ``(explicit_trigger_tokens, general_tokens)`` excluding negative clauses."""
    lower = str(description or "").lower()
    if not lower.strip():
        return [], []
    positive_sentences: list[str] = []
    for sent in _SKILL_DESC_SENTENCE_SPLIT_RE.split(lower):
        s = sent.strip()
        if not s:
            continue
        neg = _SKILL_DESC_NEGATIVE_RE.search(s)
        if neg is not None:
            prefix = s[: neg.start()].strip()
            if prefix:
                positive_sentences.append(prefix)
            continue
        positive_sentences.append(s)
    positive_text = " ".join(positive_sentences)
    if not positive_text:
        return [], []

    explicit_spans = [m.group(1) for m in _SKILL_DESC_TRIGGER_CLAUSE_RE.finditer(positive_text)]
    explicit_tokens: list[str] = []
    seen_exp: set[str] = set()
    for span in explicit_spans:
        for tok in _tokenize_skill_span(span, limit=24):
            if tok not in seen_exp:
                seen_exp.add(tok)
                explicit_tokens.append(tok)
                if len(explicit_tokens) >= 24:
                    break
        if len(explicit_tokens) >= 24:
            break

    general_tokens = [
        tok
        for tok in _tokenize_skill_span(positive_text, limit=24)
        if tok not in seen_exp
    ]
    return explicit_tokens, general_tokens


_POLICY_BLOCK_TITLE = "[协作策略]"
_CONTEXT_LAYERS = ("policy", "rules", "skills", "knowledge", "reminder")


def _prefs_line_kind(line: str) -> str:
    """Classify one preference line for the budget's fixed trim order."""
    stripped = line.lstrip()
    if stripped.startswith("[协作红线]"):
        return "core"
    if stripped.startswith("[思考判断]"):
        return "detail_thinking"
    if stripped.startswith("[表达偏好]"):
        return "detail_expression"
    return "noncore"


def _policy_block_entries(policy_card: str, prefs_card: str) -> list[list[str]]:
    """The merged policy block's lines as ``[kind, line]``, in emission order.

    Anti-laziness lines and ``[协作红线]`` are core (never trimmed); preference
    detail lines (``[思考判断]`` then ``[表达偏好]``) and non-core lines such as
    ``[协作对象]`` are trimmed before them, in that fixed order.
    """
    entries: list[list[str]] = []
    for line in (policy_card or "").split("\n"):
        if line.strip():
            entries.append(["core", line])
    for line in (prefs_card or "").split("\n"):
        if line.strip():
            entries.append([_prefs_line_kind(line), line])
    return entries


def _render_policy_layer(
    entries: list[list[str]],
    *,
    enabled: bool,
    policy_card: str = "",
    prefs_card: str = "",
) -> str:
    """One merged policy block with a single block title; legacy two cards when disabled."""
    if not enabled:
        return "\n".join(part for part in (policy_card, prefs_card) if part)
    if not entries:
        return ""
    return "\n".join([_POLICY_BLOCK_TITLE, *(line for _, line in entries)])


def _render_rules_layer(rule_blocks: list[dict[str, Any]]) -> str:
    if not rule_blocks:
        return ""
    lines = ["[命中先例规则]"]
    for block in rule_blocks:
        lines.extend(block["lines"])
    return "\n".join(lines)


def _render_skills_layer(skill_entries: list[dict[str, str]], *, enabled: bool) -> str:
    if not skill_entries:
        return ""
    if enabled:
        parts = []
        for entry in skill_entries:
            desc = entry.get("description") or ""
            parts.append(f"{entry['name']}（{desc}）" if desc else entry["name"])
        return "[推荐 Skill] " + ", ".join(parts)
    return "[推荐 Skill] " + ", ".join(entry["name"] for entry in skill_entries)


def _render_knowledge_layer(knowledge_entries: list[dict[str, str]]) -> str:
    if not knowledge_entries:
        return ""
    return "[关联知识指针] " + ", ".join(entry["text"] for entry in knowledge_entries)


class ActivationEngine:
    """Context activation, skill probing, and two-tier rule revalidation lifecycle."""

    def __init__(
        self,
        cfg: FlywheelConfig,
        db: FlywheelDB,
        fs_store: ImmutableFileStore,
        policies: PolicyEngine,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.fs_store = fs_store
        self.policies = policies
        # What the Skill probe last read (signature -> parsed entries) and what `match_rules`
        # last read (store generation, monotonic time, rules). Both are plain attributes: a
        # reader that races a writer either sees the previous whole entry or the next one.
        self._skills_cache: tuple[tuple[Any, ...], list[dict[str, Any]]] | None = None
        self._active_rules_cache: tuple[int, float, list[RuleRecord]] | None = None

    def _skills_signature(self) -> tuple[tuple[Any, ...], list[Path]]:
        """What decides whether the parsed Skills are still current, plus the files they come from.

        The signature carries every configured directory and, for each, the `(mtime_ns, size)`
        of the directory and of each `*/SKILL.md` under it. Reading and parsing a SKILL.md is
        the expensive part of the probe; this only stats. A directory that does not exist is
        part of the signature too, so one that appears is noticed.
        """
        signature: list[Any] = []
        skill_files: list[Path] = []
        for raw_dir in self.cfg.capabilities.skills_dirs:
            root = self.cfg.resolve_path(raw_dir)
            try:
                root_stat = root.stat()
            except OSError:
                signature.append((str(root), None))
                continue
            if not root.is_dir():
                signature.append((str(root), None))
                continue
            files: list[tuple[str, int, int]] = []
            for skill_md in sorted(root.glob("*/SKILL.md")):
                try:
                    stat = skill_md.stat()
                except OSError:
                    continue
                files.append((str(skill_md), stat.st_mtime_ns, stat.st_size))
                skill_files.append(skill_md)
            signature.append((str(root), root_stat.st_mtime_ns, root_stat.st_size, tuple(files)))
        return tuple(signature), skill_files

    def probe_local_skills(self) -> list[dict[str, Any]]:
        """Read-only filesystem probe for user-configured Skill directories (no registry state).

        The SKILL.md files are read and parsed only when one of them, or the set of them,
        changed since the last probe; an unchanged set answers from memory.
        """
        signature, skill_files = self._skills_signature()
        cached = self._skills_cache
        if cached is not None and cached[0] == signature:
            return [dict(entry) for entry in cached[1]]
        discovered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for skill_md in skill_files:
            fm = parse_frontmatter_file(skill_md)
            name = str(fm.get("name") or skill_md.parent.name)
            if name in seen:
                continue
            seen.add(name)
            discovered.append(
                {
                    "name": name,
                    "description": str(fm.get("description") or "").strip(),
                    "path": str(skill_md),
                }
            )
        self._skills_cache = (signature, discovered)
        return [dict(entry) for entry in discovered]

    def _active_rules(self) -> list[RuleRecord]:
        """The rules in force, shared read-only between calls; `match_rules` copies what it returns."""
        cached = self._active_rules_cache
        if (
            cached is not None
            and cached[0] == self.db.rules_generation
            and (time.monotonic() - cached[1]) < ACTIVE_RULES_CACHE_TTL_SECONDS
        ):
            return cached[2]
        rules = self.db.list_active_rules()
        # The generation is read after the rows: a write that landed while they were read
        # moves it, and the next call reads again instead of serving rows older than that write.
        self._active_rules_cache = (self.db.rules_generation, time.monotonic(), rules)
        return rules

    def _match_rules_scored(self, task: str, project: str = "generic") -> tuple[list[RuleRecord], int]:
        """`match_rules` plus how many generic rules the signal threshold excluded."""
        lower_task = task.lower()
        lower_proj = (project or "generic").lower()
        lean = bool(self.cfg.lean_context.enabled)
        min_generic_hits = int(self.cfg.lean_context.rule_generic_min_hits)
        scored: list[tuple[tuple[int, int], int, RuleRecord]] = []
        generic_excluded = 0

        for rule in self._active_rules():
            if rule.status not in {RuleStatus.VERIFIED_ACTIVE, RuleStatus.UNVERIFIED_ACTIVE}:
                continue
            rule_projects = [p.lower() for p in rule.projects]
            if lower_proj != "generic" and "generic" not in rule_projects and lower_proj not in rule_projects:
                continue
            score = 0
            trigger_hits = 0
            for trig in rule.triggers:
                t = trig.strip().lower()
                if t and _token_matches_task(t, lower_task):
                    trigger_hits += 1
                    score += 10
            title_hits = 0
            # Fallback token overlap with title
            if score == 0:
                title_tokens = [w for w in re.split(r"[\s/\-_,，。:：]+", rule.title.lower()) if len(w) >= 2]
                title_hits = sum(1 for tok in title_tokens if _token_matches_task(tok, lower_task))
                if title_hits >= 2:
                    score += title_hits * 3
            if score > 0:
                signal_hits = trigger_hits + title_hits
                is_generic_only = not rule_projects or all(p == "generic" for p in rule_projects)
                if lean and is_generic_only and signal_hits < min_generic_hits:
                    generic_excluded += 1
                    continue
                if rule.status == RuleStatus.VERIFIED_ACTIVE:
                    score += 2
                project_scoped = lower_proj != "generic" and lower_proj in rule_projects
                scored.append(((1 if project_scoped else 0, score), score, rule))

        if lean:
            scored.sort(key=lambda x: (x[0][0], x[1]), reverse=True)
        else:
            scored.sort(key=lambda x: x[1], reverse=True)
        # The cached rules are shared: a caller gets its own copies and may change them.
        rules = [rule.model_copy(deep=True) for _, _, rule in scored[:5]]
        return rules, generic_excluded

    def match_rules(self, task: str, project: str = "generic") -> list[RuleRecord]:
        """Match active rules (`unverified_active` and `verified_active`) against task text."""
        rules, _generic_excluded = self._match_rules_scored(task, project)
        return rules

    def suggest_skills(
        self,
        task: str,
        matched_rules: list[RuleRecord],
        *,
        mode: str = "baseline",
    ) -> list[dict[str, Any]]:
        skills = self.probe_local_skills()
        if not skills:
            return []
        lean = bool(self.cfg.lean_context.enabled)
        rule_skill_names = {s for r in matched_rules for s in r.applicable_skills}
        lower_task = task.lower()
        # Fast-tier prompts only surface explicitly named or rule-bound skills;
        # higher tiers require >=3 non-generic description hits to avoid noisy single-word triggers.
        min_score = 15 if mode == "fast" else 3
        out: list[dict[str, Any]] = []
        for sk in skills:
            score = 0
            primary_hit = False
            if sk["name"] in rule_skill_names:
                score += 20
                primary_hit = True
            if _token_matches_task(sk["name"].lower(), lower_task):
                score += 15
                primary_hit = True
            explicit_tokens, general_tokens = _extract_skill_desc_signals(sk["description"])
            desc_score = 0
            for tok in explicit_tokens:
                if _token_matches_task(tok, lower_task):
                    desc_score += 3 if (len(tok) >= 6 and not _ASCII_WORD_RE.fullmatch(tok)) else 2
            for tok in general_tokens:
                if _token_matches_task(tok, lower_task):
                    desc_score += 1
            # Cap description-only score below fast-tier threshold (15) so fast mode
            # never surfaces speculative skills without explicit name or rule binding.
            score += min(desc_score, 12)
            if lean:
                if primary_hit:
                    out.append({**sk, "score": score})
            elif score >= min_score:
                out.append({**sk, "score": score})
        out.sort(key=lambda x: x["score"], reverse=True)
        if lean:
            return out[: int(self.cfg.lean_context.skill_max_per_turn)]
        return out if mode == "fast" else out[:3]

    def preflight_activate(self, req: PreflightRequest) -> PreflightResponse:
        started_at = time.perf_counter()
        task = _selection_text(req.task)
        focused_review = _focused_review(task)
        mode = self.policies.determine_anti_laziness_mode(task, req.mode)
        lean_enabled = bool(self.cfg.lean_context.enabled)
        # The structured response keeps carrying the full cards; only the injected
        # compact context is incremental, so a continuation turn does not repeat
        # what the same session was already told in an earlier turn.
        policy_card = self.policies.render_anti_laziness_card(mode)
        prefs_card = self.policies.render_user_preferences_card(mode=mode)
        prefs_hash = canonical_hash({"user_preferences_card": prefs_card})[:16]
        policy_card_hash = canonical_hash({"policy_card": policy_card})[:16]
        # The merged policy block as this turn would render it in full: its content hash is
        # what the session's next turn compares against (feat-lean-context-loading).
        full_policy_entries = _policy_block_entries(policy_card, prefs_card)
        policy_block_hash = canonical_hash(
            {"policy_block": _render_policy_layer(full_policy_entries, enabled=True)}
        )[:16]
        session_key = f"{req.client}:{req.session_id}" if req.session_id else ""
        # What the session's earlier receipts say (the modes and rules it was already
        # injected, the preferences card it was told last, the knowledge it was pushed):
        # one read of the session's receipts answers all three. Without a session id it
        # is the empty state.
        session_state = self.db.get_session_preflight_state(session_key)
        has_history = session_state.has_history
        prior_modes = session_state.prior_modes
        prior_rule_ids = session_state.prior_rule_ids
        last_prefs_hash = session_state.last_prefs_hash
        already_surfaced = set(session_state.already_surfaced)
        matched_rules, rules_generic_excluded = self._match_rules_scored(task, req.project)
        # One transaction counts every hit; the returned records carry the counted value, so
        # no rule is read back. The timestamp is "" (nothing counted) when no rule matched.
        hit_now = self.db.increment_rule_hits([rule.rule_id for rule in matched_rules])

        explicit_knowledge = (
            _review_requests_knowledge(task) if focused_review else bool(_EXPLICIT_KNOWLEDGE_RE.search(task))
        )
        short_followup = (
            has_history
            and len(task.strip()) <= _SHORT_FOLLOWUP_MAX_CHARS
            and not matched_rules
            and not explicit_knowledge
        )
        # Reuse fast-tier selection for read-only reviews and short replies:
        # explicit names and rule bindings survive, description guesses do not.
        suggested_skills = self.suggest_skills(
            task, matched_rules, mode="fast" if focused_review or short_followup else mode
        )
        skills_considered = len(self.probe_local_skills())
        project_lookup = _has_project_lookup_signal(task, req.project)
        knowledge_silenced = (
            (not explicit_knowledge and not matched_rules and not extract_preflight_signal_terms(task))
            or short_followup
            or (focused_review and not explicit_knowledge)
            or (
                mode == "fast"
                and not matched_rules
                and not explicit_knowledge
                and not project_lookup
            )
        )
        # What the lean knowledge scope rules kept out of this turn and what they left. It is
        # recorded with the rules off too (every count 0), so the two modes can be compared
        # receipt by receipt. `retrieved` is what the retrieval gates returned, `returned`
        # is what survived the context budget and was actually injected into `compact_context`.
        lean = self.cfg.lean_context
        knowledge_scope: dict[str, Any] = {
            "enabled": lean.enabled,
            "project": req.project,
            "cross_project_excluded": 0,
            "unscoped_excluded": 0,
            "zero_help_excluded": 0,
            "retrieved": 0,
            "returned": 0,
        }
        knowledge_hits = (
            []
            if knowledge_silenced
            else self.db.search_knowledge_fts(
                task,
                limit=lean.knowledge_max_pointers,
                preflight_mode=True,
                exclude_paths=already_surfaced,
                project=req.project,
                scope_filter=lean.enabled,
                zero_help_surface_threshold=lean.zero_help_surface_threshold if lean.enabled else 0,
                scope_stats=knowledge_scope,
            )
        )
        knowledge_scope["retrieved"] = len(knowledge_hits)
        open_dissents = self.db.get_open_dissents_by_targets([r.rule_id for r in matched_rules])
        # An empty path list would read every card metric there is; with no hit there is
        # nothing to look up.
        freshness_map = (
            self.db.get_knowledge_freshness_map([str(h.get("doc_path", "")) for h in knowledge_hits])
            if knowledge_hits
            else {}
        )

        # Enrich knowledge hits with freshness status & demote expired cards behind fresh ones
        for hit in knowledge_hits:
            finfo = freshness_map.get(str(hit.get("doc_path", ""))) or {}
            hit["freshness_tier"] = finfo.get("freshness_tier", "evolving")
            hit["valid_until"] = finfo.get("valid_until")
            hit["is_expired"] = bool(finfo.get("is_expired", False))
            if hit["is_expired"]:
                hit["freshness_warning"] = "⚠️ [已过复核期，执行前请先核实]"
        knowledge_hits.sort(key=lambda h: 1 if h.get("is_expired") else 0)

        # ---- incremental injection: what this turn's compact context still owes the session
        is_continuation = has_history
        compact_policy_card = policy_card
        compact_prefs_card = prefs_card
        if is_continuation:
            has_full_prior = bool(prior_modes & {"baseline", "execution", "deep"})
            # The session was told the preferences card before, but an upgrade from fast
            # to full (or an edited YAML policy) is news; downgrading to fast never re-emits.
            if mode == "fast" and has_full_prior:
                compact_prefs_card = ""
            else:
                compact_prefs_card = prefs_card if prefs_hash != last_prefs_hash else ""

            has_baseline_prior = bool(prior_modes & {"baseline", "execution", "deep"})
            has_exec_prior = bool(prior_modes & {"execution", "deep"})
            if mode == "deep" and "deep" not in prior_modes:
                compact_policy_card = self.policies.render_anti_laziness_card(
                    "deep",
                    include_baseline=not has_baseline_prior,
                    include_execution=not has_exec_prior,
                )
            elif mode == "execution" and not has_exec_prior:
                compact_policy_card = self.policies.render_anti_laziness_card(
                    "execution",
                    include_baseline=not has_baseline_prior,
                )
            elif mode == "baseline" and not has_baseline_prior:
                compact_policy_card = self.policies.render_anti_laziness_card("baseline")
            else:
                compact_policy_card = ""
            if lean_enabled:
                # The whole-block hash the session's newest receipt recorded decides whether
                # what the session was told has gone stale; the two sections are then each
                # sent again only when their own content changed. A receipt from before the
                # hash existed leaves it unknown: the full block goes out once, and the
                # receipt written below makes the next turn known.
                if not session_state.policy_block_hash_known:
                    compact_policy_card = policy_card
                    compact_prefs_card = prefs_card
                elif policy_block_hash != session_state.last_policy_block_hash:
                    shown_card_hash = session_state.policy_card_hashes.get(mode)
                    if shown_card_hash is not None and shown_card_hash != policy_card_hash:
                        compact_policy_card = policy_card
        # A reviewer may inherit an earlier, abbreviated execution card.
        new_rules = [r for r in matched_rules if focused_review or r.rule_id not in prior_rule_ids]

        # What this turn tells the session about each newly injected rule, kept as the
        # receipt's record of it: the version it was shown at, and exactly the checks and
        # forbidden routes it was given.
        injected_rules: dict[str, dict[str, Any]] = {}
        for rule in new_rules:
            injected_rules[rule.rule_id] = {
                "rule_version": rule_content_version(rule),
                "shown_checks": list(rule.checklist if focused_review else rule.checklist[:SHOWN_CHECK_LIMIT]),
                "shown_forbidden_routes": list(
                    rule.forbidden_routes if focused_review else rule.forbidden_routes[:SHOWN_FORBIDDEN_ROUTE_LIMIT]
                ),
            }

        # ---- merged policy block + layered budget (feat-lean-context-loading)
        turn_policy_entries = _policy_block_entries(compact_policy_card, compact_prefs_card)

        rule_blocks: list[dict[str, Any]] = []
        for r in new_rules:
            shown = injected_rules[r.rule_id]
            badge = "已验证" if r.status == RuleStatus.VERIFIED_ACTIVE else "待自然验证"
            lines = [f"- ({r.rule_id} · {badge}) {r.title}"]
            if r.apply_when:
                lines.append(f"  适用征兆: {r.apply_when[:120]}")
            if r.why:
                lines.append(f"  防止故障: {r.why[:120]}")
            if shown["shown_checks"]:
                lines.append("  必查: " + " | ".join(shown["shown_checks"]))
            if shown["shown_forbidden_routes"]:
                lines.append("  禁用路线: " + " | ".join(shown["shown_forbidden_routes"]))
            for dis in (open_dissents.get(r.rule_id) or [])[:2]:
                scope = f"（条件: {dis['condition_scope']}）" if dis.get("condition_scope") else ""
                lines.append(f"  ⚠️ 已知分歧/例外: {dis['counter_claim'][:120]}{scope}")
            rule_blocks.append({"rule_id": r.rule_id, "lines": lines, "injected": shown})

        skill_entries = [
            {
                "name": str(s.get("name", "")),
                "description": " ".join(str(s.get("description") or "").split()),
            }
            for s in suggested_skills
        ]
        knowledge_entries = [
            {
                "doc_path": str(h.get("doc_path", "")),
                "text": (
                    f"{h['doc_path']} ⚠️[已过复核期，执行前请先核实]"
                    if h.get("is_expired")
                    else str(h["doc_path"])
                ),
            }
            for h in knowledge_hits
        ]
        reminder_text = ""
        if mode in {"execution", "deep"} and new_rules:
            # A closing nudge, never a gate: a rule only moves forward on an explicit
            # outcome with evidence, but the task that just used it is the right moment
            # to ask for one.
            reminder_text = (
                "[收尾提醒] 本任务命中先例规则，完成真实验证后请调用 "
                "flywheel_record_outcome 提交结构化回执以更新规则验证状态。"
            )

        def _render_layer(layer: str) -> str:
            if layer == "policy":
                return _render_policy_layer(
                    turn_policy_entries,
                    enabled=lean_enabled,
                    policy_card=compact_policy_card,
                    prefs_card=compact_prefs_card,
                )
            if layer == "rules":
                return _render_rules_layer(rule_blocks)
            if layer == "skills":
                return _render_skills_layer(skill_entries, enabled=lean_enabled)
            if layer == "knowledge":
                return _render_knowledge_layer(knowledge_entries)
            return reminder_text

        trimmed: list[str] = []
        over_budget_core = False

        def _trim_one(layer: str) -> bool:
            if layer == "knowledge":
                if knowledge_entries:
                    removed = knowledge_entries.pop()
                    trimmed.append(f"knowledge:{removed['doc_path']}")
                    return True
                return False
            if layer == "skills":
                if not lean_enabled:
                    return False
                for entry in reversed(skill_entries):
                    if entry["description"]:
                        entry["description"] = ""
                        trimmed.append(f"skills:{entry['name']}:description")
                        return True
                return False
            if layer == "rules":
                if len(rule_blocks) > 1:
                    removed = rule_blocks.pop()
                    trimmed.append(f"rules:{removed['rule_id']}")
                    return True
                return False
            if layer == "policy":
                if not lean_enabled:
                    return False
                for kind in ("detail_thinking", "detail_expression", "noncore"):
                    for index in range(len(turn_policy_entries) - 1, -1, -1):
                        if turn_policy_entries[index][0] == kind:
                            _kind, line = turn_policy_entries.pop(index)
                            label = (
                                line.split("]", 1)[0] + "]"
                                if line.lstrip().startswith("[")
                                else line[:16]
                            )
                            trimmed.append(f"policy:{label}")
                            return True
                return False
            return False

        budget = self.cfg.lean_context.context_budget
        if lean_enabled:
            layer_caps = {
                "policy": budget.policy_chars,
                "rules": budget.rules_chars,
                "skills": budget.skills_chars,
                "knowledge": budget.knowledge_chars,
                "reminder": budget.reminder_chars,
            }
            for layer in ("knowledge", "skills", "rules", "policy", "reminder"):
                while len(_render_layer(layer)) > layer_caps[layer]:
                    if not _trim_one(layer):
                        break
            while (
                len("\n".join(text for text in (_render_layer(layer) for layer in _CONTEXT_LAYERS) if text))
                > budget.total_chars
            ):
                if not any(_trim_one(layer) for layer in ("knowledge", "skills", "rules", "policy")):
                    over_budget_core = True
                    break

        # What the budget left in is what this turn actually injected: the receipt, the
        # exposure counters and the session's "already shown" state are built from these,
        # so a pointer or rule the budget trimmed out is not recorded as shown and can be
        # injected again on a later turn of the same session.
        injected_rules: dict[str, dict[str, Any]] = {
            block["rule_id"]: block["injected"] for block in rule_blocks
        }
        kept_paths = {entry["doc_path"] for entry in knowledge_entries}
        injected_knowledge_hits = [
            hit for hit in knowledge_hits if str(hit.get("doc_path", "")) in kept_paths
        ]
        knowledge_scope["returned"] = len(injected_knowledge_hits)
        injected_paths = [str(hit.get("doc_path", "")) for hit in injected_knowledge_hits]

        layer_texts = {layer: _render_layer(layer) for layer in _CONTEXT_LAYERS}
        compact_context_text = "\n".join(text for text in layer_texts.values() if text)
        used_chars = len(compact_context_text)
        receipt_context_budget = {
            "total_chars": int(budget.total_chars),
            "used_chars": used_chars,
            "estimated_tokens": used_chars // 4,
            "estimated": True,
            "blocks": {layer: len(layer_texts[layer]) for layer in _CONTEXT_LAYERS},
            "trimmed": trimmed,
            "over_budget_core": over_budget_core,
        }
        elapsed_ms = round((time.perf_counter() - started_at) * 1000, 2)

        receipt_id = f"pf-{uuid.uuid4().hex[:12]}"
        task_fp = canonical_hash({"task": task, "project": req.project})
        receipt_payload = {
            "receipt_id": receipt_id,
            "client": req.client,
            "session_id": req.session_id,
            "turn_id": req.turn_id,
            "project": req.project,
            "task_fingerprint": task_fp,
            "anti_laziness_mode": mode,
            "user_preferences_hash": prefs_hash,
            "policy_card_hash": policy_card_hash,
            "policy_block_hash": policy_block_hash,
            "skills_considered": skills_considered,
            "rules_generic_excluded": rules_generic_excluded,
            "context_budget": receipt_context_budget,
            "elapsed_ms": elapsed_ms,
            "matched_rule_ids": [r.rule_id for r in matched_rules],
            # The rules the compact context actually expanded in this turn, with the
            # version and the checks each was shown at: the evidence a later review is
            # judged against, and what the session's next turn calls "already shown".
            "injected_rules": injected_rules,
            "policy_deduped": is_continuation,
            "suggested_skills": [s["name"] for s in suggested_skills],
            # What the budget left in `compact_context`: trimmed pointers are not recorded
            # as shown and are not counted as surfaced.
            "knowledge_pointers": injected_paths,
            "knowledge_shadow": shadow_ranking(
                injected_knowledge_hits, task, req.project or "", self.db.experience_deliveries(),
                protected=bool(matched_rules or explicit_knowledge),
            ) if injected_knowledge_hits else [],
            "knowledge_retrieval_silenced": knowledge_silenced,
            "knowledge_scope": knowledge_scope,
            "focused_review": focused_review,
            "created_at": self.db._now_iso(),
        }
        _, receipt_hash = self.fs_store.write_receipt("preflight", receipt_id, receipt_payload)
        self.db.save_preflight_receipt(
            receipt_id=receipt_id,
            receipt_hash=receipt_hash,
            client=req.client,
            session_id=req.session_id,
            turn_id=req.turn_id,
            project=req.project,
            task_fingerprint=task_fp,
            anti_laziness_mode=mode,
            matched_rule_ids=[r.rule_id for r in matched_rules],
            payload=receipt_payload,
        )
        # D6 (2026-11-23): every card injected by a persisted preflight gets surface_count +1.
        self.db.record_knowledge_surfaces(injected_paths, receipt_payload["created_at"])

        # The records as the count above left them: one hit more, stamped with the same time.
        # Read off the matched records instead of the store, so no rule is fetched again.
        refreshed_rules = (
            [
                rule.model_copy(
                    update={"hit_count": rule.hit_count + 1, "last_hit_at": hit_now, "updated_at": hit_now}
                )
                for rule in matched_rules
            ]
            if hit_now
            else matched_rules
        )
        return PreflightResponse(
            receipt_id=receipt_id,
            receipt_hash=receipt_hash,
            anti_laziness_mode=mode,
            policy_card=policy_card,
            user_preferences_card=prefs_card,
            matched_rules=refreshed_rules,
            suggested_skills=suggested_skills,
            knowledge_hits=knowledge_hits,
            compact_context=compact_context_text,
            created_at=receipt_payload["created_at"],
        )

    def register_rule(self, req: CreateRuleRequest, *, root_cause_key: str | None = None) -> RuleRecord:
        safe_title = sanitize_and_check_secrets(req.title, context="rule:title")
        safe_checklist = [sanitize_and_check_secrets(c, context="rule:checklist") for c in req.checklist]
        safe_forbidden = [sanitize_and_check_secrets(f, context="rule:forbidden") for f in req.forbidden_routes]
        safe_why = sanitize_and_check_secrets(req.why.strip(), context="rule:why") if req.why.strip() else ""
        safe_apply_when = (
            sanitize_and_check_secrets(req.apply_when.strip(), context="rule:apply_when")
            if req.apply_when.strip()
            else ""
        )
        safe_sunset = (
            sanitize_and_check_secrets(req.sunset_condition.strip(), context="rule:sunset_condition")
            if req.sunset_condition.strip()
            else ""
        )

        rid = req.rule_id or f"rule-{uuid.uuid4().hex[:8]}"
        existing = self.db.get_rule(rid)
        if existing:
            now = self.db._now_iso()
            existing.title = safe_title
            existing.domain = req.domain
            existing.projects = req.projects or existing.projects
            existing.triggers = req.triggers or existing.triggers
            existing.checklist = safe_checklist or existing.checklist
            existing.forbidden_routes = safe_forbidden or existing.forbidden_routes
            existing.applicable_skills = req.applicable_skills or existing.applicable_skills
            existing.source_pointers = req.source_pointers or existing.source_pointers
            if safe_why:
                existing.why = safe_why
            if safe_apply_when:
                existing.apply_when = safe_apply_when
            if safe_sunset:
                existing.sunset_condition = safe_sunset
            if root_cause_key:
                existing.root_cause_key = root_cause_key
            existing.version += 1
            if existing.effective_from is None:
                existing.effective_from = now
            if existing.status in {RuleStatus.NEEDS_REVISION, RuleStatus.DORMANT, RuleStatus.PARKED}:
                existing.status = RuleStatus.UNVERIFIED_ACTIVE
                existing.dormant_at = None
                existing.parked_at = None
                # Reactivation opens a fresh effective window.
                existing.effective_from = now
                existing.effective_to = None
                existing.revalidation_history.append(
                    {
                        "at": now,
                        "event": "revised_and_reactivated",
                        "version": existing.version,
                    }
                )
            return self.db.upsert_rule(existing)

        now = self.db._now_iso()
        supersedes_id = (req.supersedes_rule_id or "").strip() or None
        rule = RuleRecord(
            rule_id=rid,
            title=safe_title,
            domain=req.domain,
            projects=req.projects or ["generic"],
            triggers=req.triggers,
            checklist=safe_checklist,
            forbidden_routes=safe_forbidden,
            applicable_skills=req.applicable_skills,
            source_pointers=req.source_pointers,
            status=RuleStatus.UNVERIFIED_ACTIVE,
            version=1,
            origin_session_key=req.origin_session_key,
            root_cause_key=root_cause_key,
            supersedes_rule_id=supersedes_id,
            effective_from=now,
            why=safe_why,
            apply_when=safe_apply_when,
            sunset_condition=safe_sunset,
            revalidation_history=[
                {
                    "at": now,
                    "event": "registered_unverified_active",
                    "version": 1,
                }
            ],
            created_at=now,
            updated_at=now,
        )
        saved = self.db.upsert_rule(rule)
        if supersedes_id:
            self._retire_superseded_rule(supersedes_id, saved.rule_id, now)
        return saved

    def _retire_superseded_rule(self, superseded_id: str, new_rule_id: str, now: str) -> None:
        """Close the superseded rule's effective window and record why.

        A rule that is already retired is left untouched: the first supersession
        is the one that gets the history entry and the audit event, so replaying
        the same registration does not pile up duplicate evidence.
        """
        superseded = self.db.get_rule(superseded_id)
        if superseded is None or superseded.status == RuleStatus.RETIRED:
            return
        superseded.status = RuleStatus.RETIRED
        superseded.effective_to = now
        superseded.revalidation_history.append(
            {
                "at": now,
                "event": "superseded",
                "superseded_by": new_rule_id,
            }
        )
        self.db.upsert_rule(superseded)
        self.db.append_audit_event(
            entity_type="rule",
            entity_id=superseded_id,
            event_type="rule_superseded",
            actor="activation",
            summary=f"规则 {superseded_id} 被新规则 {new_rule_id} 替代并停用",
            payload={"superseded_by": new_rule_id},
        )
        # A retired rule can no longer absorb its counter-claims: close them.
        self.db.close_dissents_for_retired_rules(actor="activation", rule_id=superseded_id)

    def promote_observation(
        self, obs_id: str, *, actor: str = "user"
    ) -> tuple[dict[str, Any], RuleRecord] | None:
        """Promote one mistake observation into a trial rule.

        The promotion is one decision, not four: the triggers are read off the
        observation, the rule is registered, the observation is marked ``promoted`` and
        the move is audited. The checklist and forbidden routes are what the observation
        actually established.

        An observation is promoted only when it established both: a root cause that is
        concrete — stated, not pending investigation, and more than a generic sentence —
        and at least one check that can be run. Otherwise ``ObservationPromotionError`` is
        raised before anything is written: the observation stays ``observing`` and no rule
        is created, because a rule without a check has nothing to verify and nothing to
        enforce. Returns ``None`` when the observation does not exist.
        """
        obs = self.db.get_mistake_observation(obs_id)
        if not obs:
            return None
        checklist = concrete_check_items(obs.get("truth"))
        forbidden_routes = concrete_check_items(obs.get("thinking_root_cause"))
        missing_fields = observation_promotion_missing_fields(obs)
        if missing_fields:
            raise ObservationPromotionError(obs_id, missing_fields)
        base_title = _RULE_TITLE_PREFIX_RE.sub("", str(obs["title"] or "").strip())
        triggers = derive_phrase_triggers(base_title) or ["review"]
        sess_keys = obs.get("session_keys") or []
        req = CreateRuleRequest(
            title=f"{RULE_TITLE_PREFIX}{base_title[:36]}",
            domain="engineering",
            projects=["generic"],
            triggers=triggers,
            checklist=checklist,
            forbidden_routes=forbidden_routes,
            source_pointers=sess_keys[:3],
            origin_session_key=sess_keys[0] if sess_keys else None,
        )
        rule = self.register_rule(req, root_cause_key=obs["root_cause_key"])
        updated = self.db.update_mistake_observation_status(
            obs_id, "promoted", promoted_rule_id=rule.rule_id
        )
        self.db.append_audit_event(
            entity_type="mistake_observation",
            entity_id=obs_id,
            event_type="manual_promoted",
            actor=actor,
            summary=f"手动将错题「{obs['title']}」升级为试运行规则 {rule.rule_id}",
            payload={
                "rule_id": rule.rule_id,
                "check_count": len(checklist),
                "forbidden_route_count": len(forbidden_routes),
            },
        )
        return (updated or obs), rule

    def revalidate_from_outcome(self, outcome: OutcomeRecord) -> list[dict[str, Any]]:
        """Two-tier activation lifecycle transition driven by real natural outcomes."""
        if outcome.origin != OutcomeOrigin.NATURAL:
            return []
        effects: list[dict[str, Any]] = []
        checks_by_rule = {c.rule_id: c for c in outcome.checks if c.rule_id}

        for rule_id in outcome.applied_rule_ids:
            rule = self.db.get_rule(rule_id)
            if not rule:
                continue
            # Origin session cannot self-promote its own newly created rule
            if rule.origin_session_key and outcome.session_key == rule.origin_session_key:
                effects.append(
                    {
                        "rule_id": rule_id,
                        "action": "skipped_origin_session",
                        "status": rule.status.value,
                    }
                )
                continue

            check = checks_by_rule.get(rule_id)
            if not check:
                continue

            prev_status = rule.status
            if check.result.value == "pass" and check.kind.value in {"real", "test"}:
                now = self.db._now_iso()
                rule.natural_pass_count += 1
                if rule.status == RuleStatus.UNVERIFIED_ACTIVE:
                    rule.status = RuleStatus.VERIFIED_ACTIVE
                if not rule.effective_from:
                    rule.effective_from = now
                rule.revalidation_history.append(
                    {
                        "at": now,
                        "event": "natural_pass",
                        "outcome_id": outcome.outcome_id,
                        "kind": check.kind.value,
                        "from": prev_status.value,
                        "to": rule.status.value,
                    }
                )
                self.db.upsert_rule(rule)
                effects.append(
                    {
                        "rule_id": rule_id,
                        "action": "promoted" if prev_status != rule.status else "confirmed",
                        "from": prev_status.value,
                        "to": rule.status.value,
                    }
                )
            elif check.result.value == "fail":
                if rule.status == RuleStatus.PARKED:
                    self.restore_rule_from_parked(
                        rule_id,
                        reason=f"outcome_failed: {(check.note or outcome.summary)[:160]}",
                        actor="outcome_revalidation",
                        session_key=outcome.session_key,
                        outcome_id=outcome.outcome_id,
                    )
                    effects.append(
                        {
                            "rule_id": rule_id,
                            "action": "restored_from_parked",
                            "from": prev_status.value,
                            "to": RuleStatus.VERIFIED_ACTIVE.value,
                        }
                    )
                else:
                    rule.recurrence_count += 1
                    rule.status = RuleStatus.NEEDS_REVISION
                    rule.revalidation_history.append(
                        {
                            "at": self.db._now_iso(),
                            "event": "recurrence_failed",
                            "outcome_id": outcome.outcome_id,
                            "from": prev_status.value,
                            "to": rule.status.value,
                        }
                    )
                    self.db.upsert_rule(rule)
                    effects.append(
                        {
                            "rule_id": rule_id,
                            "action": "downgraded_on_recurrence",
                            "from": prev_status.value,
                            "to": rule.status.value,
                        }
                    )
        return effects

    def restore_rule_from_parked(
        self,
        rule_id: str,
        *,
        reason: str,
        actor: str = "activation",
        session_key: str = "",
        run_id: str = "",
        outcome_id: str = "",
    ) -> RuleRecord | None:
        """Restore a ``parked`` rule back to ``verified_active`` when blind testing sees a recurrence."""
        rule = self.db.get_rule(rule_id)
        if not rule or rule.status != RuleStatus.PARKED:
            return None
        now = self.db._now_iso()
        prev_parked_at = rule.parked_at
        rule.recurrence_count += 1
        rule.status = RuleStatus.VERIFIED_ACTIVE
        rule.parked_at = None
        rule.effective_to = None
        if not rule.effective_from:
            rule.effective_from = now
        entry: dict[str, Any] = {
            "at": now,
            "event": "restored_from_parked",
            "from": RuleStatus.PARKED.value,
            "to": RuleStatus.VERIFIED_ACTIVE.value,
            "reason": reason[:200],
        }
        if session_key:
            entry["session_key"] = session_key
        if run_id:
            entry["run_id"] = run_id
        if outcome_id:
            entry["outcome_id"] = outcome_id
        rule.revalidation_history.append(entry)
        saved = self.db.upsert_rule(rule)
        self.db.append_audit_event(
            entity_type="rule",
            entity_id=rule_id,
            event_type="rule_restored_from_parked",
            actor=actor,
            summary=f"停放观察规则 {rule_id} 发生复发/违反，自动恢复为已验证生效：{rule.title}",
            payload={
                "reason": reason[:200],
                "session_key": session_key,
                "run_id": run_id,
                "outcome_id": outcome_id,
                "previous_parked_at": prev_parked_at,
                "recurrence_count": saved.recurrence_count,
            },
            from_status=RuleStatus.PARKED.value,
            to_status=RuleStatus.VERIFIED_ACTIVE.value,
            reason_code="PARKED_RULE_RECURRENCE",
        )
        return saved

    def mark_rule_recurrence(self, rule_id: str, reason: str, session_key: str = "") -> RuleRecord | None:
        rule = self.db.get_rule(rule_id)
        if not rule:
            return None
        if rule.status == RuleStatus.PARKED:
            return self.restore_rule_from_parked(
                rule_id,
                reason=reason,
                actor="signal_recurrence",
                session_key=session_key,
            )
        prev = rule.status.value
        rule.recurrence_count += 1
        rule.status = RuleStatus.NEEDS_REVISION
        rule.revalidation_history.append(
            {
                "at": self.db._now_iso(),
                "event": "signal_recurrence",
                "session_key": session_key,
                "reason": reason,
                "from": prev,
                "to": rule.status.value,
            }
        )
        return self.db.upsert_rule(rule)

    def transition_rule_status(self, rule_id: str, new_status: RuleStatus, note: str = "") -> RuleRecord | None:
        rule = self.db.get_rule(rule_id)
        if not rule:
            return None
        now = self.db._now_iso()
        prev = rule.status.value
        rule.status = new_status
        if new_status in {RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.VERIFIED_ACTIVE}:
            rule.dormant_at = None
            rule.parked_at = None
            # Activation opens the effective window: fill a missing start, and
            # refresh it when the rule comes back from dormant, parked or retired.
            if not rule.effective_from or prev in {
                RuleStatus.DORMANT.value,
                RuleStatus.PARKED.value,
                RuleStatus.RETIRED.value,
            }:
                rule.effective_from = now
            rule.effective_to = None
        elif new_status == RuleStatus.PARKED:
            rule.parked_at = now
        elif new_status in {RuleStatus.DORMANT, RuleStatus.RETIRED}:
            if new_status == RuleStatus.DORMANT:
                rule.dormant_at = now
            # Leaving service closes the window at the moment it happened.
            rule.effective_to = now
        if new_status == RuleStatus.UNVERIFIED_ACTIVE and prev == RuleStatus.NEEDS_REVISION.value:
            rule.version += 1
        rule.revalidation_history.append(
            {
                "at": now,
                "event": "manual_transition",
                "from": prev,
                "to": new_status.value,
                "note": note,
            }
        )
        saved = self.db.upsert_rule(rule)
        if new_status == RuleStatus.RETIRED:
            # A retired rule is out of service: its open counter-claims are closed
            # with it instead of waiting for a convergence that can no longer happen.
            self.db.close_dissents_for_retired_rules(actor="activation", rule_id=rule_id)
        return saved
