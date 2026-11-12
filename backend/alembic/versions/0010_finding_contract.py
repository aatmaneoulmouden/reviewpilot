"""Add explicit evidence and impact while preserving historical findings."""

from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("review_findings", sa.Column("evidence", sa.Text(), nullable=True))
    op.add_column("review_findings", sa.Column("impact", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("review_findings", "impact")
    op.drop_column("review_findings", "evidence")
