"""Add snapshot versions and append-only finding decisions."""

from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def timestamps():
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade():
    op.add_column("pull_requests", sa.Column("snapshot_event_at", sa.DateTime(timezone=True)))
    op.add_column("pull_requests", sa.Column("snapshot_requires_live", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "review_versions", *timestamps(),
        sa.Column("pull_request_id", sa.Uuid(), sa.ForeignKey("pull_requests.id"), nullable=False),
        sa.Column("head_sha", sa.String(40), nullable=False),
        sa.Column("base_sha", sa.String(40), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("pull_request_id", "head_sha", "base_sha", name="uq_review_version_snapshot"),
        sa.UniqueConstraint("pull_request_id", "id", name="uq_review_version_pr_id"),
        sa.CheckConstraint("length(head_sha) = 40 AND length(base_sha) = 40", name="ck_review_version_shas"),
    )
    op.create_index("uq_review_version_current", "review_versions", ["pull_request_id"], unique=True,
                    postgresql_where=sa.text("is_current"))
    op.create_index("ix_review_version_order", "review_versions", ["pull_request_id", "created_at", "id"])
    op.add_column("reviews", sa.Column("version_id", sa.Uuid()))
    op.create_foreign_key("fk_review_version_same_pr", "reviews", "review_versions",
                          ["pull_request_id", "version_id"], ["pull_request_id", "id"])
    # Only use explicit pins or matching provenance. Use the earliest attempt ID
    # as the deterministic historical version ID without altering the attempt.
    snapshots = """SELECT id, created_at, pull_request_id, commit_sha AS head_sha,
        coalesce(base_commit_sha, pinned_base_sha,
          CASE WHEN analysis_provenance->>'commit_sha' = commit_sha
               THEN analysis_provenance->>'base_sha' END) AS base_sha FROM reviews"""
    op.execute(sa.text(f"""
        WITH snapshots AS ({snapshots})
        INSERT INTO review_versions (id, created_at, pull_request_id, head_sha, base_sha)
        SELECT DISTINCT ON (pull_request_id, head_sha, base_sha)
            id, created_at, pull_request_id, head_sha, base_sha
        FROM snapshots
        WHERE head_sha ~ '^[a-f0-9]{{40}}$' AND base_sha ~ '^[a-f0-9]{{40}}$'
        ORDER BY pull_request_id, head_sha, base_sha, created_at, id
    """))
    op.execute(sa.text(f"""
        WITH snapshots AS ({snapshots})
        UPDATE reviews r SET version_id = v.id
        FROM snapshots s JOIN review_versions v USING (pull_request_id, head_sha, base_sha)
        WHERE r.id = s.id
    """))
    # The legacy PR stores only head. A head with multiple or unknown bases
    # cannot establish the current snapshot; wait for a trusted observation.
    op.execute("""
        UPDATE review_versions v SET is_current = true
        FROM pull_requests p WHERE p.id = v.pull_request_id AND p.head_sha = v.head_sha
        AND NOT EXISTS (SELECT 1 FROM review_versions other WHERE other.pull_request_id = p.id
                        AND other.head_sha = p.head_sha AND other.id <> v.id)
        AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.pull_request_id = p.id
                        AND r.commit_sha = p.head_sha AND r.version_id IS NULL)
    """)
    op.drop_index("uq_review_webhook_pr_commit", table_name="reviews")
    op.create_index("uq_review_webhook_pr_commit", "reviews",
                    ["pull_request_id", "commit_sha", sa.text("coalesce(pinned_base_sha, '')")],
                    unique=True, postgresql_where=sa.text("github_delivery_id IS NOT NULL"))
    op.create_index("ix_review_version_attempts", "reviews", ["version_id", "created_at", "id"])
    op.create_index("ix_review_pr_history", "reviews", ["pull_request_id", "created_at", "id"])
    op.create_index("ix_review_history_order", "reviews", ["created_at", "id"])
    op.create_index("ix_review_history_status", "reviews", ["status", "created_at", "id"])
    op.add_column("review_findings", sa.Column("source_anchor", sa.String(64)))
    op.create_index("ix_finding_review_category", "review_findings", ["review_id", "category"])
    op.create_table(
        "finding_decisions", *timestamps(),
        sa.Column("review_id", sa.Uuid(), nullable=False),
        sa.Column("finding_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("previous", sa.String(16), nullable=False),
        sa.Column("disposition", sa.String(16), nullable=False),
        sa.Column("rationale", sa.String(1000)),
        sa.ForeignKeyConstraint(["review_id", "finding_id"], ["review_findings.review_id", "review_findings.id"],
                                name="fk_decision_finding_same_review"),
        sa.UniqueConstraint("finding_id", "revision", name="uq_finding_decision_revision"),
        sa.UniqueConstraint("finding_id", "request_id", name="uq_finding_decision_request"),
        sa.CheckConstraint("revision > 0", name="ck_finding_decision_revision"),
        sa.CheckConstraint("previous IN ('open','acknowledged','dismissed','escalated','resolved')",
                           name="ck_finding_decision_previous"),
        sa.CheckConstraint("disposition IN ('open','acknowledged','dismissed','escalated','resolved') AND previous <> disposition",
                           name="ck_finding_decision_disposition"),
        sa.CheckConstraint("action IN ('acknowledge','dismiss','escalate','resolve','reopen')",
                           name="ck_finding_decision_action"),
        sa.CheckConstraint("action NOT IN ('dismiss','escalate','resolve') OR (rationale IS NOT NULL AND length(trim(rationale)) >= 8)",
                           name="ck_finding_decision_rationale"),
    )
    op.create_index("ix_finding_decision_review", "finding_decisions", ["review_id"])
    op.execute("""
        CREATE FUNCTION reject_finding_decision_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Finding decisions are append-only'; END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER finding_decisions_append_only
        BEFORE UPDATE OR DELETE OR TRUNCATE ON finding_decisions
        FOR EACH STATEMENT EXECUTE FUNCTION reject_finding_decision_mutation()
    """)


def downgrade():
    # Restoring the old paid dedup index fails if distinct bases share a head.
    # Explicit downgrade also drops decision history; take a backup first.
    op.drop_index("uq_review_webhook_pr_commit", table_name="reviews")
    op.create_index("uq_review_webhook_pr_commit", "reviews", ["pull_request_id", "commit_sha"],
                    unique=True, postgresql_where=sa.text("github_delivery_id IS NOT NULL"))
    op.drop_table("finding_decisions")
    op.execute("DROP FUNCTION reject_finding_decision_mutation()")
    op.drop_index("ix_finding_review_category", table_name="review_findings")
    op.drop_column("review_findings", "source_anchor")
    for name in ("ix_review_pr_history", "ix_review_history_status", "ix_review_history_order", "ix_review_version_attempts"):
        op.drop_index(name, table_name="reviews")
    op.drop_constraint("fk_review_version_same_pr", "reviews", type_="foreignkey")
    op.drop_column("reviews", "version_id")
    op.drop_table("review_versions")
    op.drop_column("pull_requests", "snapshot_requires_live")
    op.drop_column("pull_requests", "snapshot_event_at")
