"""Compatibility facade for the deterministic experience-candidate contract.

The implementation lives in `adapters/runners/experience.py` because the runner layer
validates P02 replies and prompts P03; keeping it there respects the layer direction
(entry -> runtime -> core -> adapters). Core code may import it from either path.
"""
from __future__ import annotations

from ai_flywheel.adapters.runners.experience import (
    EXPERIENCE_CANDIDATE_LIMIT,
    EXPERIENCE_KINDS,
    VERIFIED_EVIDENCE_KINDS,
    dedupe_experience_candidates,
    experience_dedupe_key,
    normalize_experience_candidates,
    normalize_experience_kind,
    normalize_root_cause_key,
    validate_experience_candidate,
)

__all__ = [
    "EXPERIENCE_CANDIDATE_LIMIT",
    "EXPERIENCE_KINDS",
    "VERIFIED_EVIDENCE_KINDS",
    "dedupe_experience_candidates",
    "experience_dedupe_key",
    "normalize_experience_candidates",
    "normalize_experience_kind",
    "normalize_root_cause_key",
    "validate_experience_candidate",
]
