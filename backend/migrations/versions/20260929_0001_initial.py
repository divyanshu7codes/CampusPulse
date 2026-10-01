"""Initial CampusPulse schema.

Revision ID: 20260929_0001
"""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision = "20260929_0001"
down_revision = None
branch_labels = None
depends_on = None

ADOPTION_MARKER = "campuspulse_schema_adoption"


def _record_adoption():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if ADOPTION_MARKER not in tables:
        op.create_table(ADOPTION_MARKER,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("source", sa.String(40), nullable=False))
        op.bulk_insert(sa.table(ADOPTION_MARKER, sa.column("id", sa.Integer), sa.column("source", sa.String)),
                       [{"id": 1, "source": "pre-alembic"}])


def _postgres_relation_diagnostics(bind):
    """Describe persistent relations visible through PostgreSQL's search_path."""
    rows = bind.execute(sa.text("""
        SELECT namespace.nspname AS schema_name,
               relation.relname AS relation_name,
               relation.relkind,
               COALESCE(array_agg(DISTINCT ownership.extension_name)
                   FILTER (WHERE ownership.extension_name IS NOT NULL), ARRAY[]::text[]) AS extensions
        FROM pg_class AS relation
        JOIN pg_namespace AS namespace ON namespace.oid = relation.relnamespace
        LEFT JOIN LATERAL (
            SELECT extension.extname::text AS extension_name
            FROM pg_depend AS dependency
            JOIN pg_extension AS extension ON extension.oid = dependency.refobjid
            WHERE dependency.classid = 'pg_class'::regclass
              AND dependency.objid = relation.oid
              AND dependency.refclassid = 'pg_extension'::regclass
              AND dependency.deptype IN ('e', 'x')
            UNION
            SELECT extension.extname::text AS extension_name
            FROM pg_extension AS extension
            CROSS JOIN LATERAL unnest(extension.extconfig) AS configured_table(relation_oid)
            WHERE configured_table.relation_oid = relation.oid
        ) AS ownership ON TRUE
        WHERE pg_catalog.pg_table_is_visible(relation.oid)
          AND relation.relpersistence <> 't'
          AND relation.relkind IN ('r', 'p')
        GROUP BY namespace.nspname, relation.relname, relation.relkind
        ORDER BY relation.relname
    """)).mappings()
    return [dict(row) for row in rows]


def _application_tables(inspector, bind):
    """Return user tables, excluding objects installed and owned by extensions.

    Alembic's env.py ensures PostgreSQL extensions before revision 0001 runs.
    PostGIS creates ``spatial_ref_sys`` in the active schema, so counting every
    table as application-owned incorrectly classifies a clean database as
    partially initialized. Extension membership is recorded by PostgreSQL in
    pg_depend; using that catalog preserves the guard for unrelated user tables.
    """
    tables = set(inspector.get_table_names()) - {"alembic_version"}
    if bind.dialect.name == "postgresql":
        relations = _postgres_relation_diagnostics(bind)
        extension_tables = {
            relation["relation_name"]
            for relation in relations
            if relation["extensions"]
        }
        tables -= extension_tables
    return tables


def _ensure_no_unrelated_tables(existing_tables, bind, inspector):
    if not existing_tables:
        return
    details = ""
    if bind.dialect.name == "postgresql":
        relations = _postgres_relation_diagnostics(bind)
        details = f" Visible PostgreSQL relations: {relations!r}."
    raise RuntimeError(
        "Cannot initialize CampusPulse over a partial or unrelated database schema."
        f" Application tables detected: {sorted(existing_tables)!r}.{details}"
    )

def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    baseline_tables = {"users", "items", "claims", "match_feedback"}
    existing_tables = _application_tables(inspector, bind)
    if baseline_tables.issubset(existing_tables):
        # The previous app bootstrapped this exact schema with metadata.create_all
        # before Alembic was used. Adopt it as the baseline so revision 0002 can
        # migrate its existing rows rather than failing on CREATE TABLE.
        expected_columns = {
            "users": {"id", "name", "email", "password_hash", "is_admin", "created_at"},
            "items": {"id", "owner_id", "status", "title", "description", "category", "location_name", "latitude", "longitude", "occurred_at", "image_path", "image_metadata", "embedding", "created_at"},
            "claims": {"id", "item_id", "claimant_id", "message", "verification_answer", "status", "created_at"},
            "match_feedback": {"id", "item_a_id", "item_b_id", "score"},
        }
        for table, required in expected_columns.items():
            actual = {column["name"] for column in inspector.get_columns(table)}
            if not required.issubset(actual):
                missing = ", ".join(sorted(required - actual))
                raise RuntimeError(f"Existing {table} table is not the supported pre-Alembic schema; missing: {missing}")
        _record_adoption()
        if bind.dialect.name == "postgresql":
            op.execute("CREATE EXTENSION IF NOT EXISTS vector")
            op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
            item_columns = {column["name"] for column in inspector.get_columns("items")}
            if "location" not in item_columns:
                op.execute("ALTER TABLE items ADD COLUMN location geography(Point, 4326)")
            op.execute("CREATE INDEX IF NOT EXISTS ix_items_location ON items USING GIST (location)")
        return
    _ensure_no_unrelated_tables(existing_tables, bind, inspector)
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
        embedding_type = Vector(512)
    else:
        embedding_type = sa.JSON()
    op.create_table("users",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("name", sa.String(100), nullable=False),
        sa.Column("email", sa.String(255), nullable=False), sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_table("items",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.Enum("lost", "found", "resolved", name="itemstatus"), nullable=False),
        sa.Column("title", sa.String(160), nullable=False), sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", sa.String(80), nullable=False), sa.Column("location_name", sa.String(160), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False), sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False), sa.Column("image_path", sa.String(500)),
        sa.Column("image_metadata", sa.JSON(), nullable=False), sa.Column("embedding", embedding_type),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    for col in ("owner_id", "status", "category", "occurred_at"):
        op.create_index(f"ix_items_{col}", "items", [col])
    if bind.dialect.name == "postgresql":
        # PostGIS geography point supports accurate radius and campus-area queries.
        op.execute("ALTER TABLE items ADD COLUMN location geography(Point, 4326)")
        op.execute("CREATE INDEX ix_items_location ON items USING GIST (location)")
    op.create_table("claims",
        sa.Column("id", sa.Integer(), primary_key=True), sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
        sa.Column("claimant_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False), sa.Column("message", sa.Text(), nullable=False),
        sa.Column("verification_answer", sa.String(500), nullable=False), sa.Column("status", sa.Enum("pending", "approved", "rejected", name="claimstatus"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_claims_item_id", "claims", ["item_id"])
    op.create_index("ix_claims_claimant_id", "claims", ["claimant_id"])
    op.create_table("match_feedback", sa.Column("id", sa.Integer(), primary_key=True), sa.Column("item_a_id", sa.Integer(), nullable=False),
        sa.Column("item_b_id", sa.Integer(), nullable=False), sa.Column("score", sa.Float(), nullable=False))
    op.create_index("ix_match_feedback_item_a_id", "match_feedback", ["item_a_id"])
    op.create_index("ix_match_feedback_item_b_id", "match_feedback", ["item_b_id"])

def downgrade():
    if ADOPTION_MARKER in set(sa.inspect(op.get_bind()).get_table_names()):
        # The application schema predates Alembic. Preserve it and its data when
        # returning to base; the marker also makes a later upgrade safe to repeat.
        return
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_items_location")
        op.execute("ALTER TABLE items DROP COLUMN IF EXISTS location")
    op.drop_table("match_feedback")
    op.drop_table("claims")
    op.drop_table("items")
    op.drop_table("users")
