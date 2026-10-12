"""Record genuine analysis provenance without relabeling historical reviews."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reviews", sa.Column("analysis_provenance", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True))
    op.add_column("reviews", sa.Column("error_code", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("reviews", "error_code")
    op.drop_column("reviews", "analysis_provenance")
