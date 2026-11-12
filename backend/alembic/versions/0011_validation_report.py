"""Persist versioned validation evidence alongside each completed review."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column(
        "validation_report", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True,
    ))


def downgrade() -> None:
    op.drop_column("reviews", "validation_report")
