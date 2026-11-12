"""Add unrestricted, subscription-owned monitoring policies."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    table = "monitored_repositories"
    op.add_column(table, sa.Column("policy_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    rules = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column(table, sa.Column("branch_rules", rules))
    op.add_column(table, sa.Column("language_rules", rules))
    op.add_column(table, sa.Column("policy_revision", sa.Uuid()))
    if op.get_context().dialect.name == "postgresql":
        for column, count, size in (("branch_rules", 32, 40000), ("language_rules", 5, 256)):
            op.create_check_constraint(
                f"ck_monitored_{column}_size", table,
                f"{column} IS NULL OR CASE WHEN jsonb_typeof({column}) = 'array' "
                f"THEN jsonb_array_length({column}) BETWEEN 1 AND {count} "
                f"AND octet_length({column}::text) <= {size} ELSE false END",
            )


def downgrade():
    for column in ("policy_revision", "language_rules", "branch_rules", "policy_enabled"):
        op.drop_column("monitored_repositories", column)
