"""PostgreSQL/PostGIS/pgvector tenancy checks.

Skipped unless TEST_POSTGRES_ADMIN_URL is set, e.g.
    postgresql+psycopg://campus:<password>@localhost:5432/postgres

Each run creates a throwaway database named ``campuspulse_test_<random>`` and
drops only that database afterwards. It never connects to or changes the
application database.
"""
import os
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from PIL import Image
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.config import settings

ADMIN_URL = os.environ.get("TEST_POSTGRES_ADMIN_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="TEST_POSTGRES_ADMIN_URL not set")
TEST_PREFIX = "campuspulse_test_"


@pytest.fixture
def pg_url(monkeypatch):
    name = f"{TEST_PREFIX}{uuid4().hex[:12]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setattr(settings, "database_url", url)
    try:
        yield url
    finally:
        assert name.startswith(TEST_PREFIX)  # never drop anything but the disposable test database
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _alembic(url):
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
    return config


def _mark_verified(session_factory, user_id):
    """Test-only setup: campus features require a verified email (the real path is the emailed link)."""
    from app.models import User
    with session_factory() as db:
        db.get(User, user_id).email_verified_at = datetime.now(timezone.utc)
        db.commit()


def _vector(seed: float) -> str:
    return "[" + ",".join(str(seed) for _ in range(512)) + "]"


def test_postgres_0006_backfill_constraints_and_data_preservation(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,name,email,password_hash,is_admin,created_at) VALUES "
                                "(1,'Owner','o@example.test','x',false,now()),(2,'Claimant','c@example.test','x',false,now())"))
        connection.execute(text(
            "INSERT INTO items (id,owner_id,status,title,description,category,location_name,latitude,longitude,location,occurred_at,"
            "image_path,image_metadata,embedding,text_embedding,image_embedding_provider,text_embedding_provider,created_at) VALUES "
            "(1,1,'found','Wallet','','Other','Library',28.6,77.2,ST_SetSRID(ST_MakePoint(77.2,28.6),4326)::geography,now(),"
            f"'/uploads/a.jpg','{{}}',CAST('{_vector(0.1)}' AS vector),CAST('{_vector(0.2)}' AS vector),'offline-visual-v1','offline-visual-v1',now())"))
        connection.execute(text("INSERT INTO claims (id,item_id,claimant_id,message,status,created_at,verification_passed,reviewed_by_id,reviewed_at) "
                                "VALUES (1,1,2,'mine','approved',now(),true,1,now())"))
        before = connection.execute(text("SELECT embedding::text, text_embedding::text, ST_AsText(location::geometry), image_path, status::text FROM items")).one()
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        assert connection.execute(text("SELECT slug, membership_policy FROM colleges")).all() == [("default", "closed")]
        for table in ("users", "items", "claims"):
            assert connection.execute(text(f"SELECT COUNT(*) FROM {table} WHERE college_id IS NULL")).scalar_one() == 0
        after = connection.execute(text("SELECT embedding::text, text_embedding::text, ST_AsText(location::geometry), image_path, status::text FROM items")).one()
        assert after == before
        indexes = {ix["name"] for ix in inspect(connection).get_indexes("items")}
        assert {"ix_items_embedding_hnsw", "ix_items_text_embedding_hnsw", "ix_items_location", "ix_items_college_id_status"} <= indexes
        connection.execute(text("INSERT INTO colleges (slug,name,membership_policy,allowed_email_domains,center_latitude,center_longitude,is_active,created_at) "
                                "VALUES ('other','Other College','closed','[]',0,0,true,now())"))
    # A claim row that mixes colleges is rejected by the composite foreign keys.
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            other = connection.execute(text("SELECT id FROM colleges WHERE slug='other'")).scalar_one()
            connection.execute(text("INSERT INTO claims (item_id,claimant_id,college_id,message,status,created_at) "
                                    "VALUES (1,2,:c,'forged','pending',now())"), {"c": other})
    engine.dispose()


def test_postgres_vector_and_spatial_matching_is_college_scoped(pg_url):
    command.upgrade(_alembic(pg_url), "head")
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.main import app
    from app.models import College
    from app.security import hash_join_code

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        db.add_all([College(slug="alpha", name="Alpha", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("ALPHA-CODE"), center_latitude=28.6, center_longitude=77.2),
                    College(slug="beta", name="Beta", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("BETA-CODE"), center_latitude=28.6, center_longitude=77.2)])
        db.commit()
        ids = {c.slug: c.id for c in db.query(College).all()}

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(name, slug):
            response = client.post("/api/auth/register", json={"name": name, "email": f"{name}@mail.example", "password": "safe-password-123",
                                                                "college_id": ids[slug], "join_code": f"{slug.upper()}-CODE"})
            assert response.status_code == 201, response.text
            _mark_verified(Session, response.json()["user"]["id"])
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        stream = BytesIO(); Image.new("RGB", (24, 24), "silver").save(stream, format="PNG")
        photo = stream.getvalue()

        def item(headers, status):
            body = {"status": status, "title": "Silver laptop", "description": "metal laptop", "category": "Electronics",
                    "location_name": "Library", "latitude": 28.6, "longitude": 77.2, "occurred_at": datetime.now(timezone.utc).isoformat()}
            created = client.post("/api/items", headers=headers, json=body)
            assert created.status_code == 201, created.text
            assert client.post(f"/api/items/{created.json()['id']}/image", headers=headers,
                               files={"image": ("p.png", photo, "image/png")}).status_code == 200
            return created.json()

        alpha, beta = member("alpha-user", "alpha"), member("beta-user", "beta")
        alpha_lost = item(alpha, "lost")
        alpha_found = item(alpha, "found")
        beta_found = item(beta, "found")  # identical photo, text and location, different college

        matches = client.get(f"/api/items/{alpha_lost['id']}/matches", headers=alpha)
        assert matches.status_code == 200, matches.text
        ids_found = [match["item"]["id"] for match in matches.json()]
        assert alpha_found["id"] in ids_found and beta_found["id"] not in ids_found
        assert matches.json()[0]["signals"]["image"] is not None  # pgvector path was used
        assert client.get(f"/api/items/{alpha_lost['id']}/matches", headers=beta).status_code == 404
        assert {i["id"] for i in client.get("/api/items", headers=beta).json()} == {beta_found["id"]}
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def test_postgres_notifications_flow_dedupe_and_isolation(pg_url):
    command.upgrade(_alembic(pg_url), "head")
    from fastapi.testclient import TestClient
    from app import notifications as service
    from app.db import get_db
    from app.main import app
    from app.models import College, Item, Notification, NotificationType, User
    from app.security import hash_join_code

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        db.add_all([College(slug="alpha", name="Alpha", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("ALPHA-CODE"), center_latitude=28.6, center_longitude=77.2),
                    College(slug="beta", name="Beta", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("BETA-CODE"), center_latitude=28.6, center_longitude=77.2)])
        db.commit()
        ids = {c.slug: c.id for c in db.query(College).all()}

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(name, slug):
            response = client.post("/api/auth/register", json={"name": name, "email": f"{name}@mail.example", "password": "safe-password-123",
                                                                "college_id": ids[slug], "join_code": f"{slug.upper()}-CODE"})
            assert response.status_code == 201, response.text
            _mark_verified(Session, response.json()["user"]["id"])
            return {"Authorization": f"Bearer {response.json()['access_token']}"}, response.json()["user"]

        def item(headers, status, **extra):
            body = {"status": status, "title": "Silver laptop", "description": "metal laptop", "category": "Electronics",
                    "location_name": "Library", "latitude": 28.6, "longitude": 77.2, "occurred_at": datetime.now(timezone.utc).isoformat(), **extra}
            created = client.post("/api/items", headers=headers, json=body)
            assert created.status_code == 201, created.text
            return created.json()

        loser, loser_user = member("pg-loser", "alpha")
        finder, finder_user = member("pg-finder", "alpha")
        outsider, outsider_user = member("pg-outsider", "beta")
        lost = item(loser, "lost")
        found = item(finder, "found", verification_question="Sticker colour?", verification_answer="red")
        item(outsider, "found")  # identical report in another college: must not notify alpha users

        assert [n["type"] for n in client.get("/api/notifications", headers=loser).json()] == ["MATCH_FOUND"]
        claim = client.post(f"/api/items/{found['id']}/claims", headers=loser, json={"message": "It is mine", "verification_answer": "red"})
        assert claim.status_code == 201
        assert client.get("/api/notifications/unread-count", headers=finder).json() == {"count": 1}
        assert client.patch(f"/api/claims/{claim.json()['id']}", headers=finder, json={"status": "approved"}).status_code == 200
        assert {n["type"] for n in client.get("/api/notifications", headers=loser).json()} == {"MATCH_FOUND", "CLAIM_APPROVED"}
        assert client.get("/api/notifications", headers=outsider).json() == []
        note_id = client.get("/api/notifications", headers=loser).json()[0]["id"]
        assert client.patch(f"/api/notifications/{note_id}/read", headers=outsider).status_code == 404
        assert client.post("/api/notifications/read-all", headers=loser, json={}).json()["updated"] == 2

        with Session() as db:
            recipient, db_item = db.get(User, loser_user["id"]), db.get(Item, found["id"])
            assert service.create_notification(db, recipient=recipient, type=NotificationType.MATCH_FOUND, item=db_item,
                                               dedupe_key=f"match:{lost['id']}:{found['id']}", title="t", message="m") is False  # ON CONFLICT
            db.commit()
            db.add(Notification(college_id=ids["beta"], recipient_user_id=outsider_user["id"], type="MATCH_FOUND", title="t",
                                message="m", related_item_id=found["id"], dedupe_key="forged"))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
            assert db.query(Notification).count() == 3  # MATCH_FOUND, CLAIM_SUBMITTED, CLAIM_APPROVED
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def test_postgres_email_verification_partial_index_and_flow(pg_url):
    command.upgrade(_alembic(pg_url), "head")
    import re
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.email import MEMORY_OUTBOX
    from app.main import app
    from app.models import College, EmailVerificationToken
    from app.security import hash_join_code

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        db.add_all([College(slug="alpha", name="Alpha", membership_policy="email_domain", allowed_email_domains=["alpha.example"],
                            center_latitude=28.6, center_longitude=77.2),
                    College(slug="beta", name="Beta", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("BETA-CODE"), center_latitude=28.6, center_longitude=77.2)])
        db.commit()
        ids = {c.slug: c.id for c in db.query(College).all()}

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    MEMORY_OUTBOX.clear()
    try:
        registered = client.post("/api/auth/register", json={"name": "Student", "email": "Student@ALPHA.example", "password": "safe-password-123",
                                                              "college_id": ids["alpha"]})
        assert registered.status_code == 201 and registered.json()["user"]["email_verified"] is False
        headers = {"Authorization": f"Bearer {registered.json()['access_token']}"}
        user_id = registered.json()["user"]["id"]
        assert client.get("/api/items", headers=headers).status_code == 403
        assert client.post("/api/auth/verify-email/send", headers=headers).status_code == 429
        token = re.search(r"#token=([A-Za-z0-9_-]+)", MEMORY_OUTBOX[-1].text).group(1)

        with Session() as db:  # partial unique index: a second active token is rejected on PostgreSQL
            now = datetime.now(timezone.utc)
            db.add(EmailVerificationToken(user_id=user_id, college_id=ids["alpha"], email="student@alpha.example",
                                          token_hash="f" * 64, created_at=now, expires_at=now))
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
            db.add(EmailVerificationToken(user_id=user_id, college_id=ids["beta"], email="student@alpha.example",
                                          token_hash="e" * 64, created_at=now, expires_at=now, revoked_at=now))
            with pytest.raises(IntegrityError):  # cross-college token row
                db.commit()
            db.rollback()
            stored = db.scalar(select(EmailVerificationToken.token_hash).where(EmailVerificationToken.user_id == user_id))
            assert token not in stored

        assert client.post("/api/auth/verify-email/confirm", json={"token": token}).json() == {"verified": True}
        assert client.post("/api/auth/verify-email/confirm", json={"token": token}).status_code == 400
        assert client.get("/api/auth/me", headers=headers).json()["email_verified"] is True
        assert client.get("/api/items", headers=headers).status_code == 200
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def test_postgres_image_analysis_constraints_flow_and_scoped_search(pg_url):
    command.upgrade(_alembic(pg_url), "head")
    from fastapi.testclient import TestClient
    from app.db import get_db
    from app.main import app
    from app.models import College, ItemImageAnalysis
    from app.security import hash_join_code
    from app.vision.ocr import FakeOcrBackend

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        db.add_all([College(slug="alpha", name="Alpha", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("ALPHA-CODE"), center_latitude=28.6, center_longitude=77.2),
                    College(slug="beta", name="Beta", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("BETA-CODE"), center_latitude=28.6, center_longitude=77.2)])
        db.commit()
        ids = {c.slug: c.id for c in db.query(College).all()}

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(email, slug, code):
            response = client.post("/api/auth/register", json={"name": "Member", "email": email, "password": "safe-password-123",
                                                               "college_id": ids[slug], "join_code": code})
            assert response.status_code == 201, response.text
            _mark_verified(Session, response.json()["user"]["id"])
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        alpha, beta = member("a@alpha.example", "alpha", "ALPHA-CODE"), member("b@beta.example", "beta", "BETA-CODE")
        items = {}
        for name, headers in (("alpha", alpha), ("beta", beta)):
            body = {"status": "found", "title": "Bottle", "description": "", "category": "Bottle", "location_name": "Gate",
                    "latitude": 28.6, "longitude": 77.2, "occurred_at": datetime.now(timezone.utc).isoformat()}
            items[name] = client.post("/api/items", headers=headers, json=body).json()["id"]
            stream = BytesIO(); Image.new("RGB", (24, 24), "red").save(stream, format="PNG")
            FakeOcrBackend.text = "MILTON 750ml S/N: AB12-CD345678 Call 9876543210"
            assert client.post(f"/api/items/{items[name]}/image", headers=headers,
                               files={"image": ("p.png", stream.getvalue(), "image/png")}).status_code == 200
        FakeOcrBackend.text = ""

        with Session() as db:
            rows = {row.item_id: row for row in db.scalars(select(ItemImageAnalysis)).all()}
            assert len(rows) == 2 and all(row.status == "done" for row in rows.values())
            alpha_row = rows[items["alpha"]]
            assert alpha_row.ocr_terms == ["milton", "750ml"] and alpha_row.sensitive_text_detected is True
            assert len(alpha_row.identifier_hashes) == 1
            assert rows[items["alpha"]].identifier_hashes != rows[items["beta"]].identifier_hashes  # college-scoped HMAC
            raw = db.execute(text("SELECT row_to_json(a)::text FROM item_image_analyses a")).scalars().all()
            assert not any("9876543210" in r or "ab12" in r.lower() for r in raw)
        with pytest.raises(IntegrityError):  # second row for the same item
            with engine.begin() as connection:
                connection.execute(text("INSERT INTO item_image_analyses (item_id,college_id,image_path,analyzer_version,status,colors,"
                                        "attributes,ocr_terms,identifier_hashes,sensitive_text_detected,search_text,created_at,updated_at) "
                                        "VALUES (:i,:c,'/uploads/x.jpg','v','done','{}','{}','[]','[]',false,'',now(),now())"),
                                   {"i": items["alpha"], "c": ids["alpha"]})
        with pytest.raises(IntegrityError):  # analysis row claiming another college's item
            with engine.begin() as connection:
                connection.execute(text("DELETE FROM item_image_analyses WHERE item_id = :i"), {"i": items["alpha"]})
                connection.execute(text("INSERT INTO item_image_analyses (item_id,college_id,image_path,analyzer_version,status,colors,"
                                        "attributes,ocr_terms,identifier_hashes,sensitive_text_detected,search_text,created_at,updated_at) "
                                        "VALUES (:i,:c,'/uploads/x.jpg','v','done','{}','{}','[]','[]',false,'',now(),now())"),
                                   {"i": items["alpha"], "c": ids["beta"]})
        with pytest.raises(IntegrityError):  # unknown status
            with engine.begin() as connection:
                connection.execute(text("UPDATE item_image_analyses SET status = 'bogus' WHERE item_id = :i"), {"i": items["beta"]})

        found = client.get("/api/items", params={"q": "milton"}, headers=alpha).json()
        assert [row["id"] for row in found] == [items["alpha"]]
        assert client.get("/api/items", params={"q": "ab12cd345678"}, headers=alpha).json() == []
        analysis = client.get(f"/api/items/{items['alpha']}/image-analysis", headers=alpha)
        assert analysis.status_code == 200 and analysis.json()["identifier_count"] == 1
        assert client.get(f"/api/items/{items['alpha']}/image-analysis", headers=beta).status_code == 404
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def test_postgres_iterative_hnsw_finds_filtered_neighbours_and_evidence_candidates(pg_url):
    """Phase 9 retrieval on PostgreSQL: iterative HNSW scans, fingerprint (jsonb ?|) and brand-word candidates."""
    command.upgrade(_alembic(pg_url), "head")
    import random
    from fastapi.testclient import TestClient
    from app import matching
    from app.db import get_db
    from app.main import app
    from app.models import College, Item, ItemImageAnalysis, ItemStatus
    from app.security import hash_join_code
    from app.vision.ocr import FakeOcrBackend

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    rng = random.Random(9)
    query_vector = [rng.uniform(-1, 1) for _ in range(512)]

    def near(scale):
        return "[" + ",".join(str(v + rng.uniform(-scale, scale)) for v in query_vector) + "]"

    with engine.begin() as connection:
        connection.execute(text("INSERT INTO colleges (id,slug,name,membership_policy,allowed_email_domains,center_latitude,center_longitude,is_active,created_at) "
                                "VALUES (1,'alpha','Alpha','closed','[]',28.6,77.2,true,now()),(2,'beta','Beta','closed','[]',28.6,77.2,true,now())"))
        connection.execute(text("INSERT INTO users (id,college_id,name,email,password_hash,is_admin,created_at) VALUES "
                                "(1,1,'A','a@alpha.example','x',false,now()),(2,2,'B','b@beta.example','x',false,now())"))
        for table in ("colleges", "users"):  # explicit ids above: move the sequences past them
            connection.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), (SELECT max(id) FROM {table}))"))
        insert = text("INSERT INTO items (college_id,owner_id,status,title,description,category,location_name,latitude,longitude,occurred_at,"
                      "image_metadata,embedding,image_embedding_provider,created_at) VALUES "
                      "(:c,:o,CAST(:s AS itemstatus),:t,'','Other','Gate',28.6,77.2,now(),'{}',CAST(:v AS vector),'p',now()) RETURNING id")
        source_id = connection.execute(insert, {"c": 1, "o": 1, "s": "lost", "t": "source", "v": near(0)}).scalar_one()
        target_id = connection.execute(insert, {"c": 1, "o": 1, "s": "found", "t": "target", "v": near(0.6)}).scalar_one()
        for n in range(300):  # closer neighbours, all in the other college
            connection.execute(insert, {"c": 2, "o": 2, "s": "found", "t": f"noise {n}", "v": near(0.05)})
        connection.execute(text("ANALYZE items"))

    def neighbours(tuned):
        with Session() as db:
            db.execute(text("SET LOCAL enable_seqscan = off"))
            db.execute(text("SET LOCAL enable_bitmapscan = off"))
            db.execute(text("SET LOCAL enable_sort = off"))
            applied = matching.tune_hnsw(db) if tuned else False
            item = db.get(Item, source_id)
            plan = " ".join(db.execute(text(
                "EXPLAIN SELECT id FROM items WHERE college_id = 1 AND status = 'found' AND id <> :i AND embedding IS NOT NULL "
                "AND image_embedding_provider = 'p' ORDER BY embedding <=> (SELECT embedding FROM items WHERE id = :i) LIMIT 100"),
                {"i": source_id}).scalars().all())
            ids = matching.vector_neighbours(db, item, "embedding", "image_embedding_provider", item.embedding, "p", ItemStatus.found)
            db.rollback()
            return applied, plan, ids

    applied, plan, plain_ids = neighbours(tuned=False)
    assert "ix_items_embedding_hnsw" in plan  # the HNSW index really is in use
    assert target_id not in plain_ids          # pre-Phase 9 behaviour: filtered away after ~40 global neighbours
    applied, plan, tuned_ids = neighbours(tuned=True)
    assert applied is True and target_id in tuned_ids and set(tuned_ids) == {target_id}

    # Fingerprint and brand-word candidates through the real upload flow (jsonb ?| on PostgreSQL).
    with Session() as db:
        db.add_all([College(slug="gamma", name="Gamma", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("GAMMA-CODE"), center_latitude=28.6, center_longitude=77.2),
                    College(slug="delta", name="Delta", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("DELTA-CODE"), center_latitude=28.6, center_longitude=77.2)])
        db.commit()
        ids = {c.slug: c.id for c in db.query(College).all()}

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(email, slug, code):
            response = client.post("/api/auth/register", json={"name": "Member", "email": email, "password": "safe-password-123",
                                                               "college_id": ids[slug], "join_code": code})
            assert response.status_code == 201, response.text
            _mark_verified(Session, response.json()["user"]["id"])
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        def post(headers, status, title, category="Other"):
            body = {"status": status, "title": title, "description": "", "category": category, "location_name": "Gate",
                    "latitude": 28.6, "longitude": 77.2, "occurred_at": datetime.now(timezone.utc).isoformat()}
            return client.post("/api/items", headers=headers, json=body).json()["id"]

        def photo(headers, item_id, color, ocr):
            stream = BytesIO(); Image.new("RGB", (24, 24), color).save(stream, format="PNG")
            FakeOcrBackend.text = ocr
            assert client.post(f"/api/items/{item_id}/image", headers=headers,
                               files={"image": ("p.png", stream.getvalue(), "image/png")}).status_code == 200

        gamma_finder, gamma_loser = member("f@gamma.example", "gamma", "GAMMA-CODE"), member("l@gamma.example", "gamma", "GAMMA-CODE")
        delta = member("d@delta.example", "delta", "DELTA-CODE")
        found = post(gamma_finder, "found", "Plain box")
        photo(gamma_finder, found, "red", "MILTON 750ml S/N: AB12-CD345678")
        lost_serial = post(gamma_loser, "lost", "Lost thing")
        photo(gamma_loser, lost_serial, "blue", "S/N: AB12-CD345678")
        lost_brand = post(gamma_loser, "lost", "My Milton bottle")
        delta_found = post(delta, "found", "Milton bottle")
        photo(delta, delta_found, "red", "MILTON 750ml S/N: AB12-CD345678")
        FakeOcrBackend.text = ""
        with Session() as db:
            source = db.get(Item, lost_serial)
            analyses = matching.load_analyses(db, ids["gamma"], [source])
            assert matching.fingerprint_candidates(db, source, analyses[source.id], set(), ItemStatus.found) == [found]
            brand_source = db.get(Item, lost_brand)
            assert matching.brand_candidates(db, brand_source, None, ItemStatus.found) == [found]
            for item_id in (lost_serial, lost_brand):
                candidates = matching.retrieve_candidates(db, db.get(Item, item_id))
                assert found in [c.id for c in candidates] and all(c.college_id == ids["gamma"] for c in candidates)
            rows = matching.matches_for(db, source)
            assert rows[0]["item"].id == found and rows[0]["exact_identifier_match"] is True
            raw = db.execute(text("SELECT row_to_json(a)::text FROM item_image_analyses a")).scalars().all()
            assert not any("ab12" in r.lower() for r in raw)
        response = client.get(f"/api/items/{lost_serial}/matches", headers=gamma_loser)
        assert response.status_code == 200 and "ab12" not in response.text.lower()
        assert not re.search(r"\b[0-9a-f]{64}\b", response.text)
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()


def test_postgres_admin_audit_log_is_append_only_scoped_and_reversible(pg_url, monkeypatch):
    config = _alembic(pg_url)
    command.upgrade(config, "head")
    import re
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import DBAPIError
    from app.db import get_db
    from app.email import MEMORY_OUTBOX
    from app.main import app
    from app.models import AdminAuditEvent, College, User
    from app.security import hash_join_code

    monkeypatch.setattr(settings, "admin_email", "root@alpha.example")
    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        db.add_all([College(slug="alpha", name="Alpha", membership_policy="email_domain", allowed_email_domains=["alpha.example"],
                            center_latitude=28.6, center_longitude=77.2),
                    College(slug="beta", name="Beta", membership_policy="join_code", allowed_email_domains=[],
                            join_code_hash=hash_join_code("BETA-CODE"), center_latitude=28.6, center_longitude=77.2)])
        db.commit()
        ids = {c.slug: c.id for c in db.query(College).all()}

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    MEMORY_OUTBOX.clear()

    def member(email, college, code=None):
        body = {"name": "Member", "email": email, "password": "safe-password-123", "college_id": ids[college]}
        if code:
            body["join_code"] = code
        response = client.post("/api/auth/register", json=body)
        assert response.status_code == 201, response.text
        _mark_verified(Session, response.json()["user"]["id"])
        return {"Authorization": f"Bearer {response.json()['access_token']}"}, response.json()["user"]["id"]

    try:
        registered = client.post("/api/auth/register", json={"name": "Root", "email": "root@alpha.example",
                                                              "password": "safe-password-123", "college_id": ids["alpha"]})
        root = {"Authorization": f"Bearer {registered.json()['access_token']}"}
        assert registered.json()["user"]["is_admin"] is False
        assert client.get("/api/admin/audit", headers=root).status_code == 403
        token = re.search(r"#token=([A-Za-z0-9_-]+)", MEMORY_OUTBOX[-1].text).group(1)
        assert client.post("/api/auth/verify-email/confirm", json={"token": token}).json() == {"verified": True}

        owner, _ = member("owner@alpha.example", "alpha")
        claimants = [member(f"c{i}@alpha.example", "alpha")[0] for i in range(2)]
        beta_admin, beta_admin_id = member("admin@beta.example", "beta", "BETA-CODE")
        with Session() as db:
            db.get(User, beta_admin_id).is_admin = True
            db.commit()
        item = client.post("/api/items", headers=owner, json={
            "status": "found", "title": "Silver laptop", "description": "", "category": "Electronics", "location_name": "Library",
            "latitude": 28.6, "longitude": 77.2, "occurred_at": datetime.now(timezone.utc).isoformat()}).json()["id"]
        claims = [client.post(f"/api/items/{item}/claims", headers=h, json={"message": "This laptop is mine"}).json()["id"]
                  for h in claimants]
        assert client.patch(f"/api/claims/{claims[0]}", headers=root, json={"status": "approved"}).status_code == 200

        rows = client.get("/api/admin/audit", headers=root).json()
        assert [(r["action"], r["target_id"]) for r in rows] == [
            ("claim.auto_reject", claims[1]), ("claim.approve", claims[0]), ("admin.auto_grant", rows[2]["target_id"])]
        assert client.get("/api/admin/audit", headers=beta_admin, params={"college_id": ids["alpha"]}).json() == []

        with engine.connect() as connection:
            for statement in ("UPDATE admin_audit_events SET action = 'admin.revoke'", "DELETE FROM admin_audit_events"):
                with pytest.raises(DBAPIError, match="append-only"):
                    with connection.begin():
                        connection.execute(text(statement))
            with pytest.raises(IntegrityError):  # an Alpha actor recorded in Beta
                with connection.begin():
                    connection.execute(text(
                        "INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, created_at) "
                        "VALUES (:college, 'user', :actor, 'claim.reject', 'claim', now())"),
                        {"college": ids["beta"], "actor": rows[1]["actor_id"]})
        with Session() as db:
            assert db.query(AdminAuditEvent).count() == 3
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()

    command.downgrade(config, "20261004_0009")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert "admin_audit_events" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT COUNT(*) FROM pg_proc WHERE proname = 'admin_audit_events_append_only'")).scalar_one() == 0
        assert connection.execute(text("SELECT COUNT(*) FROM claims")).scalar_one() == 2
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'admin_audit_events_no_update_delete'")).scalar_one() == 1
    engine.dispose()


def test_postgres_0011_user_status_suspension_and_constraint_swap(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "20261005_0010")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO colleges (slug,name,membership_policy,allowed_email_domains,center_latitude,"
                                "center_longitude,is_active,created_at) VALUES ('alpha','Alpha','email_domain',"
                                "CAST(:domains AS json),28.6,77.2,true,now())"), {"domains": '["alpha.example"]'})
        college_id = connection.execute(text("SELECT id FROM colleges WHERE slug = 'alpha'")).scalar_one()
        user_id = connection.execute(text("INSERT INTO users (college_id,name,email,password_hash,is_admin,created_at) VALUES "
                                          "(:college,'Old','old@alpha.example','x',false,now()) RETURNING id"),
                                     {"college": college_id}).scalar_one()
        connection.execute(text("INSERT INTO admin_audit_events (college_id,actor_type,actor_id,action,target_type,target_id,created_at) "
                                "VALUES (:college,'cli',NULL,'admin.grant','user',:user,now())"), {"college": college_id, "user": user_id})
    engine.dispose()
    command.upgrade(config, "head")

    from fastapi.testclient import TestClient
    from sqlalchemy.exc import DBAPIError
    from app.db import get_db
    from app.main import app
    from app.models import AdminAuditEvent, User

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT status FROM users WHERE id = :id"), {"id": user_id}).scalar_one() == "active"
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'admin_audit_events_no_update_delete'")).scalar_one() == 1
    with engine.connect() as connection:
        with pytest.raises(IntegrityError):
            with connection.begin():
                connection.execute(text("UPDATE users SET status = 'deleted' WHERE id = :id"), {"id": user_id})

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(email, admin=False):
            response = client.post("/api/auth/register", json={"name": "Member", "email": email, "password": "safe-password-123",
                                                               "college_id": college_id})
            assert response.status_code == 201, response.text
            new_id = response.json()["user"]["id"]
            _mark_verified(Session, new_id)
            if admin:
                with Session() as db:
                    db.get(User, new_id).is_admin = True
                    db.commit()
            return {"Authorization": f"Bearer {response.json()['access_token']}"}, new_id

        admin, _ = member("admin@alpha.example", admin=True)
        student, student_id = member("student@alpha.example")
        assert client.get("/api/items", headers=student).status_code == 200
        suspended = client.patch(f"/api/admin/users/{student_id}/status", headers=admin, json={"status": "suspended"})
        assert suspended.status_code == 200 and suspended.json()["status"] == "suspended"  # row lock works with the joined college
        assert client.get("/api/items", headers=student).status_code == 403
        assert client.patch(f"/api/admin/users/{student_id}/status", headers=admin, json={"status": "active"}).status_code == 200
        assert client.get("/api/items", headers=student).status_code == 200
        assert [r["action"] for r in client.get("/api/admin/audit", headers=admin).json()] == [
            "user.reactivate", "user.suspend", "admin.grant"]
        with engine.connect() as connection:
            with pytest.raises(DBAPIError, match="append-only"):
                with connection.begin():
                    connection.execute(text("DELETE FROM admin_audit_events"))
        with Session() as db:
            assert db.query(AdminAuditEvent).count() == 3
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()

    with pytest.raises(RuntimeError, match="account-status audit event"):
        command.downgrade(config, "20261005_0010")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        # PostgreSQL runs the whole downgrade in one transaction: the refusal leaves everything at head.
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        assert connection.execute(text("SELECT COUNT(*) FROM users WHERE status IS NOT NULL")).scalar_one() >= 2
    engine.dispose()


def test_postgres_0011_downgrade_and_reapply_without_account_history(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "head")
    command.downgrade(config, "20261005_0010")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        assert "status" not in {c["name"] for c in inspect(connection).get_columns("users")}
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'admin_audit_events_no_update_delete'")).scalar_one() == 1
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert "status" in {c["name"] for c in inspect(connection).get_columns("users")}
    engine.dispose()


def test_postgres_0012_listing_moderation_matching_and_downgrade_guard(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "20261006_0011")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        college_id = connection.execute(text(
            "INSERT INTO colleges (slug,name,membership_policy,allowed_email_domains,center_latitude,center_longitude,"
            "is_active,created_at) VALUES ('alpha','Alpha','email_domain',CAST(:domains AS json),28.6,77.2,true,now()) RETURNING id"),
            {"domains": '["alpha.example"]'}).scalar_one()
        old_user = connection.execute(text("INSERT INTO users (college_id,name,email,password_hash,is_admin,created_at) VALUES "
                                           "(:college,'Old','old@alpha.example','x',false,now()) RETURNING id"),
                                      {"college": college_id}).scalar_one()
        connection.execute(text("INSERT INTO items (college_id,owner_id,status,title,description,category,location_name,latitude,"
                                "longitude,occurred_at,image_metadata,created_at) VALUES (:college,:owner,'found','Old wallet','',"
                                "'Other','Library',28.6,77.2,now(),'{}',now())"), {"college": college_id, "owner": old_user})
        connection.execute(text("INSERT INTO admin_audit_events (college_id,actor_type,actor_id,action,target_type,target_id,created_at) "
                                "VALUES (:college,'system',NULL,'admin.auto_grant','user',:user,now())"),
                           {"college": college_id, "user": old_user})
    engine.dispose()
    command.upgrade(config, "head")

    from fastapi.testclient import TestClient
    from sqlalchemy.exc import DBAPIError
    from app.db import get_db
    from app.main import app
    from app.matching import retrieve_candidates
    from app.models import Item, ListingReport, User

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT moderation_status FROM items")).scalars().all() == ["active"]
        assert connection.execute(text("SELECT COUNT(*) FROM admin_audit_events")).scalar_one() == 1
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'admin_audit_events_no_update_delete'")).scalar_one() == 1
        indexes = {ix["name"]: ix for ix in inspect(connection).get_indexes("listing_reports")}
        assert indexes["uq_listing_reports_one_open"]["unique"]
    with engine.connect() as connection:
        with pytest.raises(IntegrityError):
            with connection.begin():
                connection.execute(text("UPDATE items SET moderation_status = 'deleted'"))

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(email, admin=False):
            response = client.post("/api/auth/register", json={"name": "Member", "email": email, "password": "safe-password-123",
                                                               "college_id": college_id})
            assert response.status_code == 201, response.text
            new_id = response.json()["user"]["id"]
            _mark_verified(Session, new_id)
            if admin:
                with Session() as db:
                    db.get(User, new_id).is_admin = True
                    db.commit()
            return {"Authorization": f"Bearer {response.json()['access_token']}"}, new_id

        def post(headers, status, title):
            body = {"status": status, "title": title, "description": "metal laptop with a red sticker", "category": "Electronics",
                    "location_name": "Library", "latitude": 28.6, "longitude": 77.2,
                    "occurred_at": datetime.now(timezone.utc).isoformat()}
            response = client.post("/api/items", headers=headers, json=body)
            assert response.status_code == 201, response.text
            return response.json()["id"]

        admin, _ = member("admin@alpha.example", admin=True)
        finder, _ = member("finder@alpha.example")
        loser, _ = member("loser@alpha.example")
        reporter, _ = member("reporter@alpha.example")
        found = post(finder, "found", "Silver laptop")
        lost = post(loser, "lost", "Silver laptop")

        def candidate_ids():
            with Session() as db:
                return {c.id for c in retrieve_candidates(db, db.get(Item, lost))}

        assert found in candidate_ids()
        assert client.post(f"/api/items/{found}/reports", headers=reporter, json={"reason": "suspicious"}).status_code == 201
        assert client.post(f"/api/items/{found}/reports", headers=reporter, json={"reason": "suspicious"}).status_code == 409
        [report_id] = [r["id"] for r in client.get("/api/admin/moderation/reports", headers=admin).json()]
        hidden = client.patch(f"/api/admin/moderation/items/{found}", headers=admin, json={"status": "hidden", "report_id": report_id})
        assert hidden.status_code == 200 and hidden.json()["moderation_status"] == "hidden"  # row lock on PostgreSQL
        assert found not in candidate_ids()  # vector, spatial, recency and evidence queries all skip it
        assert found not in [i["id"] for i in client.get("/api/items", headers=loser, params={"q": "silver"}).json()]
        assert client.get(f"/api/items/{found}", headers=loser).status_code == 404
        assert client.patch(f"/api/admin/moderation/reports/{report_id}", headers=admin, json={"status": "resolved"}).status_code == 200
        assert client.patch(f"/api/admin/moderation/items/{found}", headers=admin, json={"status": "active"}).status_code == 200
        assert found in candidate_ids()
        assert [r["action"] for r in client.get("/api/admin/audit", headers=admin).json()] == [
            "listing.restore", "listing.report_resolve", "listing.hide", "listing.report", "admin.auto_grant"]
        with Session() as db:
            stored = db.get(ListingReport, report_id)
            assert stored.status == "resolved" and stored.resolved_by_id is not None
        with engine.connect() as connection:
            with pytest.raises(DBAPIError, match="append-only"):
                with connection.begin():
                    connection.execute(text("DELETE FROM admin_audit_events WHERE action LIKE 'listing.%'"))
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()

    with pytest.raises(RuntimeError, match="listing report"):
        command.downgrade(config, "20261006_0011")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        assert connection.execute(text("SELECT COUNT(*) FROM listing_reports")).scalar_one() == 1
    engine.dispose()


def test_postgres_0012_downgrade_and_reapply_without_moderation_history(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "head")
    command.downgrade(config, "20261006_0011")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        assert "listing_reports" not in inspect(connection).get_table_names()
        assert "moderation_status" not in {c["name"] for c in inspect(connection).get_columns("items")}
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'admin_audit_events_no_update_delete'")).scalar_one() == 1
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert "listing_reports" in inspect(connection).get_table_names()
    engine.dispose()


def test_postgres_0013_claim_moderation_notes_and_downgrade_guard(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "20261007_0012")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        college_id = connection.execute(text(
            "INSERT INTO colleges (slug,name,membership_policy,allowed_email_domains,center_latitude,center_longitude,"
            "is_active,created_at) VALUES ('alpha','Alpha','email_domain',CAST(:domains AS json),28.6,77.2,true,now()) RETURNING id"),
            {"domains": '["alpha.example"]'}).scalar_one()
        connection.execute(text("INSERT INTO admin_audit_events (college_id,actor_type,actor_id,action,target_type,target_id,created_at) "
                                "VALUES (:college,'cli',NULL,'admin.grant','user',1,now())"), {"college": college_id})
    engine.dispose()
    command.upgrade(config, "head")

    from fastapi.testclient import TestClient
    from sqlalchemy.exc import DBAPIError
    from app.db import get_db
    from app.main import app
    from app.models import ClaimModerationNote, User

    engine = create_engine(pg_url)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM admin_audit_events")).scalar_one() == 1
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname IN "
                                       "('admin_audit_events_no_update_delete', 'claim_moderation_notes_no_update_delete')")).scalar_one() == 2

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    previous = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    try:
        def member(email, admin=False):
            response = client.post("/api/auth/register", json={"name": "Member", "email": email, "password": "safe-password-123",
                                                               "college_id": college_id})
            assert response.status_code == 201, response.text
            new_id = response.json()["user"]["id"]
            _mark_verified(Session, new_id)
            if admin:
                with Session() as db:
                    db.get(User, new_id).is_admin = True
                    db.commit()
            return {"Authorization": f"Bearer {response.json()['access_token']}"}, new_id

        admin, _ = member("admin@alpha.example", admin=True)
        owner, _ = member("owner@alpha.example")
        claimant, claimant_id = member("claimant@alpha.example")
        item = client.post("/api/items", headers=owner, json={
            "status": "found", "title": "Silver laptop", "description": "", "category": "Electronics", "location_name": "Library",
            "latitude": 28.6, "longitude": 77.2, "occurred_at": datetime.now(timezone.utc).isoformat()}).json()["id"]
        claim = client.post(f"/api/items/{item}/claims", headers=claimant, json={"message": "This laptop is mine"}).json()["id"]
        assert client.patch(f"/api/claims/{claim}", headers=owner, json={"status": "rejected"}).status_code == 200
        reopened = client.patch(f"/api/admin/claims/{claim}", headers=admin,
                                json={"action": "reopen", "reason": "incorrect_rejection", "note": "Wrong call"})
        assert reopened.status_code == 200 and reopened.json()["status"] == "pending"  # item and claim row locks
        assert client.patch(f"/api/admin/claims/{claim}", headers=admin,
                            json={"action": "escalate", "reason": "manual_review"}).json()["review_status"] == "escalated"
        history = client.get(f"/api/admin/claims/{claim}/history", headers=admin).json()
        assert [(h["action"], h["note"]) for h in history] == [
            ("claim.escalate", None), ("claim.reopen", "Wrong call"), ("claim.reject", None)]
        summary = client.get(f"/api/admin/users/{claimant_id}/trust-summary", headers=admin).json()
        assert (summary["signals"]["claims_submitted"], summary["signals"]["claims_escalated"]) == (1, 1)
        with engine.connect() as connection:
            for statement in ("UPDATE claim_moderation_notes SET note = 'x'", "DELETE FROM claim_moderation_notes"):
                with pytest.raises(DBAPIError, match="append-only"):
                    with connection.begin():
                        connection.execute(text(statement))
        with Session() as db:
            assert [n.note for n in db.query(ClaimModerationNote).all()] == ["Wrong call"]
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous
        engine.dispose()

    with pytest.raises(RuntimeError, match="escalated claim"):
        command.downgrade(config, "20261007_0012")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        assert connection.execute(text("SELECT COUNT(*) FROM claim_moderation_notes")).scalar_one() == 1
    engine.dispose()


def test_postgres_0013_downgrade_and_reapply_without_claim_moderation(pg_url):
    config = _alembic(pg_url)
    command.upgrade(config, "head")
    command.downgrade(config, "20261007_0012")
    engine = create_engine(pg_url)
    with engine.begin() as connection:
        assert "claim_moderation_notes" not in inspect(connection).get_table_names()
        assert "review_status" not in {c["name"] for c in inspect(connection).get_columns("claims")}
        assert connection.execute(text("SELECT COUNT(*) FROM pg_proc WHERE proname = 'claim_moderation_notes_append_only'")).scalar_one() == 0
        assert connection.execute(text("SELECT COUNT(*) FROM pg_trigger WHERE tgname = 'admin_audit_events_no_update_delete'")).scalar_one() == 1
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(pg_url)
    with engine.connect() as connection:
        assert "claim_moderation_notes" in inspect(connection).get_table_names()
    engine.dispose()
