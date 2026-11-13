"""Add opt-in notification preferences and the transactional email outbox."""

from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_preferences",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("completed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("partial", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("failed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("revision > 0", name="ck_notification_preference_revision"),
    )
    op.create_table(
        "review_email_outbox",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("review_id", sa.Uuid(), sa.ForeignKey("reviews.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(12), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("dispatch_after", sa.DateTime(timezone=True)),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("provider", sa.String(12)),
        sa.Column("provider_message_id", sa.String(64)),
        sa.Column("reason", sa.String(32)),
        sa.Column("payload_digest", sa.String(64)),
        sa.Column("possibly_accepted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("review_id", "event", "user_id", name="uq_review_email_event_recipient"),
        sa.CheckConstraint("event IN ('completed', 'partial', 'failed')", name="ck_review_email_event"),
        sa.CheckConstraint("state IN ('pending', 'sending', 'accepted', 'suppressed', 'failed', 'ambiguous')",
                           name="ck_review_email_state"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_review_email_attempts"),
    )
    op.create_index("ix_review_email_due", "review_email_outbox", ["state", "next_attempt_at", "id"])
    op.create_index("ix_review_email_user", "review_email_outbox", ["user_id"])


def downgrade():
    op.drop_table("review_email_outbox")
    op.drop_table("notification_preferences")
