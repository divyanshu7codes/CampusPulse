from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import importlib.util
import pytest

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.config import settings
from app.models import Item


def _load_initial_migration():
    migration_path = Path(__file__).parents[1] / "migrations" / "versions" / "20260929_0001_initial.py"
    spec = importlib.util.spec_from_file_location("campuspulse_initial_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_fresh_postgis_tiger_relations_are_not_application_tables(monkeypatch):
    migration = _load_initial_migration()
    tiger_relations = [
        "addr", "addrfeat", "bg", "county", "county_lookup", "county_sub_lookup",
        "direction_lookup", "edges", "faces", "featnames", "geocode_settings", "layer",
        "loader_lookuptables", "pagc_gaz", "pagc_lex", "pagc_rules", "place",
        "place_lookup", "secondary_unit_lookup", "state", "state_lookup", "street_type_lookup",
        "tabblock", "tabblock20", "topology", "tract", "zcta5", "zip_lookup",
        "zip_state", "zip_state_base",
    ]
    inspector = Mock()
    inspector.default_schema_name = "public"
    inspector.get_table_names.return_value = [*tiger_relations, "spatial_ref_sys", "alembic_version"]
    bind = Mock()
    bind.dialect = SimpleNamespace(name="postgresql")
    monkeypatch.setattr(migration, "_postgres_relation_diagnostics", lambda *_: [
        {
            "schema_name": "topology" if name == "topology" else "tiger",
            "relation_name": name,
            "extensions": ["postgis_topology" if name == "topology" else "postgis_tiger_geocoder"],
        }
        for name in tiger_relations
    ] + [{"schema_name": "public", "relation_name": "spatial_ref_sys", "extensions": ["postgis"]}])

    assert migration._application_tables(inspector, bind) == set()


def test_postgresql_relation_diagnostics_match_search_path_visibility():
    migration = _load_initial_migration()
    bind = Mock()
    bind.execute.return_value.mappings.return_value = []

    assert migration._postgres_relation_diagnostics(bind) == []
    diagnostic_sql = str(bind.execute.call_args.args[0])
    assert "pg_catalog.pg_table_is_visible(relation.oid)" in diagnostic_sql
    assert "relation.relpersistence <> 't'" in diagnostic_sql
    assert ":schema" not in diagnostic_sql


def test_spatial_ref_sys_extension_table_is_not_an_application_table(monkeypatch):
    migration = _load_initial_migration()
    inspector = Mock()
    inspector.default_schema_name = "public"
    inspector.get_table_names.return_value = ["spatial_ref_sys"]
    bind = Mock()
    bind.dialect = SimpleNamespace(name="postgresql")
    monkeypatch.setattr(migration, "_postgres_relation_diagnostics", lambda *_: [
        {"relation_name": "spatial_ref_sys", "extensions": ["postgis:e"]}
    ])

    assert migration._application_tables(inspector, bind) == set()


def test_unrelated_postgresql_table_still_trips_schema_guard():
    migration = _load_initial_migration()
    inspector = Mock()
    inspector.default_schema_name = "public"
    bind = Mock()
    bind.dialect = SimpleNamespace(name="postgresql")
    bind.execute.return_value.mappings.return_value = [{
        "schema_name": "public", "relation_name": "unrelated_data", "relkind": "r", "extensions": []
    }]

    with pytest.raises(RuntimeError, match="unrelated_data"):
        migration._ensure_no_unrelated_tables({"unrelated_data"}, bind, inspector)


def test_postgresql_item_ddl_compiles_with_geography_and_vector_indexes():
    dialect = postgresql.dialect()
    table_ddl = str(CreateTable(Item.__table__).compile(dialect=dialect))
    assert "location geography(POINT, 4326)" in table_ddl
    assert "embedding VECTOR(512)" in table_ddl
    assert "text_embedding VECTOR(512)" in table_ddl

    indexes = {index.name: str(CreateIndex(index).compile(dialect=dialect))
               for index in Item.__table__.indexes if index.name and "hnsw" in index.name}
    assert "USING hnsw (embedding vector_cosine_ops)" in indexes["ix_items_embedding_hnsw"]
    assert "USING hnsw (text_embedding vector_cosine_ops)" in indexes["ix_items_text_embedding_hnsw"]


def test_fresh_database_upgrade_to_head_creates_application_tables(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'fresh-head.db').as_posix()}"
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))

    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        table_names = set(inspect(connection).get_table_names())
        assert {"users", "items", "claims", "match_feedback"}.issubset(table_names)
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        assert {"admin_audit_events", "listing_reports", "claim_moderation_notes"} <= table_names
        item_columns = {column["name"] for column in inspect(connection).get_columns("items")}
        assert {"text_embedding", "location", "image_embedding_provider", "text_embedding_provider"}.issubset(item_columns)
    engine.dispose()


def test_upgrade_adopts_pre_alembic_database_and_erases_legacy_answer(tmp_path, monkeypatch):
    database_path = tmp_path / "legacy.db"
    database_url = f"sqlite:///{database_path.as_posix()}"
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))

    # Create the old schema, write a retained pending claim, then simulate the
    # old app's create_all database by removing Alembic's revision marker.
    command.upgrade(config, "20260929_0001")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,name,email,password_hash,is_admin,created_at) VALUES (1,'Owner','owner@example.test','x',0,'2025-01-01')"))
        connection.execute(text("INSERT INTO users (id,name,email,password_hash,is_admin,created_at) VALUES (2,'Claimant','claimant@example.test','x',0,'2025-01-01')"))
        connection.execute(text("INSERT INTO items (id,owner_id,status,title,description,category,location_name,latitude,longitude,occurred_at,image_path,image_metadata,embedding,created_at) VALUES (1,1,'found','Wallet','','Other','Library',0,0,'2025-01-01',NULL,'{\"provider\":\"clip\",\"model\":\"test-model\"}','[1.0]','2025-01-01')"))
        connection.execute(text("INSERT INTO claims (id,item_id,claimant_id,message,verification_answer,status,created_at) VALUES (1,1,2,'I lost it','legacy plaintext','pending','2025-01-01')"))
        connection.execute(text("DROP TABLE alembic_version"))
    engine.dispose()

    command.upgrade(config, "head")
    migrated = create_engine(database_url)
    with migrated.connect() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("claims")}
        assert "verification_answer" not in columns
        assert {"verification_passed", "reviewed_by_id", "reviewed_at"}.issubset(columns)
        claim = connection.execute(text("SELECT id,status,verification_passed FROM claims WHERE id=1")).one()
        item = connection.execute(text("SELECT verification_question,verification_answer_hash FROM items WHERE id=1")).one()
        item_columns = {column["name"] for column in inspect(connection).get_columns("items")}
        assert {"text_embedding", "location", "image_embedding_provider", "text_embedding_provider"}.issubset(item_columns)
        assert claim.id == 1 and claim.status == "pending" and claim.verification_passed is None
        assert item.verification_question is None and item.verification_answer_hash is None
        providers = connection.execute(text("SELECT image_embedding_provider,text_embedding_provider FROM items WHERE id=1")).one()
        assert providers.image_embedding_provider == "clip:test-model"
        assert providers.text_embedding_provider is None
    migrated.dispose()


def test_sqlite_matching_migrations_can_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'roundtrip.db').as_posix()}"
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))

    command.upgrade(config, "head")
    command.downgrade(config, "20260929_0003")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("items")}
        assert "text_embedding" in columns
        assert "location" not in columns
        assert "image_embedding_provider" not in columns
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        columns = {column["name"] for column in inspect(connection).get_columns("items")}
        assert {"text_embedding", "location", "image_embedding_provider", "text_embedding_provider"}.issubset(columns)
    engine.dispose()


def test_adopted_pre_alembic_data_survives_downgrade_to_base(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'adopted.db').as_posix()}"
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))

    command.upgrade(config, "20260929_0001")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,name,email,password_hash,is_admin,created_at) VALUES (1,'Demo','demo@example.invalid','x',0,'2025-01-01')"))
        connection.execute(text("INSERT INTO items (id,owner_id,status,title,description,category,location_name,latitude,longitude,occurred_at,image_path,image_metadata,embedding,created_at) VALUES (1,1,'found','Demo item','','Other','Library',0,0,'2025-01-01',NULL,'{}',NULL,'2025-01-01')"))
        connection.execute(text("DROP TABLE alembic_version"))
    engine.dispose()

    command.upgrade(config, "head")
    command.downgrade(config, "base")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT title FROM items WHERE id=1")).scalar_one() == "Demo item"
        assert connection.execute(text("SELECT email FROM users WHERE id=1")).scalar_one() == "demo@example.invalid"
        assert "campuspulse_schema_adoption" in inspect(connection).get_table_names()
        assert {"users", "items", "claims", "match_feedback"}.issubset(inspect(connection).get_table_names())
    engine.dispose()


def _config(database_url, monkeypatch):
    monkeypatch.setattr(settings, "database_url", database_url)
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
    return config


def _seed_0005(connection):
    """Rows shaped like the live 0005 schema: photos, vectors, resolved item, reviewed claims."""
    connection.execute(text("INSERT INTO users (id,name,email,password_hash,is_admin,created_at) VALUES "
                            "(1,'Owner','owner@example.test','x',0,'2025-01-01'),(2,'Claimant','claimant@example.test','x',0,'2025-01-01')"))
    connection.execute(text("INSERT INTO items (id,owner_id,status,title,description,category,location_name,latitude,longitude,occurred_at,"
                            "image_path,image_metadata,embedding,text_embedding,image_embedding_provider,text_embedding_provider,"
                            "verification_question,verification_answer_hash,created_at) VALUES "
                            "(1,1,'resolved','Wallet','brown','Other','Library',1.5,2.5,'2025-01-01','/uploads/a.jpg','{\"provider\":\"offline-visual-v1\"}',"
                            "'[0.1, 0.2]','[0.3, 0.4]','offline-visual-v1','offline-visual-v1','Colour?','$hash$','2025-01-01'),"
                            "(2,2,'lost','Keys','','Keys','Gym',1.5,2.5,'2025-01-02',NULL,'{}',NULL,NULL,NULL,NULL,NULL,NULL,'2025-01-02')"))
    connection.execute(text("INSERT INTO claims (id,item_id,claimant_id,message,status,created_at,verification_passed,reviewed_by_id,reviewed_at) VALUES "
                            "(1,1,2,'mine','approved','2025-01-03',1,1,'2025-01-04'),(2,1,2,'again','rejected','2025-01-03',0,NULL,NULL)"))


def test_0006_backfills_existing_rows_into_one_closed_default_college(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'tenancy.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
        before_items = connection.execute(text("SELECT * FROM items ORDER BY id")).mappings().all()
        before_claims = connection.execute(text("SELECT * FROM claims ORDER BY id")).mappings().all()
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        colleges = connection.execute(text("SELECT id,slug,name,membership_policy,allowed_email_domains,join_code_hash,"
                                           "center_latitude,center_longitude,is_active FROM colleges")).mappings().all()
        assert len(colleges) == 1
        college = colleges[0]
        assert (college["slug"], college["name"], college["membership_policy"]) == ("default", "Default College", "closed")
        assert college["allowed_email_domains"] in ("[]", []) and college["join_code_hash"] is None
        assert (college["center_latitude"], college["center_longitude"]) == (settings.campus_lat, settings.campus_lng)
        for table in ("users", "items", "claims"):
            assert connection.execute(text(f"SELECT COUNT(*) FROM {table} WHERE college_id IS NOT :id"), {"id": college["id"]}).scalar_one() == 0
            column = next(c for c in inspect(connection).get_columns(table) if c["name"] == "college_id")
            assert column["nullable"] is False
        after_items = connection.execute(text("SELECT * FROM items ORDER BY id")).mappings().all()
        after_claims = connection.execute(text("SELECT * FROM claims ORDER BY id")).mappings().all()
        # Every pre-existing value (photos, vectors, providers, statuses, hashes, reviews) is unchanged.
        assert [{k: v for k, v in row.items() if k not in ("college_id", "moderation_status")} for row in after_items] == [
            dict(row) for row in before_items]
        assert {row["moderation_status"] for row in after_items} == {"active"}  # 0012: nothing is hidden by a migration
        assert [{k: v for k, v in row.items() if k not in ("college_id", "review_status")} for row in after_claims] == [
            dict(row) for row in before_claims]
        assert {row["review_status"] for row in after_claims} == {"normal"}  # 0013: nothing is escalated by a migration
        fks = {fk["name"] for fk in inspect(connection).get_foreign_keys("claims")}
        assert {"fk_claims_college_id", "fk_claims_item_same_college", "fk_claims_claimant_same_college",
                "fk_claims_reviewer_same_college"}.issubset(fks)
        assert "ix_items_college_id_status" in {ix["name"] for ix in inspect(connection).get_indexes("items")}
    engine.dispose()


def test_0006_on_fresh_database_creates_no_guessed_college(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'fresh-tenancy.db').as_posix()}"
    command.upgrade(_config(database_url, monkeypatch), "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM colleges")).scalar_one() == 0
    engine.dispose()


def test_0006_downgrade_preserves_rows_and_refuses_to_merge_colleges(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'downgrade.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "head")

    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO colleges (slug,name,membership_policy,allowed_email_domains,center_latitude,center_longitude,is_active,created_at) "
                                "VALUES ('second','Second College','closed','[]',0,0,1,'2025-01-01')"))
    engine.dispose()
    with pytest.raises(RuntimeError, match="more than one college"):
        command.downgrade(config, "20260929_0005")

    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261001_0006"
        connection.execute(text("DELETE FROM colleges WHERE slug = 'second'"))
    engine.dispose()
    command.downgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "colleges" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT COUNT(*) FROM items")).scalar_one() == 2
        assert connection.execute(text("SELECT COUNT(*) FROM claims")).scalar_one() == 2
        assert "college_id" not in {c["name"] for c in inspect(connection).get_columns("items")}
    engine.dispose()
    command.upgrade(config, "head")  # and it re-applies cleanly


def test_0007_adds_notifications_without_touching_or_backfilling_data(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'notifications.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261001_0006")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
                  for table in ("colleges", "users", "items", "claims")}
    engine.dispose()

    command.upgrade(config, "20261002_0007")  # this revision only; later revisions have their own tests
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261002_0007"
        for table, rows in before.items():
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == rows
        assert connection.execute(text("SELECT COUNT(*) FROM notifications")).scalar_one() == 0  # no backfill
        columns = {c["name"] for c in inspect(connection).get_columns("notifications")}
        assert columns == {"id", "college_id", "recipient_user_id", "type", "title", "message", "related_item_id",
                           "related_claim_id", "dedupe_key", "is_read", "created_at", "read_at"}
        fks = {fk["name"] for fk in inspect(connection).get_foreign_keys("notifications")}
        assert {"fk_notifications_recipient_same_college", "fk_notifications_item_same_college",
                "fk_notifications_claim_same_college", "fk_notifications_college_id"} <= fks
        uniques = {u["name"] for u in inspect(connection).get_unique_constraints("notifications")}
        assert "uq_notifications_recipient_dedupe" in uniques
        assert "uq_claims_id_college_id" in {u["name"] for u in inspect(connection).get_unique_constraints("claims")}
        indexes = {ix["name"] for ix in inspect(connection).get_indexes("notifications")}
        assert {"ix_notifications_recipient_read_created", "ix_notifications_college_id"} <= indexes
    engine.dispose()


def test_0007_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'notifications-roundtrip.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "head")
    command.downgrade(config, "20261001_0006")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "notifications" not in inspect(connection).get_table_names()
        assert "uq_claims_id_college_id" not in {u["name"] for u in inspect(connection).get_unique_constraints("claims")}
        assert connection.execute(text("SELECT COUNT(*) FROM claims")).scalar_one() == 2
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "notifications" in inspect(connection).get_table_names()
    engine.dispose()


def test_0008_adds_verification_without_verifying_anyone(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'verification.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261002_0007")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
                  for table in ("colleges", "users", "items", "claims", "notifications")}
    engine.dispose()

    command.upgrade(config, "20261003_0008")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261003_0008"
        assert connection.execute(text("SELECT COUNT(*) FROM users WHERE email_verified_at IS NOT NULL")).scalar_one() == 0
        for table, rows in before.items():
            after = connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
            assert [{k: v for k, v in row.items() if k != "email_verified_at"} for row in after] == [dict(r) for r in rows]
        assert connection.execute(text("SELECT COUNT(*) FROM email_verification_tokens")).scalar_one() == 0
        fks = {fk["name"] for fk in inspect(connection).get_foreign_keys("email_verification_tokens")}
        assert "fk_email_verification_tokens_user_same_college" in fks
        indexes = {ix["name"]: ix for ix in inspect(connection).get_indexes("email_verification_tokens")}
        assert "ix_email_verification_tokens_user_created" in indexes and indexes["uq_email_verification_tokens_one_active"]["unique"]
        # The partial unique index allows history rows but only one active token per user.
        insert = ("INSERT INTO email_verification_tokens (user_id, college_id, email, token_hash, created_at, expires_at, used_at, revoked_at) "
                  "VALUES (1, 1, 'owner@example.test', :h, '2025-01-01', '2025-01-02', :used, :revoked)")
        connection.execute(text(insert), {"h": "a" * 64, "used": None, "revoked": "2025-01-01"})
        connection.execute(text(insert), {"h": "b" * 64, "used": "2025-01-01", "revoked": None})
        connection.execute(text(insert), {"h": "c" * 64, "used": None, "revoked": None})
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text(insert), {"h": "d" * 64, "used": None, "revoked": None})
    engine.dispose()


def test_0008_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'verification-roundtrip.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "head")
    command.downgrade(config, "20261002_0007")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "email_verification_tokens" not in inspect(connection).get_table_names()
        assert "email_verified_at" not in {c["name"] for c in inspect(connection).get_columns("users")}
        assert connection.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 2
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "email_verification_tokens" in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT COUNT(*) FROM users WHERE email_verified_at IS NOT NULL")).scalar_one() == 0
    engine.dispose()


ANALYSIS_INSERT = ("INSERT INTO item_image_analyses (item_id, college_id, image_path, analyzer_version, status, colors, attributes, "
                   "ocr_terms, identifier_hashes, sensitive_text_detected, search_text, created_at, updated_at) "
                   "VALUES (:item, :college, '/uploads/a.jpg', 'v', :status, '{}', '{}', '[]', '[]', 0, '', '2025-01-01', '2025-01-01')")


def test_0009_adds_image_analysis_without_backfill(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'analysis.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261003_0008")
    tables = ("colleges", "users", "items", "claims", "notifications", "email_verification_tokens")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() for table in tables}
    engine.dispose()

    command.upgrade(config, "20261004_0009")  # this revision only; later revisions have their own tests
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261004_0009"
        for table, rows in before.items():  # nothing existing is rewritten
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == rows
        # Item 1 has a photo, but the migration analyses nothing: the backfill is a separate command.
        assert connection.execute(text("SELECT COUNT(*) FROM item_image_analyses")).scalar_one() == 0
        columns = {c["name"] for c in inspect(connection).get_columns("item_image_analyses")}
        assert "ocr_text" not in columns and "raw_text" not in columns
        fks = {fk["name"]: fk for fk in inspect(connection).get_foreign_keys("item_image_analyses")}
        assert fks["fk_item_image_analyses_item_same_college"]["constrained_columns"] == ["item_id", "college_id"]
        assert fks["fk_item_image_analyses_item_same_college"]["referred_columns"] == ["id", "college_id"]
        uniques = {u["name"] for u in inspect(connection).get_unique_constraints("item_image_analyses")}
        assert "uq_item_image_analyses_item_id" in uniques
        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text(ANALYSIS_INSERT), {"item": 1, "college": 1, "status": "done"})
        for bad in ({"item": 1, "college": 1, "status": "done"},     # second row for the same item
                    {"item": 2, "college": 99, "status": "done"},    # college that does not own the item
                    {"item": 2, "college": 1, "status": "bogus"}):   # unknown status
            with pytest.raises(Exception):
                with connection.begin_nested():
                    connection.execute(text(ANALYSIS_INSERT), bad)
    engine.dispose()


def test_0009_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'analysis-roundtrip.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "head")
    command.downgrade(config, "20261003_0008")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "item_image_analyses" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261003_0008"
        assert connection.execute(text("SELECT COUNT(*) FROM items")).scalar_one() == 2
        assert connection.execute(text("SELECT image_path FROM items WHERE id = 1")).scalar_one() == "/uploads/a.jpg"
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "item_image_analyses" in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT COUNT(*) FROM item_image_analyses")).scalar_one() == 0
    engine.dispose()


AUDIT_INSERT = ("INSERT INTO admin_audit_events (college_id, actor_type, actor_id, action, target_type, target_id, details, created_at) "
                "VALUES (:college, :actor_type, :actor, :action, :target_type, 1, NULL, '2025-01-01')")


def test_0010_adds_append_only_audit_log_without_touching_data(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'audit.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261004_0009")
    tables = ("colleges", "users", "items", "claims", "notifications", "email_verification_tokens", "item_image_analyses")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() for table in tables}
    engine.dispose()

    command.upgrade(config, "20261005_0010")  # this revision only; later revisions have their own tests
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261005_0010"
        for table, rows in before.items():  # nothing existing is rewritten, and no admin is granted or revoked
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == rows
        assert connection.execute(text("SELECT COUNT(*) FROM admin_audit_events")).scalar_one() == 0  # no backfill
        columns = {c["name"]: c for c in inspect(connection).get_columns("admin_audit_events")}
        assert set(columns) == {"id", "college_id", "actor_type", "actor_id", "action", "target_type", "target_id",
                                "details", "created_at"}
        assert not columns["college_id"]["nullable"] and not columns["action"]["nullable"] and not columns["created_at"]["nullable"]
        fks = {fk["name"]: fk for fk in inspect(connection).get_foreign_keys("admin_audit_events")}
        assert fks["fk_admin_audit_events_actor_same_college"]["constrained_columns"] == ["actor_id", "college_id"]
        assert fks["fk_admin_audit_events_actor_same_college"]["referred_columns"] == ["id", "college_id"]
        assert fks["fk_admin_audit_events_college_id"]["referred_table"] == "colleges"
        indexes = {ix["name"]: ix["column_names"] for ix in inspect(connection).get_indexes("admin_audit_events")}
        assert indexes["ix_admin_audit_events_college_created"] == ["college_id", "created_at"]
        assert indexes["ix_admin_audit_events_actor_created"] == ["actor_id", "created_at"]
        assert indexes["ix_admin_audit_events_college_target"] == ["college_id", "target_type", "target_id"]

        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("INSERT INTO colleges (slug,name,membership_policy,allowed_email_domains,center_latitude,"
                                "center_longitude,is_active,created_at) VALUES ('second','Second College','closed','[]',0,0,1,'2025-01-01')"))
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": "claim.approve",
                                                "target_type": "claim"})
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "cli", "actor": None, "action": "admin.grant",
                                                "target_type": "user"})
        for bad in ({"college": 2, "actor_type": "user", "actor": 1, "action": "claim.approve", "target_type": "claim"},
                    {"college": 1, "actor_type": "user", "actor": None, "action": "claim.approve", "target_type": "claim"},
                    {"college": 1, "actor_type": "cli", "actor": 1, "action": "admin.grant", "target_type": "user"},
                    {"college": 1, "actor_type": "root", "actor": None, "action": "admin.grant", "target_type": "user"},
                    {"college": 1, "actor_type": "cli", "actor": None, "action": "item.delete", "target_type": "user"},
                    {"college": 1, "actor_type": "cli", "actor": None, "action": "admin.grant", "target_type": "college"},
                    {"college": None, "actor_type": "cli", "actor": None, "action": "admin.grant", "target_type": "user"}):
            with pytest.raises(Exception):
                with connection.begin_nested():
                    connection.execute(text(AUDIT_INSERT), bad)
        for statement in ("UPDATE admin_audit_events SET action = 'admin.revoke'", "DELETE FROM admin_audit_events"):
            with pytest.raises(Exception, match="append-only"):
                with connection.begin_nested():
                    connection.execute(text(statement))
        assert connection.execute(text("SELECT COUNT(*) FROM admin_audit_events")).scalar_one() == 2
    engine.dispose()


def test_0010_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'audit-roundtrip.db').as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "head")
    command.downgrade(config, "20261004_0009")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "admin_audit_events" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261004_0009"
        assert connection.execute(text("SELECT COUNT(*) FROM claims")).scalar_one() == 2
        assert connection.execute(text("SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'")).scalar_one() == 0
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "admin_audit_events" in inspect(connection).get_table_names()
        triggers = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert {"admin_audit_events_no_update", "admin_audit_events_no_delete"} <= triggers
    engine.dispose()


def _audit_0011_db(tmp_path, monkeypatch, name):
    """0005 seed data upgraded to 0010, plus one 0010-era audit row, then upgraded to 0011."""
    database_url = f"sqlite:///{(tmp_path / name).as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261005_0010")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "cli", "actor": None, "action": "admin.grant",
                                                "target_type": "user"})
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
                  for table in ("colleges", "users", "items", "claims", "admin_audit_events")}
    engine.dispose()
    command.upgrade(config, "20261006_0011")  # this revision only; later revisions have their own tests
    return database_url, config, before


def test_0011_adds_active_status_and_account_audit_actions(tmp_path, monkeypatch):
    database_url, _, before = _audit_0011_db(tmp_path, monkeypatch, "status.db")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261006_0011"
        users = connection.execute(text("SELECT * FROM users ORDER BY id")).mappings().all()
        assert [row["status"] for row in users] == ["active", "active"]  # nobody is suspended by the migration
        assert [{k: v for k, v in row.items() if k != "status"} for row in users] == [dict(r) for r in before["users"]]
        for table in ("colleges", "items", "claims", "admin_audit_events"):  # audit rows are copied unchanged
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == before[table]
        status = next(c for c in inspect(connection).get_columns("users") if c["name"] == "status")
        assert status["nullable"] is False
        assert "ck_users_status" in {c["name"] for c in inspect(connection).get_check_constraints("users")}
        checks = {c["name"] for c in inspect(connection).get_check_constraints("admin_audit_events")}
        assert {"ck_admin_audit_events_action", "ck_admin_audit_events_target_type", "ck_admin_audit_events_actor_type",
                "ck_admin_audit_events_actor"} <= checks
        fks = {fk["name"] for fk in inspect(connection).get_foreign_keys("admin_audit_events")}
        assert {"fk_admin_audit_events_college_id", "fk_admin_audit_events_actor_same_college"} <= fks
        indexes = {ix["name"] for ix in inspect(connection).get_indexes("admin_audit_events")}
        assert {"ix_admin_audit_events_college_created", "ix_admin_audit_events_actor_created",
                "ix_admin_audit_events_college_target"} <= indexes

        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("UPDATE users SET status = 'suspended' WHERE id = 2"))
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text("UPDATE users SET status = 'deleted' WHERE id = 2"))
        for action in ("user.suspend", "user.reactivate"):
            connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": action,
                                                    "target_type": "user"})
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": "user.delete",
                                                        "target_type": "user"})
        for statement in ("UPDATE admin_audit_events SET action = 'admin.revoke'", "DELETE FROM admin_audit_events"):
            with pytest.raises(Exception, match="append-only"):  # the rebuilt table is still append-only
                with connection.begin_nested():
                    connection.execute(text(statement))
        assert connection.execute(text("SELECT COUNT(*) FROM admin_audit_events")).scalar_one() == 3
    engine.dispose()


def test_0011_downgrade_refuses_to_lose_suspensions_or_audit_history(tmp_path, monkeypatch):
    database_url, config, _ = _audit_0011_db(tmp_path, monkeypatch, "status-refuse.db")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE users SET status = 'suspended' WHERE id = 2"))
    engine.dispose()
    with pytest.raises(RuntimeError, match="1 suspended account"):
        command.downgrade(config, "20261005_0010")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261006_0011"
        connection.execute(text("UPDATE users SET status = 'active' WHERE id = 2"))
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": "user.reactivate",
                                                "target_type": "user"})
    engine.dispose()
    with pytest.raises(RuntimeError, match="1 account-status audit event"):
        command.downgrade(config, "20261005_0010")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM admin_audit_events")).scalar_one() == 2
    engine.dispose()


def test_0011_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url, config, before = _audit_0011_db(tmp_path, monkeypatch, "status-roundtrip.db")
    command.downgrade(config, "20261005_0010")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261005_0010"
        assert "status" not in {c["name"] for c in inspect(connection).get_columns("users")}
        for table, rows in before.items():
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == rows
        triggers = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert triggers == {"admin_audit_events_no_update", "admin_audit_events_no_delete"}
        with pytest.raises(Exception):  # the 0010 allow-list is back
            with connection.begin_nested():
                connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1,
                                                        "action": "user.suspend", "target_type": "user"})
    engine.dispose()
    command.upgrade(config, "20261006_0011")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261006_0011"
        assert connection.execute(text("SELECT COUNT(*) FROM users WHERE status = 'active'")).scalar_one() == 2
    engine.dispose()


REPORT_INSERT = ("INSERT INTO listing_reports (college_id, item_id, reporter_id, reason, details, status, resolved_by_id, resolved_at, "
                 "created_at) VALUES (:college, :item, :reporter, :reason, NULL, :status, :resolver, :at, '2025-01-01')")


def _moderation_0012_db(tmp_path, monkeypatch, name):
    """0005 seed data upgraded to 0011, plus one 0011-era audit row, then upgraded to 0012."""
    database_url = f"sqlite:///{(tmp_path / name).as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261006_0011")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": "user.suspend",
                                                "target_type": "user"})
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
                  for table in ("colleges", "users", "items", "claims", "admin_audit_events")}
    engine.dispose()
    command.upgrade(config, "20261007_0012")  # this revision only; later revisions have their own tests
    return database_url, config, before


def test_0012_adds_moderation_without_hiding_anything(tmp_path, monkeypatch):
    database_url, _, before = _moderation_0012_db(tmp_path, monkeypatch, "moderation.db")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261007_0012"
        items = connection.execute(text("SELECT * FROM items ORDER BY id")).mappings().all()
        assert [row["moderation_status"] for row in items] == ["active", "active"]
        assert [{k: v for k, v in row.items() if k != "moderation_status"} for row in items] == [dict(r) for r in before["items"]]
        for table in ("colleges", "users", "claims", "admin_audit_events"):
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == before[table]
        assert connection.execute(text("SELECT COUNT(*) FROM listing_reports")).scalar_one() == 0
        fks = {fk["name"]: fk for fk in inspect(connection).get_foreign_keys("listing_reports")}
        for name, columns in (("fk_listing_reports_item_same_college", ["item_id", "college_id"]),
                              ("fk_listing_reports_reporter_same_college", ["reporter_id", "college_id"]),
                              ("fk_listing_reports_resolver_same_college", ["resolved_by_id", "college_id"])):
            assert fks[name]["constrained_columns"] == columns and fks[name]["referred_columns"] == ["id", "college_id"]
        indexes = {ix["name"]: ix for ix in inspect(connection).get_indexes("listing_reports")}
        assert indexes["ix_listing_reports_college_status_id"]["column_names"] == ["college_id", "status", "id"]
        assert indexes["uq_listing_reports_one_open"]["unique"]
        assert "ck_items_moderation_status" in {c["name"] for c in inspect(connection).get_check_constraints("items")}
        triggers = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert triggers == {"admin_audit_events_no_update", "admin_audit_events_no_delete"}

        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("UPDATE items SET moderation_status = 'hidden' WHERE id = 2"))
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text("UPDATE items SET moderation_status = 'deleted' WHERE id = 2"))
        connection.execute(text(REPORT_INSERT), {"college": 1, "item": 1, "reporter": 2, "reason": "spam", "status": "open",
                                                 "resolver": None, "at": None})
        connection.execute(text(REPORT_INSERT), {"college": 1, "item": 1, "reporter": 2, "reason": "spam", "status": "dismissed",
                                                 "resolver": 1, "at": "2025-01-02"})
        for bad in ({"college": 1, "item": 1, "reporter": 2, "reason": "spam", "status": "open", "resolver": None, "at": None},
                    {"college": 1, "item": 1, "reporter": 2, "reason": "rude", "status": "open", "resolver": None, "at": None},
                    {"college": 1, "item": 1, "reporter": 2, "reason": "other", "status": "closed", "resolver": 1, "at": "x"},
                    {"college": 1, "item": 1, "reporter": 2, "reason": "other", "status": "resolved", "resolver": None, "at": None},
                    {"college": 1, "item": 1, "reporter": 2, "reason": "other", "status": "open", "resolver": 1, "at": None},
                    {"college": 1, "item": 1, "reporter": 99, "reason": "other", "status": "open", "resolver": None, "at": None}):
            with pytest.raises(Exception):
                with connection.begin_nested():
                    connection.execute(text(REPORT_INSERT), bad)
        for action, target in (("listing.report", "listing_report"), ("listing.hide", "item"), ("listing.restore", "item"),
                               ("listing.report_resolve", "listing_report"), ("listing.report_dismiss", "listing_report")):
            connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": action,
                                                    "target_type": target})
        with pytest.raises(Exception, match="append-only"):
            with connection.begin_nested():
                connection.execute(text("DELETE FROM admin_audit_events"))
    engine.dispose()


def test_0012_downgrade_refuses_to_lose_moderation_state_or_history(tmp_path, monkeypatch):
    database_url, config, _ = _moderation_0012_db(tmp_path, monkeypatch, "moderation-refuse.db")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE items SET moderation_status = 'hidden' WHERE id = 2"))
    engine.dispose()
    with pytest.raises(RuntimeError, match="1 hidden listing"):
        command.downgrade(config, "20261006_0011")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE items SET moderation_status = 'active' WHERE id = 2"))
        connection.execute(text(REPORT_INSERT), {"college": 1, "item": 1, "reporter": 2, "reason": "spam", "status": "open",
                                                 "resolver": None, "at": None})
    engine.dispose()
    with pytest.raises(RuntimeError, match="1 listing report"):
        command.downgrade(config, "20261006_0011")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261007_0012"
        assert connection.execute(text("SELECT COUNT(*) FROM listing_reports")).scalar_one() == 1
    engine.dispose()


def test_0012_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url, config, before = _moderation_0012_db(tmp_path, monkeypatch, "moderation-roundtrip.db")
    command.downgrade(config, "20261006_0011")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261006_0011"
        assert "listing_reports" not in inspect(connection).get_table_names()
        assert "moderation_status" not in {c["name"] for c in inspect(connection).get_columns("items")}
        for table, rows in before.items():
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == rows
        triggers = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert triggers == {"admin_audit_events_no_update", "admin_audit_events_no_delete"}
        with pytest.raises(Exception):  # the 0011 allow-list is back
            with connection.begin_nested():
                connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1,
                                                        "action": "listing.hide", "target_type": "item"})
    engine.dispose()
    command.upgrade(config, "20261007_0012")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261007_0012"
        assert connection.execute(text("SELECT COUNT(*) FROM items WHERE moderation_status = 'active'")).scalar_one() == 2
    engine.dispose()


NOTE_INSERT = ("INSERT INTO claim_moderation_notes (college_id, claim_id, audit_event_id, note, created_at) "
               "VALUES (:college, :claim, :event, :note, '2025-01-01')")


def _claim_moderation_0013_db(tmp_path, monkeypatch, name):
    """0005 seed data upgraded to 0012, plus one 0012-era audit row, then upgraded to 0013."""
    database_url = f"sqlite:///{(tmp_path / name).as_posix()}"
    config = _config(database_url, monkeypatch)
    command.upgrade(config, "20260929_0005")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        _seed_0005(connection)
    engine.dispose()
    command.upgrade(config, "20261007_0012")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": "listing.hide",
                                                "target_type": "item"})
        before = {table: connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()
                  for table in ("colleges", "users", "items", "claims", "listing_reports", "admin_audit_events")}
    engine.dispose()
    command.upgrade(config, "head")
    return database_url, config, before


def test_0013_adds_claim_review_flag_and_append_only_notes(tmp_path, monkeypatch):
    database_url, _, before = _claim_moderation_0013_db(tmp_path, monkeypatch, "claim-moderation.db")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        claims = connection.execute(text("SELECT * FROM claims ORDER BY id")).mappings().all()
        assert [row["review_status"] for row in claims] == ["normal", "normal"]
        assert [{k: v for k, v in row.items() if k != "review_status"} for row in claims] == [dict(r) for r in before["claims"]]
        for table in ("colleges", "users", "items", "listing_reports", "admin_audit_events"):
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == before[table]
        assert connection.execute(text("SELECT COUNT(*) FROM claim_moderation_notes")).scalar_one() == 0
        fks = {fk["name"]: fk for fk in inspect(connection).get_foreign_keys("claim_moderation_notes")}
        assert fks["fk_claim_moderation_notes_claim_same_college"]["constrained_columns"] == ["claim_id", "college_id"]
        assert fks["fk_claim_moderation_notes_audit_event_id"]["referred_table"] == "admin_audit_events"
        assert "ck_claims_review_status" in {c["name"] for c in inspect(connection).get_check_constraints("claims")}
        triggers = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert triggers == {"admin_audit_events_no_update", "admin_audit_events_no_delete",
                            "claim_moderation_notes_no_update", "claim_moderation_notes_no_delete"}

        connection.execute(text("PRAGMA foreign_keys=ON"))
        connection.execute(text("UPDATE claims SET review_status = 'escalated' WHERE id = 1"))
        with pytest.raises(Exception):
            with connection.begin_nested():
                connection.execute(text("UPDATE claims SET review_status = 'urgent' WHERE id = 1"))
        for action in ("claim.reopen", "claim.escalate", "claim.escalation_resolve"):
            connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": action,
                                                    "target_type": "claim"})
        event_id = connection.execute(text("SELECT MAX(id) FROM admin_audit_events")).scalar_one()
        connection.execute(text(NOTE_INSERT), {"college": 1, "claim": 1, "event": event_id, "note": "checked"})
        for bad in ({"college": 1, "claim": 1, "event": event_id, "note": "second note for one event"},
                    {"college": 1, "claim": 99, "event": event_id - 1, "note": "no such claim"},
                    {"college": 1, "claim": 1, "event": 99999, "note": "no such event"}):
            with pytest.raises(Exception):
                with connection.begin_nested():
                    connection.execute(text(NOTE_INSERT), bad)
        for statement in ("UPDATE claim_moderation_notes SET note = 'x'", "DELETE FROM claim_moderation_notes",
                          "DELETE FROM admin_audit_events"):
            with pytest.raises(Exception, match="append-only"):
                with connection.begin_nested():
                    connection.execute(text(statement))
    engine.dispose()


def test_0013_downgrade_refuses_to_lose_claim_moderation(tmp_path, monkeypatch):
    database_url, config, _ = _claim_moderation_0013_db(tmp_path, monkeypatch, "claim-moderation-refuse.db")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE claims SET review_status = 'escalated' WHERE id = 2"))
    engine.dispose()
    with pytest.raises(RuntimeError, match="1 escalated claim"):
        command.downgrade(config, "20261007_0012")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("UPDATE claims SET review_status = 'normal' WHERE id = 2"))
        connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1, "action": "claim.reopen",
                                                "target_type": "claim"})
    engine.dispose()
    with pytest.raises(RuntimeError, match="1 claim-moderation audit event"):
        command.downgrade(config, "20261007_0012")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
    engine.dispose()


def test_0013_downgrade_and_reapply(tmp_path, monkeypatch):
    database_url, config, before = _claim_moderation_0013_db(tmp_path, monkeypatch, "claim-moderation-roundtrip.db")
    command.downgrade(config, "20261007_0012")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261007_0012"
        assert "claim_moderation_notes" not in inspect(connection).get_table_names()
        assert "review_status" not in {c["name"] for c in inspect(connection).get_columns("claims")}
        for table, rows in before.items():
            assert connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all() == rows
        triggers = set(connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'")).scalars())
        assert triggers == {"admin_audit_events_no_update", "admin_audit_events_no_delete"}
        with pytest.raises(Exception):  # the 0012 allow-list is back
            with connection.begin_nested():
                connection.execute(text(AUDIT_INSERT), {"college": 1, "actor_type": "user", "actor": 1,
                                                        "action": "claim.escalate", "target_type": "claim"})
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "20261008_0013"
        assert connection.execute(text("SELECT COUNT(*) FROM claims WHERE review_status = 'normal'")).scalar_one() == 2
    engine.dispose()
