import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["UPLOAD_DIR"] = "./test_uploads"

import pytest
from fastapi.testclient import TestClient
from io import BytesIO
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.db import Base, get_db
from app.email import MEMORY_OUTBOX
from app.main import app
from app.models import Claim, College, Item, ItemStatus, User
from app.security import hash_join_code, verify_verification_answer
from app.ai import CLIPImageProvider, OfflineImageProvider, get_image_provider
from app.matching import (category_similarity, cosine, location_score, matches_for,
                          retrieve_candidates, score_candidate, time_score)

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
Base.metadata.create_all(engine)


def override_db():
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_db
client = TestClient(app)
TEST_JOIN_CODE = "TEST-JOIN-CODE"


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestingSession() as db:
        # Synthetic fixture college; join-code membership keeps the existing test emails unchanged.
        db.add(College(id=1, slug="test-college", name="Test College", membership_policy="join_code",
                       allowed_email_domains=[], join_code_hash=hash_join_code(TEST_JOIN_CODE),
                       center_latitude=28.6139, center_longitude=77.2090))
        db.commit()
    yield


def register(name: str, email: str) -> tuple[str, dict]:
    response = client.post("/api/auth/register", json={"name": name, "email": email, "password": "safe-password-123",
                                                       "college_id": 1, "join_code": TEST_JOIN_CODE})
    assert response.status_code == 201, response.text
    body = response.json()
    mark_verified(body["user"]["id"])
    return body["access_token"], body["user"]


def mark_verified(user_id: int) -> None:
    """Test-only setup: these flows need an active member (the real path is the emailed link)."""
    with TestingSession() as db:
        db.get(User, user_id).email_verified_at = datetime.now(timezone.utc)
        db.commit()


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def found_item(owner_token: str, *, question: str | None = "What sticker is on the back?", answer: str | None = "Red Batman sticker") -> dict:
    payload = {
        "status": "found", "title": "Silver laptop", "description": "Found by the library", "category": "Electronics",
        "location_name": "Library", "latitude": 28.614, "longitude": 77.209,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }
    if question is not None:
        payload.update({"verification_question": question, "verification_answer": answer})
    response = client.post("/api/items", headers=auth(owner_token), json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def claim(item_id: int, claimant_token: str, answer: str | None = "Red Batman sticker"):
    return client.post(
        f"/api/items/{item_id}/claims",
        headers=auth(claimant_token),
        json={"message": "I believe this laptop is mine.", "verification_answer": answer},
    )


def test_user_registration_and_login():
    _, user = register("Asha", "asha@campus.edu")
    response = client.post("/api/auth/login", json={"email": user["email"], "password": "safe-password-123"})
    assert response.status_code == 200
    assert response.json()["user"]["id"] == user["id"]
    assert client.post("/api/auth/login", json={"email": user["email"], "password": "wrong-password"}).status_code == 401


def test_correct_answer_is_hashed_and_never_returned(caplog):
    owner_token, owner = register("Dev", "dev@campus.edu")
    claimant_token, claimant = register("Mira", "mira@campus.edu")
    secret = "Red Batman sticker"
    item = found_item(owner_token, answer=secret)

    assert "verification_question" not in item and "verification_answer" not in item and "verification_answer_hash" not in item
    public_items = client.get("/api/items", headers=auth(claimant_token)).text
    assert secret not in public_items and "What sticker is on the back?" not in public_items

    question = client.get(f"/api/items/{item['id']}/claim-question", headers=auth(claimant_token))
    assert question.status_code == 200
    assert question.json() == {"question": "What sticker is on the back?", "required": True}
    assert secret not in question.text

    submitted = claim(item["id"], claimant_token, "  red   batman STICKER ")
    assert submitted.status_code == 201
    assert submitted.json()["verification_passed"] is True
    assert submitted.json()["status"] == "pending"
    assert secret not in submitted.text

    claimant_claims = client.get("/api/claims", headers=auth(claimant_token))
    assert claimant_claims.status_code == 200
    assert claimant_claims.json()[0]["verification_passed"] is True
    assert claimant_claims.json()[0]["claimant_email"] is None
    assert secret not in claimant_claims.text

    owner_claims = client.get("/api/claims", headers=auth(owner_token))
    row = owner_claims.json()[0]
    assert row["claimant_name"] == claimant["name"]
    assert row["claimant_email"] == claimant["email"]
    assert row["item"]["title"] == item["title"]
    assert row["verification_passed"] is True
    assert secret not in owner_claims.text

    with TestingSession() as db:
        stored = db.get(Item, item["id"]).verification_answer_hash
        assert stored != secret
        assert verify_verification_answer(secret, stored)
    assert secret not in caplog.text


def test_incorrect_answer_fails_without_echo_or_plaintext_storage(caplog):
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    secret = "Red Batman sticker"
    item = found_item(owner_token, answer=secret)

    response = claim(item["id"], claimant_token, "Blue Superman sticker")
    assert response.status_code == 201
    assert response.json()["verification_passed"] is False
    assert response.json()["status"] == "rejected"
    assert secret not in response.text and "Blue Superman sticker" not in response.text
    assert secret not in caplog.text and "Blue Superman sticker" not in caplog.text

    with TestingSession() as db:
        stored = db.query(Claim).one()
        assert not hasattr(stored, "verification_answer")
        assert stored.verification_passed is False


def test_verification_attempts_are_limited():
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    item = found_item(owner_token)
    for _ in range(5):
        response = claim(item["id"], claimant_token, "Wrong answer")
        assert response.status_code == 201 and response.json()["verification_passed"] is False
    blocked = claim(item["id"], claimant_token, "Red Batman sticker")
    assert blocked.status_code == 429
    assert "Red Batman sticker" not in blocked.text


def test_active_claims_are_unique_and_own_claim_is_rejected():
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    item = found_item(owner_token)
    own = claim(item["id"], owner_token)
    assert own.status_code == 409

    first = claim(item["id"], claimant_token)
    assert first.status_code == 201 and first.json()["status"] == "pending"
    duplicate = claim(item["id"], claimant_token)
    assert duplicate.status_code == 409


def test_unauthorized_user_and_claimant_cannot_review():
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    stranger_token, _ = register("Stranger", "stranger@campus.edu")
    item = found_item(owner_token)
    created = claim(item["id"], claimant_token)
    claim_id = created.json()["id"]

    assert client.patch(f"/api/claims/{claim_id}", headers=auth(stranger_token), json={"status": "approved"}).status_code == 403
    assert client.patch(f"/api/claims/{claim_id}", headers=auth(claimant_token), json={"status": "approved"}).status_code == 403
    assert client.patch(f"/api/claims/{claim_id + 999}", headers=auth(stranger_token), json={"status": "approved"}).status_code == 404
    stranger_claims = client.get("/api/claims", headers=auth(stranger_token))
    assert stranger_claims.status_code == 200 and stranger_claims.json() == []


def test_owner_approval_records_review_and_resolves_item():
    owner_token, owner = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    item = found_item(owner_token)
    created = claim(item["id"], claimant_token)

    approved = client.patch(f"/api/claims/{created.json()['id']}", headers=auth(owner_token), json={"status": "approved"})
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["reviewed_by_id"] == owner["id"]
    assert approved.json()["reviewed_at"]
    assert approved.json()["claimant_email"] == "claimant@campus.edu"

    item_after = client.get("/api/items", headers=auth(owner_token)).json()[0]
    assert item_after["status"] == "resolved"
    assert claim(item["id"], claimant_token).status_code == 409
    assert client.patch(f"/api/claims/{created.json()['id']}", headers=auth(owner_token), json={"status": "rejected"}).status_code == 409


def test_admin_can_review_and_sees_claimant_contact(monkeypatch):
    monkeypatch.setattr(settings, "admin_email", "admin@campus.edu")
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, claimant = register("Claimant", "claimant@campus.edu")
    MEMORY_OUTBOX.clear()
    response = client.post("/api/auth/register", json={"name": "Admin", "email": "admin@campus.edu", "password": "safe-password-123",
                                                       "college_id": 1, "join_code": TEST_JOIN_CODE})
    admin_token, admin = response.json()["access_token"], response.json()["user"]
    assert admin["is_admin"] is False  # ADMIN_EMAIL is granted only after the address is verified
    token = MEMORY_OUTBOX[-1].text.split("/verify-email#token=")[1].split()[0]
    assert client.post("/api/auth/verify-email/confirm", json={"token": token}).json() == {"verified": True}
    assert client.get("/api/auth/me", headers=auth(admin_token)).json()["is_admin"] is True
    item = found_item(owner_token)
    submitted = claim(item["id"], claimant_token)

    admin_view = client.get("/api/claims", headers=auth(admin_token))
    assert admin_view.status_code == 200
    assert admin_view.json()[0]["claimant_email"] == claimant["email"]
    reviewed = client.patch(f"/api/claims/{submitted.json()['id']}", headers=auth(admin_token), json={"status": "rejected"})
    assert reviewed.status_code == 200 and reviewed.json()["reviewed_by_id"] == admin["id"]


def test_rejection_keeps_item_available_and_allows_new_claim():
    owner_token, owner = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    item = found_item(owner_token)
    first = claim(item["id"], claimant_token)
    rejected = client.patch(f"/api/claims/{first.json()['id']}", headers=auth(owner_token), json={"status": "rejected"})
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["reviewed_by_id"] == owner["id"] and rejected.json()["reviewed_at"]
    assert client.get("/api/items", headers=auth(owner_token)).json()[0]["status"] == "found"

    next_claim = claim(item["id"], claimant_token)
    assert next_claim.status_code == 201 and next_claim.json()["status"] == "pending"


def test_existing_item_without_question_keeps_manual_review_flow():
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    item = found_item(owner_token, question=None, answer=None)
    question = client.get(f"/api/items/{item['id']}/claim-question", headers=auth(claimant_token))
    assert question.json() == {"question": None, "required": False}

    submitted = claim(item["id"], claimant_token, answer=None)
    assert submitted.status_code == 201
    assert submitted.json()["verification_passed"] is None
    assert submitted.json()["status"] == "pending"


def test_missing_answer_validation_does_not_reflect_request_input():
    owner_token, _ = register("Owner", "owner@campus.edu")
    claimant_token, _ = register("Claimant", "claimant@campus.edu")
    item = found_item(owner_token)
    no_answer = client.post(
        f"/api/items/{item['id']}/claims",
        headers=auth(claimant_token),
        json={"message": "I think it is mine"},
    )
    assert no_answer.status_code == 422
    assert "verification_answer" not in no_answer.text

    response = client.post(
        f"/api/items/{item['id']}/claims",
        headers=auth(claimant_token),
        json={"message": "I think it is mine", "verification_answer": "Secret guess 8871"},
    )
    # A bad secret is stored as a failed attempt, never as a response echo.
    assert response.status_code == 201
    assert "Secret guess 8871" not in response.text

    malformed = client.post(
        f"/api/items/{item['id']}/claims",
        headers=auth(claimant_token),
        json={"message": "x", "verification_answer": "Secret guess 9922"},
    )
    assert malformed.status_code == 422
    assert "Secret guess 9922" not in malformed.text


def test_unauthenticated_claim_question_and_submit_return_401():
    owner_token, _ = register("Owner", "owner@campus.edu")
    item = found_item(owner_token)
    assert client.get(f"/api/items/{item['id']}/claim-question").status_code == 401
    assert client.post(
        f"/api/items/{item['id']}/claims",
        json={"message": "I think it is mine", "verification_answer": "Red Batman sticker"},
    ).status_code == 401


def _png(color: str) -> bytes:
    stream = BytesIO()
    Image.new("RGB", (24, 24), color).save(stream, format="PNG")
    return stream.getvalue()


def test_offline_provider_generates_real_image_and_text_vectors_without_api_key(monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "offline")
    provider = OfflineImageProvider()
    red, _ = provider.inspect(_png("red"))
    red_again, _ = provider.inspect(_png("red"))
    blue, _ = provider.inspect(_png("blue"))
    assert provider.name == "offline-visual-v1"
    assert len(red) == len(provider.embed_text("silver laptop by library")) == 512
    assert cosine(red, red_again) == pytest.approx(1.0)
    assert cosine(red, blue) < cosine(red, red_again)
    assert provider.embed_text("notebook") == provider.embed_text("laptop")


def test_configured_clip_provider_gracefully_uses_offline_fallback(monkeypatch):
    def unavailable(_cls):
        raise RuntimeError("optional model unavailable")
    monkeypatch.setattr(CLIPImageProvider, "_ensure_model", classmethod(unavailable))
    monkeypatch.setattr(settings, "ai_provider", "clip")
    provider = get_image_provider()
    vector, metadata = provider.inspect(_png("gold"))
    assert len(vector) == 512
    assert metadata["provider"] == "offline-visual-v1"
    assert metadata["fallback_from"] == "clip"
    assert len(provider.embed_text("gold laptop")) == 512


def test_image_upload_sanitizes_image_and_persists_embedding():
    owner_token, _ = register("Photo Owner", "photo-owner@campus.edu")
    report = found_item(owner_token, question=None, answer=None)
    response = client.post(f"/api/items/{report['id']}/image", headers=auth(owner_token),
                           files={"image": ("photo.png", _png("green"), "image/png")})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["image_path"].endswith(".jpg")
    assert body["image_metadata"]["provider"] == "offline-visual-v1"
    assert body["image_metadata"]["format"] == "jpeg"
    assert "text_embedding" not in body and "embedding" not in body
    stored_bytes = (settings.upload_dir + body["image_path"].removeprefix("/uploads")).replace("//", "/")
    with Image.open(stored_bytes) as stored:
        assert stored.format == "JPEG"
        assert not stored.info.get("exif")
    with TestingSession() as db:
        saved = db.get(Item, report["id"])
        assert len(saved.embedding) == 512
        assert len(saved.text_embedding) == 512
        assert saved.image_embedding_provider == "offline-visual-v1"
        assert saved.text_embedding_provider == "offline-visual-v1"


def test_image_upload_rejects_mime_and_content_mismatch():
    owner_token, _ = register("Image Owner", "image-owner@campus.edu")
    report = found_item(owner_token, question=None, answer=None)
    response = client.post(f"/api/items/{report['id']}/image", headers=auth(owner_token),
                           files={"image": ("photo.png", _png("red"), "image/jpeg")})
    assert response.status_code == 422


def test_image_upload_enforces_size_limit():
    owner_token, _ = register("Large Image Owner", "large-image@campus.edu")
    report = found_item(owner_token, question=None, answer=None)
    response = client.post(f"/api/items/{report['id']}/image", headers=auth(owner_token),
                           files={"image": ("large.jpg", b"x" * (8 * 1024 * 1024 + 1), "image/jpeg")})
    assert response.status_code == 413


def test_category_location_and_time_scoring():
    assert category_similarity("Keys", "key") == 1.0
    assert category_similarity("Electronics", "Bags") == 0.0
    assert location_score(0) == 1.0
    assert location_score(5000) == 0.0
    assert time_score(0) == 1.0
    assert time_score(24 * 14) == 0.0


def test_candidate_retrieval_only_returns_opposite_open_reports():
    now = datetime.now(timezone.utc)
    source = Item(id=501, college_id=1, owner_id=1, status="lost", title="Silver laptop", description="", category="Electronics",
                  location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now)
    same_type = Item(id=502, college_id=1, owner_id=2, status="lost", title="Laptop", description="", category="Electronics",
                     location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now)
    found = Item(id=503, college_id=1, owner_id=3, status="found", title="Silver laptop", description="", category="Electronics",
                 location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now)
    resolved = Item(id=504, college_id=1, owner_id=4, status="resolved", title="Laptop", description="", category="Electronics",
                    location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now)
    with TestingSession() as db:
        db.add_all([same_type, found, resolved]); db.commit()
        candidates = retrieve_candidates(db, source)
        source.status = "resolved"
        assert retrieve_candidates(db, source) == []
    assert [item.id for item in candidates] == [found.id]


def test_candidate_retrieval_accepts_array_like_embeddings_without_truth_test():
    class AmbiguousVector:
        def __init__(self, values):
            self.values = values

        def __len__(self):
            return len(self.values)

        def __iter__(self):
            return iter(self.values)

        def __bool__(self):
            raise ValueError("array truth value is ambiguous")

    vector = AmbiguousVector([0.25, 0.75])
    item = SimpleNamespace(
        id=1,
        college_id=1,
        status=ItemStatus.lost,
        title="Blue wallet",
        description="",
        category="Other",
        image_path=None,
        embedding=vector,
        image_embedding_provider="offline-visual-v1",
        text_embedding=None,
        text_embedding_provider=None,
        latitude=None,
        longitude=None,
        created_at=datetime.now(timezone.utc),
    )
    db = Mock()
    db.bind = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    db.execute.return_value.scalars.return_value.all.return_value = []
    db.execute.return_value.all.return_value = []  # Phase 9 fingerprint lookups
    db.scalars.return_value.all.return_value = []

    assert retrieve_candidates(db, item) == []
    # Phase 9 adds HNSW tuning and evidence lookups, so count the visual ANN query itself.
    ann_queries = [call for call in db.execute.call_args_list if "embedding <=>" in str(call.args[0])]
    assert len(ann_queries) == 1  # the visual ANN candidate query ran
    assert cosine(vector, AmbiguousVector([0.25, 0.75])) == pytest.approx(1.0)


def test_final_match_score_is_weighted_explainable_and_ranked():
    now = datetime.now(timezone.utc)
    source = Item(id=601, college_id=1, owner_id=1, status="lost", title="Silver laptop", description="metal laptop", category="Electronics",
                  location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now,
                  embedding=OfflineImageProvider().inspect(_png("silver"))[0],
                  text_embedding=OfflineImageProvider().embed_text("silver laptop Electronics metal laptop"))
    likely = Item(id=602, college_id=1, owner_id=2, status="found", title="Silver laptop", description="metal laptop", category="Electronics",
                  location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now,
                  embedding=list(source.embedding), text_embedding=list(source.text_embedding))
    weak = Item(id=603, college_id=1, owner_id=3, status="found", title="Blue backpack", description="fabric bag", category="Bags",
                location_name="Sports field", latitude=28.65, longitude=77.25,
                occurred_at=now.replace(year=now.year - 1), created_at=now,
                embedding=OfflineImageProvider().inspect(_png("blue"))[0],
                text_embedding=OfflineImageProvider().embed_text("blue backpack Bags fabric bag"))
    row = score_candidate(source, likely)
    assert row["score"] == pytest.approx(1.0)
    assert sum(row["weights"].values()) == pytest.approx(1.0)
    # Phase 9: five base signals plus three photo-analysis signals (None without analysis).
    assert set(row["signals"]) == {"image", "text", "ocr", "color", "attributes", "category", "location", "time"}
    assert row["item_similarity"] == pytest.approx(1.0) and row["context_similarity"] == pytest.approx(1.0)
    assert row["confidence"] == "high"
    assert score_candidate(source, weak)["score"] < row["score"]


def test_missing_image_signal_is_omitted_and_remaining_weights_renormalize():
    now = datetime.now(timezone.utc)
    source = Item(id=701, college_id=1, owner_id=1, status="lost", title="Blue wallet", description="", category="Other",
                  location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now,
                  embedding=None, text_embedding=None)
    other = Item(id=702, college_id=1, owner_id=2, status="found", title="Blue wallet", description="", category="Other",
                 location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now,
                 embedding=None, text_embedding=None)
    row = score_candidate(source, other)
    assert row["signals"]["image"] is None
    assert "image" not in row["weights"]
    assert sum(row["weights"].values()) == pytest.approx(1.0)
    assert score_candidate(source, other)["score"] == row["score"]


def test_vectors_from_different_providers_are_not_compared():
    now = datetime.now(timezone.utc)
    source = Item(id=711, college_id=1, owner_id=1, status="lost", title="Blue wallet", description="", category="Other",
                  location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now,
                  embedding=[1.0, 0.0], image_embedding_provider="clip:model-a",
                  text_embedding=[1.0, 0.0], text_embedding_provider="clip:model-a")
    other = Item(id=712, college_id=1, owner_id=2, status="found", title="Blue wallet", description="", category="Other",
                 location_name="Library", latitude=28.614, longitude=77.209, occurred_at=now, created_at=now,
                 embedding=[1.0, 0.0], image_embedding_provider="offline-visual-v1",
                 text_embedding=[1.0, 0.0], text_embedding_provider="offline-visual-v1")
    row = score_candidate(source, other)
    assert row["signals"]["image"] is None
    assert row["signals"]["text"] == 1.0  # lexical fallback remains available


def test_possible_match_api_returns_explainable_results_and_requires_auth():
    owner_token, _ = register("Match Owner", "match-owner@campus.edu")
    finder_token, _ = register("Match Finder", "match-finder@campus.edu")
    source = found_item(owner_token, question=None, answer=None)
    opposite = client.post("/api/items", headers=auth(finder_token), json={
        "status": "lost", "title": "Silver laptop", "description": "metal laptop", "category": "Electronics",
        "location_name": "Library", "latitude": 28.614, "longitude": 77.209,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    })
    assert opposite.status_code == 201
    assert client.get(f"/api/items/{source['id']}/matches").status_code == 401
    response = client.get(f"/api/items/{source['id']}/matches", headers=auth(owner_token))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result and result[0]["item"]["id"] == opposite.json()["id"]
    assert result[0]["score"] > 0.5
    assert result[0]["confidence"] == "high"
    assert "image" in result[0]["signals"] and "text" in result[0]["signals"]
    assert sum(result[0]["weights"].values()) == pytest.approx(1.0)


def test_lost_found_to_verified_resolution_end_to_end():
    lost_owner_token, _ = register("Lost Owner", "lost-e2e@campus.edu")
    found_owner_token, found_owner = register("Found Owner", "found-e2e@campus.edu")
    lost = client.post("/api/items", headers=auth(lost_owner_token), json={
        "status": "lost", "title": "Silver laptop", "description": "Batman sticker on lid", "category": "Electronics",
        "location_name": "Library", "latitude": 28.614, "longitude": 77.209,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    })
    assert lost.status_code == 201
    found = client.post("/api/items", headers=auth(found_owner_token), json={
        "status": "found", "title": "Silver laptop", "description": "Laptop with sticker", "category": "Electronics",
        "location_name": "Library", "latitude": 28.614, "longitude": 77.209,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "verification_question": "What sticker is on the lid?", "verification_answer": "Red Batman sticker",
    })
    assert found.status_code == 201
    for report, token in ((lost.json(), lost_owner_token), (found.json(), found_owner_token)):
        upload = client.post(f"/api/items/{report['id']}/image", headers=auth(token),
                             files={"image": ("../../untrusted.png", _png("silver"), "image/png")})
        assert upload.status_code == 200
        assert ".." not in upload.json()["image_path"]
        assert upload.json()["image_metadata"]["provider"] == "offline-visual-v1"

    possible = client.get(f"/api/items/{lost.json()['id']}/matches", headers=auth(lost_owner_token))
    assert possible.status_code == 200
    assert possible.json()[0]["item"]["id"] == found.json()["id"]
    assert possible.json()[0]["signals"]["image"] == pytest.approx(1.0)

    question = client.get(f"/api/items/{found.json()['id']}/claim-question", headers=auth(lost_owner_token))
    assert question.json() == {"question": "What sticker is on the lid?", "required": True}
    submitted = claim(found.json()["id"], lost_owner_token, "Red Batman sticker")
    assert submitted.status_code == 201 and submitted.json()["verification_passed"] is True
    reviewed = client.patch(f"/api/claims/{submitted.json()['id']}", headers=auth(found_owner_token), json={"status": "approved"})
    assert reviewed.status_code == 200
    assert reviewed.json()["reviewed_by_id"] == found_owner["id"]
    assert client.get("/api/items", headers=auth(found_owner_token)).json()[0]["status"] == "resolved"


# --- HTTP caching: private API data must never be stored (PWA groundwork) -----------------------

def test_public_api_responses_are_never_stored():
    colleges = client.get("/api/colleges")
    assert colleges.status_code == 200 and colleges.json()[0]["slug"] == "test-college"
    assert colleges.headers["cache-control"] == "no-store"
    failed_login = client.post("/api/auth/login", json={"email": "nobody@campus.edu", "password": "wrong-password-1"})
    assert failed_login.status_code == 401 and failed_login.headers["cache-control"] == "no-store"
    invalid = client.post("/api/auth/register", json={"email": "not-an-email"})
    assert invalid.status_code == 422 and invalid.headers["cache-control"] == "no-store"
    guest = client.get("/api/items")
    assert guest.status_code == 401 and guest.headers["cache-control"] == "no-store"


def test_private_api_responses_are_never_stored():
    owner_token, owner = register("Cache Owner", "cache-owner@campus.edu")
    report = found_item(owner_token)
    headers = auth(owner_token)
    for path in ("/api/auth/me", "/api/items", f"/api/items/{report['id']}", f"/api/items/{report['id']}/matches",
                 f"/api/items/{report['id']}/image-analysis", "/api/claims", "/api/notifications",
                 "/api/notifications/unread-count", "/api/stats"):
        response = client.get(path, headers=headers)
        assert response.status_code == 200, (path, response.text)
        assert response.headers["cache-control"] == "no-store", path
        assert response.headers["content-type"] == "application/json"
    assert client.get("/api/auth/me", headers=headers).json()["id"] == owner["id"]  # bodies unchanged
    created = client.post("/api/items", headers=headers, json={**{k: report[k] for k in ("title", "description", "category",
                          "location_name", "latitude", "longitude", "occurred_at")}, "status": "lost"})
    assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
    preflight = client.options("/api/items", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET",
                                                     "Access-Control-Request-Headers": "authorization"})
    assert preflight.status_code == 200 and preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert preflight.headers["cache-control"] == "no-store"


def test_health_and_uploads_keep_their_existing_caching_headers():
    health = client.get("/health")
    assert health.status_code == 200 and "cache-control" not in health.headers
    owner_token, _ = register("Upload Owner", "upload-owner@campus.edu")
    report = found_item(owner_token, question=None, answer=None)
    uploaded = client.post(f"/api/items/{report['id']}/image", headers=auth(owner_token),
                           files={"image": ("photo.png", _png("green"), "image/png")})
    assert uploaded.status_code == 200 and uploaded.headers["cache-control"] == "no-store"
    image_url = client.get(f"/api/items/{report['id']}/image-url", headers=auth(owner_token))
    assert image_url.status_code == 200
    photo = client.get(image_url.json()["url"])
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
    assert "cache-control" not in photo.headers and "etag" in photo.headers  # StaticFiles behaviour unchanged
