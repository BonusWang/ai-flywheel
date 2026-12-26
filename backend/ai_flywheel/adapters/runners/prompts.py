"""The prompts the runners send.

Two prompts, one per node: P02 reviews a batch of sessions, P03 turns a review into a
write plan. Both are deterministic functions of their input — the same batch always
produces the same prompt, so a cached reply is always the reply to that batch.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ai_flywheel.adapters.runners.contracts import P02_MAX_SESSIONS
from ai_flywheel.adapters.runners.experience import experience_id
from ai_flywheel.adapters.runners.normalizers import normalize_experience_candidates
from ai_flywheel.adapters.skills import inspect_skill_at
from ai_flywheel.plugins.wiki_schema.router import RoutingCandidates
from ai_flywheel.core.privacy import mask_credential_shapes, redact_structured_brief, strip_private_tags
from ai_flywheel.core.time_utils import shanghai_today_ymd
from ai_flywheel.models import RetroItem, RuleRecord, SessionRecord

# How much of one session's dialogue the P02 prompt carries, unless the configuration sets
# another budget (`runner.api.p02_session_char_limit`). A longer session is excerpted head +
# tail: the conclusions, the fixes and the verifications live at its end, and a plain prefix
# would drop exactly the part the reviewer needs. 16000 carries a long investigation whole;
# the head and the tail each take half of the configured budget around the omission marker.
P02_SESSION_TEXT_LIMIT = 16000
P02_MIDDLE_OMITTED = "\n...[middle omitted]...\n"

# Auxiliary-context Top-K bounds. The API runner passes the configured values; these
# defaults keep direct callers bounded too.
P02_MAX_SKILLS = 15
P02_SKILL_DESCRIPTION_CHARS = 60
P02_EXISTING_OBSERVATIONS_LIMIT = 10
P02_EXISTING_OBSERVATION_TITLE_CHARS = 60

# The active precedent rules the P02 prompt may carry for a rule check, so a rule a session
# was shown before it ran is judged against what the session then did: at most 10 entries,
# a title no longer than 80 characters and list items no longer than 120.
P02_PREFLIGHT_RULES_LIMIT = 10
P02_PREFLIGHT_RULE_TITLE_CHARS = 80
P02_PREFLIGHT_RULE_ITEM_CHARS = 120

# The client's structured brief of a session: the heading the prompt carries it under, and
# the header line of the block the queue writes after the dialogue of a queue item.
P02_BRIEF_MARKER = "[structured_brief]"
P02_APPENDED_BRIEF_HEADER = (
    "flywheel-brief: structured brief submitted by the client (evidence for the review, not dialogue)"
)


def excerpt_session_text(text: str, limit: int = P02_SESSION_TEXT_LIMIT) -> str:
    """Head + tail excerpt of a session text, kept within ``limit`` characters.

    Short texts are passed through unchanged; longer ones keep their opening and their
    closing, with the omitted middle marked so the reviewer knows it is not the whole text.
    The marker counts against the budget: the excerpt never exceeds ``limit``.
    """
    body = text or ""
    if len(body) <= limit:
        return body
    marker = len(P02_MIDDLE_OMITTED)
    # Head and tail each take 50% of the configured budget; an odd remainder goes to the tail.
    head_chars = max(0, (limit - marker) // 2)
    tail_chars = max(0, limit - marker - head_chars)
    return f"{body[:head_chars]}{P02_MIDDLE_OMITTED}{body[-tail_chars:]}" if tail_chars else body[:head_chars]


_P02_ASCII_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_-]+")
_P02_CJK_RUN_RE = re.compile(r"[一-鿿]+")


def _p02_text_tokens(text: str) -> set[str]:
    """ASCII words (length >= 2) and CJK bigrams for overlap ranking."""
    lower = str(text or "").lower()
    tokens = set(_P02_ASCII_TOKEN_RE.findall(lower))
    for run in _P02_CJK_RUN_RE.findall(lower):
        if len(run) <= 2:
            tokens.add(run)
        else:
            for index in range(len(run) - 1):
                tokens.add(run[index : index + 2])
    return tokens


def _rank_skills_for_sessions(
    skills: list[dict[str, Any]] | None,
    session_texts: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    """Top-K Skill summaries by token overlap with this batch's session text."""
    session_tokens: set[str] = set()
    for text in session_texts:
        session_tokens |= _p02_text_tokens(text)
    ranked: list[tuple[int, int, dict[str, Any]]] = []
    for index, skill in enumerate(skills or []):
        if not isinstance(skill, dict):
            continue
        name = str(skill.get("name", ""))
        description = str(skill.get("description", ""))
        overlap = len((_p02_text_tokens(name) | _p02_text_tokens(description)) & session_tokens)
        ranked.append((-overlap, index, skill))
    ranked.sort(key=lambda item: (item[0], item[1]))
    return [
        {
            "name": str(skill.get("name", "")),
            "description": str(skill.get("description", ""))[:P02_SKILL_DESCRIPTION_CHARS],
        }
        for _, _, skill in ranked[: max(0, int(limit))]
    ]


def split_appended_brief(text: str) -> tuple[str, str]:
    """``(dialogue, brief)`` of a session text that ends with the brief the queue appended to it.

    The queue writes a client's structured brief after the dialogue of a queue item, as one
    last block: a header line, then indented entries. A text that does not end with such a
    block is returned as it is, with an empty brief.
    """
    body = text or ""
    start = body.rfind("\n" + P02_APPENDED_BRIEF_HEADER)
    if start != -1:
        start += 1
    elif body.startswith(P02_APPENDED_BRIEF_HEADER):
        start = 0
    else:
        return body, ""
    lines = body[start:].split("\n")
    if lines[0] != P02_APPENDED_BRIEF_HEADER or any(not line.startswith("  - ") for line in lines[1:]):
        return body, ""
    return body[:start].rstrip("\n"), body[start:]


def _render_structured_brief(brief: Any) -> str:
    """A session's structured brief as the prompt carries it, or ``''`` when there is none.

    Shares the single-source-of-truth ``redact_structured_brief`` from ``core/privacy.py``
    so a brief supplied via ``register_session`` gets the exact same credential-key, nested
    container, non-string scalar, CJK assignment and ``<private>`` redaction as queue ingress.
    """
    if isinstance(brief, str):
        content = mask_credential_shapes(strip_private_tags(brief.strip()))
    elif isinstance(brief, dict) and brief:
        cleaned = redact_structured_brief(brief)
        content = json.dumps(cleaned, ensure_ascii=False, indent=2, default=str) if cleaned else ""
    else:
        return ""
    if not content:
        return ""
    if content.startswith(P02_BRIEF_MARKER):
        content = content[len(P02_BRIEF_MARKER) :].lstrip("\n")
    return f"{P02_BRIEF_MARKER}\n{mask_credential_shapes(strip_private_tags(content))}"


def _render_existing_observations(
    observations: list[dict[str, Any]] | None,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """The compact observing-mistake list the P02 prompt may carry.

    At most `limit` (default `P02_EXISTING_OBSERVATIONS_LIMIT`) entries, each with the four
    fields a reviewer needs to recognise a recurrence: the key to reuse, a short title, the
    grade and how often it already happened. Field bodies, sessions and ids stay out. A title
    is put through the same privacy helpers as the rest of the prompt and truncated; an entry
    without a usable key is skipped, because there is no key to hand back.
    """
    max_entries = P02_EXISTING_OBSERVATIONS_LIMIT if limit is None else max(0, int(limit))
    entries: list[dict[str, Any]] = []
    for observation in observations or []:
        if not isinstance(observation, dict):
            continue
        key = str(observation.get("root_cause_key") or "").strip()
        if not key:
            continue
        # A key that carries a credential or a private span cannot be both safe to send and
        # exact to reuse: it is left out rather than masked into a key the reviewer cannot use.
        safe_key = mask_credential_shapes(strip_private_tags(key)).strip()
        if not safe_key or safe_key != key:
            continue
        title = mask_credential_shapes(strip_private_tags(str(observation.get("title") or "")))
        title = " ".join(title.split())[:P02_EXISTING_OBSERVATION_TITLE_CHARS]
        grade = str(observation.get("severity_grade") or "yellow_caught")
        if grade not in {"red_silent", "yellow_caught", "green_minor"}:
            grade = "yellow_caught"
        try:
            count = int(observation.get("occurrence_count"))
        except (TypeError, ValueError):
            count = 1
        entries.append(
            {
                "root_cause_key": safe_key[:80],
                "title": title,
                "severity_grade": grade,
                "occurrence_count": max(1, count),
            }
        )
        if len(entries) >= max_entries:
            break
    return entries


def _render_preflight_rules(
    rules: list[dict[str, Any]] | None,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """The compact precedent-rule list the P02 prompt may carry.

    At most `limit` (default `P02_PREFLIGHT_RULES_LIMIT`) entries, each with what a reviewer
    needs to judge whether the session honoured the rule: its id, a short title, the
    must-checks, the forbidden routes and the sessions it was injected into. The checklist
    and the forbidden routes are the ones the listed sessions were actually given, as the
    preflight receipts recorded them; they are carried as they are and not cut down again.
    Every text goes through the same privacy helpers as the rest of the prompt; an entry
    without a usable rule id is skipped, because there is no id to hand back.
    """
    max_entries = P02_PREFLIGHT_RULES_LIMIT if limit is None else max(0, int(limit))
    entries: list[dict[str, Any]] = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        rule_id = str(rule.get("rule_id") or "").strip()
        if not rule_id:
            continue
        safe_id = mask_credential_shapes(strip_private_tags(rule_id)).strip()
        if not safe_id or safe_id != rule_id:
            continue

        def _texts(value: Any, limit: int) -> list[str]:
            items = value if isinstance(value, list) else []
            return [
                " ".join(mask_credential_shapes(strip_private_tags(str(item or ""))).split())[:limit]
                for item in items
                if str(item or "").strip()
            ]

        session_keys = [str(key or "").strip() for key in (rule.get("session_keys") or []) if str(key or "").strip()]
        entries.append(
            {
                "rule_id": safe_id[:80],
                "title": " ".join(
                    mask_credential_shapes(strip_private_tags(str(rule.get("title") or ""))).split()
                )[:P02_PREFLIGHT_RULE_TITLE_CHARS],
                "checklist": _texts(rule.get("checklist"), P02_PREFLIGHT_RULE_ITEM_CHARS),
                "forbidden_routes": _texts(rule.get("forbidden_routes"), P02_PREFLIGHT_RULE_ITEM_CHARS),
                "session_keys": session_keys[:P02_MAX_SESSIONS],
            }
        )
        if len(entries) >= max_entries:
            break
    return entries


def _p02_session_entry(session: SessionRecord, text: str, limit: int) -> dict[str, str]:
    """One session of the P02 input: what identifies it, its structured brief, then its dialogue.

    The brief is the client's own account of what the session established. It comes before
    the dialogue and is carried whole: only the dialogue is excerpted to the budget
    (``limit``), so the middle of a long conversation can never take the brief with it. A
    brief the queue already appended to the text is read off the end of that text, which
    leaves it neither cut by the excerpt nor carried twice.
    """
    dialogue, appended = split_appended_brief(text)
    metadata = session.metadata if isinstance(session.metadata, dict) else {}
    brief = _render_structured_brief(metadata.get("structured_brief")) or (
        f"{P02_BRIEF_MARKER}\n{mask_credential_shapes(appended)}" if appended else ""
    )
    entry = {
        "session_key": session.session_key,
        "client": session.client,
        "project": session.project,
        "title": session.title,
    }
    if metadata.get("delivery_evidence"):
        entry["delivery_evidence"] = metadata["delivery_evidence"]
    if brief:
        entry["structured_brief"] = brief
    entry["text"] = excerpt_session_text(dialogue, limit)
    return entry


class StagePrompt(str):
    """A stage prompt string that also carries its structured ``(instructions, payload_json)`` split.

    Subclasses ``str`` so every flat-string consumer (CLI subprocess stdin/argv,
    cache hashing, ``startswith`` checks, and test doubles) sees the exact same
    prompt string byte-for-byte, while ``OpenAICompatibleRunner`` can format
    prefix-cache ``system`` / ``user`` messages directly from ``instructions``
    and ``payload_json`` without reparsing ``rfind("\\n\\n{")`` + ``json.loads``.
    """

    instructions: str
    payload_json: str
    today_ymd: str | None

    def __new__(
        cls,
        instructions: str,
        payload_json: str,
        *,
        today_ymd: str | None = None,
    ) -> StagePrompt:
        obj = super().__new__(cls, f"{instructions}\n\n{payload_json}")
        obj.instructions = instructions
        obj.payload_json = payload_json
        obj.today_ymd = today_ymd
        return obj


def _build_p02_prompt_parts(
    sessions: list[tuple[SessionRecord, str]],
    open_retros: list[RetroItem],
    existing_skills: list[dict[str, Any]] | None,
    phase: str,
    *,
    session_char_limit: int | None = None,
    existing_observations: list[dict[str, Any]] | None = None,
    preflight_rules: list[dict[str, Any]] | None = None,
    max_skills: int | None = None,
    max_observations: int | None = None,
    max_preflight_rules: int | None = None,
) -> tuple[str, str]:
    """Return structured ``(static_instructions, payload_json)`` for the P02 review prompt."""
    limit = P02_SESSION_TEXT_LIMIT if session_char_limit is None else max(1, int(session_char_limit))
    sent_sessions = sessions[:P02_MAX_SESSIONS]
    payload = [_p02_session_entry(s, t, limit) for s, t in sent_sessions]
    skills_brief = _rank_skills_for_sessions(
        existing_skills,
        [text for _, text in sent_sessions],
        P02_MAX_SKILLS if max_skills is None else int(max_skills),
    )
    observation_entries = _render_existing_observations(existing_observations, limit=max_observations)
    existing_observations_note = (
        "EXISTING MISTAKE OBSERVATIONS: \"existing_observations\" in the input lists the root causes already "
        "in the observing mistake pool (root_cause_key, title, severity_grade, occurrence_count). Before you "
        "report a mistake, compare its root cause with that list: when it is the same root cause, you MUST "
        "reuse that entry's root_cause_key exactly as written (same spelling, same dashes), so the recurrence "
        "accumulates on the existing observation instead of creating a duplicate. Only a genuinely new root "
        "cause gets a new short kebab-case key.\n"
        if observation_entries
        else ""
    )
    preflight_rule_entries = _render_preflight_rules(preflight_rules, limit=max_preflight_rules)
    preflight_rules_note = (
        "PREFLIGHT RULE CHECK: \"preflight_rules\" in the input lists the precedent rules this batch's preflight "
        "receipts recorded for these sessions (rule_id, title, checklist, forbidden_routes, session_keys). The "
        "receipts prove WHICH rules each session was shown, and the checklist and forbidden_routes of an entry are "
        "exactly the ones its listed sessions were given, at the version of the rule they saw: judge each listed "
        "session against those and nothing else. For every listed rule, judge from the dialogue whether each of its "
        "listed sessions honoured it, and return one entry per (rule_id, session_key) in the top-level "
        "\"rule_evaluations\" array: \"rule_id\" (copied verbatim), \"session_key\" (copied verbatim, one of that "
        "rule's session_keys), \"verdict\" (\"passed\" | \"violated\" | \"not_applicable\") and \"evidence\" (what in "
        "the session shows it). Use \"passed\" only when the dialogue shows a concrete compliant action for a "
        "listed must-check, and \"violated\" only when it shows a listed forbidden route or a skipped listed "
        "must-check; in both cases quote the session evidence. Use \"not_applicable\" when the task never touched "
        "the rule's subject, and also when the evidence is insufficient — a receipt hit alone, or an excerpt that "
        "omits the relevant part — writing in \"evidence\" that the evidence is insufficient. Never invent a "
        "rule_id that is not listed.\n"
        if preflight_rule_entries
        else ""
    )
    # The rule-check output exists in the schema only when the prompt asked for it.
    rule_evaluations_schema = (
        ',"rule_evaluations":[{"rule_id":"...","session_key":"...","verdict":"passed|violated|not_applicable",'
        '"evidence":"..."}]'
        if preflight_rule_entries
        else ""
    )
    weekly_note = (
        "This is a FRIDAY WEEKLY REVIEW (phase=both): pay extra attention to cross-session recurring workflows, "
        "overlapping skills, and recurring issues that should be encapsulated into a reusable Skill or rule.\n"
        if phase in {"weekly", "both"}
        else ""
    )
    instructions = (
        "You are the P02 Review Worker of AI Flywheel.\n"
        f"{weekly_note}"
        "CRITICAL WORTHINESS GATE (Anti-Noise): Only project engineering sessions, reusable knowledge/research sessions, "
        "repeated workflows, or real mistake/dissent cases should be distilled! "
        "If a session is a temporary one-off Q&A, translation, weather/command lookup, chitchat, or exploratory test "
        "with NO reusable takeaway, you MUST set worthy=false, category='temp_chat', and skip_reason (do NOT fabricate lessons).\n"
        "Analyze the sessions for:\n"
        "(1) worthiness + factual lessons with CLEAN concise Chinese titles (NEVER use raw IDs like 'codex · 01a2072f'),\n"
        "(2) mistakes/pitfalls for the Mistake Observation Pool graded as 'red_silent' or 'yellow_caught', with "
        "root_cause_key (kebab-case) and thinking_root_cause. STRICT red_silent GATE: use 'red_silent' ONLY for "
        "irreversible data destruction (不可逆数据破坏), secret/privacy leak (密钥/隐私泄露), or unverified/fabricated "
        "delivery without evidence (无证据伪造交付); ordinary debugging/troubleshooting or single-project specific faults "
        "MUST be graded 'yellow_caught' or recorded under project 'events' (NEVER 'red_silent'). A one-off minor slip "
        "that was corrected on the spot is NOT a mistake observation: NEVER report it (do NOT emit 'green_minor'); "
        "report a 'yellow_caught' mistake only when it can recur across tasks,\n"
        "(3) dissents/exceptions where a session shows an existing rule or experience card does NOT apply (preserve counter-evidence),\n"
        "(4) repeated multi-step workflows worth encapsulating into a new Skill or updating an existing Skill "
        "(compare against existing_skills to avoid duplicates).\n"
        "DOMAIN SIGNALS: a finding may carry \"domain_signals\", and it holds ONLY what this session itself queried, read "
        "in the code or verified. database_tables = business tables with the fields, enum values and join keys really "
        "verified and the pitfalls met (a full DDL is never needed); project_configs = configuration facts the session "
        "confirmed and a later session must remember (data source / instance and logical database mapping, connection "
        "constraints); architecture_flows = service or interaction chains verified; business_calibers = business "
        "algorithms and statistical calibers settled or verified; service_cards = individual backend services or "
        "modules whose service_id, repository, databases, dependencies or pitfalls were verified. Leave a domain the "
        "session did not touch empty ([]) "
        "and never infer, generalise or pad it; omit the whole field when a finding has no such clue. NEVER write a "
        "password, token or private key into project_configs or service_cards, not even partly masked: name where it "
        "is kept instead.\n"
        "STRUCTURED BRIEF: a session entry may carry \"structured_brief\" ahead of its \"text\". It is the client's own "
        "account of what the session established: the tables, configuration, root causes and decisions it made sure of. "
        "It is evidence the client submitted, not dialogue: read it first, weigh it against the dialogue, and quote "
        "the dialogue, never the brief, as something the session said.\n"
        "EVENTS: one session can hold several things that stand on their own. List each as one entry of the top-level "
        "\"events\" array, in the order the session tells them: \"event_id\" (ev-1, ev-2, ...), \"kind\" "
        "(delivery|incident|decision|domain_fact), \"title\" (clean concise Chinese), \"summary\" (what happened and what "
        "it established, in Chinese) and \"session_key\" (copied verbatim). An incident is a collaboration accident: a "
        "silent failure, a wrong write or a mistaken claim an AI assistant caused or met. One entry per event, never "
        "one for two: a business delivery and the incident that happened on the way are two events, and so are two "
        "unrelated deliveries. Record every incident as its own event, whatever else its session holds; record a "
        "delivery, a decision or a domain fact as an event when it stands apart from the session's other events. "
        "Leave the array empty ([]) when there is no such event.\n"
        "EXPERIENCE CANDIDATES: in the top-level \"experience_candidates\" array, record reusable experience from\n"
        "the session evidence, one entry per candidate. \"kind\" must be exactly one of \"correction\" (执行偏差/纠偏:\n"
        "a real execution mistake that was corrected), \"new_requirement\" (新增需求/主动变化: the user changed or\n"
        "added a requirement — never record it as a correction), \"preference\" (偏好) or \"success\" (已验证成功方法).\n"
        "Each entry also carries \"session_key\" (copied verbatim), \"root_cause_key\" (kebab-case root cause for a\n"
        "correction, method key for a success), \"scope\" (applicability conditions), \"exclusions\" (when it does\n"
        "not apply), \"positive_examples\", \"negative_examples\", \"recommended_action\", \"verification_method\",\n"
        "\"source\" (the concrete dialogue evidence), \"recurrence_condition\" (when the same situation recurs),\n"
        "and for a success candidate \"acceptance_evidence\" (what was actually run and observed) plus\n"
        "\"verification_kind\" (\"real\" | \"test\" | \"static\"). A success candidate with no verifiable\n"
        "acceptance evidence must NOT be emitted: model inference is never acceptance. Deduplicate by source,\n"
        "root cause/method and scope; leave the array empty ([]) when there is none. "
        "Compare original scope, user change, actual action and results. Cancellations and scope "
        "changes are new_requirement, questions alone are not mistakes. For success use ONLY "
        "delivery_evidence: copy outcome as source, exact verified check names as acceptance_evidence "
        "and real as verification_kind. Never infer a successful method from an unverified task.\n"
        f"{existing_observations_note}"
        f"{preflight_rules_note}"
        "Return STRICT JSON ONLY:\n"
        '{"findings":[{"session_key":"...","client":"...","project":"...","title":"简洁中文标题",'
        '"worthy":true,"category":"project|knowledge|workflow|temp_chat","skip_reason":"",'
        '"facts":["..."],"anomalies":["..."],"tags":["..."],"suggest_rule":true,'
        '"skill_route":{"hit":false,"action":"none|create|update","target_skill":"slug-or-empty","reason":"..."},'
        '"domain_signals":{"database_tables":[{"table":"table_name","verified_fields":["..."],"enums":["..."],'
        '"join_keys":["..."],"pitfalls":["..."]}],"project_configs":[{"topic":"config_topic","facts":["..."],'
        '"pitfalls":["..."]}],"architecture_flows":["..."],"business_calibers":["..."],'
        '"service_cards":[{"service_id":"service-slug","repo":["..."],"databases":["..."],'
        '"depends_on":["..."],"pitfalls":["..."]}]}}],'
        '"events":[{"event_id":"ev-1","kind":"delivery|incident|decision|domain_fact","title":"简洁中文标题",'
        '"summary":"...","session_key":"..."}],'
        '"mistakes":[{"root_cause_key":"kebab-case-root-cause","severity_grade":"red_silent|yellow_caught",'
        '"title":"简短错题标题","phenomenon":"发生了什么","truth":"正确做法","thinking_root_cause":"思维盲点",'
        '"caught_by":"user|tool|self","session_key":"..."}],'
        '"dissents":[{"target_type":"rule|knowledge_doc|skill","target_id":"rule-id-or-path",'
        '"counter_claim":"反例或例外说明","condition_scope":"适用例外条件","evidence_pointer":"...","session_key":"..."}],'
        '"experience_candidates":[{"session_key":"...","kind":"correction|new_requirement|preference|success",'
        '"root_cause_key":"kebab-case-key","scope":["适用条件"],"exclusions":["排除条件"],'
        '"positive_examples":["正例"],"negative_examples":["反例"],"recommended_action":"推荐动作",'
        '"verification_method":"验证方法","source":"来源","recurrence_condition":"复发条件",'
        '"acceptance_evidence":["验收证据"],"verification_kind":"real|test|static|unknown"}],'
        f"{rule_evaluations_schema}"
        '"repeated_workflows":[{"session_key":"...","name_hint":"kebab-case-skill-slug","title":"简洁中文标题",'
        '"summary":"...","existing_skill_match":"existing-slug-or-null","action":"create|update","reason":"..."}]}'
    )
    payload_json = json.dumps(
        {
            "phase": phase,
            "sessions": payload,
            "open_retros": [r.summary for r in open_retros[:15]],
            "existing_skills": skills_brief,
            **(
                {"existing_observations": observation_entries}
                if observation_entries
                else {}
            ),
            **(
                {"preflight_rules": preflight_rule_entries}
                if preflight_rule_entries
                else {}
            ),
        },
        ensure_ascii=False,
    )
    return instructions, payload_json


def _build_p02_prompt(
    sessions: list[tuple[SessionRecord, str]],
    open_retros: list[RetroItem],
    existing_skills: list[dict[str, Any]] | None,
    phase: str,
    *,
    session_char_limit: int | None = None,
    existing_observations: list[dict[str, Any]] | None = None,
    preflight_rules: list[dict[str, Any]] | None = None,
    max_skills: int | None = None,
    max_observations: int | None = None,
    max_preflight_rules: int | None = None,
) -> StagePrompt:
    """The P02 prompt of a batch.

    ``session_char_limit`` is how much of one session's dialogue it may carry; a caller that
    passes none gets `P02_SESSION_TEXT_LIMIT`. ``existing_observations`` is the observing
    mistake pool, when the caller read one: a non-empty list adds a compact block that asks
    the reviewer to reuse an existing ``root_cause_key`` for a recurrence. ``preflight_rules``
    is the precedent rules this batch's preflight receipts recorded for the sessions, when the
    caller read them: a non-empty list adds the rule-check instruction and the
    ``rule_evaluations`` output. ``max_skills`` / ``max_observations`` /
    ``max_preflight_rules`` bound the auxiliary context; none keeps the catalog defaults.
    A caller that passes none, or an empty list, for either list gets the prompt without
    that block, byte for byte.
    """
    instructions, payload_json = _build_p02_prompt_parts(
        sessions,
        open_retros,
        existing_skills,
        phase,
        session_char_limit=session_char_limit,
        existing_observations=existing_observations,
        preflight_rules=preflight_rules,
        max_skills=max_skills,
        max_observations=max_observations,
        max_preflight_rules=max_preflight_rules,
    )
    return StagePrompt(instructions, payload_json)


def _p03_routing_text(routing_candidates: RoutingCandidates | None) -> tuple[str, str]:
    """Routing instructions for the P03 prompt: (paragraph, extra requirement inside the knowledge_doc item).

    No candidates (not a contract-governed Wiki) leaves the prompt untouched.
    """
    if routing_candidates is None:
        return "", ""
    if not routing_candidates.routable:
        return (
            "WIKI ROUTING: the knowledge base is a contract-governed Wiki that currently offers no routable page "
            'type or project (see "routing_candidates"). Do not output any "knowledge_doc" item.\n',
            "",
        )
    return (
        "WIKI ROUTING: the knowledge base is a contract-governed Wiki. "
        '"routing_candidates" in the input lists the ONLY page type and projects a "knowledge_doc" may be '
        "written as or into. "
        'EVERY "knowledge_doc" item MUST also carry "wiki_route": '
        '{"page_type": <one value copied from routing_candidates.page_types>, '
        '"project": <the "project" or "project_id" of ONE entry of routing_candidates.projects, copied exactly, or null>, '
        '"reason": "<= 40 Chinese characters saying why this note is about that project\'s own work>"}. '
        "Judge by the note's main subject, not by which project names appear in the text: declare a project only "
        "when the note is about that project's own work (its code, configuration, delivery or project-specific "
        "practice). When the note merely mentions a project in passing, compares several projects, audits or "
        'maintains the knowledge base itself, or states a lesson that spans projects, set both "page_type" and '
        '"project" to null; such a note is held back, not written. Never invent a page type or project outside '
        "routing_candidates, and never assign a project just to get a note written.\n",
        ' MUST also carry "wiki_route" (see WIKI ROUTING above)',
    )


def _domain_pages_offered(routing_candidates: RoutingCandidates | None) -> bool:
    """Whether the planner is told about project-domain pages.

    The Wiki must declare the deposit routing and offer somewhere to write: with no routable
    page type or project, the routing paragraph already rules out every knowledge document.
    """
    if routing_candidates is None or not routing_candidates.routable:
        return False
    deposit = routing_candidates.deposit_routing
    return deposit is not None and bool(deposit.domains)


def _incident_pages_offered(routing_candidates: RoutingCandidates | None) -> bool:
    """Whether the planner is told about the Wiki's incident ledger.

    Only a Wiki whose contract declares the incident page type and whose ledger this sink
    is allowed to write into offers it (see `RoutingCandidates.incident_offered`).
    """
    return routing_candidates is not None and routing_candidates.incident_offered


def _p03_incident_text(routing_candidates: RoutingCandidates | None) -> str:
    """How an incident card is planned, for a Wiki that offers the page type; nothing otherwise."""
    if not _incident_pages_offered(routing_candidates) or routing_candidates is None:
        return ""
    directory = routing_candidates.incident.directory
    return (
        "INCIDENT PAGES: this Wiki keeps a ledger of collaboration incidents and offers the page type "
        f'"incident" for it ("routing_candidates.incident_pages"). An incident card is a "knowledge_doc" whose '
        f'"relative_path" is "{directory}/<YYYY-MM-DD>-<slug>.md" (a sequence number and a dash may come first: '
        '"NNN-YYYY-MM-DD-<slug>.md"), whose "wiki_route" is {"page_type": "incident", "project": null, "reason": "..."} '
        '— the one case in which a null project is routed — and whose "action" is "create". Leave the sequence number '
        "out unless the ledger's own convention requires one: once the ledger directory exists the engine puts the next "
        'free number in front of a name that carries none, and it never writes over a page that exists. Its "content_preview" is '
        'the card itself: no "# " title; frontmatter is optional (the engine completes what the contract requires and '
        "keeps a value the draft states); and exactly these level-2 sections, in this order: "
        '"## 定性" (what kind of incident it is and how severe), "## 事实核验" (what was checked and found, each '
        'fact as verified), "## 根因" (why it happened), "## 治本规则" (the rule or the change that removes the '
        'cause) and "## 证据指针" (where the evidence lives: session keys, paths, log names — never a credential). '
        "These five sections are the whole body: do not append the generic note sections "
        '("## 适用前提与失效条件", "## 分歧与反例") to an incident card. '
        "State only what the session shows: where the root cause is not established, say so instead of guessing, and "
        "leave a section you cannot fill empty rather than inventing it. "
        "An incident page is a sensitive write: it is flagged for a human approval.\n"
    )


def _p03_card_threshold_text(routing_candidates: RoutingCandidates | None) -> str:
    """What earns a practice card of its own, and which card, for a Wiki that offers one; nothing otherwise."""
    if routing_candidates is None or not routing_candidates.routable:
        return ""
    offered = set(routing_candidates.page_types)
    note = "project-practice-note" in offered
    lite = "project-practice-lite" in offered
    if not note and not lite:
        return ""
    parts = [
        "CARD THRESHOLD: a knowledge_doc is a card someone will act on again, not a log of what happened. "
        "A routine one-off re-test, a daily operation log or anything with no value across tasks MUST NOT become a "
        "card of its own: leave it out of the plan. "
    ]
    if lite:
        parts.append(
            'A single command, an environment fact or a one-line gotcha goes to "project-practice-lite" (a lite card, '
            "within 20 lines). "
        )
    if note:
        parts.append(
            'Use "project-practice-note" only for a deep practice that will be reused across tasks, and keep it '
            "within 80 lines. "
        )
    return "".join(parts) + "\n"


def _p03_events_text(events: list[Any], routing_candidates: RoutingCandidates | None) -> str:
    """How a review that split sessions into events is planned; nothing when it holds no event."""
    if not events:
        return ""
    if _incident_pages_offered(routing_candidates):
        incident_clause = (
            " An incident event becomes one incident card of its own, as INCIDENT PAGES describes, in addition to "
            "whatever else its session deserves."
        )
    else:
        incident_clause = (
            ' This Wiki offers no incident page (see routing_candidates.page_types): an incident stays in the '
            "review's mistakes, and no knowledge_doc may claim the page type \"incident\"."
        )
    return (
        "EVENTS: the review split some sessions into events that stand on their own (\"events\" in the input: "
        'event_id, kind, title, summary, session_key). Plan by event, not by session: a delivery or a decision '
        "event that deserves a document gets an experience card of its own, built from that event alone; a "
        "domain_fact event is recorded once, in the domain pages the Wiki declares (PROJECT DOMAIN PAGES) when "
        "there are any and otherwise with its session's card. Two events are never merged into one card: above "
        "all, an incident card must not swallow the business a session delivered, and a delivery's card must not "
        'carry the incident that happened on the way. Copy the event\'s session_key into "source_session_keys" '
        "and name the event in the title." + incident_clause + "\n"
    )


def _service_card_domain(routing_candidates: RoutingCandidates | None) -> dict[str, Any] | None:
    """Return the deposit domain declaring a ``service-card`` template, if any."""
    if not _domain_pages_offered(routing_candidates) or routing_candidates is None:
        return None
    deposit = routing_candidates.deposit_routing
    if deposit is None:
        return None
    for domain in deposit.domains:
        for tmpl in domain.get("templates") or []:
            if str(tmpl.get("knowledge_kind") or "").strip().lower() == "service-card":
                return domain
    return None


def _p03_deposit_text(
    routing_candidates: RoutingCandidates | None,
    *,
    max_domain_writes: int | None = None,
    total_write_set: int | None = None,
) -> str:
    """The gradual-completion rules of a Wiki that declares a project-domain deposit routing.

    Nothing when the Wiki declares none: such a Wiki keeps the prompt it had, byte for
    byte. Everything the rules refer to (domain names, target paths, page types,
    templates) is read by the model off ``routing_candidates.deposit_routing``; none of
    it is written here.

    ``max_domain_writes`` and ``total_write_set``, when given, are the caps domain pages
    are counted under: apart from every other item, and within the batch's write set.
    """
    if not _domain_pages_offered(routing_candidates):
        return ""
    counted_apart = max_domain_writes is not None and total_write_set is not None
    if counted_apart:
        domain_cap = max(0, int(max_domain_writes))
        if domain_cap:
            planned = (
                f'Plan one "knowledge_doc" per domain page that the findings\' "domain_signals" name, at most '
                f"{domain_cap} of them, and only for a fact the session verified."
            )
        else:
            planned = "No domain page is planned in this batch: their cap is 0."
        rule_one = (
            "1. Keep at least one slot for the main experience card of rule 1: a domain page must not crowd it "
            "out. Domain pages are counted under a cap of their own, apart from every other item (see IMPORTANT "
            f"below). {planned} Never plan a domain page from a guess.\n"
        )
    else:
        rule_one = (
            '1. Keep at least one slot for the main experience card of rule 1: a domain page must not crowd it out. Only '
            'inside the item cap, plan one "knowledge_doc" per domain page that the findings\' "domain_signals" name, and '
            "only for a fact the session verified. Never plan a domain page from a guess.\n"
        )
    service_card_rule = (
        "5. service_cards, ONE SERVICE PER CARD: for each verified service in findings' \"service_cards\", "
        "when the service_id is listed in that project's domain_inventory, action=\"update\" on that existing page; "
        'otherwise action="create" named after service_id with "knowledge_kind": "service-card" and '
        '"service_id": "<service_id>" inside "wiki_route". When a newly discovered service is missing from an '
        "existing architecture/topology page in domain_inventory, plan an incremental update on that topology page "
        "too (matching the target table's header columns). NEVER output passwords, tokens, DSNs or private keys in "
        "service cards or topology updates (SECRET_LEAK_BLOCKED).\n"
        if _service_card_domain(routing_candidates) is not None
        else ""
    )
    return (
        "PROJECT DOMAIN PAGES: this Wiki also files what a session VERIFIED about one project into that project's "
        'domain pages. "routing_candidates.deposit_routing" declares them (domains, triggers, target_path, page_types '
        'and templates: nothing is invented here) and each project\'s "domain_inventory" lists the domain pages it '
        'already holds per directory; "domain_page_sections", where present, shows a page\'s sections and the header '
        "row of each of its tables.\n"
        "GRADUAL COMPLETION RULES:\n"
        f"{rule_one}"
        "2. database_tables, ONE TABLE PER PAGE: when the table name is listed in that project's domain_inventory, "
        'action="update" and relative_path is that existing page; otherwise action="create" with a page named after the '
        "table alone. Record only the verified fields, enum values, join keys and pitfalls: a full DDL is never "
        "required.\n"
        '3. project_configs: a verified configuration fact that a later session must remember is planned even when '
        'nothing was changed, so never skip it as "no config change". When the configuration page exists, prefer '
        'action="update". NEVER output a password, token or private key, not even partly masked: such an item is '
        "dropped before anyone sees it (SECRET_LEAK_BLOCKED). Name where the credential is kept instead.\n"
        "4. architecture_flows and business_calibers follow the same rule for the pages of their domain.\n"
        f"{service_card_rule}"
        'EVERY domain "knowledge_doc" carries "wiki_route"={"page_type": <one page_types value of that domain>, '
        '"project": <one project, copied exactly>, "reason": "..."}; when that domain declares MULTIPLE templates '
        '(more than one "knowledge_kind" in routing_candidates.deposit_routing), action="create" MUST also include '
        '"knowledge_kind": <one template\'s exact knowledge_kind value> inside "wiki_route" (never guess). '
        '"relative_path" = that domain\'s target_path with '
        '{project} (use the candidate\'s exact "project" directory name, not "project_id") and {page} filled in; '
        '"action"="create|update"; and a "content_preview" that REPLACES the shape of '
        'rule 1. For action="update" it is ONLY the increment: no frontmatter, no "# " title and nothing the page '
        'already holds, just the sections to extend, each as "## <section name copied from the domain\'s templates '
        'body_sections or from domain_page_sections>" followed by the new rows or bullets, a table row having exactly '
        'as many cells as that section\'s header row. For action="create" it is the template sections with what was '
        'verified, in template order (an untouched section may be left out), with no frontmatter and no "# " title: '
        "the engine writes the page from its template.\n"
    )


def _existing_skill_sections(
    review_findings: dict[str, Any], skills_root: Path | None
) -> dict[str, list[str]]:
    """The level-2 headings of the Skills this batch wants to update.

    Only the Skills the review named are inspected, so the prompt grows by a few hundred
    characters at most and never by the size of the Skill files themselves.
    """
    if skills_root is None:
        return {}
    targets: list[str] = []
    for workflow in review_findings.get("repeated_workflows", []) or []:
        if not isinstance(workflow, dict):
            continue
        matched = str(workflow.get("existing_skill_match") or "").strip()
        if matched and matched not in targets:
            targets.append(matched)
    sections: dict[str, list[str]] = {}
    for name in targets[:10]:
        info = inspect_skill_at(skills_root, name)
        if info.get("exists"):
            sections[name] = list(info.get("headings") or [])
    return sections


def _build_p03_prompt_parts(
    review_findings: dict[str, Any],
    existing_rules: list[RuleRecord],
    existing_skills: list[dict[str, Any]] | None,
    max_write_set: int,
    default_doc_prefix: str,
    phase: str,
    *,
    routing_candidates: RoutingCandidates | None = None,
    existing_skill_sections: dict[str, list[str]] | None = None,
    max_domain_writes: int | None = None,
    total_write_set: int | None = None,
    max_skill_writes_per_run: int = 0,
    skill_create_weekly_only: bool = False,
    today: str | None = None,
) -> tuple[str, str]:
    """Return structured ``(static_instructions, payload_json)`` for the P03 route/plan prompt."""
    existing_summary = [
        {
            "rule_id": r.rule_id,
            "title": r.title,
            "status": r.status.value,
            **({"root_cause_key": r.root_cause_key} if r.root_cause_key else {}),
        }
        for r in existing_rules
    ]
    skill_names = [sk.get("name", "") for sk in (existing_skills or [])[:120] if sk.get("name")]
    # The prompt's cap is the batch's own cap: a configured max_writes_per_run must not be
    # silently narrowed to a hard-coded number, or the high-write threshold never fires.
    capped_items = max(1, max_write_set)
    today_ymd = today if today is not None else shanghai_today_ymd()
    routing_paragraph, knowledge_doc_routing = _p03_routing_text(routing_candidates)
    deposit_paragraph = _p03_deposit_text(
        routing_candidates, max_domain_writes=max_domain_writes, total_write_set=total_write_set
    )
    incident_paragraph = _p03_incident_text(routing_candidates)
    card_threshold_paragraph = _p03_card_threshold_text(routing_candidates)
    events = [event for event in (review_findings.get("events") or []) if isinstance(event, dict)]
    events_paragraph = _p03_events_text(events, routing_candidates)
    experience_candidates = normalize_experience_candidates(
        review_findings.get("experience_candidates")
    )
    experience_candidates_paragraph = (
        'EXPERIENCE CANDIDATES: "experience_candidates" in the input holds the validated candidates P02 '
        'extracted from this review (a success without acceptance evidence was already refused). Use these '
        'actual candidates to deduplicate and guide the writes: do not plan a write that repeats an existing '
        'rule, Skill or another candidate with the same root_cause_key and overlapping scope; let the '
        'candidate scope, exclusions, recommended_action and verification_method inform the written content '
        'or rule_payload in the target page, rule or Skill format; never describe an unverified success as '
        'verified, and never invent acceptance evidence. '
        'A new_requirement or preference candidate is not an execution deviation. Candidates still go through '
        'the existing target_kind items and approval — they open no bypass write path. '
        'An experience write is an item that carries one of these candidates: it copies that entry\'s '
        "experience_id and lists that entry's session_key in source_session_keys; the engine binds the "
        "candidate's structured fields to that item itself, so do NOT copy the seven candidate fields "
        '(scope, exclusions, positive_examples, negative_examples, recommended_action, verification_method, '
        'recurrence_condition) verbatim into content_preview or rule_payload to carry the experience — write '
        'the body in the target page, rule or Skill format. An ordinary write omits experience_id. For '
        'conflicts propose a dissent. Skip duplicates and personal preferences.\n'
        if experience_candidates
        else ""
    )
    routable = routing_candidates is not None and routing_candidates.routable
    skill_sections = {str(name): list(headings or []) for name, headings in (existing_skill_sections or {}).items()}
    domain_pages_offered = _domain_pages_offered(routing_candidates)
    findings: list[dict[str, Any]] = []
    for finding in review_findings.get("findings", []):
        if finding.get("worthy", True) is False:
            continue
        if not domain_pages_offered and "domain_signals" in finding:
            # Only a Wiki that is told about domain pages plans them: anywhere else the review's
            # `domain_signals` stay out of the input, so the prompt is the one it had, byte for byte.
            finding = {key: value for key, value in finding.items() if key != "domain_signals"}
        findings.append(finding)
    payload: dict[str, Any] = {
        "phase": phase,
        "findings": findings,
        "eligible_promotions": review_findings.get("eligible_promotions", []),
        "repeated_workflows": review_findings.get("repeated_workflows", []),
        "existing_rules": existing_summary,
        "existing_skill_names": skill_names,
        "existing_skill_sections": skill_sections,
    }
    if events:
        payload["events"] = events
    if experience_candidates:
        payload["experience_candidates"] = [
            {**item, "experience_id": experience_id(item)} for item in experience_candidates
        ]
    if routing_candidates is not None:
        payload["routing_candidates"] = routing_candidates.to_dict(description_limit=120)
    hand_distilled_keys = [
        str(key) for key in review_findings.get("governance_only_session_keys") or [] if str(key)
    ]
    if hand_distilled_keys:
        payload["governance_only_session_keys"] = hand_distilled_keys
    hand_distilled_note = (
        'HAND-DISTILLED SESSIONS: every session_key in "governance_only_session_keys" has had its knowledge '
        "written into the Wiki by the client already. Do NOT plan a \"knowledge_doc\" whose \"source_session_keys\" "
        "all come from that list, and do not spend an item slot on one: a rule, a Skill plan, a mistake or a "
        "dissent found in such a session is still wanted.\n"
        if hand_distilled_keys
        else ""
    )
    skill_sections_note = (
        '"existing_skill_sections" in the input lists the level-2 headings each Skill to update already has. '
        "Write only what those Skills do not cover yet, and never repeat a heading that is already listed there.\n"
        if skill_sections
        else ""
    )
    skill_cadence_parts: list[str] = []
    if skill_create_weekly_only and phase == "daily":
        skill_cadence_parts.append(
            'DAILY SKILL CADENCE: on daily batches, do NOT propose skill_improvement with action="create" '
            '(leave new Skill creation for weekly review; only propose high-value action="update" on an existing Skill).'
        )
    if max_skill_writes_per_run > 0:
        skill_cadence_parts.append(
            f"SKILL WRITE CAP: output at most {max_skill_writes_per_run} skill_improvement item(s) in this batch."
        )
    if review_findings.get("eligible_promotions"):
        skill_cadence_parts.append(
            "RULE PROMOTION PRIORITY: eligible_promotions is non-empty — prioritize promoting qualified "
            "root causes into flywheel_rule items (checking existing_rules.root_cause_key to avoid duplicates) "
            "before spending slots on speculative skill_improvement proposals."
        )
    skill_cadence_note = ("\n".join(skill_cadence_parts) + "\n") if skill_cadence_parts else ""
    if domain_pages_offered and max_domain_writes is not None and total_write_set is not None:
        caps_sentence = (
            f"IMPORTANT: Output at most {capped_items} items that are not project-domain pages, and at most "
            f"{max(0, int(max_domain_writes))} project-domain pages ({max(1, int(total_write_set))} items in all). "
        )
    else:
        caps_sentence = f"IMPORTANT: Output at most {capped_items} total items. "
    instructions = (
        "You are the P03 Route & Write-Plan Worker of AI Flywheel.\n"
        "Deduplicate against existing_rules and existing_skills, then return the top highest-value writes in Chinese.\n"
        "CRITICAL TITLE RULE: Every item's title MUST be clean, concise Chinese (6-24 chars). NEVER output raw IDs like 'codex · 01a2072f'.\n"
        "OUTPUT CONTRACT: EVERY item MUST contain ALL of these keys, whatever its target_kind: "
        '"target_kind", "action", "title", "summary" (one Chinese sentence, <= 60 chars, stating what this write captures), '
        '"relative_path" (path or null), "source_session_keys" (array of session_key values copied verbatim from '
        "findings / repeated_workflows / eligible_promotions; empty only if the write comes from none of them), "
        "plus the kind-specific keys listed below. Only a write that carries an entry of "
        '"experience_candidates" is an experience write: add "experience_id" (copied verbatim from that entry) and '
        "list that entry's session_key in source_session_keys; the engine binds that candidate's structured fields "
        "to the item itself, so write content_preview or rule_payload in the target's own format without copying "
        "the seven candidate fields; an ordinary write of the batch omits experience_id. "
        'If nothing is worth writing, return {"planned_writes": []}.\n'
        f"{routing_paragraph}"
        f"{deposit_paragraph}"
        f"{incident_paragraph}"
        f"{events_paragraph}"
        f"{experience_candidates_paragraph}"
        "DOCUMENT DEPTH: a knowledge_doc is written for a reader who was not in the session and must be able to act "
        "without the transcript. Its content_preview is the complete structured body of the document: every name, "
        "value, step, condition and boundary the session verified, each stated once, in the document's own words — "
        "no restatement of the review, no filler, no summary of what its headings already say. Its length follows "
        "its content, within the limits the knowledge base sets for the page type: a project experience card "
        "(实战经验卡) stays within 80 lines and a lite card (轻记卡) within 20 lines; a project-domain page carries "
        "only the difference the session verified (已证差量), never a restatement of what the page already holds.\n"
        f"{card_threshold_paragraph}"
        f"{skill_sections_note}"
        f"{skill_cadence_note}"
        f"{hand_distilled_note}"
        "Allowed target_kind values:\n"
        f'1. "knowledge_doc": relative_path under "{default_doc_prefix}{today_ymd}-slug.md", action="create|update", '
        "content_preview=the complete structured markdown body of the document (see DOCUMENT DEPTH). "
        "STRUCTURE BY PAGE TYPE: when the item is routed to a Wiki page type that declares its own structure "
        "(for example an incident page, a T5 practice card, a T5b lite card, a project-domain page or a card "
        "template), content_preview follows that type's own schema only and MUST NOT append the generic note "
        "sections named below. Only a generic note with no page type of its own carries frontmatter "
        f"including freshness_tier (volatile|evolving|evergreen), last_verified: {today_ymd}, valid_until, "
        f'and sections "## 适用前提与失效条件" and "## 分歧与反例"{knowledge_doc_routing}.\n'
        '2. "flywheel_rule": ONLY emit for items in eligible_promotions (either red_silent or occurrence_count>=3) '
        "that pass BOTH the 6-MONTH SURVIVAL TEST (still valid 6 months later + concretely changes future decisions + "
        "not already covered by existing_rules) AND the STRUCTURE-FIRST PRINCIPLE (if a pitfall can be deterministically "
        'blocked by lint/AST/Hook/automated test, do NOT emit a prose flywheel_rule — record it in the optional '
        'top-level "structural_backlog" array instead). Global rules MUST apply cross-project ("projects":["generic"] '
        "or multiple projects; single-project specifics belong in a project experience/incident card, not a global rule). "
        "When existing_rules is near the active cap or overlaps an existing rule, prefer merging by setting "
        '"supersedes_rule_id" to the replaced rule_id (Merge-Before-Create). '
        'relative_path=null, action="register_rule", MUST include rule_payload with keys: '
        '{"title":"简短中文标题","domain":"engineering","projects":["generic"],"triggers":["kw1","kw2"],'
        '"checklist":["检查项1","检查项2"],"forbidden_routes":["禁忌路线"],'
        '"why":"防什么具体故障","apply_when":"情境触发征兆","sunset_condition":"失效前提",'
        '"root_cause_key":"optional-key","supersedes_rule_id":"optional-replaced-rule-id"}.\n'
        '3. "skill_improvement" (ONLY for high-value repeated multi-step workflows from repeated_workflows): '
        'relative_path="<skill-dir>/SKILL.md", action="create|update". For action="update" the directory MUST be the name of '
        "an existing skill from existing_skill_names (for example repeated_workflows[].existing_skill_match), never a new "
        'directory; for action="create" it MUST be a name that does not exist yet. requires_approval=true, '
        'approval_reason="简述为何值得封装或优化该 Skill", '
        'skill_route={"hit":true,"action":"create|update","target_skill":"<slug>","reason":"..."}. '
        'content_preview depends on the action: for action="create" it MUST be a complete valid SKILL.md starting with '
        'YAML frontmatter "---\\nname: <slug>\\ndescription: ...\\n---\\n\\n# ..." (250-500 chars); for action="update" it MUST be '
        'ONLY the incremental Markdown section to append at the END of the existing SKILL.md, starting with a "## " heading '
        "(200-500 chars), with NO frontmatter, NO \"# \" title and NO re-writing of the existing sections.\n"
        f"{caps_sentence}"
        "Reserve at least one slot for a worthy knowledge_doc item: a rule or a Skill must not crowd out the "
        "experience card of a session that deserves one. "
        "Return STRICT JSON ONLY:\n"
        '{"planned_writes":[{"target_kind":"...","action":"...","title":"...","summary":"...","relative_path":"... or null",'
        '"source_session_keys":["..."],"content_preview":"...","rule_payload":{...},"skill_route":{...}'
        + (',"wiki_route":{"page_type":"...","project":"... or null","reason":"..."}' if routable else "")
        + "}]}\n"
        'Optional top-level key when structure-first items apply: '
        '"structural_backlog":[{"title":"可选：可由lint/AST/Hook/测试拦截的坑","mechanism":"lint|ast|hook|test","reason":"..."}].'
    )
    return instructions, json.dumps(payload, ensure_ascii=False)


def _build_p03_prompt(
    review_findings: dict[str, Any],
    existing_rules: list[RuleRecord],
    existing_skills: list[dict[str, Any]] | None,
    max_write_set: int,
    default_doc_prefix: str,
    phase: str,
    *,
    routing_candidates: RoutingCandidates | None = None,
    existing_skill_sections: dict[str, list[str]] | None = None,
    max_domain_writes: int | None = None,
    total_write_set: int | None = None,
    max_skill_writes_per_run: int = 0,
    skill_create_weekly_only: bool = False,
) -> StagePrompt:
    """The P03 prompt of a batch.

    ``max_write_set`` is the cap on the items that are not project-domain pages. When the
    plan may hold domain pages, ``max_domain_writes`` is the cap they are counted under,
    apart from the others, and ``total_write_set`` the bound on the plan as a whole;
    without them a Wiki that declares domain pages keeps the single cap it had.
    """
    today_ymd = shanghai_today_ymd()
    instructions, payload_json = _build_p03_prompt_parts(
        review_findings,
        existing_rules,
        existing_skills,
        max_write_set,
        default_doc_prefix,
        phase,
        routing_candidates=routing_candidates,
        existing_skill_sections=existing_skill_sections,
        max_domain_writes=max_domain_writes,
        total_write_set=total_write_set,
        max_skill_writes_per_run=max_skill_writes_per_run,
        skill_create_weekly_only=skill_create_weekly_only,
        today=today_ymd,
    )
    return StagePrompt(instructions, payload_json, today_ymd=today_ymd)


# How each stage prompt opens. A stage prompt is the only text that is split for prefix
# caching: the format-repair request, and anything else a runner sends, goes out as it came in.
P02_STAGE_PROMPT_HEAD = "You are the P02 Review Worker of AI Flywheel.\n"
P03_STAGE_PROMPT_HEAD = "You are the P03 Route & Write-Plan Worker of AI Flywheel.\n"
_STAGE_PROMPT_HEADS = (P02_STAGE_PROMPT_HEAD, P03_STAGE_PROMPT_HEAD)

# What stands in for the current date inside the cached instructions; the user message says
# what the date is.
TODAY_PLACEHOLDER = "<TODAY>"

DEFAULT_WORKER_SYSTEM_PROMPT = (
    "You are an AI Flywheel workflow worker. "
    "Return strictly valid JSON with no markdown prose outside JSON."
)


def p03_has_writable_input(review_findings: dict[str, Any]) -> bool:
    """Whether anything in a review can become a write plan item.

    These are exactly the inputs `_build_p03_prompt` hands the planner: the findings it keeps,
    the eligible promotions, the events and the repeated workflows. With none of them the plan
    is empty whatever the planner is asked. A finding the prompt keeps is one whose `worthy`
    is anything but `False`. An entry of a shape the prompt cannot read counts as input: the
    planner is then shown what it was always shown, and refuses it the way it always did.
    """
    findings = review_findings.get("findings", [])
    if not isinstance(findings, list) or any(
        not isinstance(finding, dict) or finding.get("worthy", True) is not False for finding in findings
    ):
        return True
    if review_findings.get("eligible_promotions") or review_findings.get("repeated_workflows"):
        return True
    if normalize_experience_candidates(review_findings.get("experience_candidates")):
        return True
    events = review_findings.get("events")
    if not events:
        return False
    return not isinstance(events, (list, tuple)) or any(isinstance(event, dict) for event in events)


def format_prefix_cache_messages(
    instructions: str,
    payload_json: str,
    *,
    base_system_prompt: str = DEFAULT_WORKER_SYSTEM_PROMPT,
    today: str | None = None,
) -> tuple[str, str]:
    """Turn structured ``(instructions, payload_json)`` into a cacheable ``(system, user)`` pair.

    Replaces ``today`` inside ``instructions`` with ``TODAY_PLACEHOLDER`` so the cached
    prefix stays stable across days, and prepends today's Shanghai date to ``user``.
    """
    date_header = ""
    today_ymd = today if today is not None else shanghai_today_ymd()
    if today_ymd and today_ymd in instructions:
        instructions = instructions.replace(today_ymd, TODAY_PLACEHOLDER)
        date_header = (
            f"Today's date (Asia/Shanghai) is {today_ymd}. "
            f"Where the instructions say {TODAY_PLACEHOLDER}, they mean this date.\n\n"
        )
    return f"{base_system_prompt}\n\n{instructions}", f"{date_header}{payload_json}"


def split_prompt_for_prefix_cache(
    prompt: str,
    *,
    base_system_prompt: str = DEFAULT_WORKER_SYSTEM_PROMPT,
    today: str | None = None,
) -> tuple[str, str] | None:
    """Split a stage prompt into a cacheable ``system`` message and a per-batch ``user`` message.

    When ``prompt`` is a structured :class:`StagePrompt` returned by ``_build_p02_prompt`` or
    ``_build_p03_prompt``, its ``(instructions, payload_json)`` parts are formatted directly
    with zero string searching or JSON reparsing. Flat-string callers (such as legacy callers
    and direct string tests) continue to be parsed via the stage-header + trailing JSON object
    fallback; any non-stage text returns ``None`` and is sent unchanged.
    """
    if isinstance(prompt, StagePrompt):
        return format_prefix_cache_messages(
            prompt.instructions,
            prompt.payload_json,
            base_system_prompt=base_system_prompt,
            today=today if today is not None else prompt.today_ymd,
        )
    if not prompt.startswith(_STAGE_PROMPT_HEADS):
        return None
    index = prompt.rfind("\n\n{")
    if index == -1:
        return None
    instructions, payload_text = prompt[:index], prompt[index + 2 :]
    try:
        payload = json.loads(payload_text)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    return format_prefix_cache_messages(
        instructions,
        payload_text,
        base_system_prompt=base_system_prompt,
        today=today,
    )
