"""Listing moderation: member reports and admin hide/restore.

Revision ID: 20261007_0012
Revises: 20261006_0011

Additions only:
- items.moderation_status ('active' | 'hidden', NOT NULL, server default 'active', check
  constraint ck_items_moderation_status). Every existing listing stays 'active'.
- listing_reports: one member report about one listing. Same-college composite FKs from
  (item_id, college_id) to items and from (reporter_id, college_id) / (resolved_by_id,
  college_id) to users; allow-listed reason and status; a resolution check (open reports
  have no resolver, closed ones must); a (college_id, status, id) index for the queue and
  a partial unique index allowing one open report per (item, reporter, reason).
- admin_audit_events also allows the listing.* actions and the 'item' and
  'listing_report' target types. Existing audit rows are kept unchanged (SQLite rebuilds
  the table and re-creates its append-only triggers; PostgreSQL only swaps constraints).

Downgrade refuses to run while any listing is hidden, any report exists or any listing.*
audit event exists: it would otherwise unhide listings or lose moderation history.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261007_0012"
down_revision = "20261006_0011"
branch_labels = None
depends_on = None

# Frozen copies of the values at these revisions.
ACTIONS_0011 = ("claim.approve", "claim.reject", "claim.auto_reject", "admin.grant", "admin.revoke", "admin.auto_grant",
                "user.suspend", "user.reactivate")
ACTIONS_0012 = ACTIONS_0011 + ("listing.report", "listing.hide", "listing.restore", "listing.report_resolve",
                               "listing.report_dismiss")
TARGETS_0011 = ("claim", "user")
TARGETS_0012 = TARGETS_0011 + ("item", "listing_report")
REPORT_REASONS = ("spam", "duplicate", "inappropriate", "suspicious", "wrong_category", "personal_information", "other")
REPORT_STATUSES = ("open", "dismissed", "resolved")
OPEN_REPORT_CONDITION = "status = 'open'"
MESSAGE = "admin_audit_events is append-only"
SQLITE_TRIGGERS = [
    f"CREATE TRIGGER IF NOT EXISTS admin_audit_events_no_update BEFORE UPDATE ON admin_audit_events "
    f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END",
    f"CREATE TRIGGER IF NOT EXISTS admin_audit_events_no_delete BEFORE DELETE ON admin_audit_events "
    f"BEGIN SELECT RAISE(ABORT, '{MESSAGE}'); END",
]


def _sql_in(values):
    return ", ".join(f"'{value}'" for value in values)


def _audit_table(actions, targets):
    """admin_audit_events as 0010 created it, with the given action/target allow-lists (SQLite rebuild)."""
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
        sa.CheckConstraint(f"target_type IN ({_sql_in(targets)})", name="ck_admin_audit_events_target_type"),
        sa.CheckConstraint("actor_type IN ('user', 'cli', 'system')", name="ck_admin_audit_events_actor_type"),
        sa.CheckConstraint("(actor_type = 'user' AND actor_id IS NOT NULL) OR (actor_type <> 'user' AND actor_id IS NULL)",
                           name="ck_admin_audit_events_actor"),
        sa.Index("ix_admin_audit_events_college_created", "college_id", "created_at"),
        sa.Index("ix_admin_audit_events_actor_created", "actor_id", "created_at"),
        sa.Index("ix_admin_audit_events_college_target", "college_id", "target_type", "target_id"),
    )


def _set_audit_allow_lists(actions, targets):
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("admin_audit_events", copy_from=_audit_table(actions, targets), recreate="always"):
            pass
        for statement in SQLITE_TRIGGERS:  # dropped with the old table
            op.execute(statement)
    else:
        for name, column, values in (("ck_admin_audit_events_action", "action", actions),
                                     ("ck_admin_audit_events_target_type", "target_type", targets)):
            op.drop_constraint(name, "admin_audit_events", type_="check")
            op.create_check_constraint(name, "admin_audit_events", f"{column} IN ({_sql_in(values)})")


def upgrade():
    with op.batch_alter_table("items") as batch:
        batch.add_column(sa.Column("moderation_status", sa.String(16), nullable=False, server_default="active"))
        batch.create_check_constraint("ck_items_moderation_status", "moderation_status IN ('active', 'hidden')")

    op.create_table(
        "listing_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("college_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("reporter_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("details", sa.String(500), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("resolved_by_id", sa.Integer(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["college_id"], ["colleges.id"], name="fk_listing_reports_college_id"),
        sa.ForeignKeyConstraint(["item_id", "college_id"], ["items.id", "items.college_id"],
                                name="fk_listing_reports_item_same_college"),
        sa.ForeignKeyConstraint(["reporter_id", "college_id"], ["users.id", "users.college_id"],
                                name="fk_listing_reports_reporter_same_college"),
        sa.ForeignKeyConstraint(["resolved_by_id", "college_id"], ["users.id", "users.college_id"],
                                name="fk_listing_reports_resolver_same_college"),
        sa.CheckConstraint(f"reason IN ({_sql_in(REPORT_REASONS)})", name="ck_listing_reports_reason"),
        sa.CheckConstraint(f"status IN ({_sql_in(REPORT_STATUSES)})", name="ck_listing_reports_status"),
        sa.CheckConstraint("(status = 'open' AND resolved_by_id IS NULL AND resolved_at IS NULL) OR "
                           "(status <> 'open' AND resolved_by_id IS NOT NULL AND resolved_at IS NOT NULL)",
                           name="ck_listing_reports_resolution"),
    )
    op.create_index("ix_listing_reports_college_status_id", "listing_reports", ["college_id", "status", "id"])
    op.create_index("ix_listing_reports_item_id", "listing_reports", ["item_id"])
    op.create_index("uq_listing_reports_one_open", "listing_reports", ["item_id", "reporter_id", "reason"], unique=True,
                    postgresql_where=sa.text(OPEN_REPORT_CONDITION), sqlite_where=sa.text(OPEN_REPORT_CONDITION))

    _set_audit_allow_lists(ACTIONS_0012, TARGETS_0012)


def downgrade():
    bind = op.get_bind()
    hidden = bind.execute(sa.text("SELECT COUNT(*) FROM items WHERE moderation_status <> 'active'")).scalar_one()
    reports = bind.execute(sa.text("SELECT COUNT(*) FROM listing_reports")).scalar_one()
    events = bind.execute(sa.text("SELECT COUNT(*) FROM admin_audit_events WHERE action LIKE 'listing.%'")).scalar_one()
    if hidden or reports or events:
        raise RuntimeError(f"Refusing to downgrade 20261007_0012: {hidden} hidden listing(s), {reports} listing report(s) and "
                           f"{events} listing audit event(s) exist; downgrading would unhide listings or delete "
                           "moderation history.")
    _set_audit_allow_lists(ACTIONS_0011, TARGETS_0011)
    op.drop_index("uq_listing_reports_one_open", table_name="listing_reports")
    op.drop_index("ix_listing_reports_item_id", table_name="listing_reports")
    op.drop_index("ix_listing_reports_college_status_id", table_name="listing_reports")
    op.drop_table("listing_reports")
    with op.batch_alter_table("items") as batch:
        batch.drop_constraint("ck_items_moderation_status", type_="check")
        batch.drop_column("moderation_status")
