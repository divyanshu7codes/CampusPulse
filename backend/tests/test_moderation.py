"""Listing reports and moderation: member reports, the admin queue, hide/restore and report review.

Two synthetic colleges with RFC 2606 ``.example`` domains. SQLite with foreign keys enforced.
"""
import os
from datetime import datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.models import AdminAuditEvent, Claim, College, Item, ListingReport, Notification, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
REPORT_FIELDS = {"id", "item_id", "reporter_id", "reason", "details", "status", "resolved_by_id", "resolved_at", "created_at", "item"}
ITEM_SUMMARY_FIELDS = {"id", "owner_id", "status", "moderation_status", "title", "category", "created_at"}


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


def listing(token, status="found", title="Silver laptop", latitude=10.0, longitude=20.0):
    response = client.post("/api/items", headers=auth(token), json={
        "status": status, "title": title, "description": "metal laptop with a red sticker", "category": "Electronics",
        "location_name": "Library", "latitude": latitude, "longitude": longitude,
        "occurred_at": datetime.now(timezone.utc).isoformat()})
    assert response.status_code == 201, response.text
    return response.json()


def report(item_id, token, reason="spam", details=None, **extra):
    body = {"reason": reason, **extra}
    if details is not None:
        body["details"] = details
    return client.post(f"/api/items/{item_id}/reports", headers=auth(token), json=body)


def moderate(item_id, token, status, **extra):
    return client.patch(f"/api/admin/moderation/items/{item_id}", headers=auth(token), json={"status": status, **extra})


def review(report_id, token, status):
    return client.patch(f"/api/admin/moderation/reports/{report_id}", headers=auth(token), json={"status": status})


def queue(token, **params):
    response = client.get("/api/admin/moderation/reports", headers=auth(token), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def audit_rows():
    with Session() as db:
        return db.scalars(select(AdminAuditEvent).order_by(AdminAuditEvent.id)).all()


def stored_reports():
    with Session() as db:
        return db.scalars(select(ListingReport).order_by(ListingReport.id)).all()


def moderation_status(item_id):
    with Session() as db:
        return db.get(Item, item_id).moderation_status


@pytest.fixture
def world():
    a_admin, a_admin_user = member("AdaAdmin", "alpha", admin=True)
    a_owner, a_owner_user = member("AliceOwner", "alpha")
    a_reporter, a_reporter_user = member("RitaReporter", "alpha")
    a_member, a_member_user = member("AmyMember", "alpha")
    b_admin, b_admin_user = member("BenAdmin", "beta", admin=True)
    b_owner, _ = member("BobOwner", "beta")
    b_member, _ = member("BeaMember", "beta")
    a_item = listing(a_owner)
    b_item = listing(b_owner, latitude=-30.0, longitude=140.0)
    return locals()


# --- member reports --------------------------------------------------------------------------

def test_member_reports_a_same_college_listing(world):
    response = report(world["a_item"]["id"], world["a_reporter"], "suspicious", details="  Looks   like a\nscam listing  ")
    assert response.status_code == 201 and response.json() == {"received": True}
    [row] = stored_reports()
    assert (row.college_id, row.item_id, row.reporter_id, row.reason, row.status) == (
        1, world["a_item"]["id"], world["a_reporter_user"]["id"], "suspicious", "open")
    assert row.details == "Looks like a scam listing" and row.resolved_by_id is None and row.resolved_at is None
    assert report(world["a_item"]["id"], world["a_member"], "spam", details="   ").status_code == 201
    assert stored_reports()[1].details is None


def test_report_creates_listing_report_audit_event(world):
    report(world["a_item"]["id"], world["a_reporter"], "duplicate", details="contact me at rita@alpha.example")
    [event_row] = audit_rows()
    assert (event_row.action, event_row.target_type, event_row.target_id, event_row.actor_type, event_row.actor_id) == (
        "listing.report", "listing_report", stored_reports()[0].id, "user", world["a_reporter_user"]["id"])
    assert event_row.details == {"item_id": world["a_item"]["id"], "reason": "duplicate"}  # never the free-text details


def test_unverified_suspended_and_guest_members_cannot_report(world):
    token, _ = signup("UmaUnverified", "alpha")
    assert report(world["a_item"]["id"], token).status_code == 403
    set_user(world["a_member_user"]["id"], status="suspended")
    assert report(world["a_item"]["id"], world["a_member"]).status_code == 403
    assert client.post(f"/api/items/{world['a_item']['id']}/reports", json={"reason": "spam"}).status_code == 401
    assert stored_reports() == [] and audit_rows() == []


def test_cross_college_listings_cannot_be_reported(world):
    response = report(world["b_item"]["id"], world["a_reporter"])
    assert response.status_code == 404 and response.json() == {"detail": "Report not found"}
    # A college in the body or the query changes nothing.
    assert report(world["b_item"]["id"], world["a_reporter"], college_id=2).status_code == 422
    assert client.post(f"/api/items/{world['b_item']['id']}/reports?college_id=2", headers=auth(world["a_reporter"]),
                       json={"reason": "spam"}).status_code == 404
    assert report(world["a_item"]["id"], world["a_reporter"], college_id=1).status_code == 422
    assert report(99999, world["a_reporter"]).status_code == 404
    assert stored_reports() == []


def test_duplicate_open_reports_are_rejected(world):
    item_id = world["a_item"]["id"]
    assert report(item_id, world["a_reporter"], "spam").status_code == 201
    duplicate = report(item_id, world["a_reporter"], "spam", details="again")
    assert duplicate.status_code == 409
    assert report(item_id, world["a_reporter"], "suspicious").status_code == 201  # a different reason is a new report
    assert report(item_id, world["a_member"], "spam").status_code == 201          # so is a different member
    assert len(stored_reports()) == 3 and len(audit_rows()) == 3
    assert review(stored_reports()[0].id, world["a_admin"], "dismissed").status_code == 200
    assert report(item_id, world["a_reporter"], "spam").status_code == 201  # allowed again once the first is closed


def test_database_allows_one_open_report_per_item_reporter_and_reason(world):
    report(world["a_item"]["id"], world["a_reporter"], "spam")
    with Session() as db:
        db.add(ListingReport(college_id=1, item_id=world["a_item"]["id"], reporter_id=world["a_reporter_user"]["id"],
                             reason="spam", status="open"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_reasons_and_details_are_validated(world):
    item_id = world["a_item"]["id"]
    for body in ({"reason": "rude"}, {"reason": ""}, {}, {"reason": "SPAM"}, {"reason": "spam", "details": "x" * 501},
                 {"reason": "spam", "details": {"html": "<b>"}}, {"reason": "spam", "status": "resolved"},
                 {"reason": "spam", "reporter_id": 1}):
        response = client.post(f"/api/items/{item_id}/reports", headers=auth(world["a_reporter"]), json=body)
        assert response.status_code == 422, body
    assert report(item_id, world["a_reporter"], "personal_information", details="x" * 500).status_code == 201
    assert stored_reports()[0].details == "x" * 500


def test_owners_cannot_report_their_own_listing(world):
    assert report(world["a_item"]["id"], world["a_owner"]).status_code == 409
    assert stored_reports() == []


def test_database_refuses_cross_college_and_inconsistent_reports(world):
    a_reporter, b_item = world["a_reporter_user"]["id"], world["b_item"]["id"]
    insert = ("INSERT INTO listing_reports (college_id, item_id, reporter_id, reason, details, status, resolved_by_id, "
              "resolved_at, created_at) VALUES (:college, :item, :reporter, :reason, NULL, :status, :resolver, :at, '2026-01-01')")
    bad = [
        {"college": 2, "item": b_item, "reporter": a_reporter, "reason": "spam", "status": "open", "resolver": None, "at": None},
        {"college": 1, "item": b_item, "reporter": a_reporter, "reason": "spam", "status": "open", "resolver": None, "at": None},
        {"college": 1, "item": world["a_item"]["id"], "reporter": a_reporter, "reason": "rude", "status": "open",
         "resolver": None, "at": None},
        {"college": 1, "item": world["a_item"]["id"], "reporter": a_reporter, "reason": "spam", "status": "resolved",
         "resolver": None, "at": None},
        {"college": 1, "item": world["a_item"]["id"], "reporter": a_reporter, "reason": "spam", "status": "resolved",
         "resolver": world["b_admin_user"]["id"], "at": "2026-01-02"},
    ]
    for params in bad:
        with engine.connect() as connection:
            with pytest.raises(IntegrityError):
                connection.execute(text(insert), params)
    assert stored_reports() == []


# --- admin queue and detail --------------------------------------------------------------------

def test_admin_queue_is_open_reports_of_their_own_college(world):
    report(world["a_item"]["id"], world["a_reporter"], "spam", details="selling stuff")
    report(world["a_item"]["id"], world["a_member"], "inappropriate")
    report(world["b_item"]["id"], world["b_member"], "spam")
    rows = queue(world["a_admin"])
    assert [(r["reason"], r["reporter_id"]) for r in rows] == [
        ("inappropriate", world["a_member_user"]["id"]), ("spam", world["a_reporter_user"]["id"])]
    for row in rows:
        assert set(row) == REPORT_FIELDS and set(row["item"]) == ITEM_SUMMARY_FIELDS
        assert row["item"] == {**row["item"], "id": world["a_item"]["id"], "title": "Silver laptop", "status": "found",
                               "moderation_status": "active", "owner_id": world["a_owner_user"]["id"]}
    assert rows[1]["details"] == "selling stuff"
    b_rows = queue(world["b_admin"])
    assert [r["item_id"] for r in b_rows] == [world["b_item"]["id"]]
    for params in ({"college_id": 2}, {"college": "beta"}):  # no client-chosen scope
        assert queue(world["a_admin"], **params) == rows


def test_queue_filters_by_status_and_pages_newest_first(world):
    others = [member(f"Extra{i}", "alpha")[0] for i in range(4)]
    for token in others:
        report(world["a_item"]["id"], token, "spam")
    ids = [r["id"] for r in queue(world["a_admin"])]
    assert ids == sorted(ids, reverse=True) and len(ids) == 4
    first = queue(world["a_admin"], limit=3)
    second = queue(world["a_admin"], limit=3, before_id=first[-1]["id"])
    assert [r["id"] for r in first + second] == ids
    assert len(queue(world["a_admin"], limit=5000)) == 4  # clamped, not an error
    review(ids[0], world["a_admin"], "resolved")
    review(ids[1], world["a_admin"], "dismissed")
    assert [r["id"] for r in queue(world["a_admin"])] == ids[2:]
    assert [r["id"] for r in queue(world["a_admin"], status="resolved")] == [ids[0]]
    assert [r["id"] for r in queue(world["a_admin"], status="dismissed")] == [ids[1]]
    for bad in ({"status": "all"}, {"status": "deleted"}, {"limit": 0}, {"before_id": 0}):
        assert client.get("/api/admin/moderation/reports", headers=auth(world["a_admin"]), params=bad).status_code == 422


def test_admin_reads_a_report_and_cross_college_is_not_found(world):
    report(world["a_item"]["id"], world["a_reporter"], "wrong_category", details="should be Keys")
    report_id = stored_reports()[0].id
    response = client.get(f"/api/admin/moderation/reports/{report_id}", headers=auth(world["a_admin"]))
    assert response.status_code == 200 and set(response.json()) == REPORT_FIELDS
    assert (response.json()["reason"], response.json()["details"], response.json()["item"]["category"]) == (
        "wrong_category", "should be Keys", "Electronics")
    for token in (world["b_admin"],):
        missing = client.get(f"/api/admin/moderation/reports/{report_id}", headers=auth(token))
        assert missing.status_code == 404 and missing.json() == {"detail": "Report not found"}
    assert client.get("/api/admin/moderation/reports/99999", headers=auth(world["a_admin"])).status_code == 404


def test_non_admins_and_unverified_admins_are_refused(world):
    report(world["a_item"]["id"], world["a_reporter"])
    report_id, item_id = stored_reports()[0].id, world["a_item"]["id"]
    token, user = signup("UmaUnverified", "alpha")
    set_user(user["id"], is_admin=True)
    for who in (world["a_reporter"], world["a_owner"], token):
        assert client.get("/api/admin/moderation/reports", headers=auth(who)).status_code == 403
        assert client.get(f"/api/admin/moderation/reports/{report_id}", headers=auth(who)).status_code == 403
        assert review(report_id, who, "dismissed").status_code == 403
        assert moderate(item_id, who, "hidden").status_code == 403
    assert client.get("/api/admin/moderation/reports").status_code == 401
    assert moderation_status(item_id) == "active" and stored_reports()[0].status == "open"
    assert [row.action for row in audit_rows()] == ["listing.report"]


# --- hide / restore ----------------------------------------------------------------------------

def test_hide_and_restore_are_audited_once_each(world):
    item_id = world["a_item"]["id"]
    report(item_id, world["a_reporter"], "spam")
    report_id = stored_reports()[0].id
    hidden = moderate(item_id, world["a_admin"], "hidden", report_id=report_id)
    assert hidden.status_code == 200 and hidden.json()["moderation_status"] == "hidden"
    assert set(hidden.json()) == ITEM_SUMMARY_FIELDS
    assert moderate(item_id, world["a_admin"], "hidden").status_code == 200  # no-op
    restored = moderate(item_id, world["a_admin"], "active")
    assert restored.status_code == 200 and restored.json()["moderation_status"] == "active"
    assert moderate(item_id, world["a_admin"], "active").status_code == 200  # no-op

    rows = [row for row in audit_rows() if row.action != "listing.report"]
    assert [(r.action, r.target_type, r.target_id, r.actor_id) for r in rows] == [
        ("listing.hide", "item", item_id, world["a_admin_user"]["id"]),
        ("listing.restore", "item", item_id, world["a_admin_user"]["id"])]
    assert rows[0].details == {"previous_status": "active", "new_status": "hidden", "actor_role": "admin", "report_id": report_id}
    assert rows[1].details == {"previous_status": "hidden", "new_status": "active", "actor_role": "admin"}
    # Hiding is separate from the report: it stays open until reviewed.
    assert stored_reports()[0].status == "open"


def test_hide_only_accepts_known_statuses_and_matching_reports(world):
    item_id = world["a_item"]["id"]
    report(world["b_item"]["id"], world["b_member"])
    beta_report = stored_reports()[0].id
    other_item = listing(world["a_member"], title="Blue bottle")
    report(other_item["id"], world["a_reporter"])
    other_report = stored_reports()[1].id
    for body in ({"status": "deleted"}, {"status": "removed"}, {}, {"status": "hidden", "college_id": 2},
                 {"status": "hidden", "title": "x"}, {"status": "hidden", "report_id": 0}):
        response = client.patch(f"/api/admin/moderation/items/{item_id}", headers=auth(world["a_admin"]), json=body)
        assert response.status_code == 422, body
    assert moderate(item_id, world["a_admin"], "hidden", report_id=other_report).status_code == 422
    assert moderate(item_id, world["a_admin"], "hidden", report_id=beta_report).status_code == 404
    assert moderation_status(item_id) == "active"
    assert not [row for row in audit_rows() if row.action == "listing.hide"]


def test_cross_college_admins_cannot_hide_restore_or_review(world):
    item_id = world["a_item"]["id"]
    report(item_id, world["a_reporter"])
    report_id = stored_reports()[0].id
    for status in ("hidden", "active"):
        response = moderate(item_id, world["b_admin"], status)
        assert response.status_code == 404 and response.json() == {"detail": "Report not found"}
    for status in ("resolved", "dismissed"):
        assert review(report_id, world["b_admin"], status).status_code == 404
    assert moderate(item_id, world["a_admin"], "hidden").status_code == 200
    assert moderate(item_id, world["b_admin"], "active").status_code == 404
    assert moderation_status(item_id) == "hidden" and stored_reports()[0].status == "open"
    assert [row.action for row in audit_rows()] == ["listing.report", "listing.hide"]


def test_hidden_listings_leave_discovery_but_not_their_owner_or_admins(world):
    item_id = world["a_item"]["id"]
    other = listing(world["a_member"], title="Red umbrella", status="lost")
    viewer = world["a_reporter"]
    stats_before = client.get("/api/stats", headers=auth(viewer)).json()
    assert moderate(item_id, world["a_admin"], "hidden").status_code == 200

    # Browse, search, filters and the map (all served by /api/items) and the detail page.
    for params in ({}, {"q": "silver"}, {"q": "laptop"}, {"status": "found"}, {"category": "Electronics"}):
        ids = [i["id"] for i in client.get("/api/items", headers=auth(viewer), params=params).json()]
        assert item_id not in ids, params
    assert [i["id"] for i in client.get("/api/items", headers=auth(viewer)).json()] == [other["id"]]
    for path in (f"/api/items/{item_id}", f"/api/items/{item_id}/matches", f"/api/items/{item_id}/claim-question",
                 f"/api/items/{item_id}/image-analysis"):
        response = client.get(path, headers=auth(viewer))
        assert response.status_code == 404 and response.json() == {"detail": "Report not found"}, path
    stats_after = client.get("/api/stats", headers=auth(viewer)).json()
    assert (stats_after["reports"], stats_after["open_found"]) == (stats_before["reports"] - 1, stats_before["open_found"] - 1)
    assert report(item_id, viewer, "other").status_code == 404

    # The owner still sees it in My Activity (their /api/items) and on its page, marked hidden.
    own = [i for i in client.get("/api/items", headers=auth(world["a_owner"])).json() if i["id"] == item_id]
    assert len(own) == 1 and own[0]["moderation_status"] == "hidden"
    assert client.get(f"/api/items/{item_id}", headers=auth(world["a_owner"])).json()["moderation_status"] == "hidden"
    # Admins can still open it, but not in ordinary discovery.
    assert client.get(f"/api/items/{item_id}", headers=auth(world["a_admin"])).status_code == 200
    assert item_id not in [i["id"] for i in client.get("/api/items", headers=auth(world["a_admin"])).json()]
    # Other colleges never could.
    assert client.get(f"/api/items/{item_id}", headers=auth(world["b_admin"])).status_code == 404


def test_visible_listings_report_active_status(world):
    rows = client.get("/api/items", headers=auth(world["a_reporter"])).json()
    assert {row["moderation_status"] for row in rows} == {"active"}


def test_restored_listings_are_discoverable_again(world):
    item_id = world["a_item"]["id"]
    moderate(item_id, world["a_admin"], "hidden")
    assert client.get(f"/api/items/{item_id}", headers=auth(world["a_reporter"])).status_code == 404
    moderate(item_id, world["a_admin"], "active")
    assert client.get(f"/api/items/{item_id}", headers=auth(world["a_reporter"])).status_code == 200
    assert item_id in [i["id"] for i in client.get("/api/items", headers=auth(world["a_reporter"]), params={"q": "silver"}).json()]
    with Session() as db:  # nothing about the listing was rewritten
        item = db.get(Item, item_id)
        assert (item.title, item.status.value, item.description) == ("Silver laptop", "found", "metal laptop with a red sticker")


# --- claims ------------------------------------------------------------------------------------

def test_hiding_keeps_existing_claims_and_blocks_new_ones(world):
    item_id = world["a_item"]["id"]
    claim = client.post(f"/api/items/{item_id}/claims", headers=auth(world["a_member"]), json={"message": "This laptop is mine"})
    assert claim.status_code == 201
    assert moderate(item_id, world["a_admin"], "hidden").status_code == 200

    with Session() as db:
        stored = db.get(Claim, claim.json()["id"])
        assert stored is not None and stored.status.value == "pending" and stored.reviewed_by_id is None
    mine = client.get("/api/claims", headers=auth(world["a_member"])).json()
    assert [c["id"] for c in mine] == [claim.json()["id"]] and mine[0]["status"] == "pending"
    assert [c["id"] for c in client.get("/api/claims", headers=auth(world["a_owner"])).json()] == [claim.json()["id"]]
    assert [c["id"] for c in client.get("/api/claims", headers=auth(world["a_admin"])).json()] == [claim.json()["id"]]
    # New claims: hidden from members (404); even an admin who can see it gets "not open for claims".
    new = client.post(f"/api/items/{item_id}/claims", headers=auth(world["a_reporter"]), json={"message": "Mine too"})
    assert new.status_code == 404
    admin_claim = client.post(f"/api/items/{item_id}/claims", headers=auth(world["a_admin"]), json={"message": "Mine too"})
    assert admin_claim.status_code == 409
    assert client.get(f"/api/items/{item_id}/claim-question", headers=auth(world["a_admin"])).status_code == 409
    # The existing claim can still be reviewed, and restoring reopens the listing for claims.
    moderate(item_id, world["a_admin"], "active")
    assert client.post(f"/api/items/{item_id}/claims", headers=auth(world["a_reporter"]),
                       json={"message": "Mine too"}).status_code == 201


# --- matching -------------------------------------------------------------------------------

def test_hidden_listings_are_not_match_candidates_and_return_when_restored(world):
    found_id = world["a_item"]["id"]
    lost = listing(world["a_member"], status="lost")
    assert found_id in [m["item"]["id"] for m in client.get(f"/api/items/{lost['id']}/matches", headers=auth(world["a_member"])).json()]
    moderate(found_id, world["a_admin"], "hidden")
    assert found_id not in [m["item"]["id"] for m in client.get(f"/api/items/{lost['id']}/matches",
                                                                headers=auth(world["a_member"])).json()]
    assert client.get(f"/api/items/{found_id}/matches", headers=auth(world["a_owner"])).json() == []  # no matching from it

    with Session() as db:
        before = db.scalar(select(Notification.id).where(Notification.recipient_user_id == world["a_owner_user"]["id"],
                                                         Notification.type == "MATCH_FOUND").order_by(Notification.id.desc()))
    listing(world["a_reporter"], status="lost")  # a new strong match must not notify about the hidden listing
    with Session() as db:
        after = db.scalar(select(Notification.id).where(Notification.recipient_user_id == world["a_owner_user"]["id"],
                                                        Notification.type == "MATCH_FOUND").order_by(Notification.id.desc()))
        item = db.get(Item, found_id)
        assert item.text_embedding is not None  # nothing AI-related is deleted by hiding
    assert after == before

    moderate(found_id, world["a_admin"], "active")
    assert found_id in [m["item"]["id"] for m in client.get(f"/api/items/{lost['id']}/matches", headers=auth(world["a_member"])).json()]


# --- report review -----------------------------------------------------------------------------

def test_resolve_and_dismiss_are_audited_once_and_never_change_the_listing(world):
    item_id = world["a_item"]["id"]
    report(item_id, world["a_reporter"], "spam")
    report(item_id, world["a_member"], "suspicious")
    first, second = [r.id for r in stored_reports()]
    resolved = review(first, world["a_admin"], "resolved")
    assert resolved.status_code == 200
    body = resolved.json()
    assert (body["status"], body["resolved_by_id"]) == ("resolved", world["a_admin_user"]["id"]) and body["resolved_at"]
    assert review(first, world["a_admin"], "resolved").status_code == 200  # no-op
    assert review(first, world["a_admin"], "dismissed").status_code == 409  # closed reports stay closed
    dismissed = review(second, world["a_admin"], "dismissed")
    assert dismissed.status_code == 200 and dismissed.json()["status"] == "dismissed"
    assert review(second, world["a_admin"], "dismissed").status_code == 200  # no-op
    for bad in ("open", "deleted", "hidden"):
        assert review(second, world["a_admin"], bad).status_code == 422
    extra = client.patch(f"/api/admin/moderation/reports/{second}", headers=auth(world["a_admin"]),
                         json={"status": "resolved", "resolved_by_id": 1})
    assert extra.status_code == 422

    rows = [r for r in audit_rows() if r.action.startswith("listing.report_")]
    assert [(r.action, r.target_type, r.target_id, r.actor_id) for r in rows] == [
        ("listing.report_resolve", "listing_report", first, world["a_admin_user"]["id"]),
        ("listing.report_dismiss", "listing_report", second, world["a_admin_user"]["id"])]
    assert rows[0].details == {"previous_status": "open", "new_status": "resolved", "item_id": item_id, "actor_role": "admin"}
    assert moderation_status(item_id) == "active"  # resolving is not hiding


def test_reporters_learn_nothing_about_moderation(world):
    item_id = world["a_item"]["id"]
    receipt = report(item_id, world["a_reporter"], "spam", details="private note")
    assert receipt.json() == {"received": True}
    for path in ("/api/admin/moderation/reports", f"/api/admin/moderation/reports/{stored_reports()[0].id}",
                 "/api/admin/audit"):
        assert client.get(path, headers=auth(world["a_reporter"])).status_code == 403
    assert "private note" not in client.get(f"/api/items/{item_id}", headers=auth(world["a_member"])).text
    assert "report" not in client.get(f"/api/items/{item_id}", headers=auth(world["a_owner"])).text.lower()


# --- transactions ------------------------------------------------------------------------------

def test_failed_moderation_rolls_back_state_and_audit(world, monkeypatch):
    item_id = world["a_item"]["id"]
    report(item_id, world["a_reporter"])
    report_id = stored_reports()[0].id
    real_record = main_module.audit.record_event

    def record_then_fail(*args, **kwargs):
        real_record(*args, **kwargs)
        raise RuntimeError("simulated failure after the change and its audit row were flushed")

    monkeypatch.setattr(main_module.audit, "record_event", record_then_fail)
    failing = TestClient(app, raise_server_exceptions=False)
    assert failing.patch(f"/api/admin/moderation/items/{item_id}", headers=auth(world["a_admin"]),
                         json={"status": "hidden", "report_id": report_id}).status_code == 500
    assert failing.patch(f"/api/admin/moderation/reports/{report_id}", headers=auth(world["a_admin"]),
                         json={"status": "resolved"}).status_code == 500
    assert failing.post(f"/api/items/{item_id}/reports", headers=auth(world["a_member"]),
                        json={"reason": "spam"}).status_code == 500
    assert moderation_status(item_id) == "active"
    [stored] = stored_reports()
    assert (stored.status, stored.resolved_by_id, stored.resolved_at) == ("open", None, None)
    assert [row.action for row in audit_rows()] == ["listing.report"]
    assert client.get(f"/api/items/{item_id}", headers=auth(world["a_member"])).status_code == 200


# --- privacy -----------------------------------------------------------------------------------

def test_moderation_responses_contain_no_sensitive_fields(world):
    item_id = world["a_item"]["id"]
    client.post(f"/api/items/{item_id}/claims", headers=auth(world["a_member"]), json={"message": "This laptop is mine"})
    report(item_id, world["a_reporter"], "spam", details="see listing")
    report_id = stored_reports()[0].id
    bodies = [client.get("/api/admin/moderation/reports", headers=auth(world["a_admin"])).text,
              client.get(f"/api/admin/moderation/reports/{report_id}", headers=auth(world["a_admin"])).text,
              moderate(item_id, world["a_admin"], "hidden", report_id=report_id).text,
              review(report_id, world["a_admin"], "resolved").text,
              client.get("/api/admin/audit", headers=auth(world["a_admin"])).text,
              report(item_id, world["a_owner"]).text]
    for body in bodies:
        lowered = body.lower()
        for secret in ("@", "password", "hash", "token", "ocr", "identifier", "analysis", "verification", "college_id",
                       "image_path", "embedding", "this laptop is mine", "ritareporter", "alpha.example",
                       PASSWORD, settings.jwt_secret.lower()):
            assert secret not in lowered, secret
