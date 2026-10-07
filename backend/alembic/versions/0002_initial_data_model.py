"""initial data model

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-07 00:29:21.950624

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('repositories',
    sa.Column('github_repository_id', sa.BigInteger(), nullable=False),
    sa.Column('owner_login', sa.String(length=255), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('full_name', sa.String(length=512), nullable=False),
    sa.Column('github_url', sa.Text(), nullable=False),
    sa.Column('default_branch', sa.String(length=255), nullable=True),
    sa.Column('language', sa.String(length=100), nullable=True),
    sa.Column('is_private', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('is_archived', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('full_name'),
    sa.UniqueConstraint('github_repository_id')
    )
    op.create_index(op.f('ix_repositories_owner_login'), 'repositories', ['owner_login'], unique=False)
    op.create_table('users',
    sa.Column('email', sa.String(length=320), nullable=False),
    sa.Column('display_name', sa.String(length=255), nullable=True),
    sa.Column('role', sa.Enum('Member', 'Admin', name='user_role', native_enum=False, create_constraint=True), server_default='Member', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('email')
    )
    op.create_table('github_connections',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('github_user_id', sa.BigInteger(), nullable=False),
    sa.Column('github_login', sa.String(length=255), nullable=False),
    sa.Column('installation_id', sa.BigInteger(), nullable=True),
    sa.Column('installation_account_login', sa.String(length=255), nullable=True),
    sa.Column('installation_account_type', sa.String(length=50), nullable=True),
    sa.Column('status', sa.Enum('Connected', 'Disconnected', 'Suspended', name='connection_status', native_enum=False, create_constraint=True), server_default='Connected', nullable=False),
    sa.Column('credential_reference', sa.String(length=512), nullable=True),
    sa.Column('credential_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('credential_rotated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('disconnected_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'github_user_id', name='uq_connection_user_github')
    )
    op.create_index(op.f('ix_github_connections_github_user_id'), 'github_connections', ['github_user_id'], unique=False)
    op.create_index(op.f('ix_github_connections_installation_id'), 'github_connections', ['installation_id'], unique=False)
    op.create_index(op.f('ix_github_connections_user_id'), 'github_connections', ['user_id'], unique=False)
    op.create_table('pull_requests',
    sa.Column('repository_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=True),
    sa.Column('base_branch', sa.String(length=255), nullable=False),
    sa.Column('head_branch', sa.String(length=255), nullable=False),
    sa.Column('head_sha', sa.String(length=40), nullable=False),
    sa.Column('status', sa.Enum('Open', 'Closed', 'Merged', name='pull_request_status', native_enum=False, create_constraint=True), server_default='Open', nullable=False),
    sa.Column('github_url', sa.Text(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('length(head_sha) = 40', name='ck_pr_head_sha_length'),
    sa.CheckConstraint('number > 0', name='ck_pr_positive_number'),
    sa.ForeignKeyConstraint(['repository_id'], ['repositories.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('repository_id', 'number', name='uq_pr_repository_number')
    )
    op.create_index('ix_pr_repository_status', 'pull_requests', ['repository_id', 'status'], unique=False)
    op.create_table('repository_chunks',
    sa.Column('repository_id', sa.Uuid(), nullable=False),
    sa.Column('file_path', sa.Text(), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('language', sa.String(length=100), nullable=True),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('start_line', sa.Integer(), nullable=False),
    sa.Column('end_line', sa.Integer(), nullable=False),
    sa.Column('chunk_text', sa.Text(), nullable=False),
    sa.Column('embedding', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('embedding_model', sa.String(length=255), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('chunk_index >= 0', name='ck_chunk_index_nonnegative'),
    sa.CheckConstraint('length(commit_sha) = 40', name='ck_chunk_commit_sha_length'),
    sa.CheckConstraint('start_line >= 1 AND end_line >= start_line', name='ck_chunk_line_range'),
    sa.ForeignKeyConstraint(['repository_id'], ['repositories.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('repository_id', 'commit_sha', 'file_path', 'chunk_index', name='uq_chunk_repository_commit_path_index')
    )
    op.create_index('ix_chunk_repository_commit', 'repository_chunks', ['repository_id', 'commit_sha'], unique=False)
    op.create_table('monitored_repositories',
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('repository_id', sa.Uuid(), nullable=False),
    sa.Column('github_connection_id', sa.Uuid(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['github_connection_id'], ['github_connections.id'], ),
    sa.ForeignKeyConstraint(['repository_id'], ['repositories.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'repository_id', name='uq_monitored_user_repository')
    )
    op.create_index(op.f('ix_monitored_repositories_github_connection_id'), 'monitored_repositories', ['github_connection_id'], unique=False)
    op.create_index(op.f('ix_monitored_repositories_repository_id'), 'monitored_repositories', ['repository_id'], unique=False)
    op.create_index(op.f('ix_monitored_repositories_user_id'), 'monitored_repositories', ['user_id'], unique=False)
    op.create_table('reviews',
    sa.Column('pull_request_id', sa.Uuid(), nullable=False),
    sa.Column('commit_sha', sa.String(length=40), nullable=False),
    sa.Column('status', sa.Enum('Queued', 'Running', 'Completed', 'Failed', name='review_status', native_enum=False, create_constraint=True), server_default='Queued', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('length(commit_sha) = 40', name='ck_review_commit_sha_length'),
    sa.ForeignKeyConstraint(['pull_request_id'], ['pull_requests.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_review_pr_commit', 'reviews', ['pull_request_id', 'commit_sha'], unique=False)
    op.create_index(op.f('ix_reviews_status'), 'reviews', ['status'], unique=False)
    op.create_table('email_notifications',
    sa.Column('review_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('recipient_email', sa.String(length=320), nullable=False),
    sa.Column('status', sa.Enum('Pending', 'Sent', 'Failed', name='notification_status', native_enum=False, create_constraint=True), server_default='Pending', nullable=False),
    sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('provider_message_id', sa.String(length=255), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('attempt_count >= 0', name='ck_notification_attempts'),
    sa.ForeignKeyConstraint(['review_id'], ['reviews.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_email_notifications_review_id'), 'email_notifications', ['review_id'], unique=False)
    op.create_index(op.f('ix_email_notifications_status'), 'email_notifications', ['status'], unique=False)
    op.create_index(op.f('ix_email_notifications_user_id'), 'email_notifications', ['user_id'], unique=False)
    op.create_table('review_findings',
    sa.Column('review_id', sa.Uuid(), nullable=False),
    sa.Column('category', sa.String(length=100), nullable=False),
    sa.Column('severity', sa.Enum('High', 'Medium', 'Low', name='finding_severity', native_enum=False, create_constraint=True), nullable=False),
    sa.Column('file_path', sa.Text(), nullable=True),
    sa.Column('start_line', sa.Integer(), nullable=True),
    sa.Column('end_line', sa.Integer(), nullable=True),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=False),
    sa.Column('recommended_action', sa.Text(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=True),
    sa.Column('supporting_evidence', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('(start_line IS NULL AND end_line IS NULL) OR (start_line IS NOT NULL AND end_line IS NOT NULL AND start_line >= 1 AND end_line >= start_line)', name='ck_finding_line_range'),
    sa.CheckConstraint('confidence >= 0 AND confidence <= 1', name='ck_finding_confidence'),
    sa.ForeignKeyConstraint(['review_id'], ['reviews.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('review_id', 'id', name='uq_finding_review_id')
    )
    op.create_index('ix_finding_review_severity', 'review_findings', ['review_id', 'severity'], unique=False)
    op.create_table('validation_results',
    sa.Column('review_id', sa.Uuid(), nullable=False),
    sa.Column('finding_id', sa.Uuid(), nullable=True),
    sa.Column('kind', sa.Enum('Test', 'Lint', 'Security', name='validation_kind', native_enum=False, create_constraint=True), nullable=False),
    sa.Column('status', sa.Enum('Pending', 'Running', 'Passed', 'Failed', 'Error', 'Skipped', name='validation_status', native_enum=False, create_constraint=True), server_default='Pending', nullable=False),
    sa.Column('tool_name', sa.String(length=255), nullable=True),
    sa.Column('output', sa.Text(), nullable=True),
    sa.Column('details', sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql'), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['review_id', 'finding_id'], ['review_findings.review_id', 'review_findings.id'], name='fk_validation_finding_same_review'),
    sa.ForeignKeyConstraint(['review_id'], ['reviews.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_validation_results_finding_id'), 'validation_results', ['finding_id'], unique=False)
    op.create_index(op.f('ix_validation_results_review_id'), 'validation_results', ['review_id'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_validation_results_review_id'), table_name='validation_results')
    op.drop_index(op.f('ix_validation_results_finding_id'), table_name='validation_results')
    op.drop_table('validation_results')
    op.drop_index('ix_finding_review_severity', table_name='review_findings')
    op.drop_table('review_findings')
    op.drop_index(op.f('ix_email_notifications_user_id'), table_name='email_notifications')
    op.drop_index(op.f('ix_email_notifications_status'), table_name='email_notifications')
    op.drop_index(op.f('ix_email_notifications_review_id'), table_name='email_notifications')
    op.drop_table('email_notifications')
    op.drop_index(op.f('ix_reviews_status'), table_name='reviews')
    op.drop_index('ix_review_pr_commit', table_name='reviews')
    op.drop_table('reviews')
    op.drop_index(op.f('ix_monitored_repositories_user_id'), table_name='monitored_repositories')
    op.drop_index(op.f('ix_monitored_repositories_repository_id'), table_name='monitored_repositories')
    op.drop_index(op.f('ix_monitored_repositories_github_connection_id'), table_name='monitored_repositories')
    op.drop_table('monitored_repositories')
    op.drop_index('ix_chunk_repository_commit', table_name='repository_chunks')
    op.drop_table('repository_chunks')
    op.drop_index('ix_pr_repository_status', table_name='pull_requests')
    op.drop_table('pull_requests')
    op.drop_index(op.f('ix_github_connections_user_id'), table_name='github_connections')
    op.drop_index(op.f('ix_github_connections_installation_id'), table_name='github_connections')
    op.drop_index(op.f('ix_github_connections_github_user_id'), table_name='github_connections')
    op.drop_table('github_connections')
    op.drop_table('users')
    op.drop_index(op.f('ix_repositories_owner_login'), table_name='repositories')
    op.drop_table('repositories')
