"""College (tenant) isolation helpers.

Every request is scoped to the college of the authenticated user, loaded from the
database on each request. A client-supplied college_id is never used to decide
what a signed-in user may read or change; it is only accepted at registration,
where the chosen college's membership policy must be satisfied.

Reads outside the user's college return 404 (never 403) so other colleges'
record ids are not disclosed.
"""
import re

from fastapi import Depends, HTTPException
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.models import (Claim, College, Item, ListingReport, MembershipPolicy, ModerationStatus, Notification, User,
                        UserStatus)
from app.security import current_user, verify_join_code

DOMAIN_PATTERN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
SLUG_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")

DOMAIN_POLICIES = {MembershipPolicy.email_domain, MembershipPolicy.email_domain_or_join_code,
                   MembershipPolicy.email_domain_and_join_code}
CODE_POLICIES = {MembershipPolicy.join_code, MembershipPolicy.email_domain_or_join_code,
                 MembershipPolicy.email_domain_and_join_code}

REPORT_NOT_FOUND = "Report not found"
CLAIM_NOT_FOUND = "Claim not found"
USER_NOT_FOUND = "User not found"
LISTING_REPORT_NOT_FOUND = "Report not found"
ACCOUNT_SUSPENDED = "This account is suspended. Contact your college admin."


def normalize_domain(domain: str) -> str:
    value = domain.strip().lower().lstrip("@").rstrip(".")
    if not DOMAIN_PATTERN.match(value):
        raise ValueError(f"Not a valid email domain: {domain!r}")
    return value


def email_domain_allowed(email: str, allowed_domains: list[str]) -> bool:
    """Exact domain match, or a subdomain of an allowed domain (e.g. cs.example.edu)."""
    domain = email.rsplit("@", 1)[-1].strip().lower().rstrip(".")
    return any(domain == allowed or domain.endswith("." + allowed) for allowed in allowed_domains or [])


def registration_open(college: College) -> bool:
    """A college accepts sign-ups only when its policy has the domains/code it needs."""
    if not college.is_active:
        return False
    has_domains, has_code = bool(college.allowed_email_domains), bool(college.join_code_hash)
    return {
        MembershipPolicy.closed: False,
        MembershipPolicy.email_domain: has_domains,
        MembershipPolicy.join_code: has_code,
        MembershipPolicy.email_domain_or_join_code: has_domains or has_code,
        MembershipPolicy.email_domain_and_join_code: has_domains and has_code,
    }[MembershipPolicy(college.membership_policy)]


def membership_allowed(college: College, email: str, join_code: str | None) -> bool:
    """Phase 1 membership check. Email ownership is NOT verified yet."""
    if not registration_open(college):
        return False
    policy = MembershipPolicy(college.membership_policy)
    domain_ok = email_domain_allowed(email, college.allowed_email_domains)
    code_ok = bool(join_code and college.join_code_hash and verify_join_code(join_code, college.join_code_hash))
    if policy == MembershipPolicy.email_domain:
        return domain_ok
    if policy == MembershipPolicy.join_code:
        return code_ok
    if policy == MembershipPolicy.email_domain_or_join_code:
        return domain_ok or code_ok
    if policy == MembershipPolicy.email_domain_and_join_code:
        return domain_ok and code_ok
    return False


def current_member(user: User = Depends(current_user)) -> User:
    """Authenticated, non-suspended user whose college is active. All tenant-scoped endpoints depend on this.

    The user row is loaded on every request, so a suspension takes effect for tokens issued before it.
    """
    if user.status != UserStatus.active.value:
        raise HTTPException(403, ACCOUNT_SUSPENDED)
    if user.college_id is None or user.college is None:
        raise HTTPException(403, "Your account is not assigned to a college")
    if not user.college.is_active:
        raise HTTPException(403, "Your college is not active on CampusPulse")
    return user


EMAIL_UNVERIFIED = "Verify your college email to use CampusPulse"


def verified_member(user: User = Depends(current_member)) -> User:
    """Active-college member whose email ownership is verified. Required for all campus data.

    Only /api/auth/me and the verification endpoints accept unverified members.
    """
    if user.email_verified_at is None:
        raise HTTPException(403, EMAIL_UNVERIFIED)
    return user


def college_admin(user: User = Depends(verified_member)) -> User:
    """Verified admins manage only their own college; every admin query is still college-scoped."""
    if not user.is_admin:
        raise HTTPException(403, "Admin access required")
    return user


def users_in_college(user: User) -> Select:
    return select(User).where(User.college_id == user.college_id)


def get_user_for_admin(db: Session, user_id: int, admin: User, *, for_update: bool = False) -> User:
    query = users_in_college(admin).where(User.id == user_id)
    if for_update:
        query = query.with_for_update(of=User)  # lock the user row only (college is eager-joined)
    user = db.scalar(query)
    if not user:
        raise HTTPException(404, USER_NOT_FOUND)
    return user


def items_in_college(user: User) -> Select:
    return select(Item).where(Item.college_id == user.college_id)


def claims_in_college(user: User) -> Select:
    return select(Claim).where(Claim.college_id == user.college_id)


def notifications_for(user: User) -> Select:
    """Only the caller's own notifications, and only within the caller's college."""
    return select(Notification).where(Notification.recipient_user_id == user.id,
                                      Notification.college_id == user.college_id)


def visible_items_in_college(user: User) -> Select:
    """Discovery scope: the college's listings minus hidden ones, except the member's own (My Activity)."""
    return items_in_college(user).where(or_(Item.moderation_status == ModerationStatus.active.value,
                                            Item.owner_id == user.id))


def get_visible_item_for_user(db: Session, item_id: int, user: User, *, for_update: bool = False) -> Item:
    """Like get_item_for_user, but a hidden listing is 404 for everyone except its owner and the college's admins."""
    item = get_item_for_user(db, item_id, user, for_update=for_update)
    if item.moderation_status != ModerationStatus.active.value and item.owner_id != user.id and not user.is_admin:
        raise HTTPException(404, REPORT_NOT_FOUND)
    return item


def get_listing_report_for_admin(db: Session, report_id: int, admin: User, *, for_update: bool = False) -> ListingReport:
    query = select(ListingReport).where(ListingReport.college_id == admin.college_id, ListingReport.id == report_id)
    if for_update:
        query = query.with_for_update()
    report = db.scalar(query)
    if not report:
        raise HTTPException(404, LISTING_REPORT_NOT_FOUND)
    return report


def get_item_for_user(db: Session, item_id: int, user: User, *, for_update: bool = False) -> Item:
    query = items_in_college(user).where(Item.id == item_id)
    if for_update:
        query = query.with_for_update()
    item = db.scalar(query)
    if not item:
        raise HTTPException(404, REPORT_NOT_FOUND)
    return item


def get_claim_for_user(db: Session, claim_id: int, user: User, *, for_update: bool = False) -> Claim:
    query = claims_in_college(user).where(Claim.id == claim_id)
    if for_update:
        query = query.with_for_update()
    claim = db.scalar(query)
    if not claim:
        raise HTTPException(404, CLAIM_NOT_FOUND)
    return claim


def ensure_same_college(user: User, *records) -> None:
    """Defensive last check before returning records to a user."""
    for record in records:
        if record is None or getattr(record, "college_id", None) != user.college_id:
            raise HTTPException(404, REPORT_NOT_FOUND)
