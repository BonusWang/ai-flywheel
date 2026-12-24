"""The runner layer: where a batch's review and write plan come from.

Six collaborators, one contract:

- `contracts` — the wire format: where a plan or review came from, why a reply was
  refused, and the shared text helpers.
- `normalizers` — one planner item → one deterministic write (or a drop with a reason).
- `outcomes` — one runner reply → a plan or a review, or a refusal that fails the node.
- `prompts` — the P02 and P03 prompts.
- `heuristic` — the local dry-run planner.
- `clients` — the CLI and API runners, plus `resolve_runner_mode` / `build_runner`.
"""
from __future__ import annotations

# `httpx` is part of this package's surface: the reliability tests patch
# `runners.httpx.post` to simulate a gateway.
import httpx  # noqa: F401

from ai_flywheel.adapters.runners.clients import (
    CliSubprocessRunner,
    OpenAICompatibleRunner,
    build_runner,
    resolve_runner_mode,
)
from ai_flywheel.adapters.runners.contracts import (
    P02_MAX_SESSIONS,
    P03_ITEM_REQUIRED_KEYS,
    P03_REPAIR_ITEM,
    P03_REPAIR_SCHEMA_HINT,
    P03_REPAIR_SCHEMA_HINT_WITH_ROUTE,
    PLAN_SOURCE_CLI,
    PLAN_SOURCE_HEURISTIC,
    PLAN_SOURCE_MODEL,
    PLAN_SOURCE_SHORT_CIRCUIT,
    REVIEW_EMPTY_FINDINGS,
    REVIEW_EMPTY_REPLY,
    REVIEW_FINDINGS_NOT_LIST,
    REVIEW_SOURCE_CLI,
    REVIEW_SOURCE_HEURISTIC,
    REVIEW_SOURCE_MODEL,
    REVIEW_SOURCE_UNDECLARED,
    REVIEW_UNPARSABLE_REPLY,
    SUPPORTED_TARGET_KINDS,
    BaseWorkflowRunner,
    ModelCallError,
    PlanDiagnostics,
    PlanOutcome,
    PlanUnavailableError,
    ReviewDiagnostics,
    ReviewUnavailableError,
    _RAW_ID_TITLE_RE,
    _clean_title,
    is_single_project_rule_projects,
    normalize_rule_payload,
)
from ai_flywheel.adapters.runners.heuristic import DryRunHeuristicRunner
from ai_flywheel.adapters.runners.normalizers import (
    DOMAIN_SIGNAL_KEYS,
    empty_domain_signals,
    normalize_domain_signals,
    normalize_experience_candidates,
)
from ai_flywheel.adapters.runners.outcomes import (
    _plan_from_items,
    _plan_from_runner_output,
    _review_from_runner_output,
    deposit_page_types,
)
from ai_flywheel.adapters.runners.prompts import (
    P02_MIDDLE_OMITTED,
    P02_SESSION_HEAD_CHARS,
    P02_SESSION_TAIL_CHARS,
    P02_SESSION_TEXT_LIMIT,
    StagePrompt,
    _build_p02_prompt,
    _build_p03_prompt,
    _p03_deposit_text,
    excerpt_session_text,
)

__all__ = [
    "DOMAIN_SIGNAL_KEYS",
    "BaseWorkflowRunner",
    "CliSubprocessRunner",
    "DryRunHeuristicRunner",
    "ModelCallError",
    "OpenAICompatibleRunner",
    "P02_MAX_SESSIONS",
    "P02_MIDDLE_OMITTED",
    "P02_SESSION_HEAD_CHARS",
    "P02_SESSION_TAIL_CHARS",
    "P02_SESSION_TEXT_LIMIT",
    "P03_ITEM_REQUIRED_KEYS",
    "P03_REPAIR_ITEM",
    "P03_REPAIR_SCHEMA_HINT",
    "P03_REPAIR_SCHEMA_HINT_WITH_ROUTE",
    "PLAN_SOURCE_CLI",
    "PLAN_SOURCE_HEURISTIC",
    "PLAN_SOURCE_MODEL",
    "PLAN_SOURCE_SHORT_CIRCUIT",
    "PlanDiagnostics",
    "PlanOutcome",
    "PlanUnavailableError",
    "REVIEW_EMPTY_FINDINGS",
    "REVIEW_EMPTY_REPLY",
    "REVIEW_FINDINGS_NOT_LIST",
    "REVIEW_SOURCE_CLI",
    "REVIEW_SOURCE_HEURISTIC",
    "REVIEW_SOURCE_MODEL",
    "REVIEW_SOURCE_UNDECLARED",
    "REVIEW_UNPARSABLE_REPLY",
    "ReviewDiagnostics",
    "ReviewUnavailableError",
    "SUPPORTED_TARGET_KINDS",
    "StagePrompt",
    "build_runner",
    "deposit_page_types",
    "empty_domain_signals",
    "excerpt_session_text",
    "httpx",
    "is_single_project_rule_projects",
    "normalize_domain_signals",
    "normalize_experience_candidates",
    "normalize_rule_payload",
    "resolve_runner_mode",
    "_RAW_ID_TITLE_RE",
    "_build_p02_prompt",
    "_build_p03_prompt",
    "_clean_title",
    "_p03_deposit_text",
    "_plan_from_items",
    "_plan_from_runner_output",
    "_review_from_runner_output",
]
