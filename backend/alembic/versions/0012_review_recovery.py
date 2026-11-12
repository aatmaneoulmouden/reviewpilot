"""Add durable recovery metadata and the Partial lifecycle state."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("reviews", sa.Column("retry_at", sa.DateTime(timezone=True)))
    op.add_column("reviews", sa.Column("recovery", sa.JSON().with_variant(postgresql.JSONB(), "postgresql")))
    op.add_column("reviews", sa.Column("claim_token", sa.String(36)))
    op.add_column("reviews", sa.Column("pinned_base_sha", sa.String(40)))
    op.add_column("reviews", sa.Column("reconciliation_source", sa.Boolean(), nullable=False,
                                       server_default=sa.false()))
    op.drop_constraint("review_status", "reviews", type_="check")
    op.create_check_constraint("review_status", "reviews",
                               "status IN ('Queued', 'Running', 'Completed', 'Partial', 'Failed')")
    op.create_index("ix_review_recovery_due", "reviews", ["dispatch_after", "created_at"],
                    postgresql_where=sa.text("status = 'Queued'"))
    op.create_index("ix_review_pending_owner", "reviews", ["quota_installation_id"],
                    postgresql_where=sa.text("status IN ('Queued', 'Running')"))
    op.create_table("review_reconciliation_checkpoint",
                    sa.Column("id", sa.Integer(), primary_key=True),
                    sa.Column("repository_id", sa.Uuid()),
                    sa.Column("pr_page", sa.Integer(), nullable=False, server_default="1"),
                    sa.Column("pr_offset", sa.Integer(), nullable=False, server_default="0"),
                    sa.Column("lease_until", sa.DateTime(timezone=True)),
                    sa.Column("lease_token", sa.String(36)))


def downgrade():
    # Do not rewrite or hide Partial reports to force an older binary to read them.
    # The old constraint rejects downgrade when Partial rows exist.
    op.drop_constraint("review_status", "reviews", type_="check")
    op.create_check_constraint("review_status", "reviews",
                               "status IN ('Queued', 'Running', 'Completed', 'Failed')")
    op.drop_table("review_reconciliation_checkpoint")
    op.drop_index("ix_review_pending_owner", table_name="reviews")
    op.drop_index("ix_review_recovery_due", table_name="reviews")
    for name in ("reconciliation_source", "pinned_base_sha", "claim_token", "recovery", "retry_at"):
        op.drop_column("reviews", name)
