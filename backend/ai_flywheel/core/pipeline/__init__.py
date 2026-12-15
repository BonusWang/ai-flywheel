"""The P00–P07 pipeline package.

The public import surface stays :mod:`ai_flywheel.core.orchestrator`; this package
holds the implementation split by concern:

- ``constants``  — node registry, source labels and the pipeline's errors;
- ``events``     — the in-process SSE broker;
- ``git_commit`` — the optional P04 post-write local Git trail;
- ``helpers``    — candidate normalisation, promotion and routing helpers;
- ``context``    — typed :class:`PipelineContext` and :class:`StageTracker`;
- ``recovery``   — :class:`RunRecoveryRunner` (heartbeat, lock checkpoints and terminal paths);
- ``stage_pre_approval`` / ``stage_post_approval`` — typed P00–P03 and P04–P07 stage runners;
- ``coordinator``— :class:`WorkflowOrchestrator` composing the collaborators.
"""
from ai_flywheel.core.pipeline.constants import (
    LANDING_FAILED_REASON,
    NODE_TEMPLATES,
    PLAN_SOURCE_LABELS,
    REVIEW_SOURCE_LABELS,
    ApprovalLockBusy,
    BackgroundRunStartError,
    LockLostError,
    WorkflowLockError,
)
from ai_flywheel.core.pipeline.context import PipelineContext, StageTracker
from ai_flywheel.core.pipeline.coordinator import WorkflowOrchestrator
from ai_flywheel.core.pipeline.events import EventBroker
from ai_flywheel.core.pipeline.git_commit import commit_p04_written_files

__all__ = [
    "LANDING_FAILED_REASON",
    "NODE_TEMPLATES",
    "PLAN_SOURCE_LABELS",
    "REVIEW_SOURCE_LABELS",
    "ApprovalLockBusy",
    "BackgroundRunStartError",
    "EventBroker",
    "LockLostError",
    "PipelineContext",
    "StageTracker",
    "WorkflowLockError",
    "WorkflowOrchestrator",
    "commit_p04_written_files",
]
