"""Admin user management: list, inspect, suspend and reactivate accounts in the admin's own college.

Two synthetic colleges with RFC 2606 ``.example`` domains. SQLite with foreign keys enforced.
Admin roles are deliberately managed only by the server CLI; these tests also pin that decision.
"""
import os
from datetime import datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import cli
from app import main as main_module
from app.config import settings
from app.db import Base, get_db
from app.email import MEMORY_OUTBOX
from app.main import app
from app.models import AdminAuditEvent, College, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
USER_FIELDS = {"id", "name", "email", "email_verified", "email_verified_at", "is_admin", "status", "created_at"}
SUSPENDED = {"detail": "This account is suspended. Contact your college admin."}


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


def set_status(user_id, token, status, **extra):
    return client.patch(f"/api/admin/users/{user_id}/status", headers=auth(token), json={"status": status, **extra})


def status_of(user_id):
    with Session() as db:
        return db.get(User, user_id).status


def audit_rows():
    with Session() as db:
        return db.scalars(select(AdminAuditEvent).order_by(AdminAuditEvent.id)).all()


@pytest.fixture
def world():
    a_admin, a_admin_user = member("AdaAdmin", "alpha", admin=True)
    a_admin2, a_admin2_user = member("AbeAdmin", "alpha", admin=True)
    a_student, a_student_user = member("AlanStudent", "alpha")
    a_other, a_other_user = member("AmyOther", "alpha")
    b_admin, b_admin_user = member("BenAdmin", "beta", admin=True)
    b_student, b_student_user = member("BeaStudent", "beta")
    return locals()


# --- listing and detail ------------------------------------------------------------------------

def test_admin_lists_only_their_own_college(world):
    response = client.get("/api/admin/users", headers=auth(world["a_admin"]))
    assert response.status_code == 200
    rows = response.json()
    assert [row["email"] for row in rows] == ["amyother@alpha.example", "alanstudent@alpha.example",
                                              "abeadmin@alpha.example", "adaadmin@alpha.example"]  # newest first
    assert all(set(row) == USER_FIELDS for row in rows)
    assert {row["email"] for row in client.get("/api/admin/users", headers=auth(world["b_admin"])).json()} == {
        "benadmin@mail.example", "beastudent@mail.example"}


def test_college_id_parameters_cannot_widen_the_scope(world):
    own = client.get("/api/admin/users", headers=auth(world["b_admin"])).json()
    for params in ({"college_id": 1}, {"college_id": "1"}, {"college": "alpha"}, {"college_id": 1, "limit": 100}):
        assert client.get("/api/admin/users", headers=auth(world["b_admin"]), params=params).json() == own
    detail = client.get(f"/api/admin/users/{world['a_student_user']['id']}", headers=auth(world["b_admin"]),
                        params={"college_id": 1})
    assert detail.status_code == 404


def test_pagination_is_newest_first_and_bounded(world):
    for i in range(4):
        member(f"Extra{i}", "alpha")
    first = client.get("/api/admin/users", headers=auth(world["a_admin"]), params={"limit": 3}).json()
    second = client.get("/api/admin/users", headers=auth(world["a_admin"]),
                        params={"limit": 3, "before_id": first[-1]["id"]}).json()
    third = client.get("/api/admin/users", headers=auth(world["a_admin"]),
                       params={"limit": 3, "before_id": second[-1]["id"]}).json()
    ids = [row["id"] for row in first + second + third]
    assert ids == sorted(ids, reverse=True) and len(ids) == len(set(ids)) == 8
    assert len(client.get("/api/admin/users", headers=auth(world["a_admin"]), params={"limit": 5000}).json()) == 8
    for bad in ({"limit": 0}, {"before_id": 0}, {"limit": "many"}):
        assert client.get("/api/admin/users", headers=auth(world["a_admin"]), params=bad).status_code == 422


def test_admin_reads_a_same_college_user(world):
    response = client.get(f"/api/admin/users/{world['a_student_user']['id']}", headers=auth(world["a_admin"]))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == USER_FIELDS
    assert (body["email"], body["is_admin"], body["status"], body["email_verified"]) == (
        "alanstudent@alpha.example", False, "active", True)


def test_cross_college_and_unknown_users_are_not_found(world):
    for user_id in (world["a_student_user"]["id"], world["a_admin_user"]["id"], 99999):
        response = client.get(f"/api/admin/users/{user_id}", headers=auth(world["b_admin"]))
        assert response.status_code == 404 and response.json() == {"detail": "User not found"}


def test_non_admins_unverified_admins_suspended_and_guests_are_refused(world):
    target = world["a_other_user"]["id"]
    for path in ("/api/admin/users", f"/api/admin/users/{target}"):
        assert client.get(path, headers=auth(world["a_student"])).status_code == 403
        assert client.get(path).status_code == 401
    assert set_status(target, world["a_student"], "suspended").status_code == 403
    token, user = signup("UmaUnverified", "alpha")
    set_user(user["id"], is_admin=True)  # an admin flag on an unverified account grants nothing
    assert client.get("/api/admin/users", headers=auth(token)).status_code == 403
    assert set_status(target, token, "suspended").status_code == 403
    assert status_of(target) == "active" and audit_rows() == []


def test_responses_contain_no_secrets(world):
    set_user(world["a_student_user"]["id"], name="Alan Student")
    bodies = [client.get("/api/admin/users", headers=auth(world["a_admin"])).text,
              client.get(f"/api/admin/users/{world['a_student_user']['id']}", headers=auth(world["a_admin"])).text,
              set_status(world["a_student_user"]["id"], world["a_admin"], "suspended").text]
    for body in bodies:
        lowered = body.lower()
        for secret in ("password", "hash", "token", "$2b$", "college_id", "ocr", "analysis", "join_code", "secret",
                       PASSWORD, world["a_student"].lower(), settings.jwt_secret.lower()):
            assert secret not in lowered, secret
    with Session() as db:
        stored_hash = db.get(User, world["a_student_user"]["id"]).password_hash
    assert all(stored_hash not in body for body in bodies)


# --- suspend / reactivate --------------------------------------------------------------------

def test_suspend_and_reactivate_are_audited_once(world):
    target, admin_id = world["a_student_user"]["id"], world["a_admin_user"]["id"]
    suspended = set_status(target, world["a_admin"], "suspended")
    assert suspended.status_code == 200 and suspended.json()["status"] == "suspended"
    assert set_status(target, world["a_admin"], "suspended").json()["status"] == "suspended"  # no-op
    assert status_of(target) == "suspended"
    reactivated = set_status(target, world["a_admin"], "active")
    assert reactivated.status_code == 200 and reactivated.json()["status"] == "active"
    assert set_status(target, world["a_admin"], "active").status_code == 200  # no-op
    assert status_of(target) == "active"

    rows = audit_rows()
    assert [(r.action, r.target_type, r.target_id, r.college_id, r.actor_type, r.actor_id) for r in rows] == [
        ("user.suspend", "user", target, 1, "user", admin_id), ("user.reactivate", "user", target, 1, "user", admin_id)]
    assert rows[0].details == {"previous_status": "active", "new_status": "suspended", "actor_role": "admin"}
    assert rows[1].details == {"previous_status": "suspended", "new_status": "active", "actor_role": "admin"}
    audit = client.get("/api/admin/audit", headers=auth(world["a_admin"])).json()
    assert [row["action"] for row in audit] == ["user.reactivate", "user.suspend"]
    assert client.get("/api/admin/audit", headers=auth(world["b_admin"])).json() == []


def test_unverified_members_can_be_suspended(world):
    token, user = signup("NewStudent", "alpha")
    assert set_status(user["id"], world["a_admin"], "suspended").status_code == 200
    assert client.get("/api/auth/me", headers=auth(token)).status_code == 403


def test_only_known_statuses_and_only_the_status_field_are_accepted(world):
    target = world["a_student_user"]["id"]
    for body in ({"status": "deleted"}, {"status": "banned"}, {"status": ""}, {},
                 {"status": "active", "college_id": 2}, {"status": "active", "email": "x@alpha.example"},
                 {"status": "active", "is_admin": True}, {"status": "active", "password": "new-password-123"}):
        response = client.patch(f"/api/admin/users/{target}/status", headers=auth(world["a_admin"]), json=body)
        assert response.status_code == 422, body
    with Session() as db:
        user = db.get(User, target)
        assert (user.status, user.college_id, user.email, user.is_admin) == ("active", 1, "alanstudent@alpha.example", False)
    assert audit_rows() == []


def test_no_endpoint_deletes_or_edits_accounts_or_roles(world):
    target = world["a_student_user"]["id"]
    for method, path, body in (("DELETE", f"/api/admin/users/{target}", None),
                               ("PATCH", f"/api/admin/users/{target}", {"is_admin": True}),
                               ("PUT", f"/api/admin/users/{target}", {"college_id": 2}),
                               ("POST", "/api/admin/users", {"email": "x@alpha.example"}),
                               ("PATCH", f"/api/admin/users/{target}/role", {"is_admin": True}),
                               ("POST", f"/api/admin/users/{target}/admin", None),
                               ("DELETE", f"/api/admin/users/{target}/status", None)):
        response = client.request(method, path, headers=auth(world["a_admin"]), json=body)
        assert response.status_code in (404, 405), (method, path)
    with Session() as db:
        user = db.get(User, target)
        assert user is not None and user.is_admin is False and user.college_id == 1


# --- self-protection and admins ------------------------------------------------------------------

def test_admins_cannot_change_their_own_status(world):
    me = world["a_admin_user"]["id"]
    for status in ("suspended", "active"):
        response = set_status(me, world["a_admin"], status)
        assert response.status_code == 403 and response.json() == {"detail": "You can't change your own account status"}
    assert status_of(me) == "active"
    assert client.get("/api/admin/users", headers=auth(world["a_admin"])).status_code == 200
    assert audit_rows() == []


def test_admins_cannot_suspend_other_admins(world):
    response = set_status(world["a_admin2_user"]["id"], world["a_admin"], "suspended")
    assert response.status_code == 409
    assert status_of(world["a_admin2_user"]["id"]) == "active" and audit_rows() == []
    assert client.get("/api/admin/users", headers=auth(world["a_admin2"])).status_code == 200


def test_after_cli_revoke_a_former_admin_can_be_suspended(world, capsys):
    assert cli.main(["admins", "revoke", "abeadmin@alpha.example"], session_factory=Session) == 0
    capsys.readouterr()
    assert set_status(world["a_admin2_user"]["id"], world["a_admin"], "suspended").status_code == 200
    assert [row.action for row in audit_rows()] == ["admin.revoke", "user.suspend"]


# --- college isolation ------------------------------------------------------------------------

def test_cross_college_admin_cannot_modify_a_known_user(world):
    target = world["a_student_user"]["id"]
    for status in ("suspended", "active"):
        response = set_status(target, world["b_admin"], status)
        assert response.status_code == 404 and response.json() == {"detail": "User not found"}
    set_user(target, status="suspended")
    assert set_status(target, world["b_admin"], "active").status_code == 404
    assert status_of(target) == "suspended" and audit_rows() == []


# --- suspended sessions ------------------------------------------------------------------------

def test_already_issued_tokens_stop_working_while_suspended(world):
    token, target = world["a_student"], world["a_student_user"]["id"]
    protected = ["/api/auth/me", "/api/items", "/api/claims", "/api/notifications", "/api/notifications/unread-count",
                 "/api/stats"]
    for path in protected:
        assert client.get(path, headers=auth(token)).status_code == 200, path
    assert set_status(target, world["a_admin"], "suspended").status_code == 200

    for path in protected:
        response = client.get(path, headers=auth(token))
        assert response.status_code == 403 and response.json() == SUSPENDED, path
    item = {"status": "lost", "title": "Blue bottle", "description": "", "category": "Other", "location_name": "Gym",
            "latitude": 10.0, "longitude": 20.0, "occurred_at": datetime.now(timezone.utc).isoformat()}
    assert client.post("/api/items", headers=auth(token), json=item).status_code == 403
    assert client.post("/api/auth/verify-email/send", headers=auth(token)).status_code == 403
    # A new sign-in is refused too, but only once the password is right (no hint to guessers).
    login = client.post("/api/auth/login", json={"email": "alanstudent@alpha.example", "password": PASSWORD})
    assert login.status_code == 403 and login.json() == SUSPENDED
    wrong = client.post("/api/auth/login", json={"email": "alanstudent@alpha.example", "password": "wrong-password-1"})
    assert wrong.status_code == 401
    # Other members' sessions are untouched.
    assert client.get("/api/items", headers=auth(world["a_other"])).status_code == 200
    assert client.get("/api/admin/users", headers=auth(world["a_admin"])).status_code == 200


def test_reactivated_users_can_use_the_app_again(world):
    token, target = world["a_student"], world["a_student_user"]["id"]
    assert set_status(target, world["a_admin"], "suspended").status_code == 200
    assert client.get("/api/items", headers=auth(token)).status_code == 403
    assert set_status(target, world["a_admin"], "active").status_code == 200
    assert client.get("/api/items", headers=auth(token)).status_code == 200  # the same, still-valid token
    assert client.get("/api/auth/me", headers=auth(token)).json()["id"] == target
    login = client.post("/api/auth/login", json={"email": "alanstudent@alpha.example", "password": PASSWORD})
    assert login.status_code == 200 and client.get("/api/items", headers=auth(login.json()["access_token"])).status_code == 200


def test_a_suspended_admin_token_is_refused_everywhere(world):
    set_user(world["a_admin2_user"]["id"], status="suspended")  # e.g. suspended before a CLI grant was refused
    for path in ("/api/admin/users", "/api/admin/audit", "/api/dashboard", "/api/claims"):
        assert client.get(path, headers=auth(world["a_admin2"])).status_code == 403, path


# --- transactions ------------------------------------------------------------------------------

def test_failed_status_change_rolls_back_status_and_audit(world, monkeypatch):
    target = world["a_student_user"]["id"]
    real_record = main_module.audit.record_event

    def record_then_fail(*args, **kwargs):
        real_record(*args, **kwargs)
        raise RuntimeError("simulated failure after the status change and audit row were flushed")

    monkeypatch.setattr(main_module.audit, "record_event", record_then_fail)
    response = TestClient(app, raise_server_exceptions=False).patch(
        f"/api/admin/users/{target}/status", headers=auth(world["a_admin"]), json={"status": "suspended"})
    assert response.status_code == 500
    assert status_of(target) == "active" and audit_rows() == []
    assert client.get("/api/items", headers=auth(world["a_student"])).status_code == 200


# --- CLI and ADMIN_EMAIL interplay -------------------------------------------------------------

def test_cli_refuses_to_grant_admin_to_a_suspended_account(world, capsys):
    set_status(world["a_student_user"]["id"], world["a_admin"], "suspended")
    assert cli.main(["admins", "grant", "alanstudent@alpha.example"], session_factory=Session) == 1
    assert "suspended" in capsys.readouterr().err
    with Session() as db:
        assert db.get(User, world["a_student_user"]["id"]).is_admin is False
    assert [row.action for row in audit_rows()] == ["user.suspend"]
    set_status(world["a_student_user"]["id"], world["a_admin"], "active")
    assert cli.main(["admins", "grant", "alanstudent@alpha.example"], session_factory=Session) == 0
    assert [row.action for row in audit_rows()] == ["user.suspend", "user.reactivate", "admin.grant"]


def test_admin_email_is_not_granted_to_a_suspended_account(world, monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "root@alpha.example")
    _, user = signup("Root", "alpha")
    assert set_status(user["id"], world["a_admin"], "suspended").status_code == 200
    token = [m for m in MEMORY_OUTBOX if m.to == "root@alpha.example"][-1].text.split("#token=")[1].split()[0]
    assert client.post("/api/auth/verify-email/confirm", json={"token": token}).status_code == 200
    with Session() as db:
        root = db.get(User, user["id"])
        assert root.email_verified_at is not None and root.is_admin is False
    assert [row.action for row in audit_rows()] == ["user.suspend"]
