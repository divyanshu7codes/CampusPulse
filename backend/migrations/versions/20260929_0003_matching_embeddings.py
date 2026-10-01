"""Add item text embeddings and pgvector nearest-neighbor indexes.

Revision ID: 20260929_0003
Revises: 20260929_0002

The text vector is nullable so existing rows remain valid. Existing image vectors
are indexed as they stand; no records or claim-verification data are rewritten.
"""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision = "20260929_0003"
down_revision = "20260929_0002"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    text_type = Vector(512) if bind.dialect.name == "postgresql" else sa.JSON()
    op.add_column("items", sa.Column("text_embedding", text_type, nullable=True))
    if bind.dialect.name == "postgresql":
        op.execute("CREATE INDEX IF NOT EXISTS ix_items_embedding_hnsw ON items USING hnsw (embedding vector_cosine_ops)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_items_text_embedding_hnsw ON items USING hnsw (text_embedding vector_cosine_ops)")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_items_text_embedding_hnsw")
        op.execute("DROP INDEX IF EXISTS ix_items_embedding_hnsw")
    op.drop_column("items", "text_embedding")
