"""Server-backed notifications.

Revision ID: 20261002_0007
Revises: 20261001_0006

Additions only:
- UNIQUE (id, college_id) on claims, so notifications can reference a claim with a
  same-college composite foreign key (id is already unique, so no row can violate it);
- a new ``notifications`` table with same-college composite foreign keys to the
  recipient user, related item and related claim, a per-recipient dedupe key and
  read-state indexes.

No existing rows are rewritten and nothing is backfilled. Downgrade drops only what
this revision added.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261002_0007"
down_revision = "20261001_0006"
branch_labels = None
depends_on = None

NOTIFICATION_TYPES = ("MATCH_FOUND", "CLAIM_SUBMITTED", "CLAIM_APPROVED", "CLAIM_REJECTED", "ITEM_RECOVERED")


def upgrade():
    with op.batch_alter_table("claims") as batch:
        batch.create_unique_constraint("uq_claims_id_college_id", ["id", "college_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("college_id", sa.Integer(), nullable=False),
        sa.Column("recipient_user_id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(32), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("message", sa.String(1000), nullable=False),
        sa.Column("related_item_id", sa.Integer(), nullable=True),
        sa.Column("related_claim_id", sa.Integer(), nullable=True),
        sa.Column("dedupe_key", sa.String(120), nullable=False),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("type IN (" + ", ".join(f"'{t}'" for t in NOTIFICATION_TYPES) + ")", name="ck_notifications_type"),
        sa.UniqueConstraint("recipient_user_id", "dedupe_key", name="uq_notifications_recipient_dedupe"),
        sa.ForeignKeyConstraint(["college_id"], ["colleges.id"], name="fk_notifications_college_id"),
        sa.ForeignKeyConstraint(["recipient_user_id", "college_id"], ["users.id", "users.college_id"],
                                name="fk_notifications_recipient_same_college"),
        sa.ForeignKeyConstraint(["related_item_id", "college_id"], ["items.id", "items.college_id"],
                                name="fk_notifications_item_same_college"),
        sa.ForeignKeyConstraint(["related_claim_id", "college_id"], ["claims.id", "claims.college_id"],
                                name="fk_notifications_claim_same_college"),
    )
    op.create_index("ix_notifications_recipient_read_created", "notifications", ["recipient_user_id", "is_read", "created_at"])
    op.create_index("ix_notifications_college_id", "notifications", ["college_id"])


def downgrade():
    op.drop_index("ix_notifications_college_id", table_name="notifications")
    op.drop_index("ix_notifications_recipient_read_created", table_name="notifications")
    op.drop_table("notifications")
    with op.batch_alter_table("claims") as batch:
        batch.drop_constraint("uq_claims_id_college_id", type_="unique")
