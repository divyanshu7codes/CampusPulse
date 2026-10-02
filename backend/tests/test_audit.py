"""Append-only admin audit log: recording, college isolation, privacy and the ADMIN_EMAIL grant.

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

from app import audit, cli
from app import main as main_module
from app.config import settings
from app.db import Base, get_db
from app.email import MEMORY_OUTBOX
from app.main import app
from app.models import AdminAuditEvent, AuditLogIsAppendOnly, Claim, College, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
EVENT_FIELDS = {"id", "action", "target_type", "target_id", "actor_type", "actor_id", "details", "created_at"}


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
    MEMORY_OUTBOX.clear()
    with Session() as db:
        db.add_all([
            College(id=1, slug="alpha", name="Alpha College", membership_policy="email_domain",
                    allowed_email_domains=["alpha.example"], center_latitude=10.0, center_longitude=20.0),
            College(id=2, slug="beta", name="Beta College", membership_policy="join_code", allowed_email_domains=[],
                    join_code_hash=hash_join_code(BETA_CODE), center_latitude=-30.0, center_longitude=140.0),
        ])
        db.commit()
    yield
    MEMORY_OUTBOX.clear()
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


def found_item(token, latitude=10.0, longitude=20.0):
    response = client.post("/api/items", headers=auth(token), json={
        "status": "found", "title": "Silver laptop", "description": "metal laptop", "category": "Electronics",
        "location_name": "Library", "latitude": latitude, "longitude": longitude,
        "occurred_at": datetime.now(timezone.utc).isoformat()})
    assert response.status_code == 201, response.text
    return response.json()


def submit_claim(item_id, token):
    response = client.post(f"/api/items/{item_id}/claims", headers=auth(token), json={"message": "This laptop is mine"})
    assert response.status_code == 201, response.text
    return response.json()


def review(claim_id, token, status):
    return client.patch(f"/api/claims/{claim_id}", headers=auth(token), json={"status": status})


def events(token, **params):
    response = client.get("/api/admin/audit", headers=auth(token), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def all_rows():
    with Session() as db:
        return db.scalars(select(AdminAuditEvent).order_by(AdminAuditEvent.id)).all()


def verification_token(to):
    message = [m for m in MEMORY_OUTBOX if m.to == to][-1]
    return message.text.split("/verify-email#token=")[1].split()[0]


@pytest.fixture
def world():
    a_owner, a_owner_user = member("AliceOwner", "alpha")
    a_admin, a_admin_user = member("AdaAdmin", "alpha", admin=True)
    a_claimants = [member(f"AlanClaimant{i}", "alpha") for i in range(3)]
    a_member, _ = member("AmyMember", "alpha")
    b_owner, _ = member("BobOwner", "beta")
    b_admin, b_admin_user = member("BenAdmin", "beta", admin=True)
    b_claimant, _ = member("BeaClaimant", "beta")
    a_item = found_item(a_owner)
    b_item = found_item(b_owner, latitude=-30.0, longitude=140.0)
    return locals()


# --- claim review auditing ----------------------------------------------------------------

def test_approval_records_approve_and_one_auto_reject_per_sibling(world):
    claims = [submit_claim(world["a_item"]["id"], token) for token, _ in world["a_claimants"]]
    assert review(claims[0]["id"], world["a_admin"], "approved").status_code == 200

    rows = events(world["a_admin"])
    assert [row["action"] for row in rows] == ["claim.auto_reject", "claim.auto_reject", "claim.approve"]
    approve = rows[-1]
    assert (approve["target_type"], approve["target_id"]) == ("claim", claims[0]["id"])
    assert (approve["actor_type"], approve["actor_id"]) == ("user", world["a_admin_user"]["id"])
    assert approve["details"] == {"previous_status": "pending", "new_status": "approved", "review": "explicit",
                                  "reviewer_role": "admin", "item_id": world["a_item"]["id"]}
    assert {row["target_id"] for row in rows[:2]} == {claims[1]["id"], claims[2]["id"]}
    for row in rows[:2]:
        assert row["details"] == {"previous_status": "pending", "new_status": "rejected", "review": "automatic",
                                  "reviewer_role": "admin", "item_id": world["a_item"]["id"],
                                  "approved_claim_id": claims[0]["id"]}
    with Session() as db:  # the audit matches the claim state it describes
        statuses = {claim.id: claim.status.value for claim in db.scalars(select(Claim))}
    assert statuses == {claims[0]["id"]: "approved", claims[1]["id"]: "rejected", claims[2]["id"]: "rejected"}


def test_rejection_records_claim_reject_including_owner_reviews(world):
    first = submit_claim(world["a_item"]["id"], world["a_claimants"][0][0])
    second = submit_claim(world["a_item"]["id"], world["a_claimants"][1][0])
    assert review(first["id"], world["a_admin"], "rejected").status_code == 200
    assert review(second["id"], world["a_owner"], "rejected").status_code == 200

    rows = events(world["a_admin"])
    assert [(row["action"], row["target_id"], row["details"]["reviewer_role"]) for row in rows] == [
        ("claim.reject", second["id"], "owner"), ("claim.reject", first["id"], "admin")]
    assert rows[0]["actor_id"] == world["a_owner_user"]["id"]
    assert rows[1]["details"] == {"previous_status": "pending", "new_status": "rejected", "review": "explicit",
                                  "reviewer_role": "admin", "item_id": world["a_item"]["id"]}


def test_refused_review_records_nothing(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimants"][0][0])
    assert review(claim["id"], world["a_member"], "approved").status_code == 403
    assert review(claim["id"], world["b_admin"], "approved").status_code == 404
    assert review(claim["id"], world["a_admin"], "rejected").status_code == 200
    assert review(claim["id"], world["a_admin"], "approved").status_code == 409
    assert [row.action for row in all_rows()] == ["claim.reject"]


def test_audit_events_roll_back_with_a_failed_review(world, monkeypatch):
    claims = [submit_claim(world["a_item"]["id"], token) for token, _ in world["a_claimants"][:2]]

    def fail(*_args, **_kwargs):
        raise RuntimeError("simulated failure after the audit rows were added")

    monkeypatch.setattr(main_module.notifications, "notify_claim_reviewed", fail)
    failing_client = TestClient(app, raise_server_exceptions=False)
    response = failing_client.patch(f"/api/claims/{claims[0]['id']}", headers=auth(world["a_admin"]), json={"status": "approved"})
    assert response.status_code == 500
    assert all_rows() == []
    with Session() as db:
        assert {claim.status.value for claim in db.scalars(select(Claim))} == {"pending"}


def test_record_event_joins_the_callers_transaction(world):
    with Session() as db:
        actor = db.get(User, world["a_admin_user"]["id"])
        audit.record_event(db, action="claim.reject", college_id=1, target_id=None, actor=actor)
        assert db.scalar(select(AdminAuditEvent)) is not None  # flushed, visible inside the transaction
        db.rollback()
    assert all_rows() == []


def test_record_event_rejects_unlisted_values_and_cross_college_actors(world):
    with Session() as db:
        actor = db.get(User, world["a_admin_user"]["id"])
        bad_calls = [
            dict(action="item.delete", college_id=1, target_id=1, actor=actor),
            dict(action="claim.reject", college_id=2, target_id=1, actor=actor),          # actor is not in college 2
            dict(action="claim.reject", college_id=1, target_id=1, actor=None),           # user actor required
            dict(action="admin.grant", college_id=1, target_id=1, actor=actor, actor_type="cli"),
            dict(action="admin.grant", college_id=1, target_id=1, actor_type="root"),
            dict(action="claim.reject", college_id=1, target_id=1, actor=actor, details={"claimant_email": "x@alpha.example"}),
            dict(action="claim.reject", college_id=1, target_id=1, actor=actor, details={"new_status": "stolen"}),
            dict(action="claim.reject", college_id=1, target_id=1, actor=actor, details={"item_id": "1"}),
            dict(action="admin.grant", college_id=1, target_id=1, actor_type="cli", details={"new_is_admin": 1}),
        ]
        for kwargs in bad_calls:
            with pytest.raises(ValueError):
                audit.record_event(db, **kwargs)
        db.rollback()
    assert all_rows() == []


def test_database_refuses_inconsistent_rows(world):
    """Defence in depth below app.audit: the same-college actor FK and the check constraints."""
    statements = [
        # actor from Alpha recorded in Beta
        f"INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, created_at) "
        f"VALUES (2, 'user', {world['a_admin_user']['id']}, 'claim.reject', 'claim', '2026-01-01')",
        "INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, created_at) "
        "VALUES (1, 'cli', NULL, 'item.delete', 'user', '2026-01-01')",
        "INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, created_at) "
        "VALUES (1, 'user', NULL, 'claim.reject', 'claim', '2026-01-01')",
        f"INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, created_at) "
        f"VALUES (1, 'system', {world['a_admin_user']['id']}, 'admin.auto_grant', 'user', '2026-01-01')",
        "INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, created_at) "
        "VALUES (NULL, 'cli', NULL, 'admin.grant', 'user', '2026-01-01')",
    ]
    for statement in statements:
        with engine.connect() as connection:
            with pytest.raises(IntegrityError):
                connection.execute(text(statement))
    assert all_rows() == []


# --- append-only ----------------------------------------------------------------------------

def test_audit_events_cannot_be_updated_or_deleted(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimants"][0][0])
    assert review(claim["id"], world["a_admin"], "rejected").status_code == 200
    event_id = all_rows()[0].id

    for method in ("PUT", "PATCH", "DELETE", "POST"):  # no write API
        for path in ("/api/admin/audit", f"/api/admin/audit/{event_id}"):
            response = client.request(method, path, headers=auth(world["a_admin"]), json={"action": "admin.grant"})
            assert response.status_code in (404, 405), (method, path)

    with Session() as db:  # ORM unit of work
        row = db.get(AdminAuditEvent, event_id)
        row.action = "admin.grant"
        with pytest.raises(AuditLogIsAppendOnly):
            db.flush()
        db.rollback()
        db.delete(db.get(AdminAuditEvent, event_id))
        with pytest.raises(AuditLogIsAppendOnly):
            db.flush()
        db.rollback()
        for statement in (update(AdminAuditEvent).values(action="admin.grant"), delete(AdminAuditEvent)):  # ORM bulk
            with pytest.raises(AuditLogIsAppendOnly):
                db.execute(statement)
            db.rollback()
    for statement in ("UPDATE admin_audit_events SET action = 'admin.grant'", "DELETE FROM admin_audit_events"):  # raw SQL
        with engine.connect() as connection:
            with pytest.raises(SQLAlchemyError, match="append-only"):
                connection.execute(text(statement))
    rows = all_rows()
    assert [(row.id, row.action) for row in rows] == [(event_id, "claim.reject")]


# --- read endpoint: access and isolation ----------------------------------------------------

def test_admins_see_only_their_own_college(world):
    a_claim = submit_claim(world["a_item"]["id"], world["a_claimants"][0][0])
    b_claim = submit_claim(world["b_item"]["id"], world["b_claimant"])
    assert review(a_claim["id"], world["a_admin"], "rejected").status_code == 200
    assert review(b_claim["id"], world["b_admin"], "approved").status_code == 200

    a_rows, b_rows = events(world["a_admin"]), events(world["b_admin"])
    assert [(row["action"], row["target_id"]) for row in a_rows] == [("claim.reject", a_claim["id"])]
    assert [(row["action"], row["target_id"]) for row in b_rows] == [("claim.approve", b_claim["id"])]
    # A client-supplied college can't widen or switch the scope (and filters can't either).
    for params in ({"college_id": 2}, {"college_id": "2", "action": "claim.approve"}, {"college": "beta"}):
        assert [row["id"] for row in events(world["a_admin"], **params)] in ([a_rows[0]["id"]], [])
        assert all(row["target_id"] != b_claim["id"] for row in events(world["a_admin"], **params))
    assert events(world["a_admin"], action="claim.approve") == []


def test_non_admins_unverified_admins_and_guests_are_refused(world):
    claim = submit_claim(world["a_item"]["id"], world["a_claimants"][0][0])
    assert review(claim["id"], world["a_owner"], "rejected").status_code == 200
    assert client.get("/api/admin/audit", headers=auth(world["a_owner"])).status_code == 403
    assert client.get("/api/admin/audit", headers=auth(world["a_member"])).status_code == 403
    assert client.get("/api/admin/audit").status_code == 401

    token, user = signup("UmaUnverified", "alpha")
    set_user(user["id"], is_admin=True)  # an admin flag on an unverified account grants nothing
    assert client.get("/api/admin/audit", headers=auth(token)).status_code == 403
    set_user(world["a_admin_user"]["id"], is_admin=False)  # revoked admins lose access at once
    assert client.get("/api/admin/audit", headers=auth(world["a_admin"])).status_code == 403


def test_pagination_is_newest_first_and_deterministic(world):
    claims = []
    for _ in range(5):
        claims.append(submit_claim(world["a_item"]["id"], world["a_claimants"][0][0]))
        assert review(claims[-1]["id"], world["a_admin"], "rejected").status_code == 200
    first = events(world["a_admin"], limit=2)
    second = events(world["a_admin"], limit=2, before_id=first[-1]["id"])
    third = events(world["a_admin"], limit=2, before_id=second[-1]["id"])
    ids = [row["id"] for row in first + second + third]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 5
    assert [row["target_id"] for row in first + second + third] == [claim["id"] for claim in reversed(claims)]
    assert events(world["a_admin"], limit=2) == first
    assert len(events(world["a_admin"], limit=1000)) == 5  # clamped to the page maximum, not an error
    assert events(world["a_admin"], target_type="user") == []
    for bad in ({"limit": 0}, {"before_id": 0}, {"action": "item.delete"}, {"target_type": "college"}):
        assert client.get("/api/admin/audit", headers=auth(world["a_admin"]), params=bad).status_code == 422


def test_responses_contain_no_sensitive_fields(world, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "root@alpha.example")
    root_token, _ = signup("Root", "alpha")
    assert client.post("/api/auth/verify-email/confirm", json={"token": verification_token("root@alpha.example")}).status_code == 200
    claim = submit_claim(world["a_item"]["id"], world["a_claimants"][0][0])
    assert review(claim["id"], world["a_admin"], "approved").status_code == 200
    assert cli.main(["admins", "revoke", "amymember@alpha.example"], session_factory=Session) == 0  # not an admin: no change
    assert cli.main(["admins", "grant", "amymember@alpha.example"], session_factory=Session) == 0

    response = client.get("/api/admin/audit", headers=auth(root_token))
    rows = response.json()
    assert {row["action"] for row in rows} == {"claim.approve", "admin.auto_grant", "admin.grant"}
    for row in rows:
        assert set(row) == EVENT_FIELDS
    body = response.text.lower()
    for secret in ("@", "alpha.example", "password", "token", "hash", "ocr", "college_id", "claimant", "name", "message",
                   "this laptop is mine", "alanclaimant", "jwt", settings.jwt_secret.lower(), root_token.lower()):
        assert secret not in body, secret


# --- CLI grant / revoke ------------------------------------------------------------------------

def test_cli_grant_and_revoke_are_recorded_as_cli_actions(world, capsys):
    target = "amymember@alpha.example"
    with Session() as db:
        amy = db.scalar(select(User).where(User.email == target))
    assert cli.main(["admins", "grant", target], session_factory=Session) == 0
    assert cli.main(["admins", "grant", target], session_factory=Session) == 0  # already an admin: no new event
    assert cli.main(["admins", "revoke", target], session_factory=Session) == 0
    assert cli.main(["admins", "revoke", target], session_factory=Session) == 0  # no change: no event
    capsys.readouterr()

    rows = [row for row in all_rows() if row.target_type == "user"]
    assert [(row.action, row.college_id, row.target_id, row.actor_type, row.actor_id) for row in rows] == [
        ("admin.grant", 1, amy.id, "cli", None), ("admin.revoke", 1, amy.id, "cli", None)]
    assert rows[0].details == {"previous_is_admin": False, "new_is_admin": True, "source": "cli"}
    assert rows[1].details == {"previous_is_admin": True, "new_is_admin": False, "source": "cli"}
    assert [row["action"] for row in events(world["a_admin"])] == ["admin.revoke", "admin.grant"]
    assert events(world["b_admin"]) == []


def test_cli_grant_still_refuses_unverified_users_and_records_nothing(world, capsys):
    _, user = signup("PatPending", "alpha")
    assert cli.main(["admins", "grant", "patpending@alpha.example"], session_factory=Session) == 1
    assert "has not verified" in capsys.readouterr().err
    with Session() as db:
        assert db.get(User, user["id"]).is_admin is False
    assert all_rows() == []


def test_cli_grant_is_recorded_in_the_users_own_college(world):
    assert cli.main(["admins", "grant", "beaclaimant@mail.example"], session_factory=Session) == 0
    assert [row["action"] for row in events(world["b_admin"])] == ["admin.grant"]
    assert events(world["a_admin"]) == []


# --- ADMIN_EMAIL --------------------------------------------------------------------------------

def test_admin_email_is_not_an_admin_before_verification(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "Root@Alpha.example")
    token, user = signup("Root", "alpha")
    assert user["is_admin"] is False
    with Session() as db:
        assert db.get(User, user["id"]).is_admin is False
    assert client.get("/api/auth/me", headers=auth(token)).json()["is_admin"] is False
    for path in ("/api/admin/audit", "/api/dashboard"):
        assert client.get(path, headers=auth(token)).status_code == 403
    assert all_rows() == []
    # A wrong or reused token grants nothing either.
    assert client.post("/api/auth/verify-email/confirm", json={"token": "not-a-real-token"}).status_code == 400
    with Session() as db:
        assert db.get(User, user["id"]).is_admin is False


def test_admin_email_is_granted_on_verification_and_recorded(world, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "root@mail.example")
    token, user = signup("Root", "beta")
    assert client.post("/api/auth/verify-email/confirm", json={"token": verification_token("root@mail.example")}).status_code == 200

    me = client.get("/api/auth/me", headers=auth(token)).json()
    assert me["is_admin"] is True and me["email_verified"] is True
    rows = events(token)
    assert len(rows) == 1
    assert {key: rows[0][key] for key in ("action", "target_type", "target_id", "actor_type", "actor_id", "details")} == {
        "action": "admin.auto_grant", "target_type": "user", "target_id": user["id"], "actor_type": "system",
        "actor_id": None, "details": {"previous_is_admin": False, "new_is_admin": True, "source": "verified_admin_email"}}
    assert events(world["b_admin"])[0]["action"] == "admin.auto_grant"  # Beta only
    assert events(world["a_admin"]) == []


def test_admin_email_grant_happens_once_and_a_revoke_sticks(world, monkeypatch, capsys):
    monkeypatch.setattr(settings, "admin_email", "root@alpha.example")
    token, _ = signup("Root", "alpha")
    link = verification_token("root@alpha.example")
    assert client.post("/api/auth/verify-email/confirm", json={"token": link}).status_code == 200
    assert client.post("/api/auth/verify-email/confirm", json={"token": link}).status_code == 400  # single use
    assert cli.main(["admins", "revoke", "root@alpha.example"], session_factory=Session) == 0
    capsys.readouterr()
    assert client.post("/api/auth/verify-email/send", headers=auth(token)).json()["already_verified"] is True
    assert client.get("/api/auth/me", headers=auth(token)).json()["is_admin"] is False
    assert [row.action for row in all_rows()] == ["admin.auto_grant", "admin.revoke"]


def test_other_addresses_are_never_auto_granted(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "root@alpha.example")
    token, user = signup("Someone", "alpha")
    assert client.post("/api/auth/verify-email/confirm",
                       json={"token": verification_token("someone@alpha.example")}).status_code == 200
    assert client.get("/api/auth/me", headers=auth(token)).json()["is_admin"] is False
    assert all_rows() == []
