"""Link manual retries to failed reviews and pin the admission snapshot."""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column("retry_of_review_id", sa.Uuid(), nullable=True))
    op.add_column("reviews", sa.Column("retry_connection_id", sa.Uuid(), nullable=True))
    op.add_column("reviews", sa.Column("base_commit_sha", sa.String(40), nullable=True))
    op.create_foreign_key("fk_review_retry_parent", "reviews", "reviews", ["retry_of_review_id"], ["id"])
    op.create_foreign_key("fk_review_retry_connection", "reviews", "github_connections", ["retry_connection_id"], ["id"])
    op.create_unique_constraint("uq_review_retry_parent", "reviews", ["retry_of_review_id"])
    op.create_check_constraint(
        "ck_review_retry_metadata", "reviews",
        "(retry_of_review_id IS NULL AND retry_connection_id IS NULL AND base_commit_sha IS NULL) OR "
        "(retry_of_review_id IS NOT NULL AND retry_of_review_id <> id AND retry_connection_id IS NOT NULL "
        "AND base_commit_sha IS NOT NULL AND length(base_commit_sha) = 40 AND github_delivery_id IS NULL "
        "AND quota_installation_id IS NOT NULL)",
    )
    op.create_index("ix_review_pending_retry_owner", "reviews", ["quota_installation_id"],
                    postgresql_where=sa.text("retry_of_review_id IS NOT NULL AND status IN ('Queued', 'Running')"))


def downgrade() -> None:
    op.drop_index("ix_review_pending_retry_owner", table_name="reviews")
    op.drop_constraint("ck_review_retry_metadata", "reviews", type_="check")
    op.drop_constraint("uq_review_retry_parent", "reviews", type_="unique")
    op.drop_constraint("fk_review_retry_connection", "reviews", type_="foreignkey")
    op.drop_constraint("fk_review_retry_parent", "reviews", type_="foreignkey")
    op.drop_column("reviews", "base_commit_sha")
    op.drop_column("reviews", "retry_connection_id")
    op.drop_column("reviews", "retry_of_review_id")
