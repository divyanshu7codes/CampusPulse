"""College email verification.

Revision ID: 20261003_0008
Revises: 20261002_0007

Additions only:
- users.email_verified_at (nullable; NULL = unverified). Existing users are NOT
  backfilled: no stored data proves they own their email address, so every existing
  account starts unverified.
- email_verification_tokens: SHA-256 token hashes (never plaintext), same-college
  composite FK to users, unique token hash, (user_id, created_at) index for resend
  limits, and a partial unique index allowing at most one unused, unrevoked token
  per user (PostgreSQL and SQLite both support partial indexes).

Downgrade removes only these additions.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261003_0008"
down_revision = "20261002_0007"
branch_labels = None
depends_on = None

ACTIVE_TOKEN_CONDITION = "used_at IS NULL AND revoked_at IS NULL"


def upgrade():
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "email_verification_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("college_id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id", "college_id"], ["users.id", "users.college_id"],
                                name="fk_email_verification_tokens_user_same_college"),
        sa.UniqueConstraint("token_hash", name="uq_email_verification_tokens_token_hash"),
    )
    op.create_index("ix_email_verification_tokens_user_created", "email_verification_tokens", ["user_id", "created_at"])
    op.create_index("uq_email_verification_tokens_one_active", "email_verification_tokens", ["user_id"], unique=True,
                    postgresql_where=sa.text(ACTIVE_TOKEN_CONDITION), sqlite_where=sa.text(ACTIVE_TOKEN_CONDITION))


def downgrade():
    op.drop_index("uq_email_verification_tokens_one_active", table_name="email_verification_tokens")
    op.drop_index("ix_email_verification_tokens_user_created", table_name="email_verification_tokens")
    op.drop_table("email_verification_tokens")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("email_verified_at")
