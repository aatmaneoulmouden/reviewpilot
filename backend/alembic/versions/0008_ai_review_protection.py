"""Durable paid attempts, installation quotas and recoverable dispatch."""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column("quota_installation_id", sa.BigInteger(), nullable=True))
    op.add_column("reviews", sa.Column("dispatch_after", sa.DateTime(timezone=True), nullable=True))
    op.create_table("ai_quota_owners",
                    sa.Column("installation_id", sa.BigInteger(), primary_key=True),
                    sa.Column("lock_version", sa.Integer(), nullable=False, server_default="0"))
    op.create_table("ai_review_attempts",
                    sa.Column("review_id", sa.Uuid(), sa.ForeignKey("reviews.id"), primary_key=True),
                    sa.Column("installation_id", sa.BigInteger(), sa.ForeignKey("ai_quota_owners.installation_id"), nullable=False),
                    sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("released_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_ai_attempt_owner_time", "ai_review_attempts", ["installation_id", "attempted_at"])
    op.create_index("ix_ai_attempt_owner_lease", "ai_review_attempts", ["installation_id", "expires_at"])
    op.create_table("webhook_review_deliveries",
                    sa.Column("id", sa.String(255), primary_key=True),
                    sa.Column("review_id", sa.Uuid(), sa.ForeignKey("reviews.id"), nullable=False))
    op.create_index("ix_webhook_review_deliveries_review_id", "webhook_review_deliveries", ["review_id"])
    op.execute("INSERT INTO webhook_review_deliveries (id, review_id) "
               "SELECT github_delivery_id, id FROM reviews WHERE github_delivery_id IS NOT NULL")


def downgrade() -> None:
    op.drop_table("webhook_review_deliveries")
    op.drop_table("ai_review_attempts")
    op.drop_table("ai_quota_owners")
    op.drop_column("reviews", "dispatch_after")
    op.drop_column("reviews", "quota_installation_id")
