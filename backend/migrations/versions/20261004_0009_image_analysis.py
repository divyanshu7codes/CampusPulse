"""Image analysis: colours, labels and privacy-filtered OCR evidence per item photo.

Revision ID: 20261004_0009
Revises: 20261003_0008

Additions only: one new table, item_image_analyses, with a same-college composite FK
to items (id, college_id), a unique item_id (one row per item) and a status check.
No existing item, photo, vector or claim is touched, and nothing is backfilled here:
existing photos are analysed later, on demand, with `python -m app.cli images analyze`.
Raw OCR text has no column; identifier-like text exists only as keyed hashes.

Downgrade drops only this table.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261004_0009"
down_revision = "20261003_0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "item_image_analyses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("college_id", sa.Integer(), nullable=False),
        sa.Column("image_path", sa.String(500), nullable=False),
        sa.Column("analyzer_version", sa.String(120), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_code", sa.String(40), nullable=True),
        sa.Column("colors", sa.JSON(), nullable=False),
        sa.Column("attributes", sa.JSON(), nullable=False),
        sa.Column("ocr_terms", sa.JSON(), nullable=False),
        sa.Column("identifier_hashes", sa.JSON(), nullable=False),
        sa.Column("sensitive_text_detected", sa.Boolean(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["item_id", "college_id"], ["items.id", "items.college_id"],
                                name="fk_item_image_analyses_item_same_college"),
        sa.UniqueConstraint("item_id", name="uq_item_image_analyses_item_id"),
        sa.CheckConstraint("status IN ('pending', 'done', 'failed', 'skipped')", name="ck_item_image_analyses_status"),
    )


def downgrade():
    op.drop_table("item_image_analyses")
