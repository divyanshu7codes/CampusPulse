"""Record the embedding space/provider for each modality.

Revision ID: 20260929_0005
Revises: 20260929_0004

Provider identities prevent a CLIP vector and the offline descriptor from being
compared just because both happen to have 512 dimensions. Existing image vectors
are tagged from their stored analysis metadata; old text vectors without reliable
provenance use lexical comparison until they are regenerated.
"""
import json

from alembic import op
import sqlalchemy as sa

revision = "20260929_0005"
down_revision = "20260929_0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("items", sa.Column("image_embedding_provider", sa.String(length=160), nullable=True))
    op.add_column("items", sa.Column("text_embedding_provider", sa.String(length=160), nullable=True))

    bind = op.get_bind()
    items = sa.table("items", sa.column("id", sa.Integer), sa.column("image_metadata", sa.JSON),
                     sa.column("text_embedding"),
                     sa.column("image_embedding_provider", sa.String(160)),
                     sa.column("text_embedding_provider", sa.String(160)))
    rows = bind.execute(sa.select(items.c.id, items.c.image_metadata)).all()
    for row in rows:
        metadata = row.image_metadata
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except (TypeError, ValueError):
                metadata = {}
        if not isinstance(metadata, dict):
            continue
        provider = metadata.get("embedding_provider")
        if not provider and metadata.get("provider") == "clip":
            provider = f"clip:{metadata.get('model', 'unknown')}"
        elif not provider:
            provider = metadata.get("provider")
        if provider:
            bind.execute(items.update().where(items.c.id == row.id).values(image_embedding_provider=provider))
    # There is no reliable text-model provenance in the old schema. Isolate each
    # old text vector so matching uses lexical comparison instead of mixing spaces.
    old_text_vectors = bind.execute(sa.select(items.c.id).where(items.c.text_embedding.is_not(None))).all()
    for row in old_text_vectors:
        bind.execute(items.update().where(items.c.id == row.id)
                     .values(text_embedding_provider=f"legacy-unverified:{row.id}"))


def downgrade():
    op.drop_column("items", "text_embedding_provider")
    op.drop_column("items", "image_embedding_provider")
