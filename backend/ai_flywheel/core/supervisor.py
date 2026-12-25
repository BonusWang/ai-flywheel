"""The supervisor service identity: its credential and the full-authority review rules.

A supervisor is an external agent that tracks and reviews batches on the
maintainer's behalf. It presents its own credential. Per the maintainer's
decision of 2026-12-25 that credential carries the maintainer's authority: it
opens the supervisor's own surface (``/api/supervisor/*``) and every HTTP
surface the console uses, and the supervisor may approve any planned write a
batch holds — private pages, incident cards, project configurations, Skills,
rules and destructive actions alike, in every approval mode and as a subset.

What stays its own is the trail. Every supervisor approval and rejection is
recorded under the supervisor's source (``orca-supervisor``), an approval
records its reason and evidence before it claims the run, and a write through
the console's routes with the supervisor's credential is traced as a supervisor
access. Everything here is a plain function of the configuration and of stored
data, so each rule can be read and tested without a running service.
"""
from __future__ import annotations

import base64
import json
import re
import secrets
from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import parse_qsl

from ai_flywheel.config import FlywheelConfig
from ai_flywheel.core.privacy import mask_credential_shapes, redact_structured_brief, strip_private_tags
from ai_flywheel.models import (
    SENSITIVE_ACTIONS,
    SENSITIVE_CONFIG_PAGE_TYPE,
    PlannedWrite,
    WorkflowRunRecord,
    declares_private_page,
    is_incident_write,
)

__all__ = [
    "MAX_EVIDENCE_CHARS",
    "MAX_REASON_CHARS",
    "SAFE_METHODS",
    "SUPERVISOR_APPROVE_OPTION",
    "SUPERVISOR_AUTHORITY_VERSION",
    "SUPERVISOR_PREFIX",
    "SUPERVISOR_SOURCE",
    "SUPERVISOR_TRIGGER",
    "TOKEN_FILE_MAX_CHARS",
    "TOKEN_PREFIX",
    "ApprovalRefusal",
    "CredentialPresentation",
    "CredentialRefusal",
    "SupervisorIdentity",
    "approval_refusal",
    "carries_supervisor_token",
    "credential_refusal",
    "credential_slots",
    "is_supervisor_path",
    "item_category",
    "load_identity",
    "presented_token",
    "query_carries_token",
    "read_presentation",
    "reason_has_substance",
    "review_payload",
    "route_path",
    "scrub_reason",
    "token_is_wellformed",
]

#: How the audit trail names the supervisor, as an approval source and as an actor.
SUPERVISOR_SOURCE = "orca-supervisor"
#: The trigger of a batch the supervisor started.
SUPERVISOR_TRIGGER = "supervisor"
#: Every route the supervisor's own surface lives under. Its credential also works
#: everywhere else, with the maintainer's authority.
SUPERVISOR_PREFIX = "/api/supervisor"
#: What the ask card records as the chosen option when the supervisor approves.
SUPERVISOR_APPROVE_OPTION = "主管批准并写入"
#: The version of the authority rule in this file. Bump it whenever the rule or the
#: order of the checks in ``approval_refusal`` changes: every supervisor approval
#: records the version that allowed it. 2 is full authority (the supervisor approves
#: any planned write, as the maintainer may); 1 was the earlier delegated allow-list.
SUPERVISOR_AUTHORITY_VERSION = 2

TOKEN_PREFIX = "fwsp_"
_TOKEN_BODY_RE = re.compile(r"[0-9a-f]{32,}")
#: The longest file that can hold a token. A token is a few dozen characters; a
#: longer file is not a token file.
TOKEN_FILE_MAX_CHARS = 4096

#: Caps on what one supervisor approval may write into the audit trail.
MAX_REASON_CHARS = 2000
MAX_EVIDENCE_CHARS = 32_000

#: Request methods that cannot change state: a supervisor credential on the maintainer's
#: routes is traced on every other method, and reads are not traced (the console polls).
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


# ---------------------------------------------------------------- the credential


def token_is_wellformed(token: str) -> bool:
    """Whether ``token`` has the shape the service issues and recognizes."""
    body = token[len(TOKEN_PREFIX) :] if token.startswith(TOKEN_PREFIX) else ""
    return _TOKEN_BODY_RE.fullmatch(body) is not None


@dataclass(frozen=True)
class SupervisorIdentity:
    """What the service knows about its supervisor credential right now.

    ``state`` is ``disabled``, ``ready``, ``missing`` (enabled, no usable token file)
    or ``malformed`` (enabled, the file does not hold a token of the right shape).
    Only ``ready`` carries a token.
    """

    state: str
    token: str | None = None
    token_file: str = ""


def load_identity(cfg: FlywheelConfig) -> SupervisorIdentity:
    """Read the supervisor credential from its file.

    The file is read on every call, so a replaced token takes effect without a
    restart. A UTF-8 byte-order mark and surrounding whitespace are tolerated.
    Anything else is refused rather than guessed at: another encoding, another
    shape, or a file too long to be a token file (so no token is ever read off
    the truncated head of a larger file).
    """
    if not cfg.supervisor.enabled:
        return SupervisorIdentity("disabled")
    path = cfg.supervisor_token_path
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            # One character more than the cap, to tell a file at the cap from a longer one.
            raw = handle.read(TOKEN_FILE_MAX_CHARS + 1)
    except UnicodeError:
        return SupervisorIdentity("malformed", token_file=str(path))
    except OSError:
        return SupervisorIdentity("missing", token_file=str(path))
    if len(raw) > TOKEN_FILE_MAX_CHARS:
        return SupervisorIdentity("malformed", token_file=str(path))
    token = raw.strip()
    if not token:
        return SupervisorIdentity("missing", token_file=str(path))
    if not token_is_wellformed(token):
        return SupervisorIdentity("malformed", token_file=str(path))
    return SupervisorIdentity("ready", token=token, token_file=str(path))


def is_supervisor_path(path: str) -> bool:
    """Whether a request path belongs to the supervisor's own surface.

    ``path`` is the path the router matches routes against (``route_path``), not
    the raw request path.
    """
    return path == SUPERVISOR_PREFIX or path.startswith(SUPERVISOR_PREFIX + "/")


def route_path(path: str, root_path: str = "") -> str:
    """The path a router matches its routes against: ``path`` with a mount prefix taken off.

    The router decides which route answers on exactly this value, so the credential
    check must read the same one. Under a mount prefix (``root_path``) the raw path
    starts with the prefix, and a prefix test on it would miss the supervisor's
    surface while the route still answered.
    """
    if not root_path or not path.startswith(root_path):
        return path
    if path == root_path:
        return ""
    if path[len(root_path)] == "/":
        return path[len(root_path) :]
    return path


def presented_token(authorization: str | None) -> str | None:
    """The bearer credential a request presents, or ``None`` when it presents none."""
    if not authorization:
        return None
    scheme, _, value = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


#: The headers whose value is a credential by definition, whatever their scheme.
_AUTHORIZATION_HEADERS = frozenset({"authorization", "proxy-authorization"})


def _same_credential(presented: str, expected: str) -> bool:
    """Whether two credentials are equal, in time that does not depend on where they differ."""
    return secrets.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))


def _basic_parts(value: str) -> list[str]:
    """The user name and the password a Basic credential decodes to; nothing when it does not decode."""
    if not value or len(value) > TOKEN_FILE_MAX_CHARS:
        return []
    try:
        decoded = base64.b64decode(value.encode("ascii"), validate=True).decode("utf-8")
    except (UnicodeError, ValueError):  # binascii.Error is a ValueError
        return []
    user, _separator, password = decoded.partition(":")
    return [part for part in (user, password) if part]


def credential_slots(
    headers: Iterable[tuple[bytes, bytes]], query_string: bytes = b""
) -> list[tuple[str, str]]:
    """Every value a request presents as a credential, each with the place it was presented in.

    ``headers`` is the raw header list of the request, so a duplicated header is two
    values, not one merged string. A value counts whole, and a value that starts with
    a scheme word counts without it as well (``Bearer x``). A Basic credential also
    yields the user name and the password it decodes to. A cookie yields each of its
    values, the query string each of its parameter values, and every other header its
    whole value.

    The place is named, never the value: a header name, ``cookie``, ``query <name>``.
    """
    slots: list[tuple[str, str]] = []
    for raw_name, raw_value in headers:
        name = raw_name.decode("latin-1").strip().lower()
        value = raw_value.decode("latin-1").strip()
        if not value:
            continue
        if name == "cookie":
            where = "cookie"
        elif name in _AUTHORIZATION_HEADERS:
            where = name
        else:
            where = f"header {name}"
        slots.append((where, value))
        if name == "cookie":
            for part in value.split(";"):
                _key, separator, cookie_value = part.partition("=")
                if separator and cookie_value.strip():
                    slots.append(("cookie", cookie_value.strip()))
            continue
        scheme, _, rest = value.partition(" ")
        rest = rest.strip()
        if not rest:
            continue
        slots.append((where, rest))
        if name in _AUTHORIZATION_HEADERS and scheme.lower() == "basic":
            slots.extend((f"{name} (basic)", part) for part in _basic_parts(rest))
    if query_string:
        for key, value in parse_qsl(query_string.decode("latin-1"), keep_blank_values=False):
            slots.append((f"query {key}", value))
    return slots


@dataclass(frozen=True)
class CredentialPresentation:
    """What a request presents as credentials: every ``Authorization`` value, and every credential slot."""

    authorizations: tuple[str, ...] = ()
    slots: tuple[tuple[str, str], ...] = ()

    def bearers(self) -> list[str | None]:
        """The bearer credential of each ``Authorization`` header, ``None`` where a header presents none."""
        return [presented_token(authorization) for authorization in self.authorizations]

    def carriers(self, token: str) -> list[str]:
        """Where ``token`` is presented among the slots, each compared in constant time."""
        return [where for where, value in self.slots if _same_credential(value, token)]


def read_presentation(
    headers: Iterable[tuple[bytes, bytes]], query_string: bytes = b""
) -> CredentialPresentation:
    """Read a request's credentials off its raw headers and query string."""
    raw = list(headers)
    return CredentialPresentation(
        authorizations=tuple(
            value.decode("latin-1")
            for name, value in raw
            if name.decode("latin-1").strip().lower() == "authorization"
        ),
        slots=tuple(credential_slots(raw, query_string)),
    )


def query_carries_token(presentation: CredentialPresentation, identity: SupervisorIdentity) -> bool:
    """Whether the request's query string is one of the places the supervisor's token was put in.

    The server writes its access log off the request's path and query string, after
    the response. A query string that holds the token is taken out of the request
    before that, so the log keeps the path and never the token.
    """
    if identity.state != "ready":
        return False
    return any(where.startswith("query ") for where in presentation.carriers(identity.token or ""))


def carries_supervisor_token(
    presentation: CredentialPresentation, identity: SupervisorIdentity
) -> list[str]:
    """Where a request presents the supervisor's token (credential slot names only), or nothing.

    Used on the maintainer's routes: carrying the token there is allowed, and a
    write is traced with these places (names, never values).
    """
    if identity.state != "ready":
        return []
    return list(dict.fromkeys(presentation.carriers(identity.token or "")))


@dataclass(frozen=True)
class CredentialRefusal:
    """Why a request was not let through, in the shape the response carries."""

    status_code: int
    code: str
    message: str
    extra: dict[str, str] | None = None

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **(self.extra or {})}


# What an unusable identity answers on its own surface: the state, the reason code
# and how to fix it. None of them says anything about the token's value.
_UNUSABLE: dict[str, tuple[int, str, str]] = {
    "disabled": (
        503,
        "supervisor_disabled",
        "The supervisor identity is off (supervisor.enabled=false).",
    ),
    "missing": (
        503,
        "supervisor_credential_missing",
        "supervisor.enabled is on, but the token file is missing, empty or unreadable. "
        "Create it with one supervisor token (see flywheel.yaml.example).",
    ),
    "malformed": (
        503,
        "supervisor_credential_malformed",
        "The supervisor token file does not hold a token shaped fwsp_ + at least 32 "
        "lower-case hex characters. Write it as UTF-8.",
    ),
}


def credential_refusal(
    path: str, presentation: CredentialPresentation, identity: SupervisorIdentity
) -> CredentialRefusal | None:
    """Why this request must not go through, or ``None`` when it may.

    Two rules, and nothing else:

    1. On the supervisor's own surface the request must present the supervisor's
       token as a Bearer credential. An identity that is off or unusable answers 503.
    2. Every other request passes exactly as it does without the identity. The
       supervisor's token carries the maintainer's authority there (the maintainer's
       decision of 2026-12-25): presenting it — or presenting it in the wrong place —
       is never a refusal, and a request without it cannot be told from the local user.

    On the surface only the one documented form is accepted (``Authorization:
    Bearer``), so a client is never left guessing; everywhere else the token is
    recognised in whichever slot a client puts it (:func:`credential_slots`), so
    a write is traced and a query-string copy still never reaches the access log.
    """
    if not is_supervisor_path(path):
        return None
    if identity.state != "ready":
        status_code, code, message = _UNUSABLE[identity.state]
        extra = {"token_file": identity.token_file} if identity.token_file else None
        return CredentialRefusal(status_code, code, message, extra)
    _required = CredentialRefusal(
        401, "supervisor_credential_required", "Send the supervisor token as a Bearer credential."
    )
    bearers = presentation.bearers()
    if not bearers:
        return _required
    for bearer in bearers:
        if bearer is None:
            return _required
        if not _same_credential(bearer, identity.token or ""):
            return CredentialRefusal(
                401, "supervisor_credential_invalid", "The credential is not the supervisor's token."
            )
    return None


# ---------------------------------------------------------------- what a supervisor approval records

#: The categories a planned write is reported under. Descriptive only: with full
#: authority every one of them may be approved by the supervisor.
ITEM_CATEGORIES = (
    "destructive",
    "skill",
    "rule",
    "private_page",
    "incident_card",
    "project_config",
    "routine_note",
    "other",
)


def item_category(write: PlannedWrite) -> str:
    """A descriptive label for one planned write, as the supervisor sees it.

    ``sensitive`` (``models.is_sensitive_write``) travels beside it and is what the
    approval gate and the card act on. This label is for reading: it names the kind
    of write a review approved, and it is counted per category in the review record.
    """
    if write.action in SENSITIVE_ACTIONS:
        return "destructive"
    kind = write.target_kind
    if kind == "skill_improvement":
        return "skill"
    if kind == "flywheel_rule":
        return "rule"
    if kind != "knowledge_doc":
        return "other"
    if declares_private_page(write.content_preview):
        return "private_page"
    if is_incident_write(write):
        return "incident_card"
    route = write.wiki_route if isinstance(write.wiki_route, dict) else {}
    if str(route.get("page_type") or "").strip().lower() == SENSITIVE_CONFIG_PAGE_TYPE:
        return "project_config"
    return "routine_note"


@dataclass(frozen=True)
class ApprovalRefusal:
    """Why a supervisor approval was refused before anything was recorded or claimed."""

    status_code: int
    code: str
    message: str

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


def approval_refusal(
    run: WorkflowRunRecord,
    approved_indices: list[int] | None,
    reason: str,
    evidence: Any,
) -> ApprovalRefusal | None:
    """The checks every supervisor approval passes before it is recorded.

    With full authority there is no per-item allow-list, no approval mode kept back
    for the maintainer, and no all-or-nothing rule: ``approved_indices`` may name any
    subset of the batch's planned writes, in any approval mode, exactly as
    ``POST /api/site/runs/{run_id}/approve`` accepts it from the portal. ``None``
    approves every write.

    What is left are the request's own checks: the indices must name writes the
    plan has, an approval must select at least one write (cancelling the batch is
    ``reject``), and it must state a reason and carry a non-empty evidence object.
    A refusal leaves the run exactly as it was: nothing is approved, so nothing can
    be written.
    """
    total = len(run.planned_writes)
    requested = list(range(total)) if approved_indices is None else sorted(set(approved_indices))
    if any(index < 0 or index >= total for index in requested):
        return ApprovalRefusal(400, "invalid_index", "approved_indices names a write the plan does not have.")
    if not requested:
        return ApprovalRefusal(
            400,
            "nothing_approved",
            "An approval selects at least one write; use reject to cancel the batch.",
        )
    if not reason_has_substance(reason):
        return ApprovalRefusal(400, "reason_required", "A supervisor approval states its reason.")
    if not isinstance(evidence, dict) or not evidence:
        return ApprovalRefusal(400, "evidence_required", "A supervisor approval carries a non-empty evidence object.")
    if len(json.dumps(evidence, ensure_ascii=False, default=str)) > MAX_EVIDENCE_CHARS:
        return ApprovalRefusal(400, "evidence_too_large", f"Evidence is capped at {MAX_EVIDENCE_CHARS} characters.")
    return None


# ---------------------------------------------------------------- the review record


def scrub_reason(text: str) -> str:
    """A supervisor's free-text reason as it may be stored: private spans and credential shapes removed."""
    return mask_credential_shapes(strip_private_tags(text or "")).strip()[:MAX_REASON_CHARS]


#: What the privacy gate leaves where a private span or a credential stood.
_REDACTION_MARKS = ("[REDACTED_PRIVATE]", "[REDACTED]")


def reason_has_substance(text: str) -> bool:
    """Whether a free-text reason says something of its own.

    A reason made only of a private span or a credential scrubs to a redaction mark,
    and a mark records nothing a later audit can read: that is no reason.
    """
    scrubbed = scrub_reason(text)
    for mark in _REDACTION_MARKS:
        scrubbed = scrubbed.replace(mark, "")
    return bool(scrubbed.strip(" \t\r\n:：,，;；.。()（）-—"))


def review_payload(
    run: WorkflowRunRecord,
    approved_indices: list[int] | None,
    reason: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """What one supervisor approval records, besides the claim's own ``approved`` event.

    The authority version is stored with every approval, so a later audit can tell
    which rule allowed which write; ``approved_categories`` counts what kind of
    writes were approved (private pages, incident cards, …); ``not_approved_indices``
    names the writes a partial approval left out. Reason and evidence go through
    the same privacy gate as every other outbound text.
    """
    writes = run.planned_writes
    approved = list(range(len(writes))) if approved_indices is None else sorted(set(approved_indices))
    categories: dict[str, int] = {}
    for index in approved:
        category = item_category(writes[index])
        categories[category] = categories.get(category, 0) + 1
    return {
        "authority_version": SUPERVISOR_AUTHORITY_VERSION,
        "decision": "approve",
        "approved_indices": approved,
        "not_approved_indices": [index for index in range(len(writes)) if index not in approved],
        "planned_count": len(writes),
        "approved_categories": categories,
        "reason": scrub_reason(reason),
        "evidence": redact_structured_brief(evidence),
        "approval_mode": run.approval_mode,
        "runner_mode": run.runner_mode,
    }
