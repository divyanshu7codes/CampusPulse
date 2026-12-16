"""Image intelligence: colours, privacy-filtered OCR, analysis lifecycle, search and evidence.

OCR text comes from FakeOcrBackend (set in conftest), so these tests never need
Tesseract; the one real-Tesseract test skips itself when the binary is absent.
All people, numbers and domains below are synthetic (RFC 2606 ``.example``).
"""
import json
import logging
import os
import shutil
from datetime import datetime, timezone
from io import BytesIO

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import cli
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.matching import matches_for
from app.models import College, Item, ItemImageAnalysis, User
from app.security import hash_join_code
from app.vision import ImageIntelligenceService
from app.vision import ocr as ocr_module
from app.vision import store as vision_store
from app.vision.colors import color_name, dominant_colors
from app.vision.ocr import FakeOcrBackend, NoOcrBackend, OcrUnavailable, TesseractOcrBackend, get_ocr_backend
from app.vision.safety import classify_ocr_text, identifier_hash, normalize_text

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"

# Synthetic OCR output mixing safe words, a serial number and personal details.
SENSITIVE_OCR = ("MILTON Thermosteel 750ml\nS/N: AB12-CD345678\nName: Rahul Sharma\nRoll No: 21EC042\n"
                 "Call 98765 43210\nrahul.s@alpha.example\nAadhaar 1234 5678 9012\nCard 4111 1111 1111 1111")
# Fragments that must never be stored, returned or logged.
FORBIDDEN = ("rahul", "sharma", "21ec042", "98765", "43210", "rahul.s@", "5678 9012", "56789012", "4111",
             "ab12-cd345678", "ab12cd345678", "cd345678")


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
        ])
        db.commit()
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


@pytest.fixture(autouse=True)
def vision_logger_enabled():
    # Alembic's fileConfig (run by migration tests) disables existing loggers.
    logger = logging.getLogger("app.vision.store")
    was_disabled, logger.disabled = logger.disabled, False
    yield
    logger.disabled = was_disabled


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def member(name, college, verified=True, admin=False):
    body = {"name": name, "password": PASSWORD}
    if college == "alpha":
        body.update(email=f"{name.lower()}@alpha.example", college_id=1)
    else:
        body.update(email=f"{name.lower()}@mail.example", college_id=2, join_code=BETA_CODE)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 201, response.text
    with Session() as db:
        user = db.get(User, response.json()["user"]["id"])
        user.email_verified_at = datetime.now(timezone.utc) if verified else None
        user.is_admin = admin
        db.commit()
    return response.json()["access_token"], response.json()["user"]


def report(token, status="found", title="Steel bottle", category="Bottle", lat=10.0, lng=20.0, question="What sticker?"):
    body = {"status": status, "title": title, "description": "left near the stairs", "category": category,
            "location_name": "Library", "latitude": lat, "longitude": lng,
            "occurred_at": datetime.now(timezone.utc).isoformat()}
    if question:
        body.update(verification_question=question, verification_answer="Blue star")
    response = client.post("/api/items", headers=auth(token), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def png(color="red", size=(24, 24)):
    stream = BytesIO()
    Image.new("RGB", size, color).save(stream, format="PNG")
    return stream.getvalue()


def upload(token, item_id, content=None, ocr_text=""):
    FakeOcrBackend.text = ocr_text
    response = client.post(f"/api/items/{item_id}/image", headers=auth(token),
                           files={"image": ("photo.png", content or png(), "image/png")})
    assert response.status_code == 200, response.text
    return response.json()


def analysis_row(item_id):
    with Session() as db:
        return db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == item_id))


def row_blob(row, include_hashes=False):
    columns = {c.name: getattr(row, c.name) for c in row.__table__.columns
               if include_hashes or c.name != "identifier_hashes"}
    return json.dumps(columns, default=str).lower()


# --- OCR backends, normalisation and the privacy filter -------------------------------------------

def test_fake_ocr_backend_returns_configured_text_and_raises_configured_errors(monkeypatch):
    monkeypatch.setattr(settings, "ocr_backend", "fake")
    backend = get_ocr_backend()
    assert isinstance(backend, FakeOcrBackend)
    FakeOcrBackend.text = "Milton 750ml"
    assert backend.extract_text(png()) == "Milton 750ml"
    FakeOcrBackend.error = RuntimeError("engine crashed")
    with pytest.raises(RuntimeError):
        backend.extract_text(png())
    monkeypatch.setattr(settings, "ocr_backend", "none")
    assert isinstance(get_ocr_backend(), NoOcrBackend) and get_ocr_backend().extract_text(png()) == ""


def test_normalize_text_lowercases_and_collapses_whitespace_and_punctuation():
    assert normalize_text("  MILTON™   Thermo—Steel\n\n750ML!! (blue) ") == "milton thermo steel 750ml blue"
    assert normalize_text("ＨＰ　Ｐａｖｉｌｉｏｎ") == "hp pavilion"  # full-width forms are unified
    assert normalize_text("") == "" and normalize_text(None) == ""


def test_only_vocabulary_words_and_short_model_codes_are_safe_terms():
    result = classify_ocr_text("JBL Tune 510BT wireless headphones\nProperty of Priya Kapoor\n2023 batch 42")
    assert result.terms == ["jbl", "510bt", "wireless", "headphones"]
    assert "priya" not in result.terms and "kapoor" not in result.terms  # unknown words (names) are dropped
    assert "2023" not in result.terms and "42" not in result.terms       # bare numbers are dropped
    assert result.identifiers == [] and result.sensitive_detected is False
    assert result.token_count == 12


def test_identifier_like_strings_are_detected_but_not_kept_as_terms():
    result = classify_ocr_text("Dell Latitude Service Tag: 7XK2LM3\nS/N: AB12-CD345678\nIMEI: 356938035643809\n"
                               "asset tag ECA-00731 QX7700ZZ81")
    assert set(result.identifiers) == {"7xk2lm3", "ab12cd345678", "356938035643809", "eca00731", "qx7700zz81"}
    assert result.terms == ["dell"]
    assert result.sensitive_detected is False  # a labelled IMEI is an identifier, not a phone number
    assert "ab12cd345678" not in repr(result) and "356938035643809" not in repr(result)


def test_identifier_hash_is_keyed_hmac_scoped_to_college_and_disabled_without_secret():
    first = identifier_hash("key-one", 1, "AB12-CD345678")
    assert len(first) == 64 and all(ch in "0123456789abcdef" for ch in first)
    assert first == identifier_hash("key-one", 1, "ab12cd345678")  # normalised before hashing
    assert first != identifier_hash("key-two", 1, "AB12-CD345678")  # keyed
    assert first != identifier_hash("key-one", 2, "AB12-CD345678")  # college-scoped
    import hashlib
    assert first != hashlib.sha256(b"ab12cd345678").hexdigest()      # not a plain hash
    assert identifier_hash("", 1, "AB12-CD345678") is None


def test_sensitive_information_is_dropped_and_flagged():
    result = classify_ocr_text(SENSITIVE_OCR)
    assert result.sensitive_detected is True
    assert result.terms == ["milton", "thermosteel", "750ml"]
    assert result.identifiers == ["ab12cd345678"]
    stored = json.dumps({"terms": result.terms}).lower()
    for fragment in FORBIDDEN:
        assert fragment not in stored
    for text, why in (("mail me at someone@college.example", "email"), ("+91 98765-43210", "phone"),
                      ("2345 6789 0123", "aadhaar"), ("5500 0000 0000 0004", "card"), ("Enrolment No: 2021UCS1234", "roll"),
                      ("21ec042", "roll-like token"), ("STUDENT IDENTITY CARD", "id card"), ("Date of Birth", "document")):
        assert classify_ocr_text(text).sensitive_detected is True, why
    assert classify_ocr_text("Milton steel bottle").sensitive_detected is False


def test_missing_tesseract_falls_back_without_failing_the_analysis(monkeypatch):
    monkeypatch.setattr(ocr_module.shutil, "which", lambda _name: None)
    with pytest.raises(OcrUnavailable):
        TesseractOcrBackend().extract_text(png())
    result = ImageIntelligenceService(ocr=TesseractOcrBackend()).analyze(png("blue"), college_id=1)
    assert result.status == "done" and result.error_code == "ocr_unavailable"
    assert result.colors == {"blue": 1.0} and result.ocr_terms == []


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract binary not installed")
def test_real_tesseract_reads_rendered_text_and_the_filter_keeps_only_safe_terms(monkeypatch):
    monkeypatch.setattr(settings, "ocr_languages", "eng")
    image = Image.new("RGB", (900, 260), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=56)
    draw.text((30, 30), "MILTON 750ml", fill="black", font=font)
    draw.text((30, 140), "Call 9876543210", fill="black", font=font)
    stream = BytesIO()
    image.save(stream, format="PNG")
    raw = TesseractOcrBackend().extract_text(stream.getvalue())
    assert "milton" in raw.lower()
    result = classify_ocr_text(raw)
    assert "milton" in result.terms and result.sensitive_detected is True
    assert "9876543210" not in json.dumps(result.terms)


@pytest.mark.skipif(os.environ.get("RUN_CLIP_TESTS") != "1", reason="needs the optional CLIP build and model weights")
def test_real_clip_inference_produces_vectors_and_bounded_labels(monkeypatch):
    """Docker-only: proves the model actually runs (imports alone prove nothing)."""
    import torch
    from app.ai import CLIPImageProvider
    from app.vision.attributes import MATERIAL_LABELS, OBJECT_LABELS, ClipAttributeBackend
    monkeypatch.setattr(settings, "attribute_backend", "clip")
    assert torch.version.cuda is None  # CPU-only build
    content = png("navy", size=(224, 224))
    vector, _ = CLIPImageProvider().inspect(content)
    assert len(vector) == 512 and abs(sum(v * v for v in vector) - 1.0) < 1e-3
    labels = ClipAttributeBackend().labels(content)
    for label in labels:
        allowed = OBJECT_LABELS if label["kind"] == "object" else MATERIAL_LABELS
        assert label["label"] in allowed and 0 < label["confidence"] <= 1
    result = ImageIntelligenceService().analyze(content, college_id=1)
    assert result.status == "done" and result.error_code is None
    assert "attr=clip:" in result.analyzer_version


# --- Colours -----------------------------------------------------------------------------------------

def test_color_extraction_is_deterministic_named_and_centre_weighted():
    assert dominant_colors(png("red")) == {"red": 1.0}
    assert color_name(0, 0, 0) == "black" and color_name(255, 255, 255) == "white" and color_name(128, 128, 128) == "gray"
    assert color_name(20, 40, 90) == "navy" and color_name(30, 90, 220) == "blue" and color_name(120, 70, 30) == "brown"
    image = Image.new("RGB", (100, 100), "white")
    ImageDraw.Draw(image).rectangle((30, 30, 69, 69), fill="black")  # 16% of the area, in the centre
    stream = BytesIO()
    image.save(stream, format="PNG")
    first, second = dominant_colors(stream.getvalue()), dominant_colors(stream.getvalue())
    assert first == second
    assert set(first) == {"white", "black"}
    assert first["black"] >= 0.2  # centre weighting lifts it above its 16% area share
    assert list(first) == sorted(first, key=lambda name: -first[name])


# --- Upload lifecycle and persistence ----------------------------------------------------------------

def test_upload_analyses_in_background_and_never_persists_raw_or_sensitive_text(caplog):
    token, _ = member("Olive", "alpha")
    item = report(token)
    caplog.set_level(logging.INFO, logger="app.vision.store")
    saved = upload(token, item["id"], png("red"), SENSITIVE_OCR)
    assert saved["image_path"] and saved["image_metadata"]["embedding_provider"] == "offline-visual-v1"
    row = analysis_row(item["id"])
    assert row.status == "done" and row.error_code is None and row.image_path == saved["image_path"]
    assert row.colors == {"red": 1.0}
    assert row.ocr_terms == ["milton", "thermosteel", "750ml"]
    assert row.sensitive_text_detected is True
    assert len(row.identifier_hashes) == 1 and len(row.identifier_hashes[0]) == 64
    assert row.identifier_hashes[0] == identifier_hash(settings.image_identifier_hash_secret, 1, "AB12-CD345678")
    assert row.search_text == "red milton thermosteel 750ml"
    assert row.analyzer_version.startswith("vision-v1;colors-v1;ocr=fake;safety-v2;attr=none")
    blob = row_blob(row)
    for fragment in FORBIDDEN:
        assert fragment not in blob
    logged = " ".join(record.getMessage().lower() for record in caplog.records)
    assert "image analysis item_id=" in logged
    for fragment in FORBIDDEN + ("milton", "thermosteel", row.identifier_hashes[0]):
        assert fragment not in logged


def test_item_and_list_endpoints_never_expose_analysis():
    token, _ = member("Olive", "alpha")
    other, _ = member("Mallory", "alpha")
    item = report(token)
    upload(token, item["id"], png("red"), SENSITIVE_OCR)
    row = analysis_row(item["id"])
    expected_keys = {"id", "college_id", "owner_id", "status", "title", "description", "category", "location_name",
                     "latitude", "longitude", "occurred_at", "image_path", "image_metadata", "moderation_status", "created_at"}
    for viewer in (token, other):
        detail = client.get(f"/api/items/{item['id']}", headers=auth(viewer))
        listing = client.get("/api/items", headers=auth(viewer))
        assert set(detail.json()) == expected_keys
        assert set(detail.json()["image_metadata"]) <= {"width", "height", "original_width", "original_height", "format",
                                                        "provider", "embedding_provider", "fallback_from", "model"}
        for body in (detail.text.lower(), listing.text.lower()):
            for fragment in FORBIDDEN + ("milton", "thermosteel", row.identifier_hashes[0], "sensitive"):
                assert fragment not in body


def test_owner_and_admin_read_safe_analysis_and_ordinary_members_cannot():
    owner, _ = member("Olive", "alpha")
    stranger, _ = member("Mallory", "alpha")
    admin, _ = member("Ada", "alpha", admin=True)
    item = report(owner)
    upload(owner, item["id"], png("red"), SENSITIVE_OCR)
    row = analysis_row(item["id"])
    for viewer in (owner, admin):
        response = client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(viewer))
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "done" and body["colors"] == [{"name": "red", "share": 1.0}]
        assert body["text_terms"] == ["milton", "thermosteel", "750ml"]
        assert body["visible_text_found"] is True and body["identifier_count"] == 1
        assert body["sensitive_text_detected"] is True and body["text_cleared"] is False
        text = response.text.lower()
        assert row.identifier_hashes[0] not in text and "identifier_hashes" not in text
        for fragment in FORBIDDEN:
            assert fragment not in text
    denied = client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(stranger))
    assert denied.status_code == 403 and "milton" not in denied.text.lower()


def test_analysis_is_denied_across_colleges_and_to_unverified_members():
    owner, _ = member("Olive", "alpha")
    item = report(owner)
    upload(owner, item["id"], png("red"), "Milton")
    beta_member, _ = member("Bea", "beta")
    beta_admin, _ = member("Ben", "beta", admin=True)
    for viewer in (beta_member, beta_admin):
        response = client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(viewer))
        assert response.status_code == 404 and "milton" not in response.text.lower()
    unverified, _ = member("Una", "alpha", verified=False)
    assert client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(unverified)).status_code == 403
    assert client.get(f"/api/items/{item['id']}/image-analysis").status_code == 401


def test_item_without_photo_reports_no_analysis():
    owner, _ = member("Olive", "alpha")
    item = report(owner)
    body = client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(owner)).json()
    assert body["status"] == "none" and body["colors"] == [] and analysis_row(item["id"]) is None


def test_ocr_or_analysis_failure_never_fails_the_upload(monkeypatch):
    owner, _ = member("Olive", "alpha")
    item = report(owner)
    FakeOcrBackend.error = RuntimeError("ocr engine crashed")
    saved = upload(owner, item["id"], png("blue"), "")
    row = analysis_row(item["id"])
    assert saved["image_path"] and row.status == "done" and row.error_code == "ocr_failed"
    assert row.colors == {"blue": 1.0} and row.ocr_terms == []

    FakeOcrBackend.error = None
    monkeypatch.setattr("app.vision.intelligence.dominant_colors", lambda _content: (_ for _ in ()).throw(OSError("bad")))
    saved = upload(owner, item["id"], png("green"), "Milton")
    row = analysis_row(item["id"])
    assert row.status == "failed" and row.error_code == "image_unreadable" and row.image_path == saved["image_path"]
    with Session() as db:  # the photo and its vector are kept
        stored = db.get(Item, item["id"])
        assert stored.image_path == saved["image_path"] and stored.embedding is not None
    image_url = client.get(f"/api/items/{item['id']}/image-url", headers=auth(owner))
    assert image_url.status_code == 200
    assert client.get(image_url.json()["url"]).status_code == 200

    def explode(*_args, **_kwargs):
        raise RuntimeError("unexpected")
    monkeypatch.setattr(ImageIntelligenceService, "analyze", explode)
    saved = upload(owner, item["id"], png("red"), "")
    row = analysis_row(item["id"])
    assert row.status == "failed" and row.error_code == "analysis_error" and row.image_path == saved["image_path"]


def test_replacing_a_photo_invalidates_the_old_analysis():
    owner, _ = member("Olive", "alpha")
    item = report(owner)
    first = upload(owner, item["id"], png("red"), "Milton 750ml")
    assert analysis_row(item["id"]).ocr_terms == ["milton", "750ml"]
    second = upload(owner, item["id"], png("blue"), "")
    row = analysis_row(item["id"])
    assert second["image_path"] != first["image_path"] and row.image_path == second["image_path"]
    assert row.colors == {"blue": 1.0} and row.ocr_terms == [] and "milton" not in row.search_text
    with Session() as db:
        assert len(db.scalars(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == item["id"])).all()) == 1
        # A late job for the old photo must not overwrite the new photo's analysis.
        assert vision_store.run_analysis(db, item["id"], 1, first["image_path"]) == "superseded"
        db_item = db.get(Item, item["id"])
        # While the new photo is pending, nothing stale is shown.
        vision_store.reset_for_new_photo(db, db_item)
        db.commit()
        view = vision_store.safe_view(db_item, vision_store.current_analysis(db, db_item))
    assert view["status"] == "pending" and view["colors"] == [] and view["text_terms"] == []
    assert analysis_row(item["id"]).colors == {}


def test_resolving_an_item_clears_ocr_terms_hashes_and_search_text():
    owner, _ = member("Olive", "alpha")
    claimant, _ = member("Carl", "alpha")
    item = report(owner, question=None)
    upload(owner, item["id"], png("red"), SENSITIVE_OCR)
    claim = client.post(f"/api/items/{item['id']}/claims", headers=auth(claimant), json={"message": "It is my bottle"})
    assert claim.status_code == 201, claim.text
    assert client.patch(f"/api/claims/{claim.json()['id']}", headers=auth(owner), json={"status": "approved"}).status_code == 200
    row = analysis_row(item["id"])
    assert row.ocr_terms == [] and row.identifier_hashes == [] and row.sensitive_text_detected is False
    assert row.search_text == "red" and "text_tokens" not in row.attributes
    assert row.colors == {"red": 1.0} and row.status == "done" and row.analyzer_version  # history kept
    body = client.get(f"/api/items/{item['id']}/image-analysis", headers=auth(owner)).json()
    assert body["text_cleared"] is True and body["text_terms"] == [] and body["colors"] == [{"name": "red", "share": 1.0}]
    # Re-analysing a resolved item (e.g. the backfill) never stores text again.
    FakeOcrBackend.text = SENSITIVE_OCR
    with Session() as db:
        assert vision_store.run_analysis(db, item["id"], 1, row.image_path) == "done"
    row = analysis_row(item["id"])
    assert row.ocr_terms == [] and row.identifier_hashes == [] and row.search_text == "red"


def test_backfill_cli_is_idempotent_college_scoped_and_prints_no_text(capsys):
    alpha, _ = member("Olive", "alpha")
    beta, _ = member("Bea", "beta")
    items = [report(alpha, title="Alpha one"), report(alpha, title="Alpha two"),
             report(beta, title="Beta one", lat=-30.0, lng=140.0)]
    for item in items:
        upload(alpha if item["college_id"] == 1 else beta, item["id"], png("red"), SENSITIVE_OCR)
    no_photo = report(alpha, title="No photo")
    with Session() as db:  # simulate photos uploaded before this feature existed
        for row in db.scalars(select(ItemImageAnalysis)).all():
            db.delete(row)
        db.commit()

    FakeOcrBackend.text = SENSITIVE_OCR
    assert cli.main(["images", "analyze", "--college", "beta"], session_factory=Session) == 0
    with Session() as db:
        rows = db.scalars(select(ItemImageAnalysis)).all()
        assert [(r.item_id, r.college_id) for r in rows] == [(items[2]["id"], 2)]
    assert cli.main(["images", "analyze"], session_factory=Session) == 0
    assert cli.main(["images", "analyze"], session_factory=Session) == 0  # safe to run twice
    assert cli.main(["images", "analyze", "--missing-only", "--college", "1"], session_factory=Session) == 0
    with Session() as db:
        rows = db.scalars(select(ItemImageAnalysis).order_by(ItemImageAnalysis.item_id)).all()
        assert [r.item_id for r in rows] == [item["id"] for item in items]  # one row each, none for no_photo
        assert all(r.status == "done" for r in rows)
        assert all(r.college_id == db.get(Item, r.item_id).college_id for r in rows)
        hashes = [h for r in rows for h in r.identifier_hashes]
    assert no_photo["id"] not in [r.item_id for r in rows]
    output = capsys.readouterr()
    printed = (output.out + output.err).lower()
    assert "summary: done=1" in printed and "unchanged=2" in printed
    for fragment in FORBIDDEN + ("milton", "thermosteel", *hashes):
        assert fragment not in printed
    assert cli.main(["images", "analyze", "--college", "nope"], session_factory=Session) == 1


def test_backfill_marks_missing_upload_files_as_skipped():
    owner, _ = member("Olive", "alpha")
    item = report(owner)
    saved = upload(owner, item["id"], png("red"), "")
    os.remove(os.path.join(settings.upload_dir, saved["image_path"].rsplit("/", 1)[1]))
    with Session() as db:
        assert vision_store.backfill(db) == [(item["id"], "skipped")]
    row = analysis_row(item["id"])
    assert row.status == "skipped" and row.error_code == "image_missing" and row.colors == {}


# --- Matching, evidence and search -------------------------------------------------------------------

def _match_pair(found_text, lost_text, color="red"):
    finder, _ = member("Finn", "alpha")
    loser, _ = member("Lena", "alpha")
    found = report(finder, title="Steel bottle", category="Bottle")
    lost = report(loser, status="lost", title="Lost flask", category="Bottle", question=None)
    upload(finder, found["id"], png(color), found_text)
    upload(loser, lost["id"], png(color), lost_text)
    return finder, loser, found, lost


def test_analysis_adds_photo_signals_without_changing_the_base_signals():
    # Phase 9 deliberately lets analysis influence the score (Phase 8 kept it informational).
    finder, loser, found, lost = _match_pair(SENSITIVE_OCR, "Milton bottle S/N AB12-CD345678")
    base = ("image", "text", "category", "location", "time")

    def snapshot():
        with Session() as db:
            rows = matches_for(db, db.get(Item, lost["id"]))
            return [(r["item"].id, r["score"], r["signals"], r["weights"], r["confidence"]) for r in rows]

    with_analysis = snapshot()
    api_rows = client.get(f"/api/items/{lost['id']}/matches", headers=auth(loser)).json()
    assert [(r["item"]["id"], r["score"], r["signals"], r["weights"], r["confidence"]) for r in api_rows] == with_analysis
    assert with_analysis[0][2]["color"] == 1.0 and with_analysis[0][2]["ocr"] is not None
    with Session() as db:
        for row in db.scalars(select(ItemImageAnalysis)).all():
            db.delete(row)
        db.commit()
    without = snapshot()
    assert [{k: r[2][k] for k in base} for r in without] == [{k: r[2][k] for k in base} for r in with_analysis]
    assert all(r[2]["ocr"] is None and r[2]["color"] is None and r[2]["attributes"] is None for r in without)
    assert sum(without[0][3].values()) == pytest.approx(1.0) and "ocr" not in without[0][3]


def test_match_evidence_explains_without_revealing_text_or_identifiers():
    finder, loser, found, lost = _match_pair(SENSITIVE_OCR, "Milton bottle S/N AB12-CD345678")
    response = client.get(f"/api/items/{lost['id']}/matches", headers=auth(loser))
    match = next(row for row in response.json() if row["item"]["id"] == found["id"])
    assert match["evidence"] == ["Both photos show the same identifying code", "Strong visual similarity",
                                 "Both photos are mostly red", "Both photos show matching visible text",
                                 "Both items have the same category", "Reported at the same spot",
                                 "Reported within an hour of each other"]
    assert match["exact_identifier_match"] is True and match["item_similarity"] >= 0.9
    text = response.text.lower()
    hashes = analysis_row(found["id"]).identifier_hashes
    for fragment in FORBIDDEN + ("milton", "thermosteel", *hashes):
        assert fragment not in text


def test_match_evidence_needs_finished_analysis_on_both_sides():
    finder, loser, found, lost = _match_pair("Milton", "Milton")
    with Session() as db:
        db.delete(db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == found["id"])))
        db.commit()
    match = client.get(f"/api/items/{lost['id']}/matches", headers=auth(loser)).json()[0]
    # No colour or text evidence without both analyses; vector, category, place and time still explain.
    assert match["evidence"] == ["Strong visual similarity", "Both items have the same category",
                                 "Reported at the same spot", "Reported within an hour of each other"]
    assert match["signals"]["color"] is None


def test_search_uses_safe_photo_terms_and_stays_college_scoped():
    alpha, _ = member("Olive", "alpha")
    alpha_other, _ = member("Mallory", "alpha")
    beta, _ = member("Bea", "beta")
    a_item = report(alpha, title="Bottle near gate")
    b_item = report(beta, title="Bottle near gate", lat=-30.0, lng=140.0)
    upload(alpha, a_item["id"], png("red"), SENSITIVE_OCR)
    upload(beta, b_item["id"], png("red"), SENSITIVE_OCR)

    def ids(token, q):
        response = client.get("/api/items", params={"q": q}, headers=auth(token))
        assert response.status_code == 200
        return [row["id"] for row in response.json()]

    assert ids(alpha_other, "milton") == [a_item["id"]]  # OCR brand word, alpha only
    assert ids(alpha_other, "red bottle") == [a_item["id"]]  # colour + report text
    assert ids(beta, "Milton") == [b_item["id"]]
    assert ids(alpha_other, "gate") == [a_item["id"]]
    hashes = analysis_row(a_item["id"]).identifier_hashes
    for probe in ("AB12-CD345678", "ab12cd345678", hashes[0], "rahul", "9876543210", "21ec042"):
        assert ids(alpha_other, probe) == [], probe
    assert ids(alpha_other, "purple") == []
    assert client.get("/api/items", params={"q": "x" * 101}, headers=auth(alpha)).status_code == 422
