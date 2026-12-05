from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from ai_flywheel.config import FlywheelConfig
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
    utc_now_iso,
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

    def probe_local_skills(self) -> list[dict[str, Any]]:
        """Read-only filesystem probe for user-configured Skill directories (no registry state)."""
        discovered: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_dir in self.cfg.capabilities.skills_dirs:
            root = self.cfg.resolve_path(raw_dir)
            if not root.exists() or not root.is_dir():
                continue
            for skill_md in sorted(root.glob("*/SKILL.md")):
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
        return discovered

    def match_rules(self, task: str, project: str = "generic") -> list[RuleRecord]:
        """Match active rules (`unverified_active` and `verified_active`) against task text."""
        lower_task = task.lower()
        lower_proj = (project or "generic").lower()
        active_statuses = {RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.VERIFIED_ACTIVE}
        scored: list[tuple[int, RuleRecord]] = []

        for rule in self.db.list_rules():
            if rule.status not in active_statuses:
                continue
            rule_projects = [p.lower() for p in rule.projects]
            if lower_proj != "generic" and "generic" not in rule_projects and lower_proj not in rule_projects:
                continue
            score = 0
            for trig in rule.triggers:
                t = trig.strip().lower()
                if t and t in lower_task:
                    score += 10
            # Fallback token overlap with title
            if score == 0:
                title_tokens = [w for w in re.split(r"[\s/\-_,，。:：]+", rule.title.lower()) if len(w) >= 2]
                hits = sum(1 for tok in title_tokens if tok in lower_task)
                if hits >= 2:
                    score += hits * 3
            if score > 0:
                if rule.status == RuleStatus.VERIFIED_ACTIVE:
                    score += 2
                scored.append((score, rule))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in scored[:5]]

    def suggest_skills(self, task: str, matched_rules: list[RuleRecord]) -> list[dict[str, Any]]:
        skills = self.probe_local_skills()
        if not skills:
            return []
        rule_skill_names = {s for r in matched_rules for s in r.applicable_skills}
        lower_task = task.lower()
        out: list[dict[str, Any]] = []
        for sk in skills:
            score = 0
            if sk["name"] in rule_skill_names:
                score += 20
            if sk["name"].lower() in lower_task:
                score += 15
            desc_tokens = [w for w in re.split(r"[\s,，。;；]+", sk["description"].lower()) if len(w) >= 3]
            score += sum(1 for t in desc_tokens[:12] if t in lower_task)
            if score > 0:
                out.append({**sk, "score": score})
        out.sort(key=lambda x: x["score"], reverse=True)
        return out[:3]

    def preflight_activate(self, req: PreflightRequest) -> PreflightResponse:
        mode = self.policies.determine_anti_laziness_mode(req.task, req.mode)
        # The structured response keeps carrying the full cards; only the injected
        # compact context is incremental, so a continuation turn does not repeat
        # what the same session was already told in an earlier turn.
        policy_card = self.policies.render_anti_laziness_card(mode)
        prefs_card = self.policies.render_user_preferences_card()
        session_key = f"{req.client}:{req.session_id}" if req.session_id else ""
        history = self.db.list_session_preflight_history(session_key) if session_key else []
        prior_modes = {str(entry.get("anti_laziness_mode") or "") for entry in history}
        prior_rule_ids = {
            rid for entry in history for rid in (entry.get("matched_rule_ids") or [])
        }
        matched_rules = self.match_rules(req.task, req.project)
        for rule in matched_rules:
            self.db.increment_rule_hit(rule.rule_id)
        suggested_skills = self.suggest_skills(req.task, matched_rules)
        knowledge_silenced = not extract_preflight_signal_terms(req.task)
        already_surfaced = (
            set(self.db.list_session_preflight_knowledge_pointers(session_key))
            if session_key
            else set()
        )
        knowledge_hits = self.db.search_knowledge_fts(
            req.task,
            limit=4,
            preflight_mode=True,
            exclude_paths=already_surfaced,
            project=req.project,
        )
        open_dissents = self.db.get_open_dissents_by_targets([r.rule_id for r in matched_rules])
        freshness_map = self.db.get_knowledge_freshness_map([str(h.get("doc_path", "")) for h in knowledge_hits])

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
        is_continuation = bool(history)
        compact_policy_card = policy_card
        compact_prefs_card = prefs_card
        if is_continuation:
            compact_prefs_card = ""
            if mode == "execution" and "execution" not in prior_modes:
                # First upgrade from baseline to execution: add only the execution rules.
                compact_policy_card = self.policies.render_anti_laziness_card(
                    "execution", include_baseline=False
                )
            else:
                compact_policy_card = ""
        new_rules = [r for r in matched_rules if r.rule_id not in prior_rule_ids]

        compact_lines: list[str] = []
        if compact_policy_card:
            compact_lines.append(compact_policy_card)
        if compact_prefs_card:
            compact_lines.append(compact_prefs_card)
        if new_rules:
            compact_lines.append("[命中先例规则]")
            for r in new_rules:
                badge = "已验证" if r.status == RuleStatus.VERIFIED_ACTIVE else "待自然验证"
                compact_lines.append(f"- ({r.rule_id} · {badge}) {r.title}")
                if r.checklist:
                    compact_lines.append("  必查: " + " | ".join(r.checklist[:3]))
                if r.forbidden_routes:
                    compact_lines.append("  禁用路线: " + " | ".join(r.forbidden_routes[:2]))
                for dis in (open_dissents.get(r.rule_id) or [])[:2]:
                    scope = f"（条件: {dis['condition_scope']}）" if dis.get("condition_scope") else ""
                    compact_lines.append(f"  ⚠️ 已知分歧/例外: {dis['counter_claim'][:120]}{scope}")
        if suggested_skills:
            compact_lines.append(
                "[推荐 Skill] " + ", ".join(s["name"] for s in suggested_skills)
            )
        if knowledge_hits:
            formatted_hits = [
                f"{h['doc_path']} ⚠️[已过复核期，执行前请先核实]" if h.get("is_expired") else h["doc_path"]
                for h in knowledge_hits
            ]
            compact_lines.append("[关联知识指针] " + ", ".join(formatted_hits))
        if mode == "execution" and new_rules:
            # A closing nudge, never a gate: a rule only moves forward on an explicit
            # outcome with evidence, but the task that just used it is the right moment
            # to ask for one.
            compact_lines.append(
                "[收尾提醒] 本任务命中先例规则，完成真实验证后请调用 "
                "flywheel_record_outcome 提交结构化回执以更新规则验证状态。"
            )

        receipt_id = f"pf-{uuid.uuid4().hex[:12]}"
        task_fp = canonical_hash({"task": req.task, "project": req.project})
        receipt_payload = {
            "receipt_id": receipt_id,
            "client": req.client,
            "session_id": req.session_id,
            "turn_id": req.turn_id,
            "project": req.project,
            "task_fingerprint": task_fp,
            "anti_laziness_mode": mode,
            "matched_rule_ids": [r.rule_id for r in matched_rules],
            "policy_deduped": is_continuation,
            "suggested_skills": [s["name"] for s in suggested_skills],
            "knowledge_pointers": [h["doc_path"] for h in knowledge_hits],
            "knowledge_retrieval_silenced": knowledge_silenced,
            "created_at": utc_now_iso(),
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
        # D6 (2026-11-23): every card surfaced by a persisted preflight gets surface_count +1.
        self.db.record_knowledge_surfaces(
            [str(hit.get("doc_path", "")) for hit in knowledge_hits],
            receipt_payload["created_at"],
        )

        # Refresh rule records with incremented hit counts
        refreshed_rules = [self.db.get_rule(r.rule_id) or r for r in matched_rules]
        return PreflightResponse(
            receipt_id=receipt_id,
            receipt_hash=receipt_hash,
            anti_laziness_mode=mode,
            policy_card=policy_card,
            user_preferences_card=prefs_card,
            matched_rules=refreshed_rules,
            suggested_skills=suggested_skills,
            knowledge_hits=knowledge_hits,
            compact_context="\n".join(compact_lines),
        )

    def register_rule(self, req: CreateRuleRequest, *, root_cause_key: str | None = None) -> RuleRecord:
        safe_title = sanitize_and_check_secrets(req.title, context="rule:title")
        safe_checklist = [sanitize_and_check_secrets(c, context="rule:checklist") for c in req.checklist]
        safe_forbidden = [sanitize_and_check_secrets(f, context="rule:forbidden") for f in req.forbidden_routes]

        rid = req.rule_id or f"rule-{uuid.uuid4().hex[:8]}"
        existing = self.db.get_rule(rid)
        if existing:
            now = utc_now_iso()
            existing.title = safe_title
            existing.domain = req.domain
            existing.projects = req.projects or existing.projects
            existing.triggers = req.triggers or existing.triggers
            existing.checklist = safe_checklist or existing.checklist
            existing.forbidden_routes = safe_forbidden or existing.forbidden_routes
            existing.applicable_skills = req.applicable_skills or existing.applicable_skills
            existing.source_pointers = req.source_pointers or existing.source_pointers
            if root_cause_key:
                existing.root_cause_key = root_cause_key
            existing.version += 1
            if existing.effective_from is None:
                existing.effective_from = now
            if existing.status in {RuleStatus.NEEDS_REVISION, RuleStatus.DORMANT}:
                existing.status = RuleStatus.UNVERIFIED_ACTIVE
                existing.dormant_at = None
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

        now = utc_now_iso()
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
            revalidation_history=[
                {
                    "at": now,
                    "event": "registered_unverified_active",
                    "version": 1,
                }
            ],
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

    def promote_observation(
        self, obs_id: str, *, actor: str = "user"
    ) -> tuple[dict[str, Any], RuleRecord] | None:
        """Promote one mistake observation into a trial rule.

        The promotion is one decision, not four: the triggers are read off the
        observation, the rule is registered, the observation is marked
        ``promoted`` and the move is audited. Returns ``None`` when the
        observation does not exist.
        """
        obs = self.db.get_mistake_observation(obs_id)
        if not obs:
            return None
        base_title = _RULE_TITLE_PREFIX_RE.sub("", str(obs["title"] or "").strip())
        triggers = derive_phrase_triggers(base_title) or ["review"]
        sess_keys = obs.get("session_keys") or []
        req = CreateRuleRequest(
            title=f"{RULE_TITLE_PREFIX}{base_title[:36]}",
            domain="engineering",
            projects=["generic"],
            triggers=triggers,
            checklist=[
                obs.get("truth") or "执行前核对前置条件并真实验证",
                "保留真实运行证据并提交结构化回执",
            ],
            forbidden_routes=[obs.get("thinking_root_cause") or "跳过前置核查直接盲改"],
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
            payload={"rule_id": rule.rule_id},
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
                rule.natural_pass_count += 1
                if rule.status == RuleStatus.UNVERIFIED_ACTIVE:
                    rule.status = RuleStatus.VERIFIED_ACTIVE
                if not rule.effective_from:
                    rule.effective_from = utc_now_iso()
                rule.revalidation_history.append(
                    {
                        "at": utc_now_iso(),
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
                rule.recurrence_count += 1
                rule.status = RuleStatus.NEEDS_REVISION
                rule.revalidation_history.append(
                    {
                        "at": utc_now_iso(),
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

    def mark_rule_recurrence(self, rule_id: str, reason: str, session_key: str = "") -> RuleRecord | None:
        rule = self.db.get_rule(rule_id)
        if not rule:
            return None
        prev = rule.status.value
        rule.recurrence_count += 1
        rule.status = RuleStatus.NEEDS_REVISION
        rule.revalidation_history.append(
            {
                "at": utc_now_iso(),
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
        now = utc_now_iso()
        prev = rule.status.value
        rule.status = new_status
        if new_status in {RuleStatus.UNVERIFIED_ACTIVE, RuleStatus.VERIFIED_ACTIVE}:
            rule.dormant_at = None
            # Activation opens the effective window: fill a missing start, and
            # refresh it when the rule comes back from dormant or retired.
            if not rule.effective_from or prev in {RuleStatus.DORMANT.value, RuleStatus.RETIRED.value}:
                rule.effective_from = now
            rule.effective_to = None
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
        return self.db.upsert_rule(rule)
