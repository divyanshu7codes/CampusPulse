"""Server-generated notifications: the only place notification rows are created.

Rules:
- college_id always comes from the event's item/claim, which the caller loaded through
  the acting user's college scope; it is never taken from client input.
- Recipient, item and claim must share that college (checked here and by composite FKs).
- Each (recipient, dedupe_key) exists at most once: a unique constraint plus a
  conflict-skipping insert make repeated events and retries harmless.
- Messages never contain verification questions/answers, emails or match scores.
- Claim notifications are added to the caller's transaction (no commit here), so they
  commit atomically with the claim state change.
"""
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.matching import matches_for
from app.models import Claim, ClaimStatus, Item, ItemImageAnalysis, ItemStatus, Notification, NotificationType, User
from app.tenancy import notifications_for

log = logging.getLogger(__name__)

# The "high" confidence score cut-off in app.matching. Notifying also needs the matching gate
# (item similarity >= 0.60 or an exact identifier match), see row["notify_eligible"].
MATCH_NOTIFY_MIN_SCORE = 0.72
MAX_PAGE_SIZE = 100


class NotificationTenancyError(RuntimeError):
    """Raised when an event would link records from different colleges."""


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _quoted(title: str) -> str:
    return f"“{_clip(title.strip(), 120)}”"


def create_notification(db: Session, *, recipient: User, type: NotificationType, title: str, message: str,
                        dedupe_key: str, item: Item | None = None, claim: Claim | None = None) -> bool:
    """Insert one notification unless (recipient, dedupe_key) already exists.

    Returns True when a row was created. Does not commit.
    """
    anchor = item if item is not None else claim
    if anchor is None:
        raise NotificationTenancyError("A notification must reference an item or claim")
    college_id = anchor.college_id
    for record in (recipient, item, claim):
        if record is not None and record.college_id != college_id:
            raise NotificationTenancyError("Notification recipient, item and claim must share one college")
    values = {
        "college_id": college_id,
        "recipient_user_id": recipient.id,
        "type": NotificationType(type).value,
        "title": _clip(title, 200),
        "message": _clip(message, 1000),
        "related_item_id": item.id if item is not None else None,
        "related_claim_id": claim.id if claim is not None else None,
        "dedupe_key": _clip(dedupe_key, 120),
        "is_read": False,
        "created_at": datetime.now(timezone.utc),
    }
    dialect = db.get_bind().dialect.name
    if dialect in ("postgresql", "sqlite"):
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        statement = insert(Notification).values(**values).on_conflict_do_nothing(
            index_elements=["recipient_user_id", "dedupe_key"])
        return db.execute(statement).rowcount == 1
    # Portable fallback: a savepoint keeps a duplicate from aborting the caller's transaction.
    try:
        with db.begin_nested():
            db.add(Notification(**values))
        return True
    except IntegrityError:
        return False


# --- events -------------------------------------------------------------------------

def notify_claim_submitted(db: Session, claim: Claim, item: Item, claimant: User) -> None:
    """Item owner hears about a claim that is waiting for review (never about failed answers)."""
    if claim.status != ClaimStatus.pending or claim.verification_passed is False:
        return
    owner = db.get(User, item.owner_id)
    if owner is None or owner.id == claimant.id:
        return
    checked = ("Their answer to your private question matched. Review the claim when you’re ready."
               if claim.verification_passed else "No private question was set, so this claim needs your review.")
    create_notification(
        db, recipient=owner, type=NotificationType.CLAIM_SUBMITTED, item=item, claim=claim,
        dedupe_key=f"claim:{claim.id}:submitted",
        title=f"New claim on {_quoted(item.title)}",
        message=f"{_clip(claimant.name, 100)} says this item is theirs. {checked}",
    )


def notify_claim_reviewed(db: Session, claim: Claim, item: Item, reviewer: User, auto_rejected: list[Claim]) -> None:
    """Claimant outcome, auto-closed sibling claims, and admin-approved recovery."""
    claimant = db.get(User, claim.claimant_id)
    if claim.status == ClaimStatus.approved:
        create_notification(
            db, recipient=claimant, type=NotificationType.CLAIM_APPROVED, item=item, claim=claim,
            dedupe_key=f"claim:{claim.id}:approved",
            title=f"Your claim on {_quoted(item.title)} was approved",
            message="The finder can now see your contact details to arrange the handover.",
        )
        for sibling in auto_rejected:
            create_notification(
                db, recipient=db.get(User, sibling.claimant_id), type=NotificationType.CLAIM_REJECTED, item=item, claim=sibling,
                dedupe_key=f"claim:{sibling.id}:rejected",
                title=f"Your claim on {_quoted(item.title)} was closed",
                message="Another claim on this item was approved, so it has been returned and yours was closed.",
            )
        if reviewer.is_admin and reviewer.id != item.owner_id:
            owner = db.get(User, item.owner_id)
            create_notification(
                db, recipient=owner, type=NotificationType.ITEM_RECOVERED, item=item, claim=claim,
                dedupe_key=f"item:{item.id}:recovered",
                title=f"{_quoted(item.title)} was returned",
                message="A college admin approved a claim on your report, so it is now marked as returned.",
            )
    elif claim.status == ClaimStatus.rejected:
        create_notification(
            db, recipient=claimant, type=NotificationType.CLAIM_REJECTED, item=item, claim=claim,
            dedupe_key=f"claim:{claim.id}:rejected",
            title=f"Your claim on {_quoted(item.title)} was declined",
            message="The finder couldn’t confirm it was yours. The report stays open.",
        )


def notify_matches_for_new_item(db: Session, item: Item) -> int:
    """Tell owners of existing counterpart reports about a strong new match.

    Consumes the unchanged matches_for() ranking. The new report's own owner is never
    notified (they see matches on screen). Commits its own rows; callers run it only
    after the report itself has been committed.
    """
    if item.status == ItemStatus.resolved or analysis_pending(db, item):
        return 0  # a photo still being analysed: notify once the analysis has finished
    created = 0
    for row in matches_for(db, item):
        other = row["item"]
        if (row["score"] < MATCH_NOTIFY_MIN_SCORE or not row["notify_eligible"]
                or other.owner_id == item.owner_id or other.college_id != item.college_id):
            continue
        low, high = sorted((item.id, other.id))
        kind = "found" if item.status == ItemStatus.found else "lost"
        created += create_notification(
            db, recipient=db.get(User, other.owner_id), type=NotificationType.MATCH_FOUND, item=item,
            dedupe_key=f"match:{low}:{high}",
            title=f"Possible match for {_quoted(other.title)}",
            message=f"A new {kind} report, {_quoted(item.title)}, looks like a strong match for your report. Open it to compare.",
        )
    db.commit()
    return created


def analysis_pending(db: Session, item: Item) -> bool:
    """True while the item's current photo is queued for analysis."""
    if not item.image_path:
        return False
    status = db.scalar(select(ItemImageAnalysis.status).where(
        ItemImageAnalysis.item_id == item.id, ItemImageAnalysis.college_id == item.college_id,
        ItemImageAnalysis.image_path == item.image_path))
    return status == "pending"


def safe_notify_matches(db: Session, item: Item) -> None:
    """Never let a notification problem fail an already-committed report or upload."""
    try:
        notify_matches_for_new_item(db, item)
    except Exception:
        db.rollback()
        log.exception("Match notifications failed for item %s; the report itself was saved", item.id)


# --- reads (always scoped to the caller) -----------------------------------------------

def list_notifications(db: Session, user: User, *, unread_only: bool, limit: int, before_id: int | None) -> list[Notification]:
    query = notifications_for(user)
    if unread_only:
        query = query.where(Notification.is_read.is_(False))
    if before_id is not None:
        query = query.where(Notification.id < before_id)
    return db.scalars(query.order_by(Notification.id.desc()).limit(max(1, min(limit, MAX_PAGE_SIZE)))).all()


def unread_count(db: Session, user: User) -> int:
    query = notifications_for(user).where(Notification.is_read.is_(False)).with_only_columns(func.count(Notification.id))
    return db.scalar(query) or 0


def mark_read(db: Session, user: User, notification_id: int) -> Notification:
    notification = db.scalar(notifications_for(user).where(Notification.id == notification_id))
    if notification is None:
        raise HTTPException(404, "Notification not found")
    if not notification.is_read:
        notification.is_read = True
        notification.read_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(notification)
    return notification


def mark_all_read(db: Session, user: User, up_to_id: int | None) -> int:
    conditions = [Notification.recipient_user_id == user.id, Notification.college_id == user.college_id,
                  Notification.is_read.is_(False)]
    if up_to_id is not None:
        conditions.append(Notification.id <= up_to_id)
    result = db.execute(update(Notification).where(*conditions)
                        .values(is_read=True, read_at=datetime.now(timezone.utc)).execution_options(synchronize_session=False))
    db.commit()
    return result.rowcount or 0
