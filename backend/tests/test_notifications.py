"""Server-backed notifications: creation, recipients, dedupe, read state and isolation.

Two synthetic colleges (RFC 2606 ``.example`` domains), SQLite with foreign keys enforced.
"""
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import notifications as service
from app.db import Base, get_db
from app.main import app
from app.models import Claim, College, Item, Notification, NotificationType, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
QUESTION, ANSWER = "What sticker is on the lid?", "Red Batman sticker"
NOW = datetime.now(timezone.utc)


def _override_db():
    db = Session()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def setup_database():
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_db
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


def member(name, college="alpha", admin=False):
    body = {"name": name, "password": PASSWORD}
    if college == "alpha":
        body.update(email=f"{name.lower()}@alpha.example", college_id=1)
    else:
        body.update(email=f"{name.lower()}@mail.example", college_id=2, join_code=BETA_CODE)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 201, response.text
    user = response.json()["user"]
    with Session() as db:  # test-only setup: verified member (the real path is the emailed link)
        db.get(User, user["id"]).email_verified_at = datetime.now(timezone.utc)
        db.get(User, user["id"]).is_admin = admin
        db.commit()
    return response.json()["access_token"], user


def report(token, status="found", question=QUESTION, answer=ANSWER, **overrides):
    body = {"status": status, "title": "Silver laptop", "description": "metal laptop with sticker", "category": "Electronics",
            "location_name": "Library", "latitude": 10.0, "longitude": 20.0, "occurred_at": NOW.isoformat()}
    body.update(overrides)
    if question:
        body.update(verification_question=question, verification_answer=answer)
    response = client.post("/api/items", headers=auth(token), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def claim(item_id, token, answer=ANSWER):
    body = {"message": "This laptop is mine, it has my sticker."}
    if answer is not None:
        body["verification_answer"] = answer
    return client.post(f"/api/items/{item_id}/claims", headers=auth(token), json=body)


def review(claim_id, token, status):
    return client.patch(f"/api/claims/{claim_id}", headers=auth(token), json={"status": status})


def inbox(token, **params):
    response = client.get("/api/notifications", headers=auth(token), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def count(token):
    return client.get("/api/notifications/unread-count", headers=auth(token)).json()["count"]


def rows(**filters):
    with Session() as db:
        query = select(Notification)
        for key, value in filters.items():
            query = query.where(getattr(Notification, key) == value)
        return db.scalars(query).all()


def png(color="silver"):
    stream = BytesIO()
    Image.new("RGB", (24, 24), color).save(stream, format="PNG")
    return stream.getvalue()


# --- claim events -------------------------------------------------------------------

def test_pending_claim_notifies_owner_once():
    owner, owner_user = member("Owner")
    claimant, claimant_user = member("Claimant")
    item = report(owner)
    created = claim(item["id"], claimant)
    assert created.status_code == 201 and created.json()["status"] == "pending"
    [note] = inbox(owner)
    assert note["type"] == "CLAIM_SUBMITTED" and note["related_item_id"] == item["id"]
    assert note["related_claim_id"] == created.json()["id"] and note["is_read"] is False
    assert "Claimant" in note["message"]
    assert inbox(claimant) == []  # the claimant caused it
    [row] = rows(type="CLAIM_SUBMITTED")
    assert (row.recipient_user_id, row.college_id, row.dedupe_key) == (owner_user["id"], 1, f"claim:{created.json()['id']}:submitted")


def test_claim_without_question_also_notifies_owner():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    item = report(owner, question=None)
    assert claim(item["id"], claimant, answer=None).status_code == 201
    assert [n["type"] for n in inbox(owner)] == ["CLAIM_SUBMITTED"]


def test_wrong_answer_creates_no_owner_notification():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    item = report(owner)
    wrong = claim(item["id"], claimant, answer="Blue Superman sticker")
    assert wrong.status_code == 201 and wrong.json()["status"] == "rejected"
    assert rows() == [] and count(owner) == 0


def test_college_admins_do_not_get_claim_submitted():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    admin, _ = member("Admin", admin=True)
    claim(report(owner)["id"], claimant)
    assert inbox(admin) == [] and count(admin) == 0


def test_owner_approval_notifies_claimant_and_auto_rejected_siblings_without_recovery():
    owner, _ = member("Owner")
    first, first_user = member("First")
    second, second_user = member("Second")
    third, _ = member("Third")
    item = report(owner)
    c1 = claim(item["id"], first).json()
    c2 = claim(item["id"], second).json()
    wrong = claim(item["id"], third, answer="wrong guess").json()  # already rejected, not a sibling
    approved = review(c1["id"], owner, "approved")
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    with Session() as db:  # existing behaviour preserved
        assert db.get(Claim, c2["id"]).status.value == "rejected"
        assert db.get(Item, item["id"]).status.value == "resolved"
    assert [n["type"] for n in inbox(first)] == ["CLAIM_APPROVED"]
    [closed] = inbox(second)
    assert closed["type"] == "CLAIM_REJECTED" and closed["related_claim_id"] == c2["id"]
    assert inbox(third) == []
    assert not rows(type="ITEM_RECOVERED")  # owner approved their own report's claim
    assert not rows(related_claim_id=wrong["id"])
    assert rows(type="CLAIM_APPROVED")[0].recipient_user_id == first_user["id"]
    assert rows(type="CLAIM_REJECTED")[0].recipient_user_id == second_user["id"]


def test_manual_rejection_notifies_claimant():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    item = report(owner)
    created = claim(item["id"], claimant).json()
    assert review(created["id"], owner, "rejected").status_code == 200
    rejected = [n for n in inbox(claimant) if n["type"] == "CLAIM_REJECTED"]
    assert len(rejected) == 1 and rejected[0]["related_claim_id"] == created["id"]


def test_admin_approval_notifies_owner_item_recovered():
    owner, owner_user = member("Owner")
    claimant, _ = member("Claimant")
    admin, _ = member("Admin", admin=True)
    item = report(owner)
    created = claim(item["id"], claimant).json()
    assert review(created["id"], admin, "approved").status_code == 200
    recovered = [n for n in inbox(owner) if n["type"] == "ITEM_RECOVERED"]
    assert len(recovered) == 1
    assert recovered[0]["related_item_id"] == item["id"] and recovered[0]["related_claim_id"] == created["id"]
    assert [n["type"] for n in inbox(claimant)] == ["CLAIM_APPROVED"]
    assert inbox(admin) == []


def test_retried_claim_and_review_keep_409_and_counts():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    item = report(owner)
    created = claim(item["id"], claimant).json()
    assert claim(item["id"], claimant).status_code == 409
    assert len(rows()) == 1
    assert review(created["id"], owner, "approved").status_code == 200
    total = len(rows())
    assert review(created["id"], owner, "approved").status_code == 409
    assert review(created["id"], owner, "rejected").status_code == 409
    assert len(rows()) == total


def test_repeated_service_invocation_creates_one_row():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    item = report(owner)
    created = claim(item["id"], claimant).json()
    with Session() as db:
        db_claim, db_item = db.get(Claim, created["id"]), db.get(Item, item["id"])
        claimant_user = db.get(User, db_claim.claimant_id)
        for _ in range(3):
            service.notify_claim_submitted(db, db_claim, db_item, claimant_user)
        owner_user = db.get(User, db_item.owner_id)
        assert service.create_notification(db, recipient=owner_user, type=NotificationType.CLAIM_SUBMITTED, item=db_item,
                                           claim=db_claim, dedupe_key=f"claim:{db_claim.id}:submitted", title="t", message="m") is False
        db.commit()
    assert len(rows(type="CLAIM_SUBMITTED")) == 1


# --- match events -------------------------------------------------------------------

def test_strong_match_notifies_existing_counterpart_owner_only():
    loser, loser_user = member("Loser")
    finder, _ = member("Finder")
    lost = report(loser, status="lost", question=None)
    assert inbox(loser) == []
    found = report(finder, question=None)  # identical report => high-confidence match
    matches = client.get(f"/api/items/{found['id']}/matches", headers=auth(finder)).json()
    assert matches[0]["item"]["id"] == lost["id"] and matches[0]["score"] >= 0.72
    [note] = inbox(loser)
    assert note["type"] == "MATCH_FOUND" and note["related_item_id"] == found["id"] and note["related_claim_id"] is None
    assert str(matches[0]["score"]) not in note["message"] and "%" not in note["message"]
    assert inbox(finder) == []  # the new report's owner sees matches on screen instead
    assert rows(type="MATCH_FOUND")[0].dedupe_key == f"match:{lost['id']}:{found['id']}"
    assert rows(type="MATCH_FOUND")[0].recipient_user_id == loser_user["id"]


def test_below_threshold_match_creates_no_notification():
    loser, _ = member("Loser")
    finder, _ = member("Finder")
    lost = report(loser, status="lost", question=None, title="Black umbrella", description="folding umbrella",
                  latitude=10.02, longitude=20.0, occurred_at=(NOW - timedelta(days=6)).isoformat())
    found = report(finder, question=None, title="Grey jacket", description="zip hoodie", category="Electronics",
                   latitude=10.0, longitude=20.0)
    scores = {m["item"]["id"]: m["score"] for m in client.get(f"/api/items/{found['id']}/matches", headers=auth(finder)).json()}
    assert lost["id"] in scores and scores[lost["id"]] < 0.72  # still a visible (weaker) match
    assert rows(type="MATCH_FOUND") == []


def test_no_self_match_notification():
    owner, _ = member("Owner")
    report(owner, status="lost", question=None)
    report(owner, question=None)
    assert rows() == []


def test_match_found_after_image_upload_and_no_duplicates(monkeypatch):
    loser, _ = member("Loser")
    finder, _ = member("Finder")
    lost = report(loser, status="lost", question=None)
    monkeypatch.setattr(service, "MATCH_NOTIFY_MIN_SCORE", 1.01)  # nothing qualifies at creation time
    found = report(finder, question=None)
    assert rows(type="MATCH_FOUND") == []
    monkeypatch.setattr(service, "MATCH_NOTIFY_MIN_SCORE", 0.72)
    for _ in range(3):
        upload = client.post(f"/api/items/{found['id']}/image", headers=auth(finder), files={"image": ("p.png", png(), "image/png")})
        assert upload.status_code == 200
    [note] = inbox(loser)
    assert note["type"] == "MATCH_FOUND" and note["related_item_id"] == found["id"]
    with Session() as db:  # a manual re-scan is also a no-op
        assert service.notify_matches_for_new_item(db, db.get(Item, found["id"])) == 0
    assert len(rows(type="MATCH_FOUND")) == 1
    assert lost["id"]


def test_notification_failure_never_fails_report_or_upload(monkeypatch):
    finder, _ = member("Finder")

    def explode(*_args, **_kwargs):
        raise RuntimeError("notification store unavailable")

    monkeypatch.setattr(service, "notify_matches_for_new_item", explode)
    created = client.post("/api/items", headers=auth(finder), json={
        "status": "found", "title": "Silver laptop", "description": "", "category": "Electronics", "location_name": "Library",
        "latitude": 10.0, "longitude": 20.0, "occurred_at": NOW.isoformat()})
    assert created.status_code == 201
    upload = client.post(f"/api/items/{created.json()['id']}/image", headers=auth(finder), files={"image": ("p.png", png(), "image/png")})
    assert upload.status_code == 200
    with Session() as db:
        assert db.get(Item, created.json()["id"]).image_path


# --- read state ---------------------------------------------------------------------------

def _seed(user_id, item_id, n):
    with Session() as db:
        user, item = db.get(User, user_id), db.get(Item, item_id)
        for i in range(n):
            service.create_notification(db, recipient=user, type=NotificationType.MATCH_FOUND, item=item,
                                        dedupe_key=f"test:{i}", title=f"Note {i}", message="Synthetic")
        db.commit()


def test_read_state_mark_one_twice_and_unread_filter():
    owner, owner_user = member("Owner")
    item = report(owner, question=None)
    _seed(owner_user["id"], item["id"], 3)
    assert count(owner) == 3
    newest = inbox(owner)[0]
    first = client.patch(f"/api/notifications/{newest['id']}/read", headers=auth(owner))
    assert first.status_code == 200 and first.json()["is_read"] is True and first.json()["read_at"]
    again = client.patch(f"/api/notifications/{newest['id']}/read", headers=auth(owner))
    assert again.status_code == 200 and again.json()["read_at"] == first.json()["read_at"]  # idempotent
    assert count(owner) == 2
    assert {n["id"] for n in inbox(owner, unread_only="true")} == {n["id"] for n in inbox(owner)} - {newest["id"]}


def test_mark_all_and_mark_all_up_to_id():
    owner, owner_user = member("Owner")
    item = report(owner, question=None)
    _seed(owner_user["id"], item["id"], 4)
    ids = sorted(n["id"] for n in inbox(owner))
    partial = client.post("/api/notifications/read-all", headers=auth(owner), json={"up_to_id": ids[1]})
    assert partial.status_code == 200 and partial.json() == {"updated": 2}
    assert {n["id"] for n in inbox(owner, unread_only="true")} == set(ids[2:])
    rest = client.post("/api/notifications/read-all", headers=auth(owner))
    assert rest.json() == {"updated": 2} and count(owner) == 0
    assert client.post("/api/notifications/read-all", headers=auth(owner), json={}).json() == {"updated": 0}


def test_pagination_with_before_id_and_limit_cap():
    owner, owner_user = member("Owner")
    item = report(owner, question=None)
    _seed(owner_user["id"], item["id"], 5)
    page1 = inbox(owner, limit=2)
    page2 = inbox(owner, limit=2, before_id=page1[-1]["id"])
    page3 = inbox(owner, limit=2, before_id=page2[-1]["id"])
    ids = [n["id"] for n in page1 + page2 + page3]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 5 and len(page3) == 1
    assert len(inbox(owner, limit=1000)) == 5  # capped at 100, never an error
    assert client.get("/api/notifications", headers=auth(owner), params={"limit": 0}).status_code == 422


def test_response_shape_hides_internal_fields():
    owner, owner_user = member("Owner")
    item = report(owner, question=None)
    _seed(owner_user["id"], item["id"], 1)
    [note] = inbox(owner)
    assert set(note) == {"id", "type", "title", "message", "related_item_id", "related_claim_id", "is_read", "created_at", "read_at"}


# --- isolation and access -----------------------------------------------------------------

def test_other_users_and_colleges_cannot_read_or_mark():
    owner, owner_user = member("Owner")
    peer, _ = member("Peer")                      # same college, different user
    outsider, _ = member("Outsider", "beta")      # different college
    beta_admin, _ = member("BetaAdmin", "beta", admin=True)
    item = report(owner, question=None)
    _seed(owner_user["id"], item["id"], 2)
    note_id = inbox(owner)[0]["id"]
    for token in (peer, outsider, beta_admin):
        assert inbox(token) == [] and count(token) == 0
        assert client.patch(f"/api/notifications/{note_id}/read", headers=auth(token)).status_code == 404
        assert client.post("/api/notifications/read-all", headers=auth(token), json={"up_to_id": note_id}).json() == {"updated": 0}
    assert client.patch("/api/notifications/999999/read", headers=auth(owner)).status_code == 404
    assert count(owner) == 2  # nothing was marked by anyone else


def test_related_item_link_does_not_bypass_tenant_access():
    loser, _ = member("Loser")
    finder, _ = member("Finder")
    outsider, _ = member("Outsider", "beta")
    report(loser, status="lost", question=None)
    found = report(finder, question=None)
    [note] = inbox(loser)
    assert client.get(f"/api/items/{note['related_item_id']}", headers=auth(loser)).status_code == 200
    assert client.get(f"/api/items/{note['related_item_id']}", headers=auth(outsider)).status_code == 404
    assert found["id"] == note["related_item_id"]


def test_database_and_service_reject_mixed_college_notifications():
    alpha, alpha_user = member("Alpha")
    beta, beta_user = member("Beta", "beta")
    alpha_item = report(alpha, question=None)
    with Session() as db:
        beta_recipient, item = db.get(User, beta_user["id"]), db.get(Item, alpha_item["id"])
        with pytest.raises(service.NotificationTenancyError):
            service.create_notification(db, recipient=beta_recipient, type=NotificationType.MATCH_FOUND, item=item,
                                        dedupe_key="x", title="t", message="m")
        for college_id in (1, 2):  # whichever college is claimed, one side mismatches
            db.add(Notification(college_id=college_id, recipient_user_id=beta_user["id"], type="MATCH_FOUND", title="t",
                                message="m", related_item_id=alpha_item["id"], dedupe_key=f"forged-{college_id}"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        db.add(Notification(college_id=1, recipient_user_id=alpha_user["id"], type="NOT_A_TYPE", title="t", message="m",
                            related_item_id=alpha_item["id"], dedupe_key="bad-type"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_guests_get_401():
    assert client.get("/api/notifications").status_code == 401
    assert client.get("/api/notifications/unread-count").status_code == 401
    assert client.patch("/api/notifications/1/read").status_code == 401
    assert client.post("/api/notifications/read-all").status_code == 401


def test_messages_contain_no_private_data():
    owner, _ = member("Owner")
    claimant, _ = member("Claimant")
    admin, _ = member("Admin", admin=True)
    loser, _ = member("Loser")
    report(loser, status="lost", question=None)
    item = report(owner)
    created = claim(item["id"], claimant).json()
    review(created["id"], admin, "approved")
    with Session() as db:
        texts = " ".join(f"{n.title} {n.message}" for n in db.scalars(select(Notification)).all())
        emails = [u.email for u in db.scalars(select(User)).all()]
        types = set(db.scalars(select(Notification.type)).all())
    assert {"MATCH_FOUND", "CLAIM_SUBMITTED", "CLAIM_APPROVED", "ITEM_RECOVERED"} <= types
    assert QUESTION not in texts and ANSWER.lower() not in texts.lower()
    assert not any(email in texts for email in emails) and "@" not in texts
    with Session() as db:
        assert db.scalar(select(func.count(Notification.id))) == len(types)
