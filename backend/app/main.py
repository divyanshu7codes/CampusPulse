from uuid import uuid4
from datetime import datetime, timezone
from typing import Literal

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.ai import get_image_provider, sanitize_uploaded_image
from app.config import settings
from app.db import Base, engine, get_db
from app.matching import matches_for
from app.models import (AdminAuditEvent, Claim, ClaimModerationNote, ClaimStatus, College, Item, ItemStatus, ListingReport,
                        MembershipPolicy, ModerationStatus, User, UserStatus)
from app.schemas import (AdminAuditEventOut, AdminClaimOut, AdminListingReportOut, AdminUserOut, AdminUserStatusIn,
                         ClaimCreate, ClaimHistoryEntryOut, ClaimModerationIn, TrustSummaryOut,
                         ListingModerationIn, ListingReportIn, ListingReportReceipt, ListingReportReviewIn, ModeratedItemOut, ClaimOut, ClaimQuestionOut, ClaimReceipt, ClaimReview, CollegePublic, CollegeStats,
                         DashboardOut, ImageAnalysisOut, ItemCreate, ItemImageUrlOut, ItemOut, LoginIn, MatchOut, NotificationOut, ReadAllIn, ReadAllOut,
                         RegisterIn, TokenOut, UnreadCountOut, UserOut, VerificationConfirmIn, VerificationConfirmOut,
                         VerificationSendOut)
from app import audit, notifications, storage, verification
from app.vision import ImageIntelligenceService
from app.vision import store as vision_store
from app.security import create_token, hash_password, hash_verification_answer, verify_password, verify_verification_answer
from app.tenancy import (ACCOUNT_SUSPENDED, CODE_POLICIES, DOMAIN_POLICIES, claims_in_college, college_admin, current_member,
                         ensure_same_college, get_claim_for_user, get_item_for_user, get_listing_report_for_admin,
                         get_user_for_admin, get_visible_item_for_user, items_in_college, membership_allowed,
                         registration_open, users_in_college, verified_member, visible_items_in_college)

storage.get_storage()  # fail at startup, not on the first upload, if the configured backend is incomplete
app = FastAPI(title="Campus Lost & Found AI", version="1.0.0", description="Campus item recovery with explainable multimodal matching.")
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.api_route("/uploads/{name}", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_upload(name: str, request: Request, expires: int | None = None, signature: str | None = None):
    """The photo behind an item's image_path (/uploads/<name>), whichever backend stores it.

    local: the file itself, served exactly as the former StaticFiles mount did. s3: a redirect to a
    short-lived signed link; the bucket stays private and the bytes never pass through this API.
    With LEGACY_UPLOAD_LINKS=false only signed links (GET /api/items/{id}/image-url) are accepted.
    """
    signed = expires is not None and signature is not None and storage.verify_link(name, expires, signature)
    if not storage.valid_key(name) or not (settings.legacy_upload_links or signed):
        raise HTTPException(404, "Not Found")
    store = storage.get_storage()
    if isinstance(store, storage.LocalStorage):
        return await StaticFiles(directory=store.directory).get_response(name, request.scope)
    # The browser may reuse the redirect, but never for longer than the link it points at stays valid.
    reuse = max(0, settings.storage_signed_url_seconds - 60) if store.signed_links else 0
    try:
        link = await run_in_threadpool(store.url, name)
    except storage.StorageError as exc:
        raise HTTPException(503, "Photo storage is temporarily unavailable") from exc
    return RedirectResponse(link, status_code=302, headers={"Cache-Control": f"private, max-age={reuse}"})


class NoStoreApiResponses:
    """Adds `Cache-Control: no-store` to every /api/* response (private, per-user, per-college data).

    Plain ASGI rather than BaseHTTPMiddleware so bodies, status codes and BackgroundTasks are untouched.
    /uploads and /health keep their existing headers.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return

        async def send_no_store(message):
            if message["type"] == "http.response.start":
                headers = [(name, value) for name, value in message.get("headers", []) if name.lower() != b"cache-control"]
                message = {**message, "headers": [*headers, (b"cache-control", b"no-store")]}
            await send(message)

        await self.app(scope, receive, send_no_store)


# Added last, so it is the outermost middleware: CORS preflights and error responses on /api/* get it too.
app.add_middleware(NoStoreApiResponses)


@app.exception_handler(RequestValidationError)
async def validation_error_without_inputs(_request, exc: RequestValidationError):
    """Pydantic errors can include rejected input values; omit them from all API errors."""
    safe_errors = [{"loc": list(error.get("loc", ())), "msg": error.get("msg", "Invalid value"), "type": error.get("type", "value_error")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": safe_errors})


@app.get("/health")
def health():
    return {"status": "ok", "ai_provider": settings.ai_provider, "offline_fallback": "offline-visual-v1", "database": engine.dialect.name}


@app.get("/api/colleges", response_model=list[CollegePublic])
def list_colleges(db: Session = Depends(get_db)):
    """Colleges currently accepting sign-ups, with the hints the signup form needs."""
    colleges = db.scalars(select(College).where(College.is_active.is_(True)).order_by(College.name)).all()
    result = []
    for college in colleges:
        if not registration_open(college):
            continue
        policy = MembershipPolicy(college.membership_policy)
        result.append({
            "id": college.id, "slug": college.slug, "name": college.name,
            "email_domains": list(college.allowed_email_domains or []) if policy in DOMAIN_POLICIES else [],
            "requires_email_domain": policy in (MembershipPolicy.email_domain, MembershipPolicy.email_domain_and_join_code),
            "requires_join_code": policy in (MembershipPolicy.join_code, MembershipPolicy.email_domain_and_join_code),
            "accepts_join_code": policy in CODE_POLICIES and bool(college.join_code_hash),
        })
    return result


@app.post("/api/auth/register", response_model=TokenOut, status_code=201)
def register(payload: RegisterIn, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    email = payload.email.lower()
    college = db.get(College, payload.college_id)
    if not college or not registration_open(college):
        raise HTTPException(422, "Choose a college that is open for registration")
    join_code = payload.join_code.get_secret_value() if payload.join_code else None
    if not membership_allowed(college, email, join_code):
        raise HTTPException(403, "Your email domain or join code is not accepted for this college")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    # Never an admin at registration: ADMIN_EMAIL is granted only once the address is verified (app.verification).
    user = User(name=payload.name.strip(), email=email, password_hash=hash_password(payload.password), college_id=college.id)
    db.add(user)
    try:
        db.flush()
        token = verification.issue_token(db, user)  # first link; committed with the account
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An account with this email already exists")
    db.refresh(user)
    # Delivery runs after the commit; a failed send never undoes the registration.
    background_tasks.add_task(verification.deliver_verification_email, db, user.id, token)
    return {"access_token": create_token(user.id), "user": user}


@app.post("/api/auth/login", response_model=TokenOut)
def login(payload: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "Email or password is incorrect")
    if user.status != UserStatus.active.value:  # only after a correct password, so it reveals nothing to guessers
        raise HTTPException(403, ACCOUNT_SUSPENDED)
    return {"access_token": create_token(user.id), "user": user}




@app.get("/api/auth/me", response_model=UserOut)
def me(db: Session = Depends(get_db), user: User = Depends(current_member)):
    """Available to unverified members so the app can show verification state."""
    return {**UserOut.model_validate(user).model_dump(), **verification.status(db, user)}


@app.post("/api/auth/verify-email/send", response_model=VerificationSendOut, status_code=202)
def send_verification_email(background_tasks: BackgroundTasks, db: Session = Depends(get_db),
                            user: User = Depends(current_member)):
    if user.email_verified_at is not None:
        return JSONResponse(status_code=200, content={"sent": False, "already_verified": True, "resend_available_at": None})
    try:
        token = verification.issue_token(db, user)
        db.commit()
    except verification.RateLimited as limited:
        db.rollback()
        return JSONResponse(status_code=429, headers={"Retry-After": str(limited.retry_after_seconds)}, content={
            "detail": "Please wait before requesting another verification email",
            "resend_available_at": limited.available_at.isoformat()})
    except IntegrityError:  # a concurrent send won the race for the single active token
        db.rollback()
        return JSONResponse(status_code=429, headers={"Retry-After": str(settings.verification_resend_seconds)},
                            content={"detail": "Please wait before requesting another verification email"})
    available_at = verification.resend_available_at(db, user)
    background_tasks.add_task(verification.deliver_verification_email, db, user.id, token)
    return {"sent": True, "resend_available_at": available_at}


@app.post("/api/auth/verify-email/confirm", response_model=VerificationConfirmOut)
def confirm_verification_email(payload: VerificationConfirmIn, db: Session = Depends(get_db)):
    """Public: the token is the credential. Returns no account data and does not sign anyone in."""
    if not verification.confirm_token(db, payload.token):
        raise HTTPException(400, verification.INVALID_LINK)
    return {"verified": True}


@app.get("/api/items", response_model=list[ItemOut])
def list_items(status: str | None = None, category: str | None = None, q: str | None = Query(None, max_length=100),
               db: Session = Depends(get_db), user: User = Depends(verified_member)):
    query = visible_items_in_college(user).order_by(Item.created_at.desc())  # hidden: only the owner's own
    if q and q.strip():
        query = query.where(*vision_store.search_condition(q))
    if status:
        if status not in ItemStatus.__members__: raise HTTPException(422, "status must be lost, found, or resolved")
        query = query.where(Item.status == ItemStatus[status])
    if category: query = query.where(func.lower(Item.category) == category.lower())
    return db.scalars(query.limit(200)).all()


@app.get("/api/items/{item_id}", response_model=ItemOut)
def get_item(item_id: int, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    return get_visible_item_for_user(db, item_id, user)


@app.get("/api/stats", response_model=CollegeStats)
def college_stats(db: Session = Depends(get_db), user: User = Depends(verified_member)):
    def count(*conditions):
        return db.scalar(select(func.count(Item.id)).where(
            Item.college_id == user.college_id, Item.moderation_status == ModerationStatus.active.value, *conditions)) or 0
    return {"reports": count(), "open_lost": count(Item.status == ItemStatus.lost),
            "open_found": count(Item.status == ItemStatus.found), "returned": count(Item.status == ItemStatus.resolved)}


@app.post("/api/items", response_model=ItemOut, status_code=201)
def create_item(payload: ItemCreate, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    if payload.status not in ("lost", "found"): raise HTTPException(422, "status must be lost or found")
    answer = payload.verification_answer.get_secret_value() if payload.verification_answer else None
    item_data = payload.model_dump(exclude={"status", "verification_question", "verification_answer"})
    item = Item(
        owner_id=user.id,
        college_id=user.college_id,  # always the reporter's college, never a client value
        status=ItemStatus(payload.status),
        verification_question=payload.verification_question,
        verification_answer_hash=hash_verification_answer(answer) if answer else None,
        **item_data,
    )
    try:
        provider = get_image_provider()
        item.text_embedding = provider.embed_text(f"{item.title}. {item.category}. {item.description}")
        item.text_embedding_provider = getattr(provider, "text_provider_id", None) or provider.provider_id
    except Exception:
        # Reports remain usable if an optional local model is unavailable.
        item.text_embedding = None
    db.add(item)
    db.flush()
    if db.bind.dialect.name == "postgresql":
        db.execute(text("UPDATE items SET location = ST_SetSRID(ST_MakePoint(:lng, :lat), 4326)::geography WHERE id = :id"), {"lng": item.longitude, "lat": item.latitude, "id": item.id})
    db.commit(); db.refresh(item)
    notifications.safe_notify_matches(db, item)  # after the report is saved; never fails the request
    return item


@app.post("/api/items/{item_id}/image", response_model=ItemOut)
async def upload_image(item_id: int, background_tasks: BackgroundTasks, image: UploadFile = File(...),
                       db: Session = Depends(get_db), user: User = Depends(verified_member)):
    item = get_visible_item_for_user(db, item_id, user)
    if item.owner_id != user.id and not user.is_admin: raise HTTPException(403, "Only the report owner can add its photo")
    if image.content_type not in {"image/jpeg", "image/png", "image/webp"}: raise HTTPException(415, "Upload a JPG, PNG, or WebP image")
    content = await image.read(8 * 1024 * 1024 + 1)
    if len(content) > 8 * 1024 * 1024: raise HTTPException(413, "Image must be 8 MB or smaller")
    try:
        # Cleaning and embedding are CPU-bound: run them in a worker thread, off the event loop.
        safe_content, storage_mime, image_metadata = await run_in_threadpool(
            sanitize_uploaded_image, content, image.content_type or "")
        vector, provider_metadata, provider_id = await run_in_threadpool(ImageIntelligenceService.embed, safe_content)
        metadata = {**image_metadata, **provider_metadata}
    except ValueError as exc:
        raise HTTPException(422, "Could not read this image") from exc
    except Exception as exc:
        raise HTTPException(503, "Image analysis is temporarily unavailable") from exc
    suffix = {"image/jpeg": ".jpg", "image/png": ".png"}[storage_mime]
    filename = f"{uuid4().hex}{suffix}"
    store = storage.get_storage()
    try:
        await run_in_threadpool(store.put, filename, safe_content, storage_mime)
    except storage.StorageError as exc:
        raise HTTPException(503, "Photo storage is temporarily unavailable") from exc
    item.image_path = storage.image_path_for(filename)
    item.embedding = vector
    item.image_embedding_provider = provider_id
    item.image_metadata = metadata
    # Any previous analysis described the old photo: reset it in the same transaction.
    vision_store.reset_for_new_photo(db, item)
    try:
        db.commit(); db.refresh(item)
    except Exception:
        try:
            store.delete(filename)
        except storage.StorageError:
            pass  # the orphaned object is unreferenced; the database error below is the one to report
        db.rollback()
        raise
    # OCR, colours and labels run after the response; a failure never affects this upload. Match
    # notifications wait for that analysis (done, failed or skipped) instead of firing now.
    background_tasks.add_task(vision_store.analyze_in_background, db, item.id, item.college_id, item.image_path)
    return item


@app.get("/api/items/{item_id}/image-url", response_model=ItemImageUrlOut)
def get_item_image_url(item_id: int, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    """A short-lived link to the report's photo, for verified members who may see the report (same college only).

    `url` is absolute for s3 and relative to the API origin (/uploads/...) for local storage.
    """
    item = get_visible_item_for_user(db, item_id, user)
    key = storage.key_from_image_path(item.image_path)
    if not key:
        raise HTTPException(404, "This report has no photo")
    store = storage.get_storage()
    try:
        url = store.url(key)
    except storage.StorageError as exc:
        raise HTTPException(503, "Photo storage is temporarily unavailable") from exc
    return {"url": url, "expires_in": settings.storage_signed_url_seconds if store.signed_links else None}


@app.get("/api/items/{item_id}/image-analysis", response_model=ImageAnalysisOut)
def get_image_analysis(item_id: int, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    """Owner or college admin only. Safe fields only: no raw OCR text, identifier values or hashes."""
    item = get_visible_item_for_user(db, item_id, user)
    if item.owner_id != user.id and not user.is_admin:
        raise HTTPException(403, "Only the report owner or a college admin can see the photo analysis")
    return vision_store.safe_view(item, vision_store.current_analysis(db, item))


@app.get("/api/items/{item_id}/matches", response_model=list[MatchOut])
def get_matches(item_id: int, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    item = get_visible_item_for_user(db, item_id, user)  # a hidden listing has no matches (see matching)
    matches = matches_for(db, item)
    # Final defensive check: drop anything that is not in the requesting user's college.
    safe = [match for match in matches if match["item"].college_id == user.college_id == item.college_id]
    return [{**match, "item": ItemOut.model_validate(match["item"])} for match in safe]


@app.get("/api/items/{item_id}/claim-question", response_model=ClaimQuestionOut)
def get_claim_question(item_id: int, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    item = get_visible_item_for_user(db, item_id, user)
    if item.status != ItemStatus.found or item.moderation_status != ModerationStatus.active.value:
        raise HTTPException(409, "This report is not open for claims")
    if item.owner_id == user.id: raise HTTPException(403, "You cannot claim your own report")
    return {"question": item.verification_question, "required": bool(item.verification_question and item.verification_answer_hash)}


@app.post("/api/items/{item_id}/claims", response_model=ClaimReceipt, status_code=201)
def create_claim(item_id: int, payload: ClaimCreate, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    # Lock the found item before checking claims so concurrent submissions serialize on PostgreSQL.
    item = get_visible_item_for_user(db, item_id, user, for_update=True)
    if item.owner_id == user.id: raise HTTPException(409, "You cannot claim your own report")
    # A hidden listing takes no NEW claims; its existing claims are kept and can still be reviewed.
    if item.status != ItemStatus.found or item.moderation_status != ModerationStatus.active.value:
        raise HTTPException(409, "This report is not open for claims")
    active = db.scalar(select(Claim.id).where(Claim.item_id == item.id, Claim.claimant_id == user.id, Claim.status == ClaimStatus.pending))
    if active: raise HTTPException(409, "You already have an active claim for this report")

    submitted_answer = payload.verification_answer.get_secret_value().strip() if payload.verification_answer else ""
    if item.verification_question and item.verification_answer_hash:
        if not submitted_answer: raise HTTPException(422, "An answer to the private verification question is required")
        failed_attempts = db.scalar(select(func.count(Claim.id)).where(
            Claim.item_id == item.id, Claim.claimant_id == user.id, Claim.verification_passed.is_(False)
        )) or 0
        if failed_attempts >= 5: raise HTTPException(429, "Maximum verification attempts reached for this report")
        verification_passed = verify_verification_answer(submitted_answer, item.verification_answer_hash)
    else:
        if submitted_answer: raise HTTPException(422, "This report has no private verification question")
        verification_passed = None

    claim = Claim(
        item_id=item.id,
        claimant_id=user.id,
        college_id=item.college_id,  # equal to user.college_id: the item was loaded through the user's college scope
        message=payload.message.strip(),
        verification_passed=verification_passed,
        status=ClaimStatus.rejected if verification_passed is False else ClaimStatus.pending,
    )
    db.add(claim)
    try:
        db.flush()
        notifications.notify_claim_submitted(db, claim, item, user)  # same transaction as the claim
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "You already have an active claim for this report")
    db.refresh(claim)
    return claim


@app.post("/api/items/{item_id}/reports", response_model=ListingReportReceipt, status_code=201)
def report_listing(item_id: int, payload: ListingReportIn, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    """Report a listing to the college's admins. The reporter learns only that the report was received."""
    item = get_visible_item_for_user(db, item_id, user)  # same college only; hidden listings are 404 to others
    if item.owner_id == user.id: raise HTTPException(409, "You cannot report your own listing")
    duplicate = db.scalar(select(ListingReport.id).where(
        ListingReport.item_id == item.id, ListingReport.reporter_id == user.id, ListingReport.reason == payload.reason,
        ListingReport.status == "open"))
    if duplicate: raise HTTPException(409, "You have already reported this listing for that reason")
    report = ListingReport(college_id=user.college_id, item_id=item.id, reporter_id=user.id, reason=payload.reason,
                           details=payload.details, status="open")
    db.add(report)
    try:
        db.flush()
        audit.record_event(db, action="listing.report", college_id=user.college_id, target_id=report.id, actor=user,
                           details={"item_id": item.id, "reason": payload.reason})
        db.commit()
    except IntegrityError:  # a concurrent duplicate won the race for the open-report index
        db.rollback()
        raise HTTPException(409, "You have already reported this listing for that reason")
    return {"received": True}


@app.get("/api/claims", response_model=list[ClaimOut])
def list_claims(db: Session = Depends(get_db), user: User = Depends(verified_member)):
    query = claims_in_college(user).join(Claim.item).where(Item.college_id == user.college_id).order_by(Claim.created_at.desc())
    if not user.is_admin:
        query = query.where((Claim.claimant_id == user.id) | (Item.owner_id == user.id))
    claims = db.scalars(query.limit(200)).all()
    result = []
    for claim in claims:
        ensure_same_college(user, claim, claim.item)
        view = ClaimOut.model_validate(claim).model_dump()
        if user.is_admin or claim.item.owner_id == user.id:
            view.update({
                "claimant_name": claim.claimant.name,
                "claimant_email": claim.claimant.email,
                "item": ItemOut.model_validate(claim.item).model_dump(),
            })
        result.append(view)
    return result


@app.patch("/api/claims/{claim_id}", response_model=ClaimOut)
def review_claim(claim_id: int, payload: ClaimReview, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    claim_ref = get_claim_for_user(db, claim_id, user)
    item = get_item_for_user(db, claim_ref.item_id, user, for_update=True)
    if item.owner_id != user.id and not user.is_admin: raise HTTPException(403, "Only the item owner or an admin can review this claim")
    claim = get_claim_for_user(db, claim_id, user, for_update=True)
    if claim.status != ClaimStatus.pending: raise HTTPException(409, "Only pending claims can be reviewed")
    if item.status != ItemStatus.found: raise HTTPException(409, "This report is no longer open for claims")

    reviewed_at = datetime.now(timezone.utc)
    claim.status = ClaimStatus(payload.status)
    claim.reviewed_by_id = user.id
    claim.reviewed_at = reviewed_at
    auto_rejected: list[Claim] = []
    if payload.status == "approved":
        item.status = ItemStatus.resolved
        auto_rejected = db.scalars(claims_in_college(user).where(
            Claim.item_id == item.id, Claim.id != claim.id, Claim.status == ClaimStatus.pending)).all()
        db.execute(update(Claim).where(
            Claim.college_id == user.college_id,
            Claim.item_id == item.id,
            Claim.id != claim.id,
            Claim.status == ClaimStatus.pending,
        ).values(status=ClaimStatus.rejected, reviewed_by_id=user.id, reviewed_at=reviewed_at))
    if item.status == ItemStatus.resolved:
        vision_store.clear_text_evidence(db, item)  # recovered: drop OCR terms and identifier hashes
    reviewer_role = "owner" if item.owner_id == user.id else "admin"
    audit.record_event(db, action="claim.approve" if payload.status == "approved" else "claim.reject", college_id=user.college_id,
                       target_id=claim.id, actor=user, details={"previous_status": "pending", "new_status": payload.status,
                                                                "review": "explicit", "reviewer_role": reviewer_role, "item_id": item.id})
    for sibling in auto_rejected:  # same transaction as the review
        audit.record_event(db, action="claim.auto_reject", college_id=user.college_id, target_id=sibling.id, actor=user,
                           details={"previous_status": "pending", "new_status": "rejected", "review": "automatic",
                                    "reviewer_role": reviewer_role, "item_id": item.id, "approved_claim_id": claim.id})
    notifications.notify_claim_reviewed(db, claim, item, user, auto_rejected)  # same transaction as the review
    db.commit()
    db.refresh(claim)
    ensure_same_college(user, claim, item)
    view = ClaimOut.model_validate(claim).model_dump()
    view.update({"claimant_name": claim.claimant.name, "claimant_email": claim.claimant.email, "item": ItemOut.model_validate(item).model_dump()})
    return view


@app.get("/api/dashboard", response_model=DashboardOut)
def dashboard(db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    def count_items(*conditions):
        return db.scalar(select(func.count(Item.id)).where(Item.college_id == admin.college_id, *conditions)) or 0
    return {"college": admin.college,
            "reports": count_items(),
            "open_lost": count_items(Item.status == ItemStatus.lost),
            "open_found": count_items(Item.status == ItemStatus.found),
            "pending_claims": db.scalar(select(func.count(Claim.id)).where(
                Claim.college_id == admin.college_id, Claim.status == ClaimStatus.pending)) or 0,
            "open_listing_reports": db.scalar(select(func.count(ListingReport.id)).where(
                ListingReport.college_id == admin.college_id, ListingReport.status == "open")) or 0,
            "escalated_claims": db.scalar(select(func.count(Claim.id)).where(
                Claim.college_id == admin.college_id, Claim.review_status == "escalated")) or 0,
            "active_users": db.scalar(select(func.count(User.id)).where(
                User.college_id == admin.college_id, User.status == UserStatus.active.value)) or 0,
            "suspended_users": db.scalar(select(func.count(User.id)).where(
                User.college_id == admin.college_id, User.status == UserStatus.suspended.value)) or 0,
            "hidden_listings": count_items(Item.moderation_status == ModerationStatus.hidden.value),
            "recent_reports": db.scalars(items_in_college(admin).order_by(Item.created_at.desc()).limit(8)).all()}


@app.get("/api/admin/audit", response_model=list[AdminAuditEventOut])
def admin_audit_log(limit: int = Query(50, ge=1), before_id: int | None = Query(None, ge=1),
                    action: audit.AuditAction | None = None, target_type: audit.AuditTargetType | None = None,
                    db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    """Read-only. Always the admin's own college: there is no college parameter to override it."""
    return audit.list_events(db, admin, limit=limit, before_id=before_id, action=action, target_type=target_type)


# --- admin user management ----------------------------------------------------------------
# Scope: list, inspect, suspend and reactivate accounts in the admin's own college. Accounts are never deleted,
# and email, password and college can't be changed here. Admin role changes are deliberately NOT exposed over
# HTTP: `python -m app.cli admins grant|revoke` on the server is the control plane for roles (verified users only,
# audited). There is no rate limiting on these endpoints yet (none exists project-wide besides the verification
# resend limits); dedicated admin rate limiting is left for a later security-hardening step.
ADMIN_USERS_MAX_PAGE = 100


@app.get("/api/admin/users", response_model=list[AdminUserOut])
def admin_list_users(limit: int = Query(50, ge=1), before_id: int | None = Query(None, ge=1),
                     db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    """Newest accounts first (id descending); page with before_id. Always the admin's own college."""
    query = users_in_college(admin)
    if before_id is not None:
        query = query.where(User.id < before_id)
    return db.scalars(query.order_by(User.id.desc()).limit(min(limit, ADMIN_USERS_MAX_PAGE))).all()


@app.get("/api/admin/users/{user_id}", response_model=AdminUserOut)
def admin_get_user(user_id: int, db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    return get_user_for_admin(db, user_id, admin)  # 404 outside the admin's college


@app.patch("/api/admin/users/{user_id}/status", response_model=AdminUserOut)
def admin_set_user_status(user_id: int, payload: AdminUserStatusIn, db: Session = Depends(get_db),
                          admin: User = Depends(college_admin)):
    """Suspend or reactivate a member. Repeating the current status is a no-op (no audit event).

    Admins can't change their own status, and can't suspend another admin: an admin's role must first be
    revoked with the server CLI, so no admin can lock the others (or the college) out over HTTP.
    """
    if user_id == admin.id:
        raise HTTPException(403, "You can't change your own account status")
    target = get_user_for_admin(db, user_id, admin, for_update=True)
    previous = target.status
    if payload.status == previous:
        return target
    if payload.status == UserStatus.suspended.value and target.is_admin:
        raise HTTPException(409, "Admins can't be suspended. Revoke admin access with the server CLI first.")
    target.status = payload.status
    audit.record_event(db, action="user.suspend" if payload.status == UserStatus.suspended.value else "user.reactivate",
                       college_id=admin.college_id, target_id=target.id, actor=admin,
                       details={"previous_status": previous, "new_status": payload.status, "actor_role": "admin"})
    db.commit()
    db.refresh(target)
    return target


# --- listing moderation ----------------------------------------------------------------------
# Members report listings; the college's admins review reports and hide/restore listings. Hiding keeps the
# listing, its photo, analysis, embeddings and claims; it only leaves discovery and matching (owner and admins can
# still open it). Resolving or dismissing a report never hides or restores anything by itself. Moderation sends no
# notifications yet: there is no suitable event type, and the audit log is the record. No rate limiting beyond the
# one-open-report-per-listing-and-reason rule (see the user-management note above).
MODERATION_MAX_PAGE = 100


@app.get("/api/admin/moderation/reports", response_model=list[AdminListingReportOut])
def admin_list_reports(status: Literal["open", "resolved", "dismissed"] = "open", limit: int = Query(50, ge=1),
                       before_id: int | None = Query(None, ge=1), db: Session = Depends(get_db),
                       admin: User = Depends(college_admin)):
    """Newest first (id descending); page with before_id. Always the admin's own college."""
    query = (select(ListingReport).where(ListingReport.college_id == admin.college_id, ListingReport.status == status)
             .options(selectinload(ListingReport.item)))
    if before_id is not None:
        query = query.where(ListingReport.id < before_id)
    return db.scalars(query.order_by(ListingReport.id.desc()).limit(min(limit, MODERATION_MAX_PAGE))).all()


@app.get("/api/admin/moderation/reports/{report_id}", response_model=AdminListingReportOut)
def admin_get_report(report_id: int, db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    return get_listing_report_for_admin(db, report_id, admin)  # 404 outside the admin's college


@app.patch("/api/admin/moderation/reports/{report_id}", response_model=AdminListingReportOut)
def admin_review_report(report_id: int, payload: ListingReportReviewIn, db: Session = Depends(get_db),
                        admin: User = Depends(college_admin)):
    """Resolve or dismiss an open report. Repeating its current status is a no-op; closed reports stay closed.

    This never hides or restores the listing: that is a separate decision (PATCH /api/admin/moderation/items/{id}).
    """
    report = get_listing_report_for_admin(db, report_id, admin, for_update=True)
    if report.status == payload.status:
        return report
    if report.status != "open":
        raise HTTPException(409, "This report has already been closed")
    report.status = payload.status
    report.resolved_by_id = admin.id
    report.resolved_at = datetime.now(timezone.utc)
    audit.record_event(db, action="listing.report_resolve" if payload.status == "resolved" else "listing.report_dismiss",
                       college_id=admin.college_id, target_id=report.id, actor=admin,
                       details={"previous_status": "open", "new_status": payload.status, "item_id": report.item_id,
                                "actor_role": "admin"})
    db.commit()
    db.refresh(report)
    return report


@app.patch("/api/admin/moderation/items/{item_id}", response_model=ModeratedItemOut)
def admin_moderate_item(item_id: int, payload: ListingModerationIn, db: Session = Depends(get_db),
                        admin: User = Depends(college_admin)):
    """Hide or restore a listing. Repeating its current status is a no-op (no audit event)."""
    item = get_item_for_user(db, item_id, admin, for_update=True)  # 404 outside the admin's college
    if payload.report_id is not None:
        report = get_listing_report_for_admin(db, payload.report_id, admin)
        if report.item_id != item.id:
            raise HTTPException(422, "That report is about a different listing")
    previous = item.moderation_status
    if payload.status == previous:
        return item
    item.moderation_status = payload.status
    details = {"previous_status": previous, "new_status": payload.status, "actor_role": "admin"}
    if payload.report_id is not None:
        details["report_id"] = payload.report_id
    audit.record_event(db, action="listing.hide" if payload.status == ModerationStatus.hidden.value else "listing.restore",
                       college_id=admin.college_id, target_id=item.id, actor=admin, details=details)
    db.commit()
    db.refresh(item)
    return item


# --- claim moderation and trust/safety signals --------------------------------------------------
# Admin tools next to (never replacing) the owner/admin review in PATCH /api/claims/{id}:
# - reopen: a rejected claim goes back to pending, only while its listing is still found and not hidden, and only
#   if the claimant has no other pending claim on it. Sibling claims are never reopened.
# - escalate / resolve_escalation: claims.review_status flags a claim for extra manual review. It never approves or
#   rejects anything, and claimants never see it.
# History is the claim's audit events (approve, reject, auto_reject, reopen, escalate, escalation_resolve), each with
# the admin's note if one was written. Notes are stored in claim_moderation_notes, never in audit details. No
# notifications are sent for these actions (no existing type fits; admin notes must not reach claimants).
CLAIM_HISTORY_MAX_PAGE = 100


@app.get("/api/admin/claims", response_model=list[AdminClaimOut])
def admin_list_claims(status: Literal["pending", "approved", "rejected"] | None = None,
                      review_status: Literal["normal", "escalated"] | None = None, limit: int = Query(50, ge=1),
                      before_id: int | None = Query(None, ge=1), db: Session = Depends(get_db),
                      admin: User = Depends(college_admin)):
    """Newest claims first (id descending); page with before_id. Always the admin's own college."""
    query = claims_in_college(admin).options(selectinload(Claim.item))
    if status is not None:
        query = query.where(Claim.status == ClaimStatus(status))
    if review_status is not None:
        query = query.where(Claim.review_status == review_status)
    if before_id is not None:
        query = query.where(Claim.id < before_id)
    return db.scalars(query.order_by(Claim.id.desc()).limit(min(limit, CLAIM_HISTORY_MAX_PAGE))).all()


@app.get("/api/admin/claims/{claim_id}", response_model=AdminClaimOut)
def admin_get_claim(claim_id: int, db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    return get_claim_for_user(db, claim_id, admin)  # 404 outside the admin's college


@app.patch("/api/admin/claims/{claim_id}", response_model=AdminClaimOut)
def admin_moderate_claim(claim_id: int, payload: ClaimModerationIn, db: Session = Depends(get_db),
                         admin: User = Depends(college_admin)):
    """Reopen a rejected claim, or escalate / resolve an escalation. Repeating a review flag is a no-op."""
    claim_ref = get_claim_for_user(db, claim_id, admin)
    item = get_item_for_user(db, claim_ref.item_id, admin, for_update=True)  # same lock order as claim review
    claim = get_claim_for_user(db, claim_id, admin, for_update=True)
    if payload.action == "reopen":
        if claim.status != ClaimStatus.rejected:
            raise HTTPException(409, "Only rejected claims can be reopened")
        if item.moderation_status != ModerationStatus.active.value:
            raise HTTPException(409, "Claims on a hidden listing can't be reopened")
        if item.status != ItemStatus.found:
            raise HTTPException(409, "This report is no longer open for claims")
        other_pending = db.scalar(select(Claim.id).where(Claim.item_id == item.id, Claim.claimant_id == claim.claimant_id,
                                                         Claim.status == ClaimStatus.pending, Claim.id != claim.id))
        if other_pending:
            raise HTTPException(409, "The claimant already has a pending claim for this report")
        claim.status = ClaimStatus.pending
        claim.reviewed_by_id = None  # pending again: the earlier review stays in the history
        claim.reviewed_at = None
        action, previous, new = "claim.reopen", "rejected", "pending"
    else:
        previous = claim.review_status
        new = "escalated" if payload.action == "escalate" else "normal"
        if previous == new:
            return claim
        claim.review_status = new
        action = "claim.escalate" if payload.action == "escalate" else "claim.escalation_resolve"
    event_row = audit.record_event(db, action=action, college_id=admin.college_id, target_id=claim.id, actor=admin, details={
        "previous_status": previous, "new_status": new, "reason": payload.reason, "item_id": item.id,
        "actor_role": "admin", "note_recorded": payload.note is not None})
    if payload.note is not None:
        db.add(ClaimModerationNote(college_id=admin.college_id, claim_id=claim.id, audit_event_id=event_row.id,
                                   note=payload.note))
    db.commit()
    db.refresh(claim)
    return claim


@app.get("/api/admin/claims/{claim_id}/history", response_model=list[ClaimHistoryEntryOut])
def admin_claim_history(claim_id: int, limit: int = Query(50, ge=1), before_id: int | None = Query(None, ge=1),
                        db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    """Newest first (event id descending); page with before_id."""
    claim = get_claim_for_user(db, claim_id, admin)  # 404 outside the admin's college
    query = select(AdminAuditEvent).where(AdminAuditEvent.college_id == admin.college_id,
                                          AdminAuditEvent.target_type == "claim", AdminAuditEvent.target_id == claim.id)
    if before_id is not None:
        query = query.where(AdminAuditEvent.id < before_id)
    events = db.scalars(query.order_by(AdminAuditEvent.id.desc()).limit(min(limit, CLAIM_HISTORY_MAX_PAGE))).all()
    notes = dict(db.execute(select(ClaimModerationNote.audit_event_id, ClaimModerationNote.note).where(
        ClaimModerationNote.college_id == admin.college_id, ClaimModerationNote.claim_id == claim.id,
        ClaimModerationNote.audit_event_id.in_([e.id for e in events]))).all()) if events else {}
    return [{"id": e.id, "action": e.action, "actor_type": e.actor_type, "actor_id": e.actor_id, "details": e.details or {},
             "note": notes.get(e.id), "created_at": e.created_at} for e in events]


@app.get("/api/admin/users/{user_id}/trust-summary", response_model=TrustSummaryOut)
def admin_trust_summary(user_id: int, db: Session = Depends(get_db), admin: User = Depends(college_admin)):
    """Concrete, explainable activity counts for one member of the admin's college. Not a score or prediction.

    Every count comes from this college's claims, listings and listing reports. Nothing is inferred about the
    person. match_feedback is deliberately unused: it has no college_id and no rows are written to it.
    """
    target = get_user_for_admin(db, user_id, admin)  # 404 outside the admin's college
    college = admin.college_id

    def count(model, *conditions):
        return db.scalar(select(func.count(model.id)).where(model.college_id == college, *conditions)) or 0

    own_claim = Claim.claimant_id == target.id
    own_listings = select(Item.id).where(Item.college_id == college, Item.owner_id == target.id)
    signals = {
        "claims_submitted": count(Claim, own_claim),
        "claims_pending": count(Claim, own_claim, Claim.status == ClaimStatus.pending),
        "claims_approved": count(Claim, own_claim, Claim.status == ClaimStatus.approved),
        "claims_rejected": count(Claim, own_claim, Claim.status == ClaimStatus.rejected),
        "claims_failed_verification": count(Claim, own_claim, Claim.verification_passed.is_(False)),
        "claims_escalated": count(Claim, own_claim, Claim.review_status == "escalated"),
        "listings_posted": count(Item, Item.owner_id == target.id),
        "listings_hidden": count(Item, Item.owner_id == target.id, Item.moderation_status == ModerationStatus.hidden.value),
        "reports_against_listings": count(ListingReport, ListingReport.item_id.in_(own_listings)),
        "open_reports_against_listings": count(ListingReport, ListingReport.item_id.in_(own_listings),
                                               ListingReport.status == "open"),
        "reports_submitted": count(ListingReport, ListingReport.reporter_id == target.id),
        "reports_submitted_dismissed": count(ListingReport, ListingReport.reporter_id == target.id,
                                             ListingReport.status == "dismissed"),
    }
    return {"user_id": target.id, "account_status": target.status, "email_verified": target.email_verified,
            "is_admin": target.is_admin, "signals": signals}


@app.get("/api/notifications", response_model=list[NotificationOut])
def list_notifications(unread_only: bool = False, limit: int = Query(30, ge=1), before_id: int | None = Query(None, ge=1),
                       db: Session = Depends(get_db), user: User = Depends(verified_member)):
    return notifications.list_notifications(db, user, unread_only=unread_only, limit=limit, before_id=before_id)


@app.get("/api/notifications/unread-count", response_model=UnreadCountOut)
def notification_unread_count(db: Session = Depends(get_db), user: User = Depends(verified_member)):
    return {"count": notifications.unread_count(db, user)}


@app.patch("/api/notifications/{notification_id}/read", response_model=NotificationOut)
def mark_notification_read(notification_id: int, db: Session = Depends(get_db), user: User = Depends(verified_member)):
    return notifications.mark_read(db, user, notification_id)


@app.post("/api/notifications/read-all", response_model=ReadAllOut)
def mark_all_notifications_read(payload: ReadAllIn = Body(default_factory=ReadAllIn), db: Session = Depends(get_db),
                                user: User = Depends(verified_member)):
    return {"updated": notifications.mark_all_read(db, user, payload.up_to_id)}
