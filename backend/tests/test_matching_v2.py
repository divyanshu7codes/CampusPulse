"""Phase 9 matching: two-group scoring, photo-analysis signals, retrieval, ranking and notification timing.

Deterministic: OCR text comes from FakeOcrBackend, vectors are fixed, and all people,
codes and domains are synthetic (RFC 2606 ``.example``).
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from io import BytesIO
from math import sqrt
from types import SimpleNamespace as NS

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("UPLOAD_DIR", "./test_uploads")

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import cli, matching, notifications
from app.ai import text_vector
from app.config import settings
from app.db import Base, get_db
from app.main import app
from app.matching import (CONTEXT_WEIGHTS, GROUP_WEIGHTS, ITEM_WEIGHTS, LIST_MIN_SCORE, MatchContext, brand_candidates,
                          category_similarity, common_fingerprints, fingerprint_candidates, load_analyses, matches_for,
                          retrieve_candidates, score_candidate, tune_hnsw)
from app.models import College, Item, ItemImageAnalysis, ItemStatus, Notification, User
from app.security import hash_join_code
from app.vision import store as vision_store
from app.vision.ocr import FakeOcrBackend
from app.vision.safety import classify_ocr_text, identifier_hash
from app.vision.similarity import (attribute_similarity, color_similarity, identifier_match, ocr_similarity,
                                   safe_report_words)

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
client = TestClient(app)
PASSWORD = "safe-password-123"
BETA_CODE = "BETA-JOIN-42"
NOW = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)
SERIAL_TEXT = "MILTON Thermosteel 750ml S/N: AB12-CD345678 Call 98765 43210"
FORBIDDEN = ("ab12", "cd345678", "98765", "43210", "milton", "thermosteel", "750ml")
HEX64 = re.compile(r"\b[0-9a-f]{64}\b")


# --- fixtures ------------------------------------------------------------------------------------------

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
                    center_latitude=10.0, center_longitude=20.0),
        ])
        db.commit()
    yield
    if previous is None:
        app.dependency_overrides.pop(get_db, None)
    else:
        app.dependency_overrides[get_db] = previous


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def member(name, college="alpha"):
    body = {"name": name, "password": PASSWORD}
    if college == "alpha":
        body.update(email=f"{name.lower()}@alpha.example", college_id=1)
    else:
        body.update(email=f"{name.lower()}@mail.example", college_id=2, join_code=BETA_CODE)
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 201, response.text
    with Session() as db:
        db.get(User, response.json()["user"]["id"]).email_verified_at = datetime.now(timezone.utc)
        db.commit()
    return response.json()["access_token"], response.json()["user"]


def report(token, status="found", title="Steel bottle", category="Bottle", description="left near the stairs",
           lat=10.0, lng=20.0, when=None):
    body = {"status": status, "title": title, "description": description, "category": category,
            "location_name": "Library", "latitude": lat, "longitude": lng,
            "occurred_at": (when or datetime.now(timezone.utc)).isoformat()}
    response = client.post("/api/items", headers=auth(token), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def png(color="red"):
    stream = BytesIO()
    Image.new("RGB", (24, 24), color).save(stream, format="PNG")
    return stream.getvalue()


def upload(token, item_id, color="red", ocr_text=""):
    FakeOcrBackend.text = ocr_text
    response = client.post(f"/api/items/{item_id}/image", headers=auth(token),
                           files={"image": ("photo.png", png(color), "image/png")})
    assert response.status_code == 200, response.text
    return response.json()


def notes(user_id, kind="MATCH_FOUND"):
    with Session() as db:
        return db.scalar(select(func.count(Notification.id)).where(Notification.recipient_user_id == user_id,
                                                                   Notification.type == kind)) or 0


# --- pure scoring helpers ---------------------------------------------------------------------------------

def item(item_id, title="Steel bottle", category="Bottle", description="", lat=10.0, lng=20.0, when=NOW,
         image=None, provider=None, text=None):
    return NS(id=item_id, college_id=1, title=title, category=category, description=description, latitude=lat,
              longitude=lng, occurred_at=when, image_path=f"/uploads/{item_id:032x}.jpg" if image else None,
              embedding=image, image_embedding_provider=provider,
              text_embedding=text if text is not None else text_vector(f"{title}. {category}. {description}"),
              text_embedding_provider="offline-visual-v1")


def analysis(colors=None, terms=None, hashes=None, labels=None):
    return NS(colors=colors or {}, ocr_terms=terms or [], identifier_hashes=hashes or [],
              attributes={"labels": labels or []}, status="done")


def unit(angle_cos):
    return [angle_cos, sqrt(max(0.0, 1 - angle_cos * angle_cos))]


# 1, 2
def test_final_score_is_the_two_group_formula_and_weights_renormalise_within_groups():
    a = item(1, image=[1.0, 0.0], provider="p")
    b = item(2, image=unit(0.6), provider="p", lat=10.009)  # about 1 km away
    ctx = MatchContext(analyses={1: analysis({"black": 0.8}), 2: analysis({"black": 0.5, "red": 0.3})})
    row = score_candidate(a, b, ctx)
    s = row["signals"]
    item_part = sum(ITEM_WEIGHTS[k] * s[k] for k in ("image", "text", "color")) / sum(ITEM_WEIGHTS[k] for k in ("image", "text", "color"))
    context_part = sum(CONTEXT_WEIGHTS[k] * s[k] for k in CONTEXT_WEIGHTS)
    assert s["ocr"] is None and s["attributes"] is None  # not measurable: excluded, not zero
    assert row["item_similarity"] == pytest.approx(item_part, abs=1e-4)
    assert row["context_similarity"] == pytest.approx(context_part, abs=1e-4)
    assert row["score"] == pytest.approx(0.65 * item_part + 0.35 * context_part, abs=1e-4)
    assert GROUP_WEIGHTS == {"item": 0.65, "context": 0.35}
    w = row["weights"]
    assert sum(w[k] for k in ("image", "text", "color")) == pytest.approx(0.65, abs=1e-3)
    assert sum(w[k] for k in CONTEXT_WEIGHTS) == pytest.approx(0.35, abs=1e-3)
    assert "ocr" not in w and "attributes" not in w and sum(w.values()) == pytest.approx(1.0, abs=1e-3)
    labels = {d["key"]: d["label"] for d in row["signal_details"]}
    assert labels["ocr"] == "Brand/model text" and labels["attributes"] == "Object type"
    assert {g["key"]: g["strength"] for g in row["groups"]}["context"] == "strong"


# 3
def test_other_versus_other_only_half_agrees():
    assert category_similarity("Other", "Other") == 0.5
    assert category_similarity("Electronics", "Electronics") == 1.0
    assert category_similarity("ID & Cards", "Bags") == 0.0


# 4, 5, 6
def test_identifier_exact_match_lifts_item_similarity_and_differences_change_nothing():
    a, b = item(1, image=[1.0, 0.0], provider="p"), item(2, image=[0.0, 1.0], provider="p", title="Blue box")
    plain = score_candidate(a, b, MatchContext(analyses={1: analysis(), 2: analysis()}))
    same = score_candidate(a, b, MatchContext(analyses={1: analysis(hashes=["h1"]), 2: analysis(hashes=["h1", "h2"])}))
    different = score_candidate(a, b, MatchContext(analyses={1: analysis(hashes=["h1"]), 2: analysis(hashes=["h9"])}))
    one_sided = score_candidate(a, b, MatchContext(analyses={1: analysis(hashes=["h1"]), 2: analysis()}))
    assert plain["item_similarity"] < 0.5 and plain["exact_identifier_match"] is False
    assert same["exact_identifier_match"] is True and same["item_similarity"] >= 0.90
    assert same["score"] > plain["score"] and "Both photos show the same identifying code" in same["evidence"]
    for row in (different, one_sided):  # no penalty, no boost
        assert row["exact_identifier_match"] is False
        assert (row["score"], row["item_similarity"]) == (plain["score"], plain["item_similarity"])
        assert "Both photos show the same identifying code" not in row["evidence"]


# 7
def test_fingerprints_shared_by_three_items_are_ignored():
    assert identifier_match(["h1"], ["h1"], common={"h1"}) is False
    assert identifier_match(["h1", "h2"], ["h1", "h2"], common={"h1"}) is True
    owner, _ = member("Olive")
    ids = [report(owner, title=f"Charger {n}")["id"] for n in range(3)]
    for item_id in ids[:2]:
        upload(owner, item_id, ocr_text="S/N: QZ90-XY778812")
    with Session() as db:
        assert common_fingerprints(db, 1) == set()  # two items: still unique enough
    upload(owner, ids[2], ocr_text="S/N: QZ90-XY778812")
    with Session() as db:
        common = common_fingerprints(db, 1)
        assert len(common) == 1 and common_fingerprints(db, 2) == set()
        assert common == {identifier_hash(settings.image_identifier_hash_secret, 1, "QZ90XY778812")}


# 8
def test_part_numbers_are_model_text_not_unique_identifiers():
    result = classify_ocr_text("Dell P/N: 7XK2LM34AB Model No: X200 S/N: QZ90-XY778812 part of kit")
    assert result.identifiers == ["qz90xy778812"]
    assert "7xk2lm34ab" in result.terms and "x200" in result.terms
    assert "of" not in result.terms and "kit" in result.terms


# 9-12
def test_colour_similarity_identical_neighbouring_different_and_background():
    assert color_similarity({"black": 0.6, "red": 0.3}, {"black": 0.6, "red": 0.3}) == 1.0
    assert color_similarity({"navy": 1.0}, {"blue": 1.0}) == pytest.approx(0.7)
    assert color_similarity({"teal": 0.8}, {"green": 0.8}) == pytest.approx(0.5)
    assert color_similarity({"red": 0.9}, {"green": 0.9}) == 0.0
    background = color_similarity({"white": 0.7, "gray": 0.26}, {"white": 0.71, "gray": 0.26})
    assert background == 0.5  # white/gray agreement alone is probably the backdrop
    assert color_similarity({"black": 0.6, "white": 0.4}, {"black": 0.6, "white": 0.4}) == 1.0
    assert color_similarity({}, {"red": 1.0}) is None and color_similarity(None, None) is None
    # Background counts half: the same chromatic agreement scores higher against white than against black.
    assert color_similarity({"red": 0.5, "white": 0.5}, {"red": 0.5}) > color_similarity({"red": 0.5, "black": 0.5}, {"red": 0.5})


# 13-16
def test_ocr_similarity_photo_to_photo_report_text_weighting_and_missing():
    photo = ["milton", "thermosteel", "750ml"]
    both = ocr_similarity(photo, photo, set(), set())
    assert both.score == 1.0 and both.photo_text_match is True
    report_words = safe_report_words("Milton steel bottle", "", "Other")
    cross = ocr_similarity(photo, None, set(), report_words)
    assert cross.score == pytest.approx(0.625) and cross.report_text_match is True and cross.photo_text_match is False
    brand = ocr_similarity(["milton"], ["milton"], set(), set())
    generic = ocr_similarity(["bottle", "steel"], ["bottle", "steel"], set(), set())
    assert brand.score == 1.0 and generic.score == pytest.approx(0.6) and generic.photo_text_match is False
    assert ocr_similarity(None, None, report_words, report_words).score is None  # no photo text at all
    no_brand_report = safe_report_words("Blue bottle", "", "Other")
    assert ocr_similarity(["milton"], None, set(), no_brand_report).score is None  # silence is not a mismatch
    assert ocr_similarity(["milton"], None, set(), safe_report_words("Cello bottle", "", "")).score == 0.0


# 17-19
def test_clip_attributes_need_the_same_provider():
    backpack = {"kind": "object", "label": "backpack", "confidence": 0.8, "provider": "clip:a"}
    leather = {"kind": "material", "label": "leather", "confidence": 0.6, "provider": "clip:a"}
    score, shared = attribute_similarity({"labels": [backpack, leather]}, {"labels": [backpack, leather]})
    assert score == 1.0 and shared == "backpack"
    weak_material = {**leather, "confidence": 0.3}
    assert attribute_similarity({"labels": [backpack, weak_material]}, {"labels": [backpack, leather]}) == (1.0, "backpack")
    other_provider = {**backpack, "provider": "clip:b"}
    assert attribute_similarity({"labels": [backpack]}, {"labels": [other_provider]}) == (None, None)
    assert attribute_similarity({"labels": []}, {"labels": [backpack]}) == (None, None)
    assert attribute_similarity({}, None) == (None, None)


# 20
def test_missing_analysis_leaves_photo_signals_out():
    a, b = item(1, image=[1.0, 0.0], provider="p"), item(2, image=[1.0, 0.0], provider="p")
    row = score_candidate(a, b, MatchContext(analyses={1: analysis({"red": 1.0}, ["milton"])}))
    assert row["signals"]["color"] is None and row["signals"]["attributes"] is None
    assert row["signals"]["ocr"] is None  # photo text on one side, no brand in the other report
    assert set(row["weights"]) == {"image", "text", "category", "location", "time"}


# 21, 22, 28
def test_context_alone_cannot_make_a_high_confidence_match():
    umbrella, bottle = item(1, "Black umbrella", "Other"), item(2, "Steel water bottle", "Other")
    row = score_candidate(umbrella, bottle)
    assert row["confidence"] == "low" and row["score"] < 0.48 and row["notify_eligible"] is False
    calc, buds = item(3, "Calculator", "Electronics"), item(4, "Earphones", "Electronics", lat=10.0027)
    row = score_candidate(calc, buds)
    assert row["confidence"] != "high" and row["notify_eligible"] is False
    # Score above 0.72 but item similarity below 0.60: medium, not high.
    a, b = item(5, "A", "Electronics", text=[1.0, 0.0]), item(6, "B", "Electronics", text=unit(0.58))
    row = score_candidate(a, b)
    assert row["score"] >= 0.72 and row["item_similarity"] < 0.60
    assert row["confidence"] == "medium" and row["notify_eligible"] is False
    # The same pair with an exact identifier match is eligible.
    row = score_candidate(a, b, MatchContext(analyses={5: analysis(hashes=["h"]), 6: analysis(hashes=["h"])}))
    assert row["confidence"] == "high" and row["notify_eligible"] is True


# 23 (unit part; the PostgreSQL behaviour is in test_postgres_tenancy)
def test_hnsw_tuning_only_on_pgvector_0_8_and_never_breaks_retrieval():
    class FakeDb:
        def __init__(self, version):
            self.version, self.statements = version, []
            self.bind = NS(url=f"postgresql://fake/{version}", dialect=NS(name="postgresql"))

        def execute(self, statement, *_args):
            self.statements.append(str(statement))
            return NS(scalar=lambda: self.version)

        def begin_nested(self):
            class Nested:
                def __enter__(self_inner): return self_inner
                def __exit__(self_inner, *exc): return False
            return Nested()

    new, old = FakeDb("0.8.6"), FakeDb("0.7.4")
    assert tune_hnsw(new) is True
    assert any("hnsw.iterative_scan = relaxed_order" in s for s in new.statements)
    assert any("hnsw.ef_search = 100" in s and "SET LOCAL" in s for s in new.statements)
    assert tune_hnsw(old) is False and not any("SET LOCAL" in s for s in old.statements)
    broken = NS(bind=NS(url="postgresql://broken", dialect=NS(name="postgresql")),
                execute=lambda *_: (_ for _ in ()).throw(RuntimeError("no extension")))
    assert tune_hnsw(broken) is False


# 24, 25, 34
def test_fingerprint_and_brand_candidates_are_found_and_college_scoped():
    finder, _ = member("Finn")
    loser, _ = member("Lena")
    beta, _ = member("Bea", "beta")
    found = report(finder, title="Steel bottle")
    upload(finder, found["id"], "red", SERIAL_TEXT)
    lost_serial = report(loser, status="lost", title="Lost flask", category="Other")
    upload(loser, lost_serial["id"], "blue", "S/N: AB12-CD345678")
    lost_brand = report(loser, status="lost", title="My Milton bottle", category="Other", description="")
    beta_found = report(beta, title="Milton bottle", lat=10.0, lng=20.0)
    upload(beta, beta_found["id"], "red", SERIAL_TEXT)
    with Session() as db:  # a forged beta row carrying the alpha fingerprint must still be excluded
        alpha_row = db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == found["id"]))
        beta_row = db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == beta_found["id"]))
        beta_row.identifier_hashes = list(alpha_row.identifier_hashes)
        db.commit()
    with Session() as db:
        source = db.get(Item, lost_serial["id"])
        ctx = MatchContext(analyses=load_analyses(db, 1, [source]), common_fingerprints=common_fingerprints(db, 1))
        assert fingerprint_candidates(db, source, ctx.analyses[source.id], ctx.common_fingerprints, ItemStatus.found) == [found["id"]]
        brand_source = db.get(Item, lost_brand["id"])
        assert brand_candidates(db, brand_source, None, ItemStatus.found) == [found["id"]]  # OCR word on the photo
        found_item = db.get(Item, found["id"])
        found_ctx = load_analyses(db, 1, [found_item])
        assert set(brand_candidates(db, found_item, found_ctx[found_item.id], ItemStatus.lost)) == {lost_brand["id"]}
        for source_item in (source, brand_source, found_item):
            assert all(c.college_id == 1 for c in retrieve_candidates(db, source_item))
            assert beta_found["id"] not in [c.id for c in retrieve_candidates(db, source_item)]
        beta_item = db.get(Item, beta_found["id"])
        assert all(c.college_id == 2 for c in retrieve_candidates(db, beta_item))


# 26, 27
def test_ranking_is_deterministic_and_the_listing_threshold_holds():
    loser, _ = member("Lena")
    finder, _ = member("Finn")
    when = datetime.now(timezone.utc)
    source = report(loser, status="lost", title="Black wallet", category="Other", description="leather wallet", when=when)
    far = report(finder, title="Black wallet", category="Other", description="leather wallet", lat=10.01, when=when)
    tie_a = report(finder, title="Black wallet", category="Other", description="leather wallet", when=when)
    tie_b = report(finder, title="Black wallet", category="Other", description="leather wallet", when=when)
    unrelated = report(finder, title="Physics textbook", category="Books", description="hardcover",
                       lat=12.0, lng=22.0, when=when - timedelta(days=60))
    with Session() as db:
        rows = matches_for(db, db.get(Item, source["id"]))
    ids = [row["item"].id for row in rows]
    assert ids[:3] == sorted([tie_a["id"], tie_b["id"]]) + [far["id"]]
    assert rows[0]["score"] == rows[1]["score"] and rows[1]["distance_meters"] == rows[0]["distance_meters"]
    assert unrelated["id"] not in ids and all(row["score"] >= LIST_MIN_SCORE for row in rows)
    with Session() as db:
        low = score_candidate(db.get(Item, source["id"]), db.get(Item, unrelated["id"]))
    assert low["score"] < LIST_MIN_SCORE


# 29
def test_context_only_reports_do_not_notify():
    first, first_user = member("Asha")
    second, _ = member("Ravi")
    report(first, status="lost", title="Calculator", category="Electronics", description="")
    report(second, title="Earphones", category="Electronics", description="")
    assert notes(first_user["id"]) == 0


# 30, 31, 33
def test_upload_waits_for_analysis_then_notifies_exactly_once(monkeypatch):
    loser, loser_user = member("Lena")
    finder, _ = member("Finn")
    lost = report(loser, status="lost", title="Lost flask", category="Bottle")
    upload(loser, lost["id"], "red", "S/N: AB12-CD345678")
    found = report(finder, title="Plain box", category="Bottle", description="cardboard")
    assert notes(loser_user["id"]) == 0  # text and context alone are not enough
    queued = []
    monkeypatch.setattr(vision_store, "analyze_in_background", lambda *args: queued.append(args))
    saved = upload(finder, found["id"], "red", SERIAL_TEXT)
    with Session() as db:
        row = db.scalar(select(ItemImageAnalysis).where(ItemImageAnalysis.item_id == found["id"]))
        assert row.status == "pending" and len(queued) == 1
        found_item = db.get(Item, found["id"])
        # With the new photo's vector the pair is already eligible, so only the pending guard holds it back.
        eligible = [r for r in matching.matches_for(db, found_item) if r["item"].id == lost["id"] and r["notify_eligible"]]
        assert eligible
        assert notifications.notify_matches_for_new_item(db, found_item) == 0  # still pending
    assert notes(loser_user["id"]) == 0
    monkeypatch.undo()
    with Session() as db:
        vision_store.analyze_in_background(db, found["id"], 1, saved["image_path"])
    assert notes(loser_user["id"]) == 1
    with Session() as db:  # repeated analysis or matching never notifies the same pair twice
        vision_store.analyze_in_background(db, found["id"], 1, saved["image_path"])
        notifications.notify_matches_for_new_item(db, db.get(Item, found["id"]))
    assert notes(loser_user["id"]) == 1


def test_failed_analysis_still_runs_matching_once(monkeypatch):
    loser, loser_user = member("Lena")
    finder, _ = member("Finn")
    lost = report(loser, status="lost", title="Steel bottle", category="Bottle")
    upload(loser, lost["id"], "red")
    found = report(finder, title="Steel bottle", category="Bottle")
    assert notes(loser_user["id"]) == 1  # strong text-only match notified at creation (no photo yet)
    monkeypatch.setattr("app.vision.intelligence.dominant_colors", lambda _c: (_ for _ in ()).throw(OSError("bad")))
    upload(finder, found["id"], "red")
    with Session() as db:
        assert db.scalar(select(ItemImageAnalysis.status).where(ItemImageAnalysis.item_id == found["id"])) == "failed"
    assert notes(loser_user["id"]) == 1  # matching ran again after the failure; the pair key prevented a duplicate


# 32
def test_backfill_notifies_only_with_the_notify_flag(capsys):
    loser, loser_user = member("Lena")
    finder, _ = member("Finn")
    lost = report(loser, status="lost", title="Lost flask", category="Bottle")
    upload(loser, lost["id"], "red", "S/N: AB12-CD345678")
    found = report(finder, title="Plain box", category="Other", description="")
    upload(finder, found["id"], "red", SERIAL_TEXT)
    with Session() as db:
        db.query(Notification).delete()
        db.commit()
    FakeOcrBackend.text = SERIAL_TEXT
    assert cli.main(["images", "analyze"], session_factory=Session) == 0
    assert notes(loser_user["id"]) == 0
    assert cli.main(["images", "analyze", "--notify"], session_factory=Session) == 0
    assert notes(loser_user["id"]) == 1
    assert cli.main(["images", "analyze", "--notify"], session_factory=Session) == 0
    assert notes(loser_user["id"]) == 1
    printed = capsys.readouterr().out.lower()
    assert not HEX64.search(printed) and not any(f in printed for f in FORBIDDEN)


# 35
def test_match_responses_and_notifications_never_leak_text_or_fingerprints():
    loser, loser_user = member("Lena")
    finder, _ = member("Finn")
    lost = report(loser, status="lost", title="Lost flask", category="Bottle", description="")
    upload(loser, lost["id"], "red", SERIAL_TEXT)
    found = report(finder, title="Steel thing", category="Bottle", description="")
    upload(finder, found["id"], "red", SERIAL_TEXT)
    response = client.get(f"/api/items/{lost['id']}/matches", headers=auth(loser))
    body = response.text.lower()
    match = response.json()[0]
    assert match["exact_identifier_match"] is True and "Both photos show matching visible text" in match["evidence"]
    assert not HEX64.search(body) and "identifier_hashes" not in body and "ocr_terms" not in body
    for fragment in FORBIDDEN:
        assert fragment not in body
    with Session() as db:
        messages = " ".join(f"{n.title} {n.message}" for n in db.scalars(select(Notification)).all()).lower()
    assert messages and not HEX64.search(messages) and not any(f in messages for f in FORBIDDEN)
    assert "%" not in messages and str(match["score"]) not in messages
