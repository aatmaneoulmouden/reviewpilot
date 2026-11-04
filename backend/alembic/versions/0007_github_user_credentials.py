"""Persist encrypted GitHub user credentials for live repository checks."""

from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "github_installation_deliveries",
        sa.Column("id", sa.String(255), primary_key=True),
        sa.Column("installation_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
    )
    op.create_index("ix_github_installation_deliveries_installation_id",
                    "github_installation_deliveries", ["installation_id"])
    op.create_table(
        "github_removed_repositories",
        sa.Column("installation_id", sa.BigInteger(), primary_key=True),
        sa.Column("repository_id", sa.BigInteger(), primary_key=True),
    )
    op.add_column("github_connections", sa.Column("encrypted_user_credentials", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_table("github_removed_repositories")
    op.drop_index("ix_github_installation_deliveries_installation_id", table_name="github_installation_deliveries")
    op.drop_table("github_installation_deliveries")
    op.drop_column("github_connections", "encrypted_user_credentials")
