"""Multi-college tenancy: colleges table and college_id on users, items and claims.

Revision ID: 20261001_0006
Revises: 20260929_0005

Non-destructive, in order:
1. create ``colleges``;
2. add nullable ``college_id`` to users, items and claims;
3. if any users/items/claims exist, create one placeholder college
   ("Default College", slug ``default``) with registration CLOSED and the
   app's configured campus centre, and backfill every existing row into it;
4. verify that no row was left without a college;
5. only then make ``college_id`` NOT NULL and add foreign keys, same-college
   composite keys and indexes.

No real college names or email domains are invented. A fresh database gets no
college; create colleges with ``python -m app.cli colleges create``.
Existing rows, photos, vectors, claims and statuses are not modified apart from
``college_id``. Downgrade refuses to merge tenants when more than one college exists.
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "20261001_0006"
down_revision = "20260929_0005"
branch_labels = None
depends_on = None

DEFAULT_SLUG = "default"
DEFAULT_NAME = "Default College"
TENANT_TABLES = ("users", "items", "claims")


def _campus_center() -> tuple[float, float]:
    # The same configured centre the app already used before colleges existed.
    from app.config import settings
    return settings.campus_lat, settings.campus_lng


def upgrade():
    bind = op.get_bind()
    op.create_table(
        "colleges",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("slug", sa.String(64), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("membership_policy", sa.String(40), nullable=False, server_default="closed"),
        sa.Column("allowed_email_domains", sa.JSON(), nullable=False),
        sa.Column("join_code_hash", sa.String(255), nullable=True),
        sa.Column("center_latitude", sa.Float(), nullable=False),
        sa.Column("center_longitude", sa.Float(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("slug", name="uq_colleges_slug"),
        sa.UniqueConstraint("name", name="uq_colleges_name"),
        sa.CheckConstraint("membership_policy IN ('closed', 'email_domain', 'join_code', "
                           "'email_domain_or_join_code', 'email_domain_and_join_code')",
                           name="ck_colleges_membership_policy"),
    )

    for table in TENANT_TABLES:
        op.add_column(table, sa.Column("college_id", sa.Integer(), nullable=True))

    existing = {table: bind.execute(sa.text(f"SELECT COUNT(*) FROM {table}")).scalar_one() for table in TENANT_TABLES}
    if any(existing.values()):
        latitude, longitude = _campus_center()
        colleges = sa.table("colleges",
                            sa.column("slug", sa.String), sa.column("name", sa.String),
                            sa.column("membership_policy", sa.String), sa.column("allowed_email_domains", sa.JSON),
                            sa.column("join_code_hash", sa.String), sa.column("center_latitude", sa.Float),
                            sa.column("center_longitude", sa.Float), sa.column("is_active", sa.Boolean),
                            sa.column("created_at", sa.DateTime(timezone=True)))
        bind.execute(colleges.insert().values(
            slug=DEFAULT_SLUG, name=DEFAULT_NAME, membership_policy="closed", allowed_email_domains=[],
            join_code_hash=None, center_latitude=latitude, center_longitude=longitude, is_active=True,
            created_at=datetime.now(timezone.utc)))
        default_id = bind.execute(sa.text("SELECT id FROM colleges WHERE slug = :slug"), {"slug": DEFAULT_SLUG}).scalar_one()
        for table in TENANT_TABLES:
            bind.execute(sa.text(f"UPDATE {table} SET college_id = :college_id WHERE college_id IS NULL"),
                         {"college_id": default_id})

    for table in TENANT_TABLES:
        missing = bind.execute(sa.text(f"SELECT COUNT(*) FROM {table} WHERE college_id IS NULL")).scalar_one()
        if missing:
            raise RuntimeError(f"Backfill incomplete: {missing} {table} rows have no college; aborting before constraints")

    with op.batch_alter_table("users") as batch:
        batch.alter_column("college_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key("fk_users_college_id", "colleges", ["college_id"], ["id"])
        batch.create_unique_constraint("uq_users_id_college_id", ["id", "college_id"])
        batch.create_index("ix_users_college_id", ["college_id"])

    with op.batch_alter_table("items") as batch:
        batch.alter_column("college_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key("fk_items_college_id", "colleges", ["college_id"], ["id"])
        batch.create_unique_constraint("uq_items_id_college_id", ["id", "college_id"])
        batch.create_foreign_key("fk_items_owner_same_college", "users", ["owner_id", "college_id"], ["id", "college_id"])
        batch.create_index("ix_items_college_id", ["college_id"])
        batch.create_index("ix_items_college_id_status", ["college_id", "status"])

    with op.batch_alter_table("claims") as batch:
        batch.alter_column("college_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key("fk_claims_college_id", "colleges", ["college_id"], ["id"])
        batch.create_foreign_key("fk_claims_item_same_college", "items", ["item_id", "college_id"], ["id", "college_id"])
        batch.create_foreign_key("fk_claims_claimant_same_college", "users", ["claimant_id", "college_id"], ["id", "college_id"])
        batch.create_foreign_key("fk_claims_reviewer_same_college", "users", ["reviewed_by_id", "college_id"], ["id", "college_id"])
        batch.create_index("ix_claims_college_id", ["college_id"])


def downgrade():
    bind = op.get_bind()
    colleges = bind.execute(sa.text("SELECT COUNT(*) FROM colleges")).scalar_one()
    if colleges > 1:
        raise RuntimeError(
            "Refusing to downgrade: more than one college exists and removing college_id would merge "
            "their users, reports and claims. Export or separate the data first.")

    with op.batch_alter_table("claims") as batch:
        batch.drop_index("ix_claims_college_id")
        batch.drop_constraint("fk_claims_reviewer_same_college", type_="foreignkey")
        batch.drop_constraint("fk_claims_claimant_same_college", type_="foreignkey")
        batch.drop_constraint("fk_claims_item_same_college", type_="foreignkey")
        batch.drop_constraint("fk_claims_college_id", type_="foreignkey")
        batch.drop_column("college_id")

    with op.batch_alter_table("items") as batch:
        batch.drop_index("ix_items_college_id_status")
        batch.drop_index("ix_items_college_id")
        batch.drop_constraint("fk_items_owner_same_college", type_="foreignkey")
        batch.drop_constraint("uq_items_id_college_id", type_="unique")
        batch.drop_constraint("fk_items_college_id", type_="foreignkey")
        batch.drop_column("college_id")

    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_college_id")
        batch.drop_constraint("uq_users_id_college_id", type_="unique")
        batch.drop_constraint("fk_users_college_id", type_="foreignkey")
        batch.drop_column("college_id")

    op.drop_table("colleges")
