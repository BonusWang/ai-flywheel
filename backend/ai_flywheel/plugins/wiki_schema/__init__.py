"""The Wiki gate: the contract a mounted Wiki imposes on what may be written.

Eleven collaborators, one contract:

- `schema` — the mounted Wiki's `.wiki-schema.md`: how to read it, contract versions,
  and which path segments no write may touch.
- `routing_models` — routing data models (`DepositRouting`, `RouteContext`,
  `RouteDecision`, `RoutingCandidates`), reason vocabularies, and schema projections.
- `router` — where a knowledge document belongs: declared route validated by evidence
  and project/domain discovery.
- `validator` — the write-time check of one document against that contract.
- `t5_adapter` — the generic draft rewritten into the Wiki's practice-card (T5 / T5b)
  or incident-card shape.
- `domain_pages` — project-domain pages built from templates and completed by lossless
  increments.
- `practice_dedup` — two-stage near-duplicate and same-session guard for project
  practice cards.
- `practice_index` — atomic registration of project practice cards in their project
  notes index.
- `global_index` — atomic registration of non-project formal pages in the mounted
  Wiki's root index.
- `postflight` — post-write hooks, topic lint, and rollback resync.
- `gate` — `WikiGate`, the object the rest of the product talks to.
"""
from __future__ import annotations

from ai_flywheel.plugins.wiki_schema.domain_pages import (
    MergeResult,
    build_domain_page,
    is_single_table_name,
    merge_domain_increment,
    page_section_sketch,
    preserves_existing,
)
from ai_flywheel.plugins.wiki_schema.gate import (
    WIKI_GATE_ROOT_MISSING,
    WIKI_GATE_SCHEMA_MISSING,
    WIKI_GATE_SCHEMA_UNREADABLE,
    WikiGate,
    WikiGateContractError,
)
from ai_flywheel.plugins.wiki_schema.global_index import (
    WIKI_INDEX_SIDE_EFFECT_KIND,
    WIKI_INDEX_TYPE,
    WikiIndexError,
    WikiIndexRegistration,
    approved_wiki_index_registration_matches,
    plan_wiki_index_registration,
)
from ai_flywheel.plugins.wiki_schema.postflight import (
    resolve_bash_executable,
    resync_after_rollback,
    run_postflight,
    run_topic_lint,
    work_root_env,
)
from ai_flywheel.plugins.wiki_schema.practice_dedup import (
    ENTITY_KEYED_KINDS,
    PRACTICE_CARD_TYPES,
    build_practice_fingerprint,
    check_practice_duplicate,
    scan_project_practice_cards,
)
from ai_flywheel.plugins.wiki_schema.practice_index import (
    PRACTICE_INDEX_FILE,
    PRACTICE_INDEX_MARKER,
    PRACTICE_INDEX_TYPE,
    PracticeIndexError,
    PracticeIndexRegistration,
    approved_registration_matches,
    plan_practice_index_registration,
    practice_index_write_lock,
)
from ai_flywheel.plugins.wiki_schema.router import (
    CREATE_TARGET_EXISTS,
    DOMAIN_INVENTORY_LIMIT,
    ROUTE_DECLARED,
    ROUTE_EVIDENCE,
    ROUTE_PATH,
    SECRET_LEAK_BLOCKED,
    UNROUTED_DOC_REASON,
    UNROUTED_REASON_LABEL,
    UNROUTED_REASON_TEXT,
    UPDATE_NO_NEW_CONTENT,
    DepositRouting,
    RouteContext,
    RouteDecision,
    RoutingCandidates,
    _workspace_segments,
    declared_project,
    discover_domain_pages,
    discover_practice_projects,
    evaluate_route,
    evidence_hits,
    project_of_path,
    routable_page_types,
    select_practice_project,
)
from ai_flywheel.plugins.wiki_schema.schema import (
    DEPOSIT_ROUTING_KEY,
    FORBIDDEN_PATH_SEGMENTS,
    REQUIRED_SCHEMA_BLOCKS,
    SCHEMA_FILE_NAME,
    SUPPORTED_CONTENT_CONTRACT_MAJOR,
    WikiGateError,
    WikiSchemaLoader,
    deposit_routing_rules,
    normalize_relative_path,
    split_frontmatter,
    validate_content_contract_version,
)
from ai_flywheel.plugins.wiki_schema.t5_adapter import (
    INCIDENT_KEPT_FIELDS,
    DraftLayout,
    _CARD_BODY_MAPPERS,
    normalize_planned_document,
)
from ai_flywheel.plugins.wiki_schema.validator import (
    ALLOWED_LOAD_POLICIES,
    MAX_DESCRIPTION_CHARS,
    MAX_TAGS,
    PRACTICE_FIELD_WHITELIST,
    PRACTICE_TYPES,
    T5_MAX_BODY_LINES,
    T5_SECTIONS,
    T5_V5_SECTIONS,
    T5B_MAX_BODY_LINES,
    T5B_SECTIONS,
    WikiGateResult,
    domain_page_issues,
    validate_body,
    validate_document,
)

__all__ = [
    "ALLOWED_LOAD_POLICIES",
    "CREATE_TARGET_EXISTS",
    "DEPOSIT_ROUTING_KEY",
    "DOMAIN_INVENTORY_LIMIT",
    "ENTITY_KEYED_KINDS",
    "FORBIDDEN_PATH_SEGMENTS",
    "INCIDENT_KEPT_FIELDS",
    "MAX_DESCRIPTION_CHARS",
    "MAX_TAGS",
    "PRACTICE_CARD_TYPES",
    "PRACTICE_FIELD_WHITELIST",
    "PRACTICE_INDEX_FILE",
    "PRACTICE_INDEX_MARKER",
    "PRACTICE_INDEX_TYPE",
    "PRACTICE_TYPES",
    "REQUIRED_SCHEMA_BLOCKS",
    "ROUTE_DECLARED",
    "ROUTE_EVIDENCE",
    "ROUTE_PATH",
    "SCHEMA_FILE_NAME",
    "SECRET_LEAK_BLOCKED",
    "SUPPORTED_CONTENT_CONTRACT_MAJOR",
    "T5B_MAX_BODY_LINES",
    "T5B_SECTIONS",
    "T5_MAX_BODY_LINES",
    "T5_SECTIONS",
    "T5_V5_SECTIONS",
    "UNROUTED_DOC_REASON",
    "UNROUTED_REASON_LABEL",
    "UNROUTED_REASON_TEXT",
    "UPDATE_NO_NEW_CONTENT",
    "WIKI_GATE_ROOT_MISSING",
    "WIKI_GATE_SCHEMA_MISSING",
    "WIKI_GATE_SCHEMA_UNREADABLE",
    "WIKI_INDEX_SIDE_EFFECT_KIND",
    "WIKI_INDEX_TYPE",
    "DepositRouting",
    "DraftLayout",
    "MergeResult",
    "PracticeIndexError",
    "PracticeIndexRegistration",
    "RouteContext",
    "RouteDecision",
    "RoutingCandidates",
    "WikiGate",
    "WikiGateContractError",
    "WikiGateError",
    "WikiGateResult",
    "WikiIndexError",
    "WikiIndexRegistration",
    "WikiSchemaLoader",
    "_CARD_BODY_MAPPERS",
    "_workspace_segments",
    "approved_registration_matches",
    "approved_wiki_index_registration_matches",
    "build_domain_page",
    "build_practice_fingerprint",
    "check_practice_duplicate",
    "declared_project",
    "deposit_routing_rules",
    "discover_domain_pages",
    "discover_practice_projects",
    "domain_page_issues",
    "evaluate_route",
    "evidence_hits",
    "is_single_table_name",
    "merge_domain_increment",
    "normalize_planned_document",
    "normalize_relative_path",
    "page_section_sketch",
    "plan_practice_index_registration",
    "plan_wiki_index_registration",
    "practice_index_write_lock",
    "preserves_existing",
    "project_of_path",
    "resolve_bash_executable",
    "resync_after_rollback",
    "routable_page_types",
    "run_postflight",
    "run_topic_lint",
    "scan_project_practice_cards",
    "select_practice_project",
    "split_frontmatter",
    "validate_body",
    "validate_content_contract_version",
    "validate_document",
    "work_root_env",
]
