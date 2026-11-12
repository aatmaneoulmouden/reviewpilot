"""Snapshot grouping shared by webhook, reconciliation and manual admission."""

from sqlalchemy import func, select, update

from app.models import Repository, ReviewVersion


def lock_repository(db, repository_id):
    """Acquire the same durable admission lock even in local SQLite tests."""
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Repository).where(Repository.id == repository_id)
                   .values(github_repository_id=Repository.github_repository_id, updated_at=Repository.updated_at))
    else:
        db.execute(select(Repository.id).where(Repository.id == repository_id).with_for_update()).scalar_one()


def snapshot_version(db, pr_id, head, base):
    if base is not None:
        return db.scalar(select(ReviewVersion).where(
            ReviewVersion.pull_request_id == pr_id, ReviewVersion.head_sha == head, ReviewVersion.base_sha == base,
        ))


def ensure_version(db, pr_id, head, base, *, created_at=None):
    if base is None:
        return None
    version = snapshot_version(db, pr_id, head, base)
    if version is None:
        version = ReviewVersion(pull_request_id=pr_id, head_sha=head, base_sha=base)
        if created_at is not None:
            version.created_at = created_at
        elif db.get_bind().dialect.name == "postgresql":
            version.created_at = func.clock_timestamp()
        db.add(version)
        db.flush()
    return version


def select_current(db, version):
    if version is None or version.is_current:
        return
    db.execute(update(ReviewVersion).where(
        ReviewVersion.pull_request_id == version.pull_request_id, ReviewVersion.is_current.is_(True),
    ).values(is_current=False))
    version.is_current = True
