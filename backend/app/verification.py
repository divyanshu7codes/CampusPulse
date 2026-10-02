"""College email ownership verification (link only).

- Tokens are secrets.token_urlsafe(32) (256 bits). Only SHA-256(token) is stored.
- One usable token per user (partial unique index); issuing a new one revokes the old.
- Tokens expire after VERIFICATION_TOKEN_HOURS, work once, and are bound to the email
  address they were sent to and to the user's college.
- Resend limits come from the user's token rows (no Redis).
- The plaintext token exists only in memory long enough to build the emailed link.
  It is never logged, stored, or returned by the API.
- ADMIN_EMAIL becomes an admin only here, when that address is first verified, and the
  grant is recorded as admin.auto_grant in the same commit. Registration never grants it.
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import audit
from app.config import settings
from app.email import get_email_service
from app.models import EmailVerificationToken, User

log = logging.getLogger(__name__)

INVALID_LINK = "This link is invalid or has expired"
MAX_TOKEN_LENGTH = 256


class RateLimited(Exception):
    def __init__(self, available_at: datetime):
        super().__init__("Verification email rate limit")
        self.available_at = available_at

    @property
    def retry_after_seconds(self) -> int:
        return max(1, int((self.available_at - _now()).total_seconds() + 0.999))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    # SQLite returns naive datetimes; every stored timestamp is UTC.
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(email: str) -> str:
    # Same normalisation as registration/login (address lowercased).
    return email.strip().lower()


def resend_available_at(db: Session, user: User) -> datetime | None:
    """When the next verification email may be sent; None if it may be sent now."""
    now = _now()
    since = now - timedelta(days=1)
    sent = [_aware(t) for t in db.scalars(
        select(EmailVerificationToken.created_at)
        .where(EmailVerificationToken.user_id == user.id, EmailVerificationToken.created_at > since)
        .order_by(EmailVerificationToken.created_at.desc())).all()]
    if not sent:
        return None
    candidates = [sent[0] + timedelta(seconds=settings.verification_resend_seconds)]
    last_hour = [t for t in sent if t > now - timedelta(hours=1)]
    if len(last_hour) >= settings.verification_max_per_hour:
        candidates.append(last_hour[settings.verification_max_per_hour - 1] + timedelta(hours=1))
    if len(sent) >= settings.verification_max_per_day:
        candidates.append(sent[settings.verification_max_per_day - 1] + timedelta(days=1))
    available = max(candidates)
    return available if available > now else None


def issue_token(db: Session, user: User, *, enforce_limits: bool = True) -> str:
    """Revoke the user's active token and create a new one. Does not commit.

    Returns the plaintext token, which the caller must only pass to the email sender.
    """
    if enforce_limits:
        available = resend_available_at(db, user)
        if available is not None:
            raise RateLimited(available)
    now = _now()
    db.execute(update(EmailVerificationToken)
               .where(EmailVerificationToken.user_id == user.id, EmailVerificationToken.used_at.is_(None),
                      EmailVerificationToken.revoked_at.is_(None))
               .values(revoked_at=now).execution_options(synchronize_session=False))
    token = secrets.token_urlsafe(32)
    db.add(EmailVerificationToken(
        user_id=user.id, college_id=user.college_id, email=normalize_email(user.email), token_hash=hash_token(token),
        created_at=now, expires_at=now + timedelta(hours=settings.verification_token_hours)))
    db.flush()
    return token


def confirm_token(db: Session, token: str) -> bool:
    """Verify the owner of a valid token. Any failure returns False (one generic error)."""
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return False
    record = db.scalar(select(EmailVerificationToken)
                       .where(EmailVerificationToken.token_hash == hash_token(token)).with_for_update())
    now = _now()
    if record is None or record.used_at is not None or record.revoked_at is not None or _aware(record.expires_at) <= now:
        return False
    user = db.get(User, record.user_id)
    if (user is None or user.college_id != record.college_id
            or normalize_email(user.email) != normalize_email(record.email)):
        return False
    record.used_at = now
    if user.email_verified_at is None:
        user.email_verified_at = now
        _grant_configured_admin(db, user)
    db.commit()
    return True


def _grant_configured_admin(db: Session, user: User) -> None:
    """First verification of ADMIN_EMAIL: make it an admin of its own college only. Does not commit."""
    configured = normalize_email(settings.admin_email or "")
    if not configured or normalize_email(user.email) != configured or user.is_admin or user.status != "active":
        return
    user.is_admin = True
    audit.record_event(db, action="admin.auto_grant", college_id=user.college_id, target_id=user.id, actor_type="system",
                       details={"previous_is_admin": False, "new_is_admin": True, "source": "verified_admin_email"})


def status(db: Session, user: User) -> dict:
    return {
        "email_verified": user.email_verified_at is not None,
        "email_verified_at": user.email_verified_at,
        "verification_resend_available_at": None if user.email_verified_at else resend_available_at(db, user),
    }


def verification_link(token: str) -> str:
    # The token travels in the URL fragment, which browsers never send to servers.
    return f"{settings.frontend_url.rstrip('/')}/verify-email#token={token}"


def deliver_verification_email(db: Session, user_id: int, token: str) -> None:
    """Background task (after commit). Failures are logged without token, link or credentials."""
    service = None
    try:
        user = db.get(User, user_id)
        if user is None or user.email_verified_at is not None:
            return
        record = db.scalar(select(EmailVerificationToken).where(EmailVerificationToken.token_hash == hash_token(token)))
        if record is None or record.revoked_at is not None or record.used_at is not None:
            return  # superseded before delivery
        service = get_email_service()
        service.send_verification_email(to=user.email, college_name=user.college.name, link=verification_link(token),
                                        expires_hours=settings.verification_token_hours)
        record.sent_at = _now()
        db.commit()
        log.info("Verification email sent user_id=%s backend=%s", user_id, service.backend.name)
    except Exception as exc:
        db.rollback()
        backend = service.backend.name if service else settings.email_backend
        log.warning("Verification email failed user_id=%s backend=%s error=%s", user_id, backend, type(exc).__name__)
    finally:
        db.close()
