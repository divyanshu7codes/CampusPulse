"""Account status for admin user management.

Revision ID: 20261006_0011
Revises: 20261005_0010

Additions only:
- users.status ('active' | 'suspended', NOT NULL, server default 'active', check
  constraint ck_users_status). Every existing account becomes 'active': nobody is
  suspended by the migration.
- admin_audit_events.action also allows 'user.suspend' and 'user.reactivate'. Existing
  audit rows are kept unchanged. On SQLite the table is rebuilt to change its check
  constraint (rows copied as-is) and its append-only triggers are re-created; on
  PostgreSQL only the constraint is swapped, and the triggers stay in place.

Downgrade refuses to run while any account is suspended or any user.* audit event
exists (dropping either would silently reactivate accounts or lose audit history).
"""
from alembic import op
import sqlalchemy as sa

revision = "20261006_0011"
down_revision = "20261005_0010"
branch_labels = None
depends_on = None

# Frozen copies of the values at this revision.
ACTIONS_0010 = ("claim.approve", "claim.reject", "claim.auto_reject", "admin.grant", "admin.revoke", "admin.auto_grant")
ACTIONS_0011 = ACTIONS_0010 + ("user.suspend", "user.reactivate")
MESSAGE = "admin_audit_events is append-only"
SQLITE_TRIGGERS = [
    f"CREATE TRIGGER IF NOT EXISTS admin_audit_events_no_update BEFORE UPDATE ON admin_audit_events "
    f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END",
    f"CREATE TRIGGER IF NOT EXISTS admin_audit_events_no_delete BEFORE DELETE ON admin_audit_events "
    f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END",
]
USER_STATUS_CHECK = "status IN ('active', 'suspended')"


def _sql_in(values):
    return ", ".join(f"'{value}'" for value in values)


def _audit_table(actions):
    """admin_audit_events exactly as 0010 created it, with the given action allow-list (SQLite rebuild)."""
    metadata = sa.MetaData()
    sa.Table("colleges", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("college_id", sa.Integer()))
    return sa.Table(
        "admin_audit_events", metadata,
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
        sa.CheckConstraint(f"action IN ({_sql_in(actions)})", name="ck_admin_audit_events_action"),
        sa.CheckConstraint("target_type IN ('claim', 'user')", name="ck_admin_audit_events_target_type"),
        sa.CheckConstraint("actor_type IN ('user', 'cli', 'system')", name="ck_admin_audit_events_actor_type"),
        sa.CheckConstraint("(actor_type = 'user' AND actor_id IS NOT NULL) OR (actor_type <> 'user' AND actor_id IS NULL)",
                           name="ck_admin_audit_events_actor"),
        sa.Index("ix_admin_audit_events_college_created", "college_id", "created_at"),
        sa.Index("ix_admin_audit_events_actor_created", "actor_id", "created_at"),
        sa.Index("ix_admin_audit_events_college_target", "college_id", "target_type", "target_id"),
    )


def _set_audit_actions(actions):
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("admin_audit_events", copy_from=_audit_table(actions), recreate="always"):
            pass
        for statement in SQLITE_TRIGGERS:  # dropped with the old table
            op.execute(statement)
    else:
        op.drop_constraint("ck_admin_audit_events_action", "admin_audit_events", type_="check")
        op.create_check_constraint("ck_admin_audit_events_action", "admin_audit_events", f"action IN ({_sql_in(actions)})")


def upgrade():
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("status", sa.String(16), nullable=False, server_default="active"))
        batch.create_check_constraint("ck_users_status", USER_STATUS_CHECK)
    _set_audit_actions(ACTIONS_0011)


def downgrade():
    bind = op.get_bind()
    suspended = bind.execute(sa.text("SELECT COUNT(*) FROM users WHERE status <> 'active'")).scalar_one()
    events = bind.execute(sa.text("SELECT COUNT(*) FROM admin_audit_events WHERE action IN ('user.suspend', 'user.reactivate')")).scalar_one()
    if suspended or events:
        raise RuntimeError(f"Refusing to downgrade 20261006_0011: {suspended} suspended account(s) and {events} account-status "
                           "audit event(s) exist; downgrading would reactivate accounts or require deleting audit history.")
    _set_audit_actions(ACTIONS_0010)
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("ck_users_status", type_="check")
        batch.drop_column("status")
