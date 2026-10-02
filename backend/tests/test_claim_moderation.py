"""Admin claim moderation (reopen, escalate, resolve escalation), claim history and trust/safety signals.

Two synthetic colleges with RFC 2606 ``.example`` domains. SQLite with foreign keys enforced.
"""
import os
from datetime import datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models import AdminAuditEvent, AuditLogIsAppendOnly, Claim, ClaimModerationNote, College, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
ANSWER = "Red Batman sticker"
CLAIM_FIELDS = {"id", "item_id", "claimant_id", "status", "review_status", "verification_passed", "reviewed_by_id",
                "reviewed_at", "created_at", "item"}
ITEM_SUMMARY_FIELDS = {"id", "owner_id", "status", "moderation_status", "title", "category", "created_at"}
HISTORY_FIELDS = {"id", "action", "actor_type", "actor_id", "details", "note", "created_at"}
SIGNALS = {"claims_submitted", "claims_pending", "claims_approved", "claims_rejected", "claims_failed_verification",
           "claims_escalated", "listings_posted", "listings_hidden", "reports_against_listings",
           "open_reports_against_listings", "reports_submitted", "reports_submitted_dismissed"}


def _override_db():
    db = Session()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def two_colleges(monkeypatch):
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_db
    monkeypatch.setattr(settings, "admin_email", "")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session() as db:
        db.add_all([
            College(id=1, slug="alpha", name="Alpha College", membership_policy="email_domain",
                    allowed_email_domains=["alpha.example"], center_latitude=10.0, center_longitude=20.0),
            College(id=2, slug="beta", name="Beta College", membership_policy="join_code", allowed_email_domains=[],
                    join_code_hash=hash_join_code(BETA_CODE), center_latitude=-30.0, center_longitude=140.0),
        ])
        db.commit()
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def signup(name, college):
    body = {"name": name, "password": PASSWORD}
    if college == "alpha":
        body.update(email=f"{name.lower()}@alpha.example", college_id=1)
    else:
        body.update(email=f"{name.lower()}@mail.example", college_id=2, join_code=BETA_CODE)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()["access_token"], response.json()["user"]


def set_user(user_id, **values):
    with Session() as db:
        user = db.get(User, user_id)
        for key, value in values.items():
            setattr(user, key, value)
        db.commit()


def member(name, college, admin=False):
    """Test-only setup: an active (verified) member; the real path is the emailed link."""
    token, user = signup(name, college)
    set_user(user["id"], email_verified_at=datetime.now(timezone.utc), is_admin=admin)
    return token, user


def listing(token, status="found", latitude=10.0, longitude=20.0, question=True):
    body = {"status": status, "title": "Silver laptop", "description": "metal laptop", "category": "Electronics",
            "location_name": "Library", "latitude": latitude, "longitude": longitude,
            "occurred_at": datetime.now(timezone.utc).isoformat()}
    if question:
        body.update(verification_question="What sticker is on it?", verification_answer=ANSWER)
    response = client.post("/api/items", headers=auth(token), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def submit_claim(item_id, token, answer=ANSWER, message="This laptop is mine"):
    response = client.post(f"/api/items/{item_id}/claims", headers=auth(token),
                           json={"message": message, "verification_answer": answer})
    assert response.status_code == 201, response.text
    return response.json()


def review(claim_id, token, status):
    return client.patch(f"/api/claims/{claim_id}", headers=auth(token), json={"status": status})


def moderate(claim_id, token, action, reason, note=None, **extra):
    body = {"action": action, "reason": reason, **extra}
    if note is not None:
        body["note"] = note
    return client.patch(f"/api/admin/claims/{claim_id}", headers=auth(token), json=body)


def history(claim_id, token, **params):
    response = client.get(f"/api/admin/claims/{claim_id}/history", headers=auth(token), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def claim_row(claim_id):
    with Session() as db:
        return db.get(Claim, claim_id)


def audit_rows(action_prefix="claim."):
    with Session() as db:
        return [r for r in db.scalars(select(AdminAuditEvent).order_by(AdminAuditEvent.id)) if r.action.startswith(action_prefix)]


def notes():
    with Session() as db:
        return db.scalars(select(ClaimModerationNote).order_by(ClaimModerationNote.id)).all()


@pytest.fixture
def world():
    a_admin, a_admin_user = member("AdaAdmin", "alpha", admin=True)
    a_owner, a_owner_user = member("AliceOwner", "alpha")
    a_claimant, a_claimant_user = member("AlanClaimant", "alpha")
    a_claimant2, a_claimant2_user = member("AbeClaimant", "alpha")
    b_admin, b_admin_user = member("BenAdmin", "beta", admin=True)
    b_owner, _ = member("BobOwner", "beta")
    b_claimant, _ = member("BeaClaimant", "beta")
    a_item = listing(a_owner)
    b_item = listing(b_owner, latitude=-30.0, longitude=140.0)
    return locals()


def rejected_claim(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    assert review(claim["id"], world["a_owner"], "rejected").status_code == 200
    return claim


# --- reopen ------------------------------------------------------------------------------------

def test_admin_reopens_an_eligible_rejected_claim(world):
    claim = rejected_claim(world)
    response = moderate(claim["id"], world["a_admin"], "reopen", "incorrect_rejection", note="Owner misread the sticker")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == CLAIM_FIELDS
    assert (body["status"], body["reviewed_by_id"], body["reviewed_at"], body["review_status"]) == ("pending", None, None, "normal")
    assert body["verification_passed"] is True  # the claimant's answer result is untouched
    with Session() as db:
        assert db.scalar(text(f"SELECT status FROM items WHERE id = {world['a_item']['id']}")) == "found"
    # The owner can now review it again through the normal flow.
    assert review(claim["id"], world["a_owner"], "approved").status_code == 200


def test_reopen_is_audited_with_safe_details_and_a_separate_note(world):
    claim = rejected_claim(world)
    moderate(claim["id"], world["a_admin"], "reopen", "new_evidence", note="Receipt shown at the desk")
    event_row = audit_rows("claim.reopen")[0]
    assert (event_row.target_type, event_row.target_id, event_row.actor_type, event_row.actor_id, event_row.college_id) == (
        "claim", claim["id"], "user", world["a_admin_user"]["id"], 1)
    assert event_row.details == {"previous_status": "rejected", "new_status": "pending", "reason": "new_evidence",
                                 "item_id": world["a_item"]["id"], "actor_role": "admin", "note_recorded": True}
    [note] = notes()
    assert (note.audit_event_id, note.claim_id, note.college_id, note.note) == (event_row.id, claim["id"], 1,
                                                                                "Receipt shown at the desk")
    # The general audit log carries the allow-listed details only, never the note.
    assert "Receipt" not in client.get("/api/admin/audit", headers=auth(world["a_admin"])).text


def test_only_rejected_claims_on_open_visible_listings_can_be_reopened(world):
    pending = submit_claim(world["a_item"]["id"], world["a_claimant"])
    assert moderate(pending["id"], world["a_admin"], "reopen", "other").status_code == 409
    sibling = submit_claim(world["a_item"]["id"], world["a_claimant2"])
    assert review(pending["id"], world["a_owner"], "approved").status_code == 200  # resolves the item, auto-rejects sibling
    approved = moderate(pending["id"], world["a_admin"], "reopen", "other")
    assert approved.status_code == 409 and approved.json() == {"detail": "Only rejected claims can be reopened"}
    resolved_item = moderate(sibling["id"], world["a_admin"], "reopen", "other")
    assert resolved_item.status_code == 409 and resolved_item.json() == {"detail": "This report is no longer open for claims"}
    assert claim_row(sibling["id"]).status.value == "rejected" and claim_row(pending["id"]).status.value == "approved"
    assert audit_rows("claim.reopen") == []


def test_claims_on_hidden_listings_cannot_be_reopened(world):
    claim = rejected_claim(world)
    assert client.patch(f"/api/admin/moderation/items/{world['a_item']['id']}", headers=auth(world["a_admin"]),
                        json={"status": "hidden"}).status_code == 200
    response = moderate(claim["id"], world["a_admin"], "reopen", "moderation_review")
    assert response.status_code == 409 and response.json() == {"detail": "Claims on a hidden listing can't be reopened"}
    assert claim_row(claim["id"]).status.value == "rejected"
    # Hidden listings still take no new claims either (Step 3 rule unchanged).
    assert client.post(f"/api/items/{world['a_item']['id']}/claims", headers=auth(world["a_claimant2"]),
                       json={"message": "This laptop is mine", "verification_answer": ANSWER}).status_code == 404


def test_reopen_refuses_a_second_pending_claim_for_the_same_claimant(world):
    first = rejected_claim(world)
    submit_claim(world["a_item"]["id"], world["a_claimant"])  # a new pending claim after the rejection
    response = moderate(first["id"], world["a_admin"], "reopen", "owner_request")
    assert response.status_code == 409 and claim_row(first["id"]).status.value == "rejected"


def test_failed_verification_claims_keep_their_result_when_reopened(world):
    failed = submit_claim(world["a_item"]["id"], world["a_claimant"], answer="Blue Superman sticker")
    assert failed["status"] == "rejected"
    reopened = moderate(failed["id"], world["a_admin"], "reopen", "moderation_review").json()
    assert reopened["status"] == "pending" and reopened["verification_passed"] is False


def test_reopen_rolls_back_state_audit_and_note_together(world, monkeypatch):
    claim = rejected_claim(world)
    real_record = main_module.audit.record_event

    def record_then_fail(*args, **kwargs):
        real_record(*args, **kwargs)
        raise RuntimeError("simulated failure after the change and its audit row were flushed")

    monkeypatch.setattr(main_module.audit, "record_event", record_then_fail)
    failing = TestClient(app, raise_server_exceptions=False)
    for action, reason in (("reopen", "new_evidence"), ("escalate", "manual_review")):
        response = failing.patch(f"/api/admin/claims/{claim['id']}", headers=auth(world["a_admin"]),
                                 json={"action": action, "reason": reason, "note": "will not be saved"})
        assert response.status_code == 500
    stored = claim_row(claim["id"])
    assert (stored.status.value, stored.review_status, stored.reviewed_by_id) == ("rejected", "normal", world["a_owner_user"]["id"])
    assert audit_rows("claim.reopen") == [] and audit_rows("claim.escalate") == [] and notes() == []


# --- escalation --------------------------------------------------------------------------------

def test_escalate_and_resolve_are_audited_once_and_never_decide_the_claim(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    escalated = moderate(claim["id"], world["a_admin"], "escalate", "ownership_dispute", note="Two people describe it")
    assert escalated.status_code == 200
    assert (escalated.json()["review_status"], escalated.json()["status"]) == ("escalated", "pending")
    again = moderate(claim["id"], world["a_admin"], "escalate", "suspicious_activity", note="ignored: no change")
    assert again.status_code == 200 and again.json()["review_status"] == "escalated"
    resolved = moderate(claim["id"], world["a_admin"], "resolve_escalation", "evidence_reviewed")
    assert (resolved.json()["review_status"], resolved.json()["status"]) == ("normal", "pending")
    assert moderate(claim["id"], world["a_admin"], "resolve_escalation", "other").json()["review_status"] == "normal"

    rows = audit_rows("claim.escal")
    assert [(r.action, r.details["previous_status"], r.details["new_status"], r.details["reason"]) for r in rows] == [
        ("claim.escalate", "normal", "escalated", "ownership_dispute"),
        ("claim.escalation_resolve", "escalated", "normal", "evidence_reviewed")]
    assert [n.note for n in notes()] == ["Two people describe it"]
    stored = claim_row(claim["id"])
    assert (stored.status.value, stored.reviewed_by_id, stored.reviewed_at) == ("pending", None, None)


def test_escalated_claims_follow_the_normal_review_rules(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    sibling = submit_claim(world["a_item"]["id"], world["a_claimant2"])
    moderate(sibling["id"], world["a_admin"], "escalate", "duplicate_claim")
    assert review(claim["id"], world["a_owner"], "approved").status_code == 200
    stored = claim_row(sibling["id"])
    assert (stored.status.value, stored.review_status) == ("rejected", "escalated")  # auto-rejected, flag kept
    assert [r.action for r in audit_rows()] == ["claim.escalate", "claim.approve", "claim.auto_reject"]


def test_approved_claims_can_be_escalated_without_changing_the_outcome(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    review(claim["id"], world["a_owner"], "approved")
    response = moderate(claim["id"], world["a_admin"], "escalate", "ownership_dispute")
    assert response.status_code == 200 and response.json()["status"] == "approved"


# --- validation --------------------------------------------------------------------------------

def test_actions_reasons_and_notes_are_validated(world):
    claim = rejected_claim(world)
    for body in ({"action": "approve", "reason": "other"}, {"action": "delete", "reason": "other"},
                 {"action": "reopen", "reason": "ownership_dispute"},       # an escalation reason
                 {"action": "escalate", "reason": "new_evidence"},          # a reopen reason
                 {"action": "resolve_escalation", "reason": "manual_review"},
                 {"action": "reopen", "reason": "because"}, {"action": "reopen"}, {"reason": "other"},
                 {"action": "reopen", "reason": "other", "note": "x" * 501},
                 {"action": "reopen", "reason": "other", "note": {"html": "<b>"}},
                 {"action": "reopen", "reason": "other", "status": "approved"},
                 {"action": "reopen", "reason": "other", "college_id": 2}):
        response = client.patch(f"/api/admin/claims/{claim['id']}", headers=auth(world["a_admin"]), json=body)
        assert response.status_code == 422, body
    assert claim_row(claim["id"]).status.value == "rejected" and audit_rows("claim.reopen") == []


def test_notes_are_normalized_plain_text(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    moderate(claim["id"], world["a_admin"], "escalate", "manual_review", note="  <b>Check</b>\n\n the   \x00\x07receipt  ")
    moderate(claim["id"], world["a_admin"], "resolve_escalation", "other", note="   \n  ")  # blank: no note
    assert moderate(claim["id"], world["a_admin"], "escalate", "manual_review", note="y" * 500).status_code == 200
    assert [n.note for n in notes()] == ["<b>Check</b> the receipt", "y" * 500]  # stored as text, never rendered
    rows = history(claim["id"], world["a_admin"])
    assert [r["note"] for r in rows] == ["y" * 500, None, "<b>Check</b> the receipt"]
    assert [r["details"]["note_recorded"] for r in rows] == [True, False, True]


def test_notes_are_append_only(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    moderate(claim["id"], world["a_admin"], "escalate", "manual_review", note="first")
    note_id = notes()[0].id
    with Session() as db:
        row = db.get(ClaimModerationNote, note_id)
        row.note = "rewritten"
        with pytest.raises(AuditLogIsAppendOnly):
            db.flush()
        db.rollback()
        for statement in (update(ClaimModerationNote).values(note="x"), delete(ClaimModerationNote)):
            with pytest.raises(AuditLogIsAppendOnly):
                db.execute(statement)
            db.rollback()
    for statement in ("UPDATE claim_moderation_notes SET note = 'x'", "DELETE FROM claim_moderation_notes"):
        with engine.connect() as connection:
            with pytest.raises(SQLAlchemyError, match="append-only"):
                connection.execute(text(statement))
    assert [n.note for n in notes()] == ["first"]


def test_database_ties_notes_to_the_claims_college(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    moderate(claim["id"], world["a_admin"], "escalate", "manual_review")
    event_id = audit_rows("claim.escalate")[0].id
    for college, event_ref in ((2, event_id), (1, 99999)):
        with engine.connect() as connection:
            with pytest.raises(IntegrityError):
                connection.execute(text("INSERT INTO claim_moderation_notes (college_id, claim_id, audit_event_id, note, created_at) "
                                        "VALUES (:college, :claim, :event, 'x', '2026-01-01')"),
                                   {"college": college, "claim": claim["id"], "event": event_ref})


# --- access control ----------------------------------------------------------------------------

def test_members_unverified_and_suspended_admins_are_refused(world):
    claim = rejected_claim(world)
    token, user = signup("UmaUnverified", "alpha")
    set_user(user["id"], is_admin=True)
    suspended, suspended_user = member("SamSuspended", "alpha", admin=True)
    set_user(suspended_user["id"], status="suspended")
    for who in (world["a_owner"], world["a_claimant"], token, suspended):
        assert moderate(claim["id"], who, "reopen", "other").status_code == 403
        assert moderate(claim["id"], who, "escalate", "other").status_code == 403
        assert client.get(f"/api/admin/claims/{claim['id']}", headers=auth(who)).status_code == 403
        assert client.get(f"/api/admin/claims/{claim['id']}/history", headers=auth(who)).status_code == 403
        assert client.get(f"/api/admin/users/{world['a_claimant_user']['id']}/trust-summary", headers=auth(who)).status_code == 403
    assert client.get(f"/api/admin/claims/{claim['id']}/history").status_code == 401
    assert claim_row(claim["id"]).status.value == "rejected" and audit_rows("claim.reopen") == []


def test_cross_college_admins_get_not_found(world):
    claim = rejected_claim(world)
    for response in (moderate(claim["id"], world["b_admin"], "reopen", "other"),
                     moderate(claim["id"], world["b_admin"], "escalate", "other"),
                     client.get(f"/api/admin/claims/{claim['id']}", headers=auth(world["b_admin"])),
                     client.get(f"/api/admin/claims/{claim['id']}/history", headers=auth(world["b_admin"]),
                                params={"college_id": 1})):
        assert response.status_code == 404 and response.json() == {"detail": "Claim not found"}
    assert claim_row(claim["id"]).status.value == "rejected" and claim_row(claim["id"]).review_status == "normal"
    assert audit_rows("claim.reopen") == [] and audit_rows("claim.escalate") == []


# --- history -----------------------------------------------------------------------------------

def test_history_shows_every_decision_newest_first(world):
    claim = rejected_claim(world)  # claim.reject by the owner
    moderate(claim["id"], world["a_admin"], "reopen", "incorrect_rejection", note="Wrong call")
    moderate(claim["id"], world["a_admin"], "escalate", "manual_review")
    review(claim["id"], world["a_admin"], "approved")
    other = submit_claim(world["b_item"]["id"], world["b_claimant"])
    review(other["id"], world["b_admin"], "rejected")

    rows = history(claim["id"], world["a_admin"])
    assert [r["action"] for r in rows] == ["claim.approve", "claim.escalate", "claim.reopen", "claim.reject"]
    assert all(set(r) == HISTORY_FIELDS for r in rows)
    assert [(r["actor_id"], r["details"].get("reviewer_role") or r["details"].get("actor_role")) for r in rows] == [
        (world["a_admin_user"]["id"], "admin"), (world["a_admin_user"]["id"], "admin"),
        (world["a_admin_user"]["id"], "admin"), (world["a_owner_user"]["id"], "owner")]
    assert rows[2]["note"] == "Wrong call" and rows[2]["details"]["reason"] == "incorrect_rejection"
    page = history(claim["id"], world["a_admin"], limit=2)
    rest = history(claim["id"], world["a_admin"], limit=2, before_id=page[-1]["id"])
    assert [r["id"] for r in page + rest] == [r["id"] for r in rows]
    assert len(history(claim["id"], world["a_admin"], limit=5000)) == 4
    assert [r["action"] for r in history(other["id"], world["b_admin"])] == ["claim.reject"]
    for bad in ({"limit": 0}, {"before_id": 0}):
        assert client.get(f"/api/admin/claims/{claim['id']}/history", headers=auth(world["a_admin"]),
                          params=bad).status_code == 422


def test_claimants_and_owners_never_see_review_flags_or_notes(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    moderate(claim["id"], world["a_admin"], "escalate", "suspicious_activity", note="Internal: check CCTV")
    for who in (world["a_claimant"], world["a_owner"]):
        body = client.get("/api/claims", headers=auth(who)).text
        assert "escalat" not in body and "review_status" not in body and "CCTV" not in body and "suspicious" not in body
    notifications = client.get("/api/notifications", headers=auth(world["a_claimant"])).text
    assert "CCTV" not in notifications and "escalat" not in notifications


def test_admin_claim_responses_contain_no_sensitive_fields(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"], message="My laptop, serial AB12-CD34")
    moderate(claim["id"], world["a_admin"], "escalate", "manual_review", note="checked")
    review(claim["id"], world["a_owner"], "rejected")
    bodies = [client.get(f"/api/admin/claims/{claim['id']}", headers=auth(world["a_admin"])).text,
              client.get(f"/api/admin/claims/{claim['id']}/history", headers=auth(world["a_admin"])).text,
              moderate(claim["id"], world["a_admin"], "reopen", "other").text,
              client.get(f"/api/admin/users/{world['a_claimant_user']['id']}/trust-summary", headers=auth(world["a_admin"])).text]
    for body in bodies:
        lowered = body.lower()
        for secret in ("@", "alpha.example", "password", "hash", "token", "ocr", "identifier", "verification_answer",
                       "batman", "ab12", "serial", "message", "college_id", '"email"', "name", "score",
                       PASSWORD, settings.jwt_secret.lower()):
            assert secret not in lowered, secret


# --- trust / safety signals -------------------------------------------------------------------

def test_trust_summary_is_concrete_counts_for_a_same_college_user(world):
    a, b, item_id = world["a_claimant"], world["a_claimant2"], world["a_item"]["id"]
    failed = submit_claim(item_id, a, answer="Wrong answer")                    # rejected by verification
    rejected = submit_claim(item_id, a)
    review(rejected["id"], world["a_owner"], "rejected")
    pending = submit_claim(item_id, a)
    moderate(pending["id"], world["a_admin"], "escalate", "suspicious_activity")
    own = listing(a, status="lost", question=False)
    hidden = listing(a, status="found", question=False)
    client.patch(f"/api/admin/moderation/items/{hidden['id']}", headers=auth(world["a_admin"]), json={"status": "hidden"})
    for reporter, reason in ((b, "spam"), (world["a_owner"], "duplicate")):
        assert client.post(f"/api/items/{own['id']}/reports", headers=auth(reporter), json={"reason": reason}).status_code == 201
    for reason in ("spam", "suspicious"):
        assert client.post(f"/api/items/{item_id}/reports", headers=auth(a), json={"reason": reason}).status_code == 201
    queue = client.get("/api/admin/moderation/reports", headers=auth(world["a_admin"])).json()
    dismiss = [r["id"] for r in queue if r["reporter_id"] == world["a_claimant_user"]["id"]][0]
    client.patch(f"/api/admin/moderation/reports/{dismiss}", headers=auth(world["a_admin"]), json={"status": "dismissed"})
    resolve = [r["id"] for r in queue if r["item_id"] == own["id"]][0]
    client.patch(f"/api/admin/moderation/reports/{resolve}", headers=auth(world["a_admin"]), json={"status": "resolved"})
    # Beta activity never counts.
    submit_claim(world["b_item"]["id"], world["b_claimant"])

    response = client.get(f"/api/admin/users/{world['a_claimant_user']['id']}/trust-summary", headers=auth(world["a_admin"]))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"kind", "user_id", "account_status", "email_verified", "is_admin", "signals"}
    assert (body["kind"], body["user_id"], body["account_status"], body["email_verified"], body["is_admin"]) == (
        "activity_signals", world["a_claimant_user"]["id"], "active", True, False)
    assert set(body["signals"]) == SIGNALS
    assert body["signals"] == {
        "claims_submitted": 3, "claims_pending": 1, "claims_approved": 0, "claims_rejected": 2,
        "claims_failed_verification": 1, "claims_escalated": 1, "listings_posted": 2, "listings_hidden": 1,
        "reports_against_listings": 2, "open_reports_against_listings": 1, "reports_submitted": 2,
        "reports_submitted_dismissed": 1}
    assert all(type(value) is int for value in body["signals"].values())
    # Deterministic: the same records give the same answer.
    assert client.get(f"/api/admin/users/{world['a_claimant_user']['id']}/trust-summary",
                      headers=auth(world["a_admin"])).json() == body


def test_trust_summary_is_college_scoped_and_shows_suspension(world):
    target = world["a_claimant_user"]["id"]
    for params in ({}, {"college_id": 1}):
        response = client.get(f"/api/admin/users/{target}/trust-summary", headers=auth(world["b_admin"]), params=params)
        assert response.status_code == 404 and response.json() == {"detail": "User not found"}
    set_user(target, status="suspended")
    body = client.get(f"/api/admin/users/{target}/trust-summary", headers=auth(world["a_admin"])).json()
    assert body["account_status"] == "suspended"
    assert client.get("/api/items", headers=auth(world["a_claimant"])).status_code == 403  # suspension still applies
    empty = client.get(f"/api/admin/users/{world['a_claimant2_user']['id']}/trust-summary", headers=auth(world["a_admin"])).json()
    assert set(empty["signals"].values()) == {0}


# --- admin claim list and dashboard counts (used by the admin UI) ------------------------------

def test_admin_claim_list_is_paged_filtered_and_college_scoped(world):
    claims = [submit_claim(world["a_item"]["id"], token) for token in (world["a_claimant"], world["a_claimant2"])]
    review(claims[0]["id"], world["a_owner"], "rejected")
    moderate(claims[1]["id"], world["a_admin"], "escalate", "manual_review")
    submit_claim(world["b_item"]["id"], world["b_claimant"])

    rows = client.get("/api/admin/claims", headers=auth(world["a_admin"])).json()
    assert [r["id"] for r in rows] == [claims[1]["id"], claims[0]["id"]]
    assert all(set(r) == CLAIM_FIELDS and set(r["item"]) == ITEM_SUMMARY_FIELDS for r in rows)
    assert rows[0]["item"]["title"] == "Silver laptop"
    filtered = lambda **p: [r["id"] for r in client.get("/api/admin/claims", headers=auth(world["a_admin"]), params=p).json()]
    assert filtered(status="rejected") == [claims[0]["id"]]
    assert filtered(review_status="escalated") == [claims[1]["id"]]
    assert filtered(status="pending", review_status="normal") == []
    assert filtered(limit=1) == [claims[1]["id"]] and filtered(limit=1, before_id=claims[1]["id"]) == [claims[0]["id"]]
    assert filtered(college_id=2) == [claims[1]["id"], claims[0]["id"]]  # no client-chosen scope
    assert len(client.get("/api/admin/claims", headers=auth(world["b_admin"])).json()) == 1
    for bad in ({"status": "escalated"}, {"review_status": "urgent"}, {"limit": 0}, {"before_id": 0}):
        assert client.get("/api/admin/claims", headers=auth(world["a_admin"]), params=bad).status_code == 422
    for who in (world["a_claimant"], world["a_owner"]):
        assert client.get("/api/admin/claims", headers=auth(who)).status_code == 403
    body = client.get("/api/admin/claims", headers=auth(world["a_admin"])).text.lower()
    assert "message" not in body and "@" not in body and "answer" not in body


def test_dashboard_moderation_counts_are_real_and_college_scoped(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimant"])
    moderate(claim["id"], world["a_admin"], "escalate", "manual_review")
    assert client.post(f"/api/items/{world['a_item']['id']}/reports", headers=auth(world["a_claimant2"]),
                       json={"reason": "spam"}).status_code == 201
    client.patch(f"/api/admin/moderation/items/{world['a_item']['id']}", headers=auth(world["a_admin"]), json={"status": "hidden"})
    set_user(world["a_claimant2_user"]["id"], status="suspended")
    a_dash = client.get("/api/dashboard", headers=auth(world["a_admin"])).json()
    b_dash = client.get("/api/dashboard", headers=auth(world["b_admin"])).json()
    assert (a_dash["pending_claims"], a_dash["open_listing_reports"], a_dash["escalated_claims"], a_dash["active_users"],
            a_dash["suspended_users"], a_dash["hidden_listings"]) == (1, 1, 1, 3, 1, 1)
    assert (b_dash["open_listing_reports"], b_dash["escalated_claims"], b_dash["active_users"], b_dash["suspended_users"],
            b_dash["hidden_listings"]) == (0, 0, 3, 0, 0)
