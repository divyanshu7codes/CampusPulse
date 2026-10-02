"""Admin audit log: an append-only, college-scoped record of sensitive actions.

Revision ID: 20261005_0010
Revises: 20261004_0009

Additions only: one new table, admin_audit_events, with
- college_id (NOT NULL, FK to colleges) and a same-college composite FK from
  (actor_id, college_id) to users (id, college_id), so a member actor always belongs to
  the event's college;
- check constraints that allow-list action, target_type and actor_type, and require
  actor_id exactly when actor_type = 'user' (CLI and automatic rules have no account);
- indexes on (college_id, created_at), (actor_id, created_at) and
  (college_id, target_type, target_id);
- triggers that refuse UPDATE and DELETE (PostgreSQL and SQLite).
No existing row is touched and nothing is backfilled.

Downgrade drops only this table and its trigger function.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261005_0010"
down_revision = "20261004_0009"
branch_labels = None
depends_on = None

# Frozen copies of the values in app.models at this revision (a later model change needs a new migration).
AUDIT_ACTIONS = ("claim.approve", "claim.reject", "claim.auto_reject", "admin.grant", "admin.revoke", "admin.auto_grant")
AUDIT_TARGET_TYPES = ("claim", "user")
AUDIT_ACTOR_TYPES = ("user", "cli", "system")
MESSAGE = "admin_audit_events is append-only"
AUDIT_TRIGGER_DDL = {
    "sqlite": [
        f"CREATE TRIGGER admin_audit_events_no_update BEFORE UPDATE ON admin_audit_events "
        f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END",
        f"CREATE TRIGGER admin_audit_events_no_delete BEFORE DELETE ON admin_audit_events "
        f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END",
    ],
    "postgresql": [
        "CREATE OR REPLACE FUNCTION admin_audit_events_append_only() RETURNS trigger LANGUAGE plpgsql AS "
        f"$$ BEGIN RAISE EXCEPTION '{MESSAGE}'; END $$",
        "CREATE TRIGGER admin_audit_events_no_update_delete BEFORE UPDATE OR DELETE ON admin_audit_events "
        "FOR EACH ROW EXECUTE FUNCTION admin_audit_events_append_only()",
    ],
}
AUDIT_POSTGRES_DROP_FUNCTION = "DROP FUNCTION IF EXISTS admin_audit_events_append_only()"


def _sql_in(values):
    return ", ".join(f"'{value}'" for value in values)


def upgrade():
    op.create_table(
        "admin_audit_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("college_id", sa.Integer(), nullable=False),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("target_type", sa.String(16), nullable=False),
        sa.Column("target_id", sa.Integer(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["college_id"], ["colleges.id"], name="fk_admin_audit_events_college_id"),
        sa.ForeignKeyConstraint(["actor_id", "college_id"], ["users.id", "users.college_id"],
                                name="fk_admin_audit_events_actor_same_college"),
        sa.CheckConstraint(f"action IN ({_sql_in(AUDIT_ACTIONS)})", name="ck_admin_audit_events_action"),
        sa.CheckConstraint(f"target_type IN ({_sql_in(AUDIT_TARGET_TYPES)})", name="ck_admin_audit_events_target_type"),
        sa.CheckConstraint(f"actor_type IN ({_sql_in(AUDIT_ACTOR_TYPES)})", name="ck_admin_audit_events_actor_type"),
        sa.CheckConstraint("(actor_type = 'user' AND actor_id IS NOT NULL) OR (actor_type <> 'user' AND actor_id IS NULL)",
                           name="ck_admin_audit_events_actor"),
    )
    op.create_index("ix_admin_audit_events_college_created", "admin_audit_events", ["college_id", "created_at"])
    op.create_index("ix_admin_audit_events_actor_created", "admin_audit_events", ["actor_id", "created_at"])
    op.create_index("ix_admin_audit_events_college_target", "admin_audit_events", ["college_id", "target_type", "target_id"])
    for statement in AUDIT_TRIGGER_DDL.get(op.get_bind().dialect.name, []):
        op.execute(statement)


def downgrade():
    op.drop_table("admin_audit_events")  # its triggers go with it
    if op.get_bind().dialect.name == "postgresql":
        op.execute(AUDIT_POSTGRES_DROP_FUNCTION)
