"""Deduplicate webhook reviews while retaining explicit reruns.

Revision ID: 0005
Revises: 0004
"""

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column("github_delivery_id", sa.String(255), nullable=True))
    op.create_unique_constraint("uq_reviews_github_delivery_id", "reviews", ["github_delivery_id"])
    op.create_index("uq_review_webhook_pr_commit", "reviews", ["pull_request_id", "commit_sha"],
                    unique=True, postgresql_where=sa.text("github_delivery_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_review_webhook_pr_commit", table_name="reviews")
    op.drop_constraint("uq_reviews_github_delivery_id", "reviews", type_="unique")
    op.drop_column("reviews", "github_delivery_id")
