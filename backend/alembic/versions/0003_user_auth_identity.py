"""Persist the stable managed-provider identity on users."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("auth_provider", sa.String(512), nullable=True))
    op.add_column("users", sa.Column("auth_subject", sa.String(255), nullable=True))
    op.create_unique_constraint("uq_user_auth_identity", "users", ["auth_provider", "auth_subject"])
    op.create_check_constraint(
        "ck_user_auth_identity_pair", "users",
        "(auth_provider IS NULL AND auth_subject IS NULL) OR "
        "(auth_provider IS NOT NULL AND auth_subject IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_user_auth_identity_pair", "users", type_="check")
    op.drop_constraint("uq_user_auth_identity", "users", type_="unique")
    op.drop_column("users", "auth_subject")
    op.drop_column("users", "auth_provider")
