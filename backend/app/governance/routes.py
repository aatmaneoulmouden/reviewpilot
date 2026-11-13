"""Read-only governance access for local admins with a live repository grant."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import and_, func, or_, select, tuple_

from app.github import routes as github
from app.governance.audit import Event, record
from app.governance.retention import database_now, execution_enabled, latest_policy, policy_status, preview
from app.models import AuditEvent, GitHubConnection, PullRequest, UserRole
from app.repositories.routes import GitHubRepositoryID, own_policy
from app.reviews.recovery import utc

router = APIRouter(prefix="/api/governance", tags=["governance"], route_class=github.SafeValidationRoute)
NO_STORE = {"Cache-Control": "private, no-store"}
UNAVAILABLE = "Governance data is unavailable."


class AuditItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    created_at: datetime
    version: int
    event_type: str
    actor_type: str
    actor_id: UUID | None
    installation_id: int | None
    target_type: str
    target_id: UUID | None
    action: str
    outcome: str
    reason: str | None
    correlation_id: UUID | None
    related_event_id: UUID | None
    policy_version: int | None
    tool: str | None


@router.get("/access")
def access(user: github.CurrentUser, response: Response):
    response.headers.update(NO_STORE)
    return {"repository_governance": user.role == UserRole.ADMIN}


def repository_scope(db, user, repository_id, response):
    response.headers.update(NO_STORE)
    github.lock_user(db, user)
    db.refresh(user, ["role"])
    if user.role != UserRole.ADMIN:
        raise HTTPException(404, UNAVAILABLE, headers=NO_STORE)
    try:
        selection = own_policy(db, user, repository_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            record(db, Event.GOVERNANCE_DENIED, actor_id=user.id, outcome="denied", reason="missing_grant")
            db.commit()
        raise HTTPException(exc.status_code, UNAVAILABLE, headers=NO_STORE) from None
    connection = db.get(GitHubConnection, selection.github_connection_id)
    return selection.repository_id, connection.installation_id


@router.get("/repositories/{repository_id}/retention")
def retention(repository_id: GitHubRepositoryID, user: github.CurrentUser, db: github.Database, response: Response):
    repo, _ = repository_scope(db, user, repository_id, response)
    policy = latest_policy(db, repo)
    result = {"status": policy_status(policy, database_now(db)), "automatic_execution": execution_enabled(),
              "policy": None if policy is None else {
                  "version": policy.version, "category": policy.category, "start_event": policy.start_event,
                  "duration_days": policy.duration_days, "effective_at": policy.effective_at,
                  "approved_at": policy.approved_at,
              }}
    db.commit()
    return result


@router.get("/repositories/{repository_id}/pull-requests/{number}/deletion-preview")
def deletion_preview(repository_id: GitHubRepositoryID, number: Annotated[int, Path(ge=1, le=2_147_483_647)],
                     user: github.CurrentUser, db: github.Database, response: Response,
                     hypothetical_days: Annotated[int | None, Query(ge=1, le=36500)] = None):
    repo, _ = repository_scope(db, user, repository_id, response)
    pr = db.scalar(select(PullRequest).where(PullRequest.repository_id == repo, PullRequest.number == number))
    if pr is None:
        db.commit()
        raise HTTPException(404, UNAVAILABLE, headers=NO_STORE)
    result = preview(db, pr, latest_policy(db, repo), hypothetical=hypothetical_days)
    db.commit()
    return result


@router.get("/repositories/{repository_id}/audit-events")
def audit_events(
    repository_id: GitHubRepositoryID, user: github.CurrentUser, db: github.Database, response: Response,
    before: UUID | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 25,
    event_type: Literal["authorization", "configuration", "validation", "disposition", "governance"] | None = None,
    resource_type: Literal["connection", "installation", "repository", "subscription",
                           "attempt", "finding", "pull_request"] | None = None,
    actor_id: UUID | None = None,
    outcome: Literal["recorded", "succeeded", "failed", "denied", "blocked"] | None = None,
    from_at: AwareDatetime | None = None, until_at: AwareDatetime | None = None,
):
    if from_at and until_at and from_at >= until_at:
        raise HTTPException(422, "Invalid audit date range.", headers=NO_STORE)
    repo, installation_id = repository_scope(db, user, repository_id, response)
    scope = or_(
        and_(AuditEvent.repository_id == repo,
             or_(AuditEvent.installation_id.is_(None), AuditEvent.installation_id == installation_id)),
        and_(AuditEvent.repository_id.is_(None), AuditEvent.installation_id == installation_id,
             or_(AuditEvent.actor_id == user.id, AuditEvent.target_type == "installation")),
    )
    for column, value in ((AuditEvent.event_type, event_type), (AuditEvent.target_type, resource_type),
                          (AuditEvent.actor_id, actor_id), (AuditEvent.outcome, outcome)):
        if value is not None:
            scope = and_(scope, column == value)
    time_column = AuditEvent.created_at
    if db.get_bind().dialect.name == "sqlite":
        time_column = func.julianday(time_column)
        from_at = func.julianday(utc(from_at).isoformat()) if from_at else None
        until_at = func.julianday(utc(until_at).isoformat()) if until_at else None
    if from_at is not None:
        scope = and_(scope, time_column >= from_at)
    if until_at is not None:
        scope = and_(scope, time_column < until_at)
    query = select(AuditEvent).where(scope)
    if before is not None:
        anchor = db.execute(select(AuditEvent.created_at, AuditEvent.id).where(scope, AuditEvent.id == before)).one_or_none()
        if anchor is None:
            db.commit()
            raise HTTPException(404, UNAVAILABLE, headers=NO_STORE)
        anchor_key = select(AuditEvent.created_at, AuditEvent.id).where(
            AuditEvent.id == before,
        ).correlate(None).scalar_subquery()
        query = query.where(tuple_(AuditEvent.created_at, AuditEvent.id) < anchor_key)
    events = db.scalars(query.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(limit + 1)).all()
    result = {"events": [AuditItem.model_validate(item) for item in events[:limit]],
              "next_before": events[limit - 1].id if len(events) > limit else None}
    db.commit()
    return result
