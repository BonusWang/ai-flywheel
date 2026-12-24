"""Evidence projections for a delivery. Unknown observations stay absent from verdicts."""

from collections import Counter, defaultdict
from typing import Any

from ai_flywheel.models import CheckResult, OutcomeCheck, VerificationKind
from ai_flywheel.storage.db.knowledge_repo import normalize_knowledge_doc_path


def diagnose(check: OutcomeCheck, recommended: bool | None) -> tuple[str, str]:
    """A failure of the named check is direct evidence only for an eligible repeat."""
    item = check.experience
    if item.scope_change or item.applicable is False or item.opportunity is False:
        return "excluded", ""
    if not (item.history_ref.strip() and item.applicable and item.opportunity):
        return "unknown", "R10"
    if check.kind != VerificationKind.REAL or not any(e.strip() for e in check.evidence):
        return "unknown", "R10"
    if check.result == CheckResult.PASS:
        if item.executed and not (item.invalid_method or item.missed_check):
            return "clear", ""
        return "unknown", "R10"
    if check.result != CheckResult.FAIL:
        return "unknown", "R10"

    stages = [item.captured, item.approved, recommended, item.delivered,
              item.read, item.adopted, item.executed]
    for index, value in enumerate(stages, 1):
        if value is False:
            return "recurred", f"R{index:02}"
    if item.missed_check:
        return "recurred", "R09"
    if item.executed and item.invalid_method:
        return "recurred", "R08"
    return "recurred", "R10"


def project_experience(checks: list[OutcomeCheck], pointers: set[str], used: list[str],
                       verified: set[str], knowledge_root) -> dict[str, Any]:
    """One card per delivery and one verdict per scoped root, including child checks."""
    cards = {path: {"recommended": path in pointers, "effective": path in verified}
             for path in sorted(pointers.union(used))}
    roots = {}
    priority = {"excluded": 0, "unknown": 1, "clear": 2, "recurred": 3}
    for check in checks:
        item = check.experience
        if item is None:
            continue
        if not any(s.strip() for s in check.evidence):
            raise ValueError("Experience stages require evidence on the associated check.")
        path = normalize_knowledge_doc_path(item.path, knowledge_root)
        if item.path and (not path or path not in cards and not item.history_ref.strip()):
            raise ValueError("Experience path requires a recommendation, use or prior reference.")
        recommended = path in pointers if path else None
        if item.delivered and not recommended:
            raise ValueError("Delivery evidence requires a pointer on the bound preflight.")
        if path:
            if item.adopted is not None and item.adopted != (path in used):
                raise ValueError("Adoption conflicts with used_knowledge_paths.")
            card = cards.setdefault(path, {"recommended": False, "effective": False})
            for stage in ("delivered", "read", "adopted", "executed", "applicable"):
                value = getattr(item, stage)
                if value is not None:
                    if stage in card and card[stage] != value:
                        raise ValueError(f"Conflicting evidence for {stage}.")
                    card[stage] = value
            if card["effective"] and any(card.get(k) is False for k in ("read", "adopted", "executed", "applicable")):
                raise ValueError("Contradictory knowledge verification.")
        if path and path in used and not recommended:
            # A direct lookup bypasses recommendation and delivery.
            recommended = None
        verdict, reason = diagnose(check, recommended)
        key = (item.root_cause_key.strip().casefold(), item.scope.strip().casefold())
        if not all(key):
            raise ValueError("Experience requires a root cause and scope.")
        if key not in roots or priority[verdict] > priority[roots[key]["verdict"]]:
            roots[key] = dict(root=key[0], scope=key[1], verdict=verdict, reason=reason)
        if path and (item.invalid_method or item.missed_check or verdict == "excluded"):
            card["effective"] = False
        if path and verdict == "recurred":
            card["review"] = True
            card["effective"] = False
    for path in used:
        cards[path]["adopted"] = True
        if cards[path].get("executed") is not True:
            cards[path]["effective"] = False
    return {"cards": cards, "roots": list(roots.values())}


def card_signals(deliveries):
    counts = defaultdict(Counter)
    for delivery in deliveries:
        for path, card in delivery.get("experience", {}).get("cards", {}).items():
            if card.get("review"):
                counts[path]["review"] += 1
            elif card.get("applicable") is False:
                counts[path]["irrelevant"] += 1
            elif card.get("effective"):
                counts[path]["effective"] += 1
    return counts


def shadow_ranking(hits, task, project, deliveries, *, protected=False):
    """Explain a proposed order without changing actual exposure or injecting extra text."""
    signals = card_signals(deliveries)
    ranked = []
    for rank, hit in enumerate(hits, 1):
        path = hit["doc_path"]
        explicit = path.rsplit("/", 1)[-1].casefold() in task.casefold()
        owner = str(hit.get("project_id") or "generic").casefold()
        cross_project = owner != "generic" and project.casefold() not in {"", "generic", owner}
        counts = signals[path]
        reasons = []
        if protected or explicit:
            reasons.append("protected" if protected else "explicit")
        if cross_project:
            reasons.append("other_project")
        if hit.get("is_expired"):
            reasons.append("expired")
        if counts["review"] >= 2 or counts["irrelevant"] >= 2:
            reasons.append("review")
        if counts["effective"] >= 2:
            reasons.append("reused")
        omit = bool({"other_project", "expired", "review"}.intersection(reasons)) and not (protected or explicit)
        ranked.append(dict(path=path, rank=rank, reasons=reasons, omit=omit))
    if not protected:
        ranked.sort(key=lambda row: (row["omit"], "explicit" not in row["reasons"],
                                     "reused" not in row["reasons"]))
    return ranked


def experience_metrics(deliveries, runs=()):
    supply = Counter()
    for run in runs:
        for node in run.nodes:
            if node.node_id != "P02_REVIEW":
                continue
            for item in node.payload.get("experience_candidates") or []:
                if isinstance(item, dict) and item.get("kind") in {"success", "correction"}:
                    supply[item["kind"]] += 1
            supply["merged"] += (node.payload.get("experience_counts") or {}).get("merged", 0)
        if run.status == "PASS":
            supply["approved"] += sum(bool(w.experience_id and w.approved) for w in run.planned_writes)
    counts = Counter()
    reasons = Counter()
    for delivery in deliveries:
        data = delivery.get("experience")
        if not data:
            counts["unobserved"] += 1
            continue
        for card in data["cards"].values():
            if card["recommended"]:
                counts["recommended"] += 1
                counts["delivered"] += card.get("delivered") is True
                counts["delivery_unknown"] += card.get("delivered") is None
                if card.get("delivered"):
                    counts["read"] += card.get("read") is True
                    counts["read_unknown"] += card.get("read") is None
            counts["adopted"] += card.get("adopted") is True
            counts["effective"] += card["effective"]
        for root in data["roots"]:
            counts[root["verdict"]] += 1
            if root["reason"]:
                reasons[root["reason"]] += 1
    signals = card_signals(deliveries)
    return dict(deliveries=len(deliveries), reasons=dict(reasons), supply=dict(supply),
                review=sum(bool(s["review"] or s["irrelevant"] >= 2) for s in signals.values()),
                reuse=sum(s["effective"] >= 2 and not s["review"] and s["irrelevant"] < 2
                          for s in signals.values()), **counts)
