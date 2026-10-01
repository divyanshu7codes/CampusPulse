"""Hash item verification secrets and remove legacy plaintext claim answers.

Revision ID: 20260929_0002
Revises: 20260929_0001

Existing items keep working without a question and continue to manual owner review.
Existing claims are retained with verification_passed=NULL; their legacy
verification_answer values are intentionally discarded and cannot be recovered.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260929_0002"
down_revision = "20260929_0001"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("items") as batch:
        batch.add_column(sa.Column("verification_question", sa.String(length=500), nullable=True))
        batch.add_column(sa.Column("verification_answer_hash", sa.String(length=255), nullable=True))

    with op.batch_alter_table("claims") as batch:
        batch.drop_column("verification_answer")
        batch.add_column(sa.Column("verification_passed", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("reviewed_by_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_foreign_key("fk_claims_reviewed_by_users", "users", ["reviewed_by_id"], ["id"])


def downgrade():
    with op.batch_alter_table("claims") as batch:
        batch.drop_constraint("fk_claims_reviewed_by_users", type_="foreignkey")
        batch.drop_column("reviewed_at")
        batch.drop_column("reviewed_by_id")
        batch.drop_column("verification_passed")
        # The old plaintext was deliberately erased. Restored values are blank.
        batch.add_column(sa.Column("verification_answer", sa.String(length=500), nullable=False, server_default=""))
    with op.batch_alter_table("items") as batch:
        batch.drop_column("verification_answer_hash")
        batch.drop_column("verification_question")
