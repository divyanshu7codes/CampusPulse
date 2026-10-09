from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator, model_validator

from app.audit import CLAIM_ESCALATE_REASONS, CLAIM_REOPEN_REASONS, CLAIM_RESOLVE_REASONS


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    # The college being joined. Membership is proven by its email-domain/join-code policy.
    college_id: int
    join_code: SecretStr | None = Field(default=None, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class CollegePublic(BaseModel):
    """Registration options for one college. Never includes the join-code hash."""
    id: int
    slug: str
    name: str
    email_domains: list[str]
    requires_email_domain: bool
    requires_join_code: bool
    accepts_join_code: bool


class CollegeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    slug: str
    name: str
    center_latitude: float
    center_longitude: float


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: EmailStr
    is_admin: bool
    college_id: int
    college: CollegeOut
    email_verified: bool
    email_verified_at: datetime | None = None
    # Only filled by GET /api/auth/me; None means a verification email may be sent now.
    verification_resend_available_at: datetime | None = None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class ItemCreate(BaseModel):
    status: str
    title: str = Field(min_length=3, max_length=160)
    description: str = Field(default="", max_length=2000)
    category: str = Field(min_length=2, max_length=80)
    location_name: str = Field(min_length=2, max_length=160)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    occurred_at: datetime
    verification_question: str | None = Field(default=None, min_length=5, max_length=500)
    verification_answer: SecretStr | None = Field(default=None, min_length=2, max_length=500)

    @model_validator(mode="after")
    def require_question_and_answer_together(self):
        question = (self.verification_question or "").strip()
        answer = self.verification_answer.get_secret_value().strip() if self.verification_answer else ""
        if bool(question) != bool(answer):
            raise ValueError("Provide both a private verification question and answer, or leave both blank")
        self.verification_question = question or None
        return self


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    college_id: int
    owner_id: int
    status: str
    title: str
    description: str
    category: str
    location_name: str
    latitude: float
    longitude: float
    occurred_at: datetime
    image_path: str | None
    image_metadata: dict
    # "hidden" is only ever seen by the listing's owner and the college's admins.
    moderation_status: Literal["active", "hidden"] = "active"
    created_at: datetime


class SignalDetail(BaseModel):
    key: str
    label: str
    group: Literal["item", "context"]
    value: float | None
    weight: float
    strength: Literal["strong", "moderate", "weak"] | None


class GroupDetail(BaseModel):
    key: Literal["item", "context"]
    label: str
    score: float | None
    strength: Literal["strong", "moderate", "weak"] | None
    weight: float


class MatchOut(BaseModel):
    """score = 0.65 * item_similarity + 0.35 * context_similarity (initial heuristic weights).

    Never contains OCR words, identifier values or fingerprints: identifier agreement is a boolean.
    """
    item: ItemOut
    score: float
    distance_meters: float
    time_difference_hours: float
    item_similarity: float | None
    context_similarity: float
    exact_identifier_match: bool
    signals: dict[str, float | None]
    weights: dict[str, float]  # effective share of each available signal in the final score
    signal_details: list[SignalDetail]
    groups: list[GroupDetail]
    confidence: Literal["high", "medium", "low"]
    # Plain-language agreement statements built from the same signals as the score.
    evidence: list[str] = []


class DetectedColor(BaseModel):
    name: str
    share: float


class DetectedLabel(BaseModel):
    kind: str
    label: str
    confidence: float


class ItemImageUrlOut(BaseModel):
    """A link to a report's photo. expires_in is None only when the bucket was deliberately made public."""
    url: str
    expires_in: int | None


class ImageAnalysisOut(BaseModel):
    """Owner/admin view of a photo analysis. Never raw OCR text, identifier values or hashes."""
    item_id: int
    status: Literal["none", "pending", "done", "failed", "skipped"]
    analyzer_version: str | None
    error_code: str | None
    colors: list[DetectedColor]
    labels: list[DetectedLabel]
    text_terms: list[str]
    visible_text_found: bool
    identifier_count: int
    sensitive_text_detected: bool
    text_cleared: bool
    updated_at: datetime | None


class ClaimCreate(BaseModel):
    message: str = Field(min_length=5, max_length=1500)
    verification_answer: SecretStr | None = Field(default=None, min_length=2, max_length=500)


class ClaimOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    college_id: int
    item_id: int
    claimant_id: int
    message: str
    status: str
    verification_passed: bool | None
    created_at: datetime
    reviewed_by_id: int | None
    reviewed_at: datetime | None
    claimant_name: str | None = None
    claimant_email: EmailStr | None = None
    item: ItemOut | None = None


class ClaimReceipt(BaseModel):
    id: int
    item_id: int
    status: str
    verification_passed: bool | None
    created_at: datetime


class ClaimQuestionOut(BaseModel):
    question: str | None
    required: bool


class ClaimReview(BaseModel):
    status: Literal["approved", "rejected"]


class CollegeStats(BaseModel):
    reports: int
    open_lost: int
    open_found: int
    returned: int


class DashboardOut(BaseModel):
    college: CollegeOut
    reports: int
    open_lost: int
    open_found: int
    pending_claims: int
    # Moderation counts for the admin control centre (all scoped to the admin's college).
    open_listing_reports: int
    escalated_claims: int
    active_users: int
    suspended_users: int
    hidden_listings: int
    recent_reports: list[ItemOut]


class NotificationOut(BaseModel):
    """Never exposes college_id, recipient_user_id or dedupe_key."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    type: str
    title: str
    message: str
    related_item_id: int | None
    related_claim_id: int | None
    is_read: bool
    created_at: datetime
    read_at: datetime | None


class AdminAuditEventOut(BaseModel):
    """Never exposes college_id or anything about the actor beyond its type and member id."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    action: str
    target_type: str
    target_id: int | None
    actor_type: str
    actor_id: int | None
    details: dict[str, str | int | bool] = Field(default_factory=dict)
    created_at: datetime

    @field_validator("details", mode="before")
    @classmethod
    def empty_details(cls, value):
        return value or {}


class AdminUserOut(BaseModel):
    """An account as its college's admins see it. No password hash, tokens, college_id or AI data."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: EmailStr
    email_verified: bool
    email_verified_at: datetime | None
    is_admin: bool
    status: Literal["active", "suspended"]
    created_at: datetime


class AdminUserStatusIn(BaseModel):
    """Only the account status can be changed here: never email, password, college or admin role."""
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "suspended"]


ReportReason = Literal["spam", "duplicate", "inappropriate", "suspicious", "wrong_category", "personal_information", "other"]


class ListingReportIn(BaseModel):
    """A member's report about a listing. Only these two fields are accepted (no college, no free-form JSON)."""
    model_config = ConfigDict(extra="forbid")
    reason: ReportReason
    details: str | None = Field(default=None, max_length=500)

    @field_validator("details")
    @classmethod
    def trim_details(cls, value):
        value = " ".join(value.split()) if value else ""  # collapse whitespace/newlines; empty means none
        return value or None


class ListingReportReceipt(BaseModel):
    """All a reporter is told: the report was received. No moderation decisions or other reports."""
    received: bool = True


class ModeratedItemOut(BaseModel):
    """The listing as moderators see it in a report: no photo analysis, verification data or claims."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    owner_id: int
    status: str
    moderation_status: Literal["active", "hidden"]
    title: str
    category: str
    created_at: datetime


class AdminListingReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    item_id: int
    reporter_id: int
    reason: ReportReason
    details: str | None
    status: Literal["open", "resolved", "dismissed"]
    resolved_by_id: int | None
    resolved_at: datetime | None
    created_at: datetime
    item: ModeratedItemOut


class ListingModerationIn(BaseModel):
    """Hide or restore a listing. report_id optionally records which open report prompted it."""
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "hidden"]
    report_id: int | None = Field(default=None, ge=1)


class ListingReportReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["resolved", "dismissed"]


ClaimModerationAction = Literal["reopen", "escalate", "resolve_escalation"]
CLAIM_MODERATION_REASONS = {"reopen": CLAIM_REOPEN_REASONS, "escalate": CLAIM_ESCALATE_REASONS,
                            "resolve_escalation": CLAIM_RESOLVE_REASONS}


def _plain_note(value: str | None) -> str | None:
    """Plain text, whitespace collapsed; control characters dropped. Never rendered as HTML by the API."""
    if not value:
        return None
    cleaned = "".join(ch for ch in value if ch.isprintable() or ch.isspace())
    return " ".join(cleaned.split()) or None


class ClaimModerationIn(BaseModel):
    """One admin claim-moderation action. Only these fields are accepted."""
    model_config = ConfigDict(extra="forbid")
    action: ClaimModerationAction
    reason: str = Field(min_length=1, max_length=40)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value):
        return _plain_note(value)

    @model_validator(mode="after")
    def reason_fits_action(self):
        if self.reason not in CLAIM_MODERATION_REASONS[self.action]:
            raise ValueError(f"reason must be one of: {', '.join(CLAIM_MODERATION_REASONS[self.action])}")
        return self


class AdminClaimOut(BaseModel):
    """A claim as moderators see it: lifecycle and review flags only (no message, answer or contact details)."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    item_id: int
    claimant_id: int
    status: Literal["pending", "approved", "rejected"]
    review_status: Literal["normal", "escalated"]
    verification_passed: bool | None
    reviewed_by_id: int | None
    reviewed_at: datetime | None
    created_at: datetime
    item: ModeratedItemOut


class ClaimHistoryEntryOut(BaseModel):
    """One audit event about a claim, with the admin's note if one was recorded."""
    id: int
    action: str
    actor_type: str
    actor_id: int | None
    details: dict[str, str | int | bool]
    note: str | None
    created_at: datetime


class TrustSignalsOut(BaseModel):
    """Concrete activity counts from this college's records. Not a score, rating or prediction."""
    claims_submitted: int
    claims_pending: int
    claims_approved: int
    claims_rejected: int
    claims_failed_verification: int
    claims_escalated: int
    listings_posted: int
    listings_hidden: int
    reports_against_listings: int
    open_reports_against_listings: int
    reports_submitted: int
    reports_submitted_dismissed: int


class TrustSummaryOut(BaseModel):
    kind: Literal["activity_signals"] = "activity_signals"
    user_id: int
    account_status: Literal["active", "suspended"]
    email_verified: bool
    is_admin: bool
    signals: TrustSignalsOut


class UnreadCountOut(BaseModel):
    count: int


class ReadAllIn(BaseModel):
    up_to_id: int | None = Field(default=None, ge=1)


class ReadAllOut(BaseModel):
    updated: int


class VerificationSendOut(BaseModel):
    sent: bool
    already_verified: bool = False
    resend_available_at: datetime | None = None


class VerificationConfirmIn(BaseModel):
    token: str = Field(max_length=256)


class VerificationConfirmOut(BaseModel):
    verified: bool
