"""Claim moderation: escalation flag, admin notes and the claim-moderation audit actions.

Revision ID: 20261008_0013
Revises: 20261007_0012

Additions only:
- claims.review_status ('normal' | 'escalated', NOT NULL, server default 'normal', check
  constraint ck_claims_review_status). Every existing claim is 'normal'; no claim's
  pending/approved/rejected status or review fields change.
- claim_moderation_notes: an admin's plain-text note (<= 500 chars) attached to one
  claim-moderation audit event. Same-college composite FK to claims (id, college_id),
  FK and unique key on audit_event_id, and append-only triggers (PostgreSQL and SQLite).
- admin_audit_events also allows 'claim.reopen', 'claim.escalate' and
  'claim.escalation_resolve'. Existing audit rows are kept unchanged (SQLite rebuilds the
  table and re-creates its triggers; PostgreSQL only swaps the constraint).

Downgrade refuses to run while any claim is escalated, any note exists or any of the new
audit events exists: it would otherwise lose moderation state or history.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261008_0013"
down_revision = "20261007_0012"
branch_labels = None
depends_on = None

# Frozen copies of the values at these revisions.
ACTIONS_0012 = ("claim.approve", "claim.reject", "claim.auto_reject", "admin.grant", "admin.revoke", "admin.auto_grant",
                "user.suspend", "user.reactivate", "listing.report", "listing.hide", "listing.restore",
                "listing.report_resolve", "listing.report_dismiss")
NEW_ACTIONS = ("claim.reopen", "claim.escalate", "claim.escalation_resolve")
ACTIONS_0013 = ACTIONS_0012 + NEW_ACTIONS
TARGETS = ("claim", "user", "item", "listing_report")
AUDIT_MESSAGE = "admin_audit_events is append-only"
NOTES_MESSAGE = "claim_moderation_notes is append-only"
AUDIT_SQLITE_TRIGGERS = [
    f"CREATE TRIGGER IF NOT EXISTS admin_audit_events_no_update BEFORE UPDATE ON admin_audit_events "
    f"BEGIN SELECT RAISE(ABORT, '{AUDIT_MESSAGE}'); END",
    f"CREATE TRIGGER IF NOT EXISTS admin_audit_events_no_delete BEFORE DELETE ON admin_audit_events "
    f"BEGIN SELECT RAISE(ABORT, '{AUDIT_MESSAGE}'); END",
]
NOTES_TRIGGERS = {
    "sqlite": [
        f"CREATE TRIGGER claim_moderation_notes_no_update BEFORE UPDATE ON claim_moderation_notes "
        f"BEGIN SELECT RAISE(ABORT, '{NOTES_MESSAGE}'); END",
        f"CREATE TRIGGER claim_moderation_notes_no_delete BEFORE DELETE ON claim_moderation_notes "
        f"BEGIN SELECT RAISE(ABORT, '{NOTES_MESSAGE}'); END",
    ],
    "postgresql": [
        "CREATE OR REPLACE FUNCTION claim_moderation_notes_append_only() RETURNS trigger LANGUAGE plpgsql AS "
        f"$$ BEGIN RAISE EXCEPTION '{NOTES_MESSAGE}'; END $$",
        "CREATE TRIGGER claim_moderation_notes_no_update_delete BEFORE UPDATE OR DELETE ON claim_moderation_notes "
        "FOR EACH ROW EXECUTE FUNCTION claim_moderation_notes_append_only()",
    ],
}


def _sql_in(values):
    return ", ".join(f"'{value}'" for value in values)


def _audit_table(actions):
    """admin_audit_events as 0010 created it, with the given action allow-list (SQLite rebuild)."""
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
        sa.CheckConstraint(f"target_type IN ({_sql_in(TARGETS)})", name="ck_admin_audit_events_target_type"),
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
        for statement in AUDIT_SQLITE_TRIGGERS:  # dropped with the old table
            op.execute(statement)
    else:
        op.drop_constraint("ck_admin_audit_events_action", "admin_audit_events", type_="check")
        op.create_check_constraint("ck_admin_audit_events_action", "admin_audit_events", f"action IN ({_sql_in(actions)})")


def upgrade():
    with op.batch_alter_table("claims") as batch:
        batch.add_column(sa.Column("review_status", sa.String(16), nullable=False, server_default="normal"))
        batch.create_check_constraint("ck_claims_review_status", "review_status IN ('normal', 'escalated')")

    # The audit table is rebuilt (SQLite) before anything references it.
    _set_audit_actions(ACTIONS_0013)

    op.create_table(
        "claim_moderation_notes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("college_id", sa.Integer(), nullable=False),
        sa.Column("claim_id", sa.Integer(), nullable=False),
        sa.Column("audit_event_id", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["college_id"], ["colleges.id"], name="fk_claim_moderation_notes_college_id"),
        sa.ForeignKeyConstraint(["claim_id", "college_id"], ["claims.id", "claims.college_id"],
                                name="fk_claim_moderation_notes_claim_same_college"),
        sa.ForeignKeyConstraint(["audit_event_id"], ["admin_audit_events.id"], name="fk_claim_moderation_notes_audit_event_id"),
        sa.UniqueConstraint("audit_event_id", name="uq_claim_moderation_notes_audit_event_id"),
    )
    op.create_index("ix_claim_moderation_notes_claim_id", "claim_moderation_notes", ["claim_id"])
    for statement in NOTES_TRIGGERS.get(op.get_bind().dialect.name, []):
        op.execute(statement)


def downgrade():
    bind = op.get_bind()
    escalated = bind.execute(sa.text("SELECT COUNT(*) FROM claims WHERE review_status <> 'normal'")).scalar_one()
    notes = bind.execute(sa.text("SELECT COUNT(*) FROM claim_moderation_notes")).scalar_one()
    events = bind.execute(sa.text(f"SELECT COUNT(*) FROM admin_audit_events WHERE action IN ({_sql_in(NEW_ACTIONS)})")).scalar_one()
    if escalated or notes or events:
        raise RuntimeError(f"Refusing to downgrade 20261008_0013: {escalated} escalated claim(s), {notes} moderation note(s) and "
                           f"{events} claim-moderation audit event(s) exist; downgrading would lose moderation state or history.")
    op.drop_index("ix_claim_moderation_notes_claim_id", table_name="claim_moderation_notes")
    op.drop_table("claim_moderation_notes")  # its triggers go with it
    if bind.dialect.name == "postgresql":
        op.execute("DROP FUNCTION IF EXISTS claim_moderation_notes_append_only()")
    _set_audit_actions(ACTIONS_0012)
    with op.batch_alter_table("claims") as batch:
        batch.drop_constraint("ck_claims_review_status", type_="check")
        batch.drop_column("review_status")
