"""Append-only admin audit log: the only place AdminAuditEvent rows are created or read.

- record_event() joins the caller's transaction (flush, never commit), so an event and the
  change it describes are saved or rolled back together.
- Actions, target types and actor types come from fixed allow-lists; a claim action always
  targets a claim and an admin action always targets a user.
- details accepts only the keys and values in DETAIL_RULES. Anything else is a programming
  error and raises, so contact details, OCR, hashes, tokens or request bodies can't slip in.
- Reads are always scoped to the admin's own college.
"""
from collections.abc import Mapping
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AUDIT_ACTIONS, AUDIT_ACTOR_TYPES, REPORT_REASONS, AdminAuditEvent, User

# Allow-listed reasons an admin gives for each claim-moderation action (validated again in app.schemas).
CLAIM_REOPEN_REASONS = ("new_evidence", "incorrect_rejection", "owner_request", "moderation_review", "other")
CLAIM_ESCALATE_REASONS = ("conflicting_evidence", "duplicate_claim", "suspicious_activity", "ownership_dispute",
                          "manual_review", "other")
CLAIM_RESOLVE_REASONS = ("verified_legitimate", "evidence_reviewed", "duplicate_handled", "no_action_needed", "other")

AuditAction = Literal["claim.approve", "claim.reject", "claim.auto_reject", "admin.grant", "admin.revoke", "admin.auto_grant",
                      "user.suspend", "user.reactivate",
                      "listing.report", "listing.hide", "listing.restore", "listing.report_resolve", "listing.report_dismiss",
                      "claim.reopen", "claim.escalate", "claim.escalation_resolve"]
AuditTargetType = Literal["claim", "user", "item", "listing_report"]
ActorType = Literal["user", "cli", "system"]

TARGET_TYPE_FOR = {
    "claim.approve": "claim", "claim.reject": "claim", "claim.auto_reject": "claim",
    "admin.grant": "user", "admin.revoke": "user", "admin.auto_grant": "user",
    "user.suspend": "user", "user.reactivate": "user",
    "listing.report": "listing_report", "listing.report_resolve": "listing_report", "listing.report_dismiss": "listing_report",
    "listing.hide": "item", "listing.restore": "item",
    "claim.reopen": "claim", "claim.escalate": "claim", "claim.escalation_resolve": "claim",
}
assert set(TARGET_TYPE_FOR) == set(AUDIT_ACTIONS)

CLAIM_STATUSES = {"pending", "approved", "rejected"}
ACCOUNT_STATUSES = {"active", "suspended"}
LISTING_STATUSES = {"active", "hidden"}
REPORT_STATUSES = {"open", "resolved", "dismissed"}
CLAIM_REVIEW_STATUSES = {"normal", "escalated"}
ALL_STATUSES = CLAIM_STATUSES | ACCOUNT_STATUSES | LISTING_STATUSES | REPORT_STATUSES | CLAIM_REVIEW_STATUSES
DETAIL_RULES: dict[str, object] = {
    "previous_status": ALL_STATUSES,
    "new_status": ALL_STATUSES,
    "reason": set(REPORT_REASONS) | set(CLAIM_REOPEN_REASONS) | set(CLAIM_ESCALATE_REASONS) | set(CLAIM_RESOLVE_REASONS),
    "note_recorded": bool,  # whether a note was saved (claim_moderation_notes); the note itself never goes here
    "report_id": int,
    "actor_role": {"admin"},
    "review": {"explicit", "automatic"},
    "reviewer_role": {"owner", "admin"},
    "item_id": int,
    "approved_claim_id": int,
    "previous_is_admin": bool,
    "new_is_admin": bool,
    "source": {"cli", "verified_admin_email"},
}
MAX_PAGE_SIZE = 100


def _clean_details(details: Mapping[str, object] | None) -> dict | None:
    if not details:
        return None
    clean = {}
    for key, value in details.items():
        rule = DETAIL_RULES.get(key)
        if rule is None:
            raise ValueError(f"Audit detail {key!r} is not allowed")
        if rule is bool:
            ok = type(value) is bool
        elif rule is int:
            ok = type(value) is int and value > 0
        else:
            ok = isinstance(value, str) and value in rule
        if not ok:
            raise ValueError(f"Audit detail {key!r} has a value that is not allowed")
        clean[key] = value
    return clean


def record_event(db: Session, *, action: AuditAction, college_id: int, target_id: int | None,
                 actor: User | None = None, actor_type: ActorType = "user",
                 details: Mapping[str, object] | None = None) -> AdminAuditEvent:
    """Add one event to the caller's transaction. Does not commit."""
    if action not in TARGET_TYPE_FOR:
        raise ValueError(f"Unknown audit action {action!r}")
    if actor_type not in AUDIT_ACTOR_TYPES:
        raise ValueError(f"Unknown audit actor type {actor_type!r}")
    if actor_type == "user":
        if actor is None or actor.college_id != college_id:
            raise ValueError("A user-actor audit event must be recorded in the actor's own college")
    elif actor is not None:
        raise ValueError("CLI and system audit events have no user actor")
    event = AdminAuditEvent(college_id=college_id, actor_type=actor_type, actor_id=actor.id if actor else None,
                            action=action, target_type=TARGET_TYPE_FOR[action], target_id=target_id,
                            details=_clean_details(details))
    db.add(event)
    db.flush()
    return event


def list_events(db: Session, admin: User, *, limit: int, before_id: int | None = None,
                action: AuditAction | None = None, target_type: AuditTargetType | None = None) -> list[AdminAuditEvent]:
    """Newest first (id descending); page with before_id = the last id received."""
    query = select(AdminAuditEvent).where(AdminAuditEvent.college_id == admin.college_id)
    if before_id is not None:
        query = query.where(AdminAuditEvent.id < before_id)
    if action is not None:
        query = query.where(AdminAuditEvent.action == action)
    if target_type is not None:
        query = query.where(AdminAuditEvent.target_type == target_type)
    return db.scalars(query.order_by(AdminAuditEvent.id.desc()).limit(max(1, min(limit, MAX_PAGE_SIZE)))).all()
