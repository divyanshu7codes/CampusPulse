"""Align the mapped location field and persistent spatial schema.

Revision ID: 20260929_0004
Revises: 20260929_0003

PostgreSQL databases created by earlier revisions already have PostGIS geography;
existing rows with coordinates but no point are backfilled before the GiST index.
SQLite databases receive a nullable text placeholder that is not used for spatial
queries, matching SQLAlchemy metadata while retaining the existing latitude/longitude.
"""
from alembic import op
import sqlalchemy as sa

from app.models import GeographyPoint

revision = "20260929_0004"
down_revision = "20260929_0003"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("items")}
    if "location" not in columns:
        location_type = GeographyPoint() if bind.dialect.name == "postgresql" else sa.Text()
        op.add_column("items", sa.Column("location", location_type, nullable=True))
    if bind.dialect.name == "postgresql":
        op.execute("""
            UPDATE items
            SET location = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography
            WHERE location IS NULL AND latitude IS NOT NULL AND longitude IS NOT NULL
        """)
        op.execute("CREATE INDEX IF NOT EXISTS ix_items_location ON items USING GIST (location)")


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # The geography column and GiST index belong to revision 0001 on PostgreSQL.
        # Revision 0004 only backfills their contents and ensures the index exists.
        return
    columns = {column["name"] for column in sa.inspect(bind).get_columns("items")}
    if "location" in columns:
        op.drop_column("items", "location")
