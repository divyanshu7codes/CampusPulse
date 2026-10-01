"""College email verification: registration, tokens, confirm, limits, gates and delivery.

Synthetic colleges use RFC 2606 ``.example`` domains. SQLite with foreign keys enforced.
"""
import hashlib
import io
import logging
import os
import re
import smtplib
import ssl
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import cli, email as email_module, verification
from app.db import Base, get_db
from app.email import MEMORY_OUTBOX, ConsoleBackend, EmailService, MemoryBackend, OutgoingEmail, SmtpBackend
from app.main import app
from app.models import College, EmailVerificationToken, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
TOKEN_IN_LINK = re.compile(r"/verify-email#token=([A-Za-z0-9_-]+)")
GENERIC = {"detail": "This link is invalid or has expired"}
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
    MEMORY_OUTBOX.clear()
    with Session() as db:
        db.add_all([
            College(id=1, slug="alpha", name="Alpha College", membership_policy="email_domain",
                    allowed_email_domains=["alpha.example"], center_latitude=10.0, center_longitude=20.0),
            College(id=2, slug="beta", name="Beta College", membership_policy="join_code", allowed_email_domains=[],
                    join_code_hash=hash_join_code("BETA-CODE-1"), center_latitude=-30.0, center_longitude=140.0),
        ])
        db.commit()
    yield
    MEMORY_OUTBOX.clear()
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


@pytest.fixture(autouse=True)
def verification_logger_enabled():
    # Alembic's fileConfig() in the migration tests disables loggers that already exist;
    # re-enable this one so log assertions don't depend on test order.
    logger = logging.getLogger("app.verification")
    previous, logger.disabled = logger.disabled, False
    yield
    logger.disabled = previous


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def register(email, college_id=1, join_code=None, name="Student"):
    body = {"name": name, "email": email, "password": PASSWORD, "college_id": college_id}
    if join_code:
        body["join_code"] = join_code
    return client.post("/api/auth/register", json=body)


def member(email="student@alpha.example", **kwargs):
    response = register(email, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()["access_token"], response.json()["user"]


def last_token(to=None):
    messages = [m for m in MEMORY_OUTBOX if to is None or m.to == to]
    assert messages, "no verification email captured"
    return TOKEN_IN_LINK.search(messages[-1].text).group(1)


def tokens_for(user_id):
    with Session() as db:
        return db.scalars(select(EmailVerificationToken).where(EmailVerificationToken.user_id == user_id)
                          .order_by(EmailVerificationToken.id)).all()


def backdate_tokens(user_id, delta):
    """Shift a user's token history into the past (simulates elapsed time)."""
    with Session() as db:
        for row in db.scalars(select(EmailVerificationToken).where(EmailVerificationToken.user_id == user_id)):
            row.created_at = row.created_at.replace(tzinfo=timezone.utc) - delta
        db.commit()


def add_history(user_id, created_ats):
    with Session() as db:
        user = db.get(User, user_id)
        for i, at in enumerate(created_ats):
            db.add(EmailVerificationToken(user_id=user.id, college_id=user.college_id, email=user.email,
                                          token_hash=f"{i:064x}", created_at=at, expires_at=at + timedelta(hours=24), revoked_at=at))
        db.commit()


def confirm(token):
    return client.post("/api/auth/verify-email/confirm", json={"token": token})


def verify(email="student@alpha.example", **kwargs):
    token, user = member(email, **kwargs)
    assert confirm(last_token(email)).status_code == 200
    return token, user


# --- registration -------------------------------------------------------------------------

def test_registration_creates_unverified_account_and_sends_one_link():
    token, user = member()
    assert user["email_verified"] is False and user["email_verified_at"] is None
    [row] = tokens_for(user["id"])
    [message] = MEMORY_OUTBOX
    plaintext = last_token()
    assert message.to == "student@alpha.example"
    assert row.token_hash == hashlib.sha256(plaintext.encode()).hexdigest() and plaintext not in row.token_hash
    assert row.email == "student@alpha.example" and row.college_id == 1 and row.sent_at is not None
    assert row.used_at is None and row.revoked_at is None
    with Session() as db:
        assert db.get(User, user["id"]).email_verified_at is None


def test_subdomain_is_accepted_and_wrong_or_lookalike_domains_rejected():
    assert register("a@cs.alpha.example").status_code == 201
    for bad in ("b@beta.example", "c@notalpha.example", "d@alpha.example.evil.example"):
        assert register(bad).status_code == 403
    with Session() as db:
        assert db.scalar(select(EmailVerificationToken).where(EmailVerificationToken.email != "a@cs.alpha.example")) is None
    assert [m.to for m in MEMORY_OUTBOX] == ["a@cs.alpha.example"]


def test_uppercase_email_is_normalized_and_still_verifies():
    _, user = member("Student.Name@ALPHA.EXAMPLE")
    assert user["email"] == "student.name@alpha.example"
    assert tokens_for(user["id"])[0].email == "student.name@alpha.example"
    assert confirm(last_token()).status_code == 200


def test_join_code_college_also_requires_verification():
    token, user = member("someone@mail.example", college_id=2, join_code="BETA-CODE-1")
    assert user["email_verified"] is False and len(tokens_for(user["id"])) == 1
    assert client.get("/api/items", headers=auth(token)).status_code == 403
    assert confirm(last_token()).status_code == 200
    assert client.get("/api/items", headers=auth(token)).status_code == 200


def test_failed_email_send_does_not_fail_registration(monkeypatch, caplog):
    def broken(self, message):
        raise ConnectionRefusedError("smtp down")
    monkeypatch.setattr(MemoryBackend, "send", broken)
    with caplog.at_level(logging.DEBUG):
        response = register("student@alpha.example")
    assert response.status_code == 201
    [row] = tokens_for(response.json()["user"]["id"])
    assert row.sent_at is None and row.revoked_at is None  # resend remains possible
    assert "Verification email failed" in caplog.text and "ConnectionRefusedError" in caplog.text
    assert "#token=" not in caplog.text


# --- tokens and confirm ---------------------------------------------------------------------

def test_valid_token_verifies_without_returning_account_data_or_signing_in():
    session_token, user = member()
    plaintext = last_token()
    response = client.post("/api/auth/verify-email/confirm", json={"token": plaintext})  # no Authorization header
    assert response.status_code == 200 and response.json() == {"verified": True}
    assert "access_token" not in response.text and "student@alpha.example" not in response.text
    assert "set-cookie" not in {k.lower() for k in response.headers}
    [row] = tokens_for(user["id"])
    assert row.used_at is not None
    me = client.get("/api/auth/me", headers=auth(session_token)).json()
    assert me["email_verified"] is True and me["email_verified_at"] and me["verification_resend_available_at"] is None


def test_token_expires_after_24_hours():
    _, user = member()
    [row] = tokens_for(user["id"])
    lifetime = row.expires_at.replace(tzinfo=timezone.utc) - row.created_at.replace(tzinfo=timezone.utc)
    assert lifetime == timedelta(hours=24)
    plaintext = last_token()
    with Session() as db:
        db.execute(update(EmailVerificationToken).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        db.commit()
    assert confirm(plaintext).json() == GENERIC and confirm(plaintext).status_code == 400


def test_used_token_cannot_be_reused():
    member()
    plaintext = last_token()
    assert confirm(plaintext).status_code == 200
    second = confirm(plaintext)
    assert second.status_code == 400 and second.json() == GENERIC


def test_resend_revokes_the_old_token_and_keeps_one_active():
    session_token, user = member()
    old = last_token()
    backdate_tokens(user["id"], timedelta(seconds=61))
    sent = client.post("/api/auth/verify-email/send", headers=auth(session_token))
    assert sent.status_code == 202 and sent.json()["sent"] is True and sent.json()["resend_available_at"]
    new = last_token()
    assert new != old
    rows = tokens_for(user["id"])
    assert len(rows) == 2 and rows[0].revoked_at is not None
    assert [r.id for r in rows if r.used_at is None and r.revoked_at is None] == [rows[1].id]
    assert confirm(old).json() == GENERIC
    assert confirm(new).status_code == 200


def test_database_allows_only_one_active_token_per_user():
    _, user = member()
    with Session() as db:
        db.add(EmailVerificationToken(user_id=user["id"], college_id=1, email="student@alpha.example", token_hash="f" * 64,
                                      created_at=NOW, expires_at=NOW + timedelta(hours=24)))
        with pytest.raises(IntegrityError):
            db.commit()


def test_token_bound_to_current_email_and_college():
    _, user = member()
    plaintext = last_token()
    with Session() as db:  # simulates a future email change: the old link must stop working
        db.get(User, user["id"]).email = "changed@alpha.example"
        db.commit()
    assert confirm(plaintext).json() == GENERIC
    with Session() as db:  # a token row can never point at another college's copy of the user
        db.add(EmailVerificationToken(user_id=user["id"], college_id=2, email="x@alpha.example", token_hash="e" * 64,
                                      created_at=NOW, expires_at=NOW + timedelta(hours=24), revoked_at=NOW))
        with pytest.raises(IntegrityError):
            db.commit()


def test_all_failures_share_one_generic_response():
    member()
    plaintext = last_token()
    with Session() as db:
        db.execute(update(EmailVerificationToken).values(revoked_at=datetime.now(timezone.utc)))
        db.commit()
    responses = [confirm(t) for t in (plaintext, "not-a-real-token", "", "x" * 256)]
    assert all(r.status_code == 400 and r.json() == GENERIC for r in responses)
    too_long = confirm("x" * 300)
    assert too_long.status_code == 422 and "xxxx" not in too_long.text  # validation never echoes input


# --- rate limits -------------------------------------------------------------------------

def test_resend_within_60_seconds_is_429_with_retry_after():
    session_token, user = member()
    limited = client.post("/api/auth/verify-email/send", headers=auth(session_token))
    assert limited.status_code == 429
    assert 1 <= int(limited.headers["Retry-After"]) <= 60 and limited.json()["resend_available_at"]
    me = client.get("/api/auth/me", headers=auth(session_token)).json()
    assert me["verification_resend_available_at"]  # server-driven countdown
    assert len(MEMORY_OUTBOX) == 1 and len(tokens_for(user["id"])) == 1


def test_more_than_five_sends_per_hour_is_429():
    session_token, user = member()
    now = datetime.now(timezone.utc)
    backdate_tokens(user["id"], timedelta(minutes=50))
    add_history(user["id"], [now - timedelta(minutes=m) for m in (40, 30, 20, 10)])  # 5 sends in the last hour
    limited = client.post("/api/auth/verify-email/send", headers=auth(session_token))
    assert limited.status_code == 429
    assert 9 * 60 <= int(limited.headers["Retry-After"]) <= 10 * 60 + 1  # oldest of the five leaves the window


def test_more_than_ten_sends_per_day_is_429():
    session_token, user = member()
    now = datetime.now(timezone.utc)
    backdate_tokens(user["id"], timedelta(hours=20))
    add_history(user["id"], [now - timedelta(hours=h) for h in (19, 18, 17, 16, 15, 14, 13, 12, 11)])  # 10 in a day
    limited = client.post("/api/auth/verify-email/send", headers=auth(session_token))
    assert limited.status_code == 429
    assert 3 * 3600 <= int(limited.headers["Retry-After"]) <= 4 * 3600 + 1


def test_send_succeeds_again_after_the_interval():
    session_token, user = member()
    backdate_tokens(user["id"], timedelta(seconds=61))
    assert client.post("/api/auth/verify-email/send", headers=auth(session_token)).status_code == 202


def test_verified_user_send_is_a_safe_no_op():
    session_token, user = verify()
    MEMORY_OUTBOX.clear()
    response = client.post("/api/auth/verify-email/send", headers=auth(session_token))
    assert response.status_code == 200 and response.json() == {"sent": False, "already_verified": True, "resend_available_at": None}
    assert MEMORY_OUTBOX == [] and len(tokens_for(user["id"])) == 1


# --- gates ---------------------------------------------------------------------------------

PROTECTED = [
    ("GET", "/api/items", None), ("GET", "/api/items/1", None), ("GET", "/api/stats", None),
    ("POST", "/api/items", {"status": "found", "title": "Silver laptop", "description": "", "category": "Electronics",
                             "location_name": "Library", "latitude": 10.0, "longitude": 20.0, "occurred_at": NOW.isoformat()}),
    ("POST", "/api/items/1/image", None), ("GET", "/api/items/1/matches", None), ("GET", "/api/items/1/claim-question", None),
    ("POST", "/api/items/1/claims", {"message": "This laptop is mine"}), ("GET", "/api/claims", None),
    ("PATCH", "/api/claims/1", {"status": "approved"}), ("GET", "/api/notifications", None),
    ("GET", "/api/notifications/unread-count", None), ("PATCH", "/api/notifications/1/read", None),
    ("POST", "/api/notifications/read-all", {}), ("GET", "/api/dashboard", None),
]


def call(method, path, token, body):
    kwargs = {"headers": auth(token)}
    if path.endswith("/image"):
        kwargs["files"] = {"image": ("p.png", b"not-an-image", "image/png")}
    elif body is not None:
        kwargs["json"] = body
    return client.request(method, path, **kwargs)


def test_unverified_member_can_use_me_and_send_but_nothing_else():
    session_token, user = member()
    me = client.get("/api/auth/me", headers=auth(session_token))
    assert me.status_code == 200 and me.json()["email_verified"] is False
    backdate_tokens(user["id"], timedelta(seconds=61))
    assert client.post("/api/auth/verify-email/send", headers=auth(session_token)).status_code == 202
    for method, path, body in PROTECTED:
        response = call(method, path, session_token, body)
        assert response.status_code == 403, (method, path, response.status_code)
        assert response.json() == {"detail": "Verify your college email to use CampusPulse"}


def test_verified_member_can_use_campus_features():
    owner, _ = verify("owner@alpha.example")
    claimant, _ = verify("claimant@alpha.example")
    created = call(*PROTECTED[3][:2], owner, PROTECTED[3][2])
    assert created.status_code == 201
    item_id = created.json()["id"]
    for method, path in (("GET", "/api/items"), ("GET", f"/api/items/{item_id}"), ("GET", "/api/stats"),
                         ("GET", f"/api/items/{item_id}/matches"), ("GET", "/api/claims"), ("GET", "/api/notifications"),
                         ("GET", "/api/notifications/unread-count")):
        assert client.request(method, path, headers=auth(owner)).status_code == 200, path
    assert client.get(f"/api/items/{item_id}/claim-question", headers=auth(claimant)).status_code == 200
    assert client.post(f"/api/items/{item_id}/claims", headers=auth(claimant), json={"message": "This laptop is mine"}).status_code == 201
    assert client.post("/api/notifications/read-all", headers=auth(owner), json={}).status_code == 200


def test_admins_must_be_verified_for_dashboard():
    session_token, user = member("admin@alpha.example")
    with Session() as db:  # e.g. ADMIN_EMAIL at registration: admin flag but not yet verified
        db.get(User, user["id"]).is_admin = True
        db.commit()
    assert client.get("/api/dashboard", headers=auth(session_token)).status_code == 403
    assert confirm(last_token()).status_code == 200
    assert client.get("/api/dashboard", headers=auth(session_token)).status_code == 200


def test_cli_refuses_to_grant_admin_to_unverified_users(capsys):
    _, user = member("pending@alpha.example")
    assert cli.main(["admins", "grant", "pending@alpha.example"], session_factory=Session) == 1
    assert "has not verified" in capsys.readouterr().err
    with Session() as db:
        assert db.get(User, user["id"]).is_admin is False
    assert confirm(last_token()).status_code == 200
    assert cli.main(["admins", "grant", "pending@alpha.example"], session_factory=Session) == 0
    assert cli.main(["admins", "list"], session_factory=Session) == 0
    assert "email=verified" in capsys.readouterr().out
    assert cli.main(["colleges", "list"], session_factory=Session) == 0
    assert "verified=1" in capsys.readouterr().out


def test_tenant_isolation_unchanged_for_verified_users():
    alpha, _ = verify("owner@alpha.example")
    beta, _ = verify("someone@mail.example", college_id=2, join_code="BETA-CODE-1")
    item = call(*PROTECTED[3][:2], alpha, PROTECTED[3][2]).json()
    assert client.get(f"/api/items/{item['id']}", headers=auth(beta)).status_code == 404
    assert client.get("/api/items", headers=auth(beta)).json() == []


def test_guests_get_401_on_send_and_me():
    assert client.post("/api/auth/verify-email/send").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


# --- email delivery and secrecy ---------------------------------------------------------------

def test_email_content_is_minimal():
    member("student@alpha.example")
    [message] = MEMORY_OUTBOX
    assert message.subject == "Confirm your college email for CampusPulse"
    assert "CampusPulse" in message.text and "Alpha College" in message.text and "st•••@alpha.example" in message.text
    assert "http://localhost:5173/verify-email#token=" in message.text and "24 hours" in message.text
    assert "If you did not create this account, ignore this email." in message.text
    assert PASSWORD not in message.text and "student@alpha.example" not in message.text


def test_token_never_appears_in_api_responses_or_logs(caplog):
    with caplog.at_level(logging.DEBUG):
        registered = register("student@alpha.example")
        plaintext = last_token()
        session_token = registered.json()["access_token"]
        me = client.get("/api/auth/me", headers=auth(session_token))
        limited = client.post("/api/auth/verify-email/send", headers=auth(session_token))
        confirmed = confirm(plaintext)
    for response in (registered, me, limited, confirmed):
        assert plaintext not in response.text and "#token=" not in response.text
    assert plaintext not in caplog.text and "#token=" not in caplog.text
    assert "Verification email sent" in caplog.text


def test_console_backend_writes_message_to_its_stream():
    stream = io.StringIO()
    EmailService(ConsoleBackend(stream)).send_verification_email(to="a@alpha.example", college_name="Alpha College",
                                                                 link="http://localhost:5173/verify-email#token=abc", expires_hours=24)
    assert "DEVELOPMENT EMAIL" in stream.getvalue() and "Alpha College" in stream.getvalue()


def fake_smtp_classes(calls: list, login_error: Exception | None = None):
    """Network-free stand-ins for smtplib.SMTP / SMTP_SSL that record every call (and any TLS context)."""
    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port, timeout))
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        def starttls(self, context=None):
            calls.append(("starttls", context))
        def login(self, username, password):
            if login_error is not None:
                raise login_error
            calls.append(("login", username, password))
        def send_message(self, message):
            calls.append(("send", message["To"], message["From"]))

    class FakeSMTPSSL(FakeSMTP):
        def __init__(self, host, port, timeout, context=None):
            calls.append(("connect_ssl", host, port, timeout, context))

    return FakeSMTP, FakeSMTPSSL


def assert_verifying_context(context):
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True


def test_smtp_backend_configures_without_network_and_sends_via_smtplib(monkeypatch):
    calls = []
    fake_smtp, _ = fake_smtp_classes(calls)
    backend = SmtpBackend(host="smtp.example", port=587, username="user", password="smtp-secret", security="starttls",
                          sender="CampusPulse <no-reply@mail.example>", timeout=5)
    assert "smtp-secret" not in repr(backend)
    assert calls == []  # constructing it never touches the network
    monkeypatch.setattr(email_module.smtplib, "SMTP", fake_smtp)
    backend.send(OutgoingEmail(to="a@alpha.example", subject="s", text="t"))
    assert [call[0] for call in calls] == ["connect", "starttls", "login", "send"]
    assert calls[0] == ("connect", "smtp.example", 587, 5)
    assert calls[2:] == [("login", "user", "smtp-secret"), ("send", "a@alpha.example", "CampusPulse <no-reply@mail.example>")]
    with pytest.raises(ValueError):
        SmtpBackend(host="", port=587, username="", password="", security="starttls", sender="x@mail.example", timeout=5)


def test_starttls_receives_a_certificate_verifying_context(monkeypatch):
    calls = []
    fake_smtp, fake_ssl = fake_smtp_classes(calls)
    monkeypatch.setattr(email_module.smtplib, "SMTP", fake_smtp)
    monkeypatch.setattr(email_module.smtplib, "SMTP_SSL", fake_ssl)
    SmtpBackend(host="smtp.example", port=587, username="user", password="smtp-secret", security="starttls",
                sender="x@mail.example", timeout=5).send(OutgoingEmail(to="a@alpha.example", subject="s", text="t"))
    [starttls] = [call for call in calls if call[0] == "starttls"]
    assert_verifying_context(starttls[1])
    assert not any(call[0] == "connect_ssl" for call in calls)  # plain connection, upgraded by STARTTLS


def test_smtp_ssl_receives_a_certificate_verifying_context(monkeypatch):
    calls = []
    fake_smtp, fake_ssl = fake_smtp_classes(calls)
    monkeypatch.setattr(email_module.smtplib, "SMTP", fake_smtp)
    monkeypatch.setattr(email_module.smtplib, "SMTP_SSL", fake_ssl)
    SmtpBackend(host="smtp.example", port=465, username="user", password="smtp-secret", security="ssl",
                sender="x@mail.example", timeout=7).send(OutgoingEmail(to="a@alpha.example", subject="s", text="t"))
    assert [call[0] for call in calls] == ["connect_ssl", "login", "send"]  # no STARTTLS on an SSL connection
    _, host, port, timeout, context = calls[0]
    assert (host, port, timeout) == ("smtp.example", 465, 7)
    assert_verifying_context(context)


def test_smtp_security_none_and_no_username_keep_their_behaviour(monkeypatch):
    calls = []
    fake_smtp, fake_ssl = fake_smtp_classes(calls)
    monkeypatch.setattr(email_module.smtplib, "SMTP", fake_smtp)
    monkeypatch.setattr(email_module.smtplib, "SMTP_SSL", fake_ssl)
    SmtpBackend(host="relay.example", port=25, username="", password="", security="none",
                sender="x@mail.example", timeout=5).send(OutgoingEmail(to="a@alpha.example", subject="s", text="t"))
    assert calls == [("connect", "relay.example", 25, 5), ("send", "a@alpha.example", "x@mail.example")]  # no TLS, no login
    with pytest.raises(ValueError):
        SmtpBackend(host="smtp.example", port=587, username="", password="", security="tls", sender="x@mail.example", timeout=5)
    with pytest.raises(ValueError):
        SmtpBackend(host="smtp.example", port=587, username="", password="", security="starttls", sender="", timeout=5)


def test_smtp_backend_is_built_from_settings_unchanged(monkeypatch):
    for name, value in {"email_backend": "smtp", "smtp_host": "smtp.example", "smtp_port": 2525, "smtp_username": "user",
                        "smtp_password": "smtp-secret", "smtp_security": "ssl", "email_from": "CampusPulse <a@mail.example>",
                        "smtp_timeout_seconds": 3.5}.items():
        monkeypatch.setattr(email_module.settings, name, value)
    backend = email_module.build_backend()
    assert isinstance(backend, SmtpBackend)
    assert (backend.host, backend.port, backend.username, backend.security, backend.sender, backend.timeout) == (
        "smtp.example", 2525, "user", "ssl", "CampusPulse <a@mail.example>", 3.5)
    assert "smtp-secret" not in repr(backend) and "smtp-secret" not in str(backend)


def test_smtp_failure_logs_never_contain_credentials_or_links(monkeypatch, caplog):
    secret = "smtp-secret-value-123"
    calls = []
    fake_smtp, _ = fake_smtp_classes(calls, login_error=smtplib.SMTPAuthenticationError(535, f"bad {secret}".encode()))
    monkeypatch.setattr(email_module.smtplib, "SMTP", fake_smtp)
    backend = SmtpBackend(host="smtp.example", port=587, username="user", password=secret, security="starttls",
                          sender="x@mail.example", timeout=5)
    monkeypatch.setattr(verification, "get_email_service", lambda: EmailService(backend))
    with caplog.at_level(logging.DEBUG):
        registered = register("student@alpha.example")
    assert registered.status_code == 201  # a failed send never fails registration
    assert "Verification email failed" in caplog.text and "error=SMTPAuthenticationError" in caplog.text
    assert secret not in caplog.text and "#token=" not in caplog.text and secret not in registered.text


def test_existing_users_are_unverified_until_they_confirm():
    # Users created outside registration (e.g. migrated rows) have no verification at all.
    with Session() as db:
        db.add(User(id=50, college_id=1, name="Legacy", email="legacy@gmail.example", password_hash="x"))
        db.commit()
        assert db.get(User, 50).email_verified_at is None
        assert db.execute(text("SELECT COUNT(*) FROM email_verification_tokens WHERE user_id = 50")).scalar_one() == 0
