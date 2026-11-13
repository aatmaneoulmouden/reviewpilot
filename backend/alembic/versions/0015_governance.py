"""Add prospective retention and protected audit storage."""

from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "retention_policies",
        sa.Column("repository_id", sa.Uuid(), sa.ForeignKey("repositories.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("category", sa.String(24), nullable=False),
        sa.Column("start_event", sa.String(24), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by", sa.Uuid()),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("version > 0 AND duration_days BETWEEN 1 AND 36500", name="ck_retention_limits"),
        sa.CheckConstraint("category = 'review_history' AND start_event = 'attempt_created'",
                           name="ck_retention_category"),
        sa.CheckConstraint(
            "(status = 'draft' AND approved_by IS NULL AND approved_at IS NULL) OR "
            "(status IN ('approved', 'active') AND approved_by IS NOT NULL AND approved_at IS NOT NULL "
            "AND effective_at >= approved_at)", name="ck_retention_approval"),
    )
    op.create_table(
        "security_audit_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("event_type", sa.String(24), nullable=False),
        sa.Column("actor_type", sa.String(8), nullable=False),
        sa.Column("actor_id", sa.Uuid()),
        sa.Column("repository_id", sa.Uuid()),
        sa.Column("github_repository_id", sa.BigInteger()),
        sa.Column("installation_id", sa.BigInteger()),
        sa.Column("target_type", sa.String(24), nullable=False),
        sa.Column("target_id", sa.Uuid()),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("outcome", sa.String(12), nullable=False),
        sa.Column("reason", sa.String(32)),
        sa.Column("correlation_id", sa.Uuid()),
        sa.Column("related_event_id", sa.Uuid(), unique=True),
        sa.Column("policy_version", sa.Integer()),
        sa.Column("tool", sa.String(24)),
        sa.CheckConstraint("version = 1 AND actor_type IN ('user', 'system', 'github')",
                           name="ck_security_audit_actor"),
        sa.CheckConstraint("outcome IN ('recorded', 'succeeded', 'failed', 'denied', 'blocked')",
                           name="ck_security_audit_outcome"),
    )
    op.create_index("ix_security_audit_repository_page", "security_audit_events",
                    ["repository_id", "created_at", "id"])
    op.create_index("ix_security_audit_installation_page", "security_audit_events",
                    ["installation_id", "created_at", "id"])
    op.create_index("ix_security_audit_target", "security_audit_events", ["target_id", "action", "created_at"])
    op.add_column("pull_requests", sa.Column("reviews_purged_at", sa.DateTime(timezone=True)))
    op.add_column("pull_requests", sa.Column("review_retention_hold", sa.Boolean(),
                                             nullable=False, server_default=sa.false()))
    if op.get_context().dialect.name == "postgresql":
        for table in ("ai_review_attempts", "webhook_review_deliveries"):
            op.drop_constraint(f"{table}_review_id_fkey", table, type_="foreignkey")
        op.execute("""
            CREATE FUNCTION reject_security_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'Security audit history is append-only' USING ERRCODE = '42501';
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER security_audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
            ON security_audit_events FOR EACH STATEMENT EXECUTE FUNCTION reject_security_audit_mutation()
        """)
        op.execute("""
            CREATE FUNCTION assign_security_audit_timestamp() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                NEW.created_at := clock_timestamp();
                RETURN NEW;
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER security_audit_timestamp BEFORE INSERT ON security_audit_events
            FOR EACH ROW EXECUTE FUNCTION assign_security_audit_timestamp()
        """)
        op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON security_audit_events FROM PUBLIC")
        op.execute("DROP TRIGGER finding_decisions_append_only ON finding_decisions")
        op.execute("""
            CREATE TRIGGER finding_decisions_append_only BEFORE UPDATE OR TRUNCATE ON finding_decisions
            FOR EACH STATEMENT EXECUTE FUNCTION reject_finding_decision_mutation()
        """)
        op.execute("""
            CREATE FUNCTION allow_fenced_disposition_purge() RETURNS trigger
            LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
            BEGIN
                IF EXISTS (
                    SELECT 1 FROM reviews AS review
                    JOIN pull_requests AS pr ON pr.id = review.pull_request_id
                    JOIN security_audit_events AS audit
                      ON audit.repository_id = pr.repository_id AND audit.target_id = pr.id
                    JOIN retention_policies AS policy
                      ON policy.repository_id = pr.repository_id AND policy.version = audit.policy_version
                    WHERE review.id = OLD.review_id AND pr.reviews_purged_at IS NOT NULL
                      AND audit.action = 'deletion_requested' AND audit.actor_type = 'system'
                      AND audit.xmin = pg_current_xact_id()::xid
                      AND policy.status = 'active' AND policy.effective_at <= pr.reviews_purged_at
                      AND NOT EXISTS (SELECT 1 FROM retention_policies AS newer
                                      WHERE newer.repository_id = policy.repository_id
                                        AND newer.version > policy.version)
                ) THEN
                    RETURN OLD;
                END IF;
                RAISE EXCEPTION 'Finding decisions are append-only' USING ERRCODE = '42501';
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER finding_decisions_fenced_delete BEFORE DELETE ON finding_decisions
            FOR EACH ROW EXECUTE FUNCTION allow_fenced_disposition_purge()
        """)
        op.execute("""
            CREATE FUNCTION reject_purged_review_admission() RETURNS trigger
            LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
            DECLARE purged_at timestamptz;
            BEGIN
                SELECT reviews_purged_at INTO purged_at FROM pull_requests
                WHERE id = NEW.pull_request_id FOR SHARE;
                IF purged_at IS NOT NULL THEN
                    RAISE EXCEPTION 'Review history was purged' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END;
            $$
        """)
        for table in ("reviews", "review_versions"):
            op.execute(f"CREATE TRIGGER {table}_governance_fence BEFORE INSERT OR UPDATE OF pull_request_id "
                       f"ON {table} FOR EACH ROW EXECUTE FUNCTION reject_purged_review_admission()")
        op.execute("""
            CREATE FUNCTION preserve_review_purge_fence() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF OLD.reviews_purged_at IS NOT NULL AND NEW.reviews_purged_at IS DISTINCT FROM OLD.reviews_purged_at THEN
                    RAISE EXCEPTION 'Review purge fence is immutable' USING ERRCODE = '42501';
                END IF;
                RETURN NEW;
            END;
            $$
        """)
        op.execute("""
            CREATE TRIGGER pull_requests_preserve_review_purge_fence BEFORE UPDATE OF reviews_purged_at
            ON pull_requests FOR EACH ROW EXECUTE FUNCTION preserve_review_purge_fence()
        """)
    elif op.get_context().dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(f"CREATE TRIGGER security_audit_no_{action.lower()} BEFORE {action} "
                       "ON security_audit_events BEGIN SELECT RAISE(ABORT, 'Audit history is append-only'); END")


def downgrade():
    if op.get_context().dialect.name != "postgresql":
        raise RuntimeError("Governance downgrade is supported on PostgreSQL before governance is used.")
    op.execute("LOCK TABLE security_audit_events, retention_policies, pull_requests IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM security_audit_events) OR EXISTS (SELECT 1 FROM retention_policies)
                OR EXISTS (SELECT 1 FROM pull_requests WHERE reviews_purged_at IS NOT NULL OR review_retention_hold) THEN
                RAISE EXCEPTION 'Governance rollback would remove retained history or policy state';
            END IF;
        END;
        $$
    """)
    for table in ("reviews", "review_versions"):
        op.execute(f"DROP TRIGGER {table}_governance_fence ON {table}")
    op.execute("DROP FUNCTION reject_purged_review_admission()")
    op.execute("DROP TRIGGER pull_requests_preserve_review_purge_fence ON pull_requests")
    op.execute("DROP FUNCTION preserve_review_purge_fence()")
    op.execute("DROP TRIGGER finding_decisions_fenced_delete ON finding_decisions")
    op.execute("DROP FUNCTION allow_fenced_disposition_purge()")
    op.execute("DROP TRIGGER finding_decisions_append_only ON finding_decisions")
    op.execute("""
        CREATE TRIGGER finding_decisions_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON finding_decisions
        FOR EACH STATEMENT EXECUTE FUNCTION reject_finding_decision_mutation()
    """)
    op.drop_table("security_audit_events")
    op.execute("DROP FUNCTION assign_security_audit_timestamp()")
    op.execute("DROP FUNCTION reject_security_audit_mutation()")
    op.drop_table("retention_policies")
    for table in ("ai_review_attempts", "webhook_review_deliveries"):
        op.create_foreign_key(f"{table}_review_id_fkey", table, "reviews", ["review_id"], ["id"])
    op.drop_column("pull_requests", "review_retention_hold")
    op.drop_column("pull_requests", "reviews_purged_at")
