"""Two-college isolation tests.

College A ("Alpha") uses email-domain membership and college B ("Beta") uses a
join code. All names and domains are synthetic (RFC 2606 ``.example``).
"""
import os
from datetime import datetime, timezone
from io import BytesIO

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import cli
from app.db import Base, get_db
from app.main import app
from app.matching import matches_for, retrieve_candidates
from app.models import Claim, College, Item, User
from app.security import hash_join_code

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    # SQLite only enforces the same-college composite foreign keys with this pragma.
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"


def _override_db():
    db = Session()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def two_colleges():
    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _override_db
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with Session() as db:
        db.add_all([
            College(id=1, slug="alpha", name="Alpha College", membership_policy="email_domain",
                    allowed_email_domains=["alpha.example"], center_latitude=10.0, center_longitude=20.0),
            College(id=2, slug="beta", name="Beta College", membership_policy="join_code",
                    allowed_email_domains=[], join_code_hash=hash_join_code(BETA_CODE),
                    center_latitude=-30.0, center_longitude=140.0),
            College(id=3, slug="closed", name="Closed College", membership_policy="closed",
                    allowed_email_domains=[], center_latitude=0.0, center_longitude=0.0),
            College(id=4, slug="both", name="Both College", membership_policy="email_domain_and_join_code",
                    allowed_email_domains=["both.example"], join_code_hash=hash_join_code("BOTH-CODE-1"),
                    center_latitude=1.0, center_longitude=1.0),
        ])
        db.commit()
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def signup(name, email, college_id, join_code=None):
    body = {"name": name, "email": email, "password": PASSWORD, "college_id": college_id}
    if join_code is not None:
        body["join_code"] = join_code
    return client.post("/api/auth/register", json=body)


def member(name, college):
    if college == "alpha":
        response = signup(name, f"{name.lower()}@alpha.example", 1)
    else:
        response = signup(name, f"{name.lower()}@mail.example", 2, BETA_CODE)
    assert response.status_code == 201, response.text
    mark_verified(response.json()["user"]["id"])
    return response.json()["access_token"], response.json()["user"]


def mark_verified(user_id):
    """Test-only setup: campus features require a verified email (the real path is the emailed link)."""
    with Session() as db:
        db.get(User, user_id).email_verified_at = datetime.now(timezone.utc)
        db.commit()


def make_admin(user_id):
    with Session() as db:
        db.get(User, user_id).is_admin = True
        db.commit()


def report(token, status="found", question="What sticker is on it?", answer="Red Batman sticker", **extra):
    body = {"status": status, "title": "Silver laptop", "description": "metal laptop with sticker", "category": "Electronics",
            "location_name": "Library", "latitude": 10.0, "longitude": 20.0,
            "occurred_at": datetime.now(timezone.utc).isoformat(), **extra}
    if question:
        body.update(verification_question=question, verification_answer=answer)
    response = client.post("/api/items", headers=auth(token), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def png(color="silver"):
    stream = BytesIO()
    Image.new("RGB", (24, 24), color).save(stream, format="PNG")
    return stream.getvalue()


@pytest.fixture
def world():
    """Owner/claimant/admin in each college, plus one found and one lost report in each."""
    a_owner, a_owner_user = member("AliceOwner", "alpha")
    a_claimant, _ = member("AlanClaimant", "alpha")
    a_admin, a_admin_user = member("AdaAdmin", "alpha")
    b_owner, b_owner_user = member("BobOwner", "beta")
    b_claimant, _ = member("BeaClaimant", "beta")
    b_admin, b_admin_user = member("BenAdmin", "beta")
    make_admin(a_admin_user["id"]); make_admin(b_admin_user["id"])
    a_found = report(a_owner)
    a_lost = report(a_claimant, status="lost", question=None)
    b_found = report(b_owner, latitude=-30.0, longitude=140.0)
    b_lost = report(b_claimant, status="lost", question=None, latitude=-30.0, longitude=140.0)
    return locals()


# --- registration and membership -------------------------------------------------

def test_colleges_endpoint_lists_open_colleges_without_secrets():
    response = client.get("/api/colleges")
    assert response.status_code == 200
    by_slug = {college["slug"]: college for college in response.json()}
    assert set(by_slug) == {"alpha", "beta", "both"}  # closed college is not offered
    assert by_slug["alpha"]["email_domains"] == ["alpha.example"] and by_slug["alpha"]["requires_email_domain"]
    assert by_slug["beta"]["requires_join_code"] and by_slug["beta"]["email_domains"] == []
    assert by_slug["both"]["requires_email_domain"] and by_slug["both"]["requires_join_code"]
    assert "hash" not in response.text and BETA_CODE not in response.text


def test_registration_requires_a_college():
    response = client.post("/api/auth/register", json={"name": "No College", "email": "x@alpha.example", "password": PASSWORD})
    assert response.status_code == 422


def test_registration_email_domain_validation():
    assert signup("Ok", "ok@alpha.example", 1).status_code == 201
    assert signup("Sub", "sub@cs.alpha.example", 1).status_code == 201
    assert signup("Wrong", "wrong@beta.example", 1).status_code == 403
    assert signup("Lookalike", "evil@notalpha.example", 1).status_code == 403
    assert signup("Suffix", "evil@alpha.example.evil.example", 1).status_code == 403


def test_registration_join_code_validation():
    assert signup("Nocode", "nocode@mail.example", 2).status_code == 403
    wrong = signup("Wrong", "wrong@mail.example", 2, "NOT-THE-CODE")
    assert wrong.status_code == 403 and "NOT-THE-CODE" not in wrong.text
    assert signup("Spaces", "spaces@mail.example", 2, "  beta-join-42 ").status_code == 201  # case/space-insensitive


def test_registration_domain_and_code_policy_needs_both():
    assert signup("Domain only", "d@both.example", 4).status_code == 403
    assert signup("Code only", "c@mail.example", 4, "BOTH-CODE-1").status_code == 403
    assert signup("Both", "b@both.example", 4, "BOTH-CODE-1").status_code == 201


def test_registration_rejects_closed_and_unknown_colleges():
    assert signup("Closed", "c@alpha.example", 3).status_code == 422
    assert signup("Unknown", "u@alpha.example", 999).status_code == 422


def test_me_includes_college_and_map_center():
    token, user = member("Carol", "beta")
    me = client.get("/api/auth/me", headers=auth(token)).json()
    assert user["college"]["slug"] == "beta"
    assert me["college_id"] == 2
    assert me["college"] == {"id": 2, "slug": "beta", "name": "Beta College", "center_latitude": -30.0, "center_longitude": 140.0}


# --- items ----------------------------------------------------------------------

def test_guests_cannot_list_or_open_items(world):
    assert client.get("/api/items").status_code == 401
    assert client.get(f"/api/items/{world['a_found']['id']}").status_code == 401
    assert client.get("/api/stats").status_code == 401


def test_item_listing_is_college_scoped(world):
    a_ids = {item["id"] for item in client.get("/api/items", headers=auth(world["a_owner"])).json()}
    b_ids = {item["id"] for item in client.get("/api/items", headers=auth(world["b_owner"])).json()}
    assert a_ids == {world["a_found"]["id"], world["a_lost"]["id"]}
    assert b_ids == {world["b_found"]["id"], world["b_lost"]["id"]}
    # Filters cannot widen the scope.
    found_a = client.get("/api/items?status=found", headers=auth(world["a_owner"])).json()
    assert [item["id"] for item in found_a] == [world["a_found"]["id"]]


def test_direct_item_access_across_colleges_is_404(world):
    own = client.get(f"/api/items/{world['a_found']['id']}", headers=auth(world["a_claimant"]))
    assert own.status_code == 200 and own.json()["college_id"] == 1
    for token in (world["b_owner"], world["b_admin"]):
        assert client.get(f"/api/items/{world['a_found']['id']}", headers=auth(token)).status_code == 404
    missing = client.get("/api/items/999999", headers=auth(world["b_owner"]))
    other = client.get(f"/api/items/{world['a_found']['id']}", headers=auth(world["b_owner"]))
    assert missing.json() == other.json()  # same response as a non-existent id


def test_image_upload_across_colleges_is_404(world):
    files = {"image": ("photo.png", png(), "image/png")}
    for token in (world["b_owner"], world["b_admin"]):
        assert client.post(f"/api/items/{world['a_found']['id']}/image", headers=auth(token), files=files).status_code == 404
    with Session() as db:
        assert db.get(Item, world["a_found"]["id"]).image_path is None
    ok = client.post(f"/api/items/{world['a_found']['id']}/image", headers=auth(world["a_owner"]), files=files)
    assert ok.status_code == 200


# --- matching -------------------------------------------------------------------

def test_matching_candidates_never_cross_colleges(world):
    # Identical opposite reports exist in both colleges at the same spot; only same-college ones may match.
    b_twin = report(world["b_owner"], status="found", question=None, latitude=10.0, longitude=20.0)
    for token, college_id in ((world["a_claimant"], 1), (world["b_claimant"], 2)):
        source = world["a_lost"] if college_id == 1 else world["b_lost"]
        response = client.get(f"/api/items/{source['id']}/matches", headers=auth(token))
        assert response.status_code == 200
        assert response.json(), "expected at least one same-college match"
        assert {match["item"]["college_id"] for match in response.json()} == {college_id}
    a_matches = client.get(f"/api/items/{world['a_lost']['id']}/matches", headers=auth(world["a_claimant"])).json()
    assert b_twin["id"] not in {match["item"]["id"] for match in a_matches}


def test_matches_endpoint_for_other_college_item_is_404(world):
    response = client.get(f"/api/items/{world['a_lost']['id']}/matches", headers=auth(world["b_admin"]))
    assert response.status_code == 404


def test_candidate_retrieval_is_scoped_and_requires_a_college(world):
    with Session() as db:
        source = db.get(Item, world["a_lost"]["id"])
        assert {item.college_id for item in retrieve_candidates(db, source)} == {1}
        assert {row["item"].college_id for row in matches_for(db, source)} <= {1}
        detached = Item(id=None, college_id=None, status="lost", title="x", description="", category="Other",
                        location_name="", latitude=0, longitude=0, occurred_at=datetime.now(timezone.utc))
        with pytest.raises(ValueError):
            retrieve_candidates(db, detached)


# --- claims ---------------------------------------------------------------------

def test_claim_question_across_colleges_is_404(world):
    response = client.get(f"/api/items/{world['a_found']['id']}/claim-question", headers=auth(world["b_claimant"]))
    assert response.status_code == 404
    assert "sticker" not in response.text


def test_creating_claim_across_colleges_is_404_and_stores_nothing(world):
    response = client.post(f"/api/items/{world['a_found']['id']}/claims", headers=auth(world["b_claimant"]),
                           json={"message": "This is mine, honestly", "verification_answer": "Red Batman sticker"})
    assert response.status_code == 404
    with Session() as db:
        assert db.scalars(select(Claim)).all() == []


def test_same_college_claim_records_item_college(world):
    response = client.post(f"/api/items/{world['a_found']['id']}/claims", headers=auth(world["a_claimant"]),
                           json={"message": "This is my laptop", "verification_answer": "red batman sticker"})
    assert response.status_code == 201 and response.json()["verification_passed"] is True
    with Session() as db:
        assert db.get(Claim, response.json()["id"]).college_id == 1


def test_claim_review_and_listing_across_colleges(world):
    created = client.post(f"/api/items/{world['a_found']['id']}/claims", headers=auth(world["a_claimant"]),
                          json={"message": "This is my laptop", "verification_answer": "Red Batman sticker"}).json()
    # Other college's admin and users cannot see or review it.
    assert client.patch(f"/api/claims/{created['id']}", headers=auth(world["b_admin"]), json={"status": "approved"}).status_code == 404
    assert client.patch(f"/api/claims/{created['id']}", headers=auth(world["b_owner"]), json={"status": "rejected"}).status_code == 404
    assert client.get("/api/claims", headers=auth(world["b_admin"])).json() == []
    with Session() as db:
        assert db.get(Claim, created["id"]).status.value == "pending"
    # The item's own college admin still can (private verification flow unchanged).
    a_view = client.get("/api/claims", headers=auth(world["a_admin"])).json()
    assert [claim["id"] for claim in a_view] == [created["id"]] and a_view[0]["claimant_email"]
    approved = client.patch(f"/api/claims/{created['id']}", headers=auth(world["a_admin"]), json={"status": "approved"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"


# --- admin, dashboard, statistics, maps --------------------------------------------

def test_admin_access_is_limited_to_own_college(world):
    assert client.get("/api/dashboard", headers=auth(world["a_owner"])).status_code == 403
    a_dash = client.get("/api/dashboard", headers=auth(world["a_admin"])).json()
    b_dash = client.get("/api/dashboard", headers=auth(world["b_admin"])).json()
    assert a_dash["college"]["slug"] == "alpha" and b_dash["college"]["slug"] == "beta"
    assert {item["college_id"] for item in a_dash["recent_reports"]} == {1}
    assert {item["college_id"] for item in b_dash["recent_reports"]} == {2}


def test_dashboard_counts_are_college_scoped(world):
    report(world["a_owner"], question=None)  # one extra found report in Alpha
    client.post(f"/api/items/{world['a_found']['id']}/claims", headers=auth(world["a_claimant"]),
                json={"message": "This is my laptop", "verification_answer": "Red Batman sticker"})
    a_dash = client.get("/api/dashboard", headers=auth(world["a_admin"])).json()
    b_dash = client.get("/api/dashboard", headers=auth(world["b_admin"])).json()
    assert (a_dash["reports"], a_dash["open_found"], a_dash["open_lost"], a_dash["pending_claims"]) == (3, 2, 1, 1)
    assert (b_dash["reports"], b_dash["open_found"], b_dash["open_lost"], b_dash["pending_claims"]) == (2, 1, 1, 0)


def test_statistics_and_map_data_are_college_scoped(world):
    a_stats = client.get("/api/stats", headers=auth(world["a_owner"])).json()
    b_stats = client.get("/api/stats", headers=auth(world["b_owner"])).json()
    assert a_stats == {"reports": 2, "open_lost": 1, "open_found": 1, "returned": 0} == b_stats
    report(world["b_owner"], question=None, latitude=-30.0, longitude=140.0)
    assert client.get("/api/stats", headers=auth(world["b_owner"])).json()["reports"] == 3
    assert client.get("/api/stats", headers=auth(world["a_owner"])).json()["reports"] == 2
    # Map markers come from the scoped listing; map centre comes from the user's college.
    a_points = {(i["latitude"], i["longitude"]) for i in client.get("/api/items", headers=auth(world["a_owner"])).json()}
    assert a_points == {(10.0, 20.0)}
    assert client.get("/api/auth/me", headers=auth(world["a_owner"])).json()["college"]["center_latitude"] == 10.0
    assert client.get("/api/auth/me", headers=auth(world["b_owner"])).json()["college"]["center_latitude"] == -30.0


# --- client-supplied college_id attacks --------------------------------------------

def test_client_supplied_college_id_is_ignored_everywhere(world):
    spoof = {"X-College-Id": "1"}
    # Report creation: body college_id is ignored; the reporter's college is used.
    created = report(world["b_owner"], question=None, college_id=1)
    assert created["college_id"] == 2
    # Listing with query/header spoofing still returns only the caller's college.
    listed = client.get("/api/items?college_id=1", headers={**auth(world["b_owner"]), **spoof}).json()
    assert {item["college_id"] for item in listed} == {2}
    assert client.get(f"/api/items/{world['a_found']['id']}?college_id=1", headers={**auth(world["b_owner"]), **spoof}).status_code == 404
    # Claim body college_id cannot redirect a claim into another college.
    attempt = client.post(f"/api/items/{world['a_found']['id']}/claims?college_id=1", headers={**auth(world["b_claimant"]), **spoof},
                          json={"message": "Mine mine mine", "verification_answer": "Red Batman sticker", "college_id": 1})
    assert attempt.status_code == 404
    # Stats/dashboard ignore it too.
    assert client.get("/api/stats?college_id=1", headers=auth(world["b_owner"])).json()["reports"] == 3
    assert client.get("/api/dashboard?college_id=1", headers=auth(world["b_admin"])).json()["college"]["slug"] == "beta"


def test_registration_college_id_must_satisfy_that_colleges_policy():
    # Choosing Alpha's id with a non-Alpha email (and Beta's join code) is refused.
    assert signup("Hopper", "hopper@mail.example", 1, BETA_CODE).status_code == 403


# --- database-level guard -----------------------------------------------------------

def test_database_rejects_cross_college_claim_rows(world):
    with Session() as db:
        b_claimant = db.scalar(select(User).where(User.email == "beaclaimant@mail.example"))
        db.add(Claim(item_id=world["a_found"]["id"], claimant_id=b_claimant.id, college_id=1, message="forged"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        db.add(Claim(item_id=world["a_found"]["id"], claimant_id=b_claimant.id, college_id=2, message="forged"))
        with pytest.raises(IntegrityError):
            db.commit()


# --- CLI ------------------------------------------------------------------------------

def run_cli(*argv):
    return cli.main(list(argv), session_factory=Session)


def test_cli_creates_and_updates_colleges_without_guessing(capsys):
    assert run_cli("colleges", "create", "--slug", "gamma", "--name", "Gamma College", "--lat", "1.5", "--lng", "2.5",
                   "--policy", "email_domain", "--domain", "Gamma.Example") == 0
    with Session() as db:
        gamma = db.scalar(select(College).where(College.slug == "gamma"))
        assert gamma.allowed_email_domains == ["gamma.example"] and gamma.join_code_hash is None
    # Policies that need a domain/code refuse to be created without one.
    assert run_cli("colleges", "create", "--slug", "delta", "--name", "Delta", "--lat", "0", "--lng", "0", "--policy", "email_domain") == 1
    assert run_cli("colleges", "create", "--slug", "delta", "--name", "Delta", "--lat", "0", "--lng", "0", "--policy", "join_code") == 1
    capsys.readouterr()
    assert run_cli("colleges", "update", "gamma", "--policy", "email_domain_or_join_code", "--generate-join-code") == 0
    printed = capsys.readouterr().out
    code = printed.strip().rsplit(": ", 1)[-1]
    assert signup("Code user", "someone@mail.example", gamma.id, code).status_code == 201
    with Session() as db:
        assert code not in (db.scalar(select(College.join_code_hash).where(College.slug == "gamma")) or "")
    assert run_cli("colleges", "update", "gamma", "--deactivate") == 0
    assert "gamma" not in {college["slug"] for college in client.get("/api/colleges").json()}


def test_cli_admin_grant_is_scoped_to_the_users_college(world, capsys):
    assert run_cli("admins", "grant", "alicoowner@alpha.example") == 1  # unknown email
    assert run_cli("admins", "grant", "aliceowner@alpha.example") == 0
    assert "Alpha College" in capsys.readouterr().out
    dash = client.get("/api/dashboard", headers=auth(world["a_owner"])).json()
    assert dash["college"]["slug"] == "alpha" and {i["college_id"] for i in dash["recent_reports"]} == {1}
    assert run_cli("admins", "revoke", "aliceowner@alpha.example") == 0
    assert client.get("/api/dashboard", headers=auth(world["a_owner"])).status_code == 403


def test_deactivated_college_members_are_locked_out(world):
    with Session() as db:
        db.get(College, 2).is_active = False
        db.commit()
    assert client.get("/api/items", headers=auth(world["b_owner"])).status_code == 403
    assert client.get("/api/items", headers=auth(world["a_owner"])).status_code == 200
