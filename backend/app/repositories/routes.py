"""Owner-scoped, authorized replacement of persisted monitoring selections."""

from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Path, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.github import routes as github
from app.github.access import accessible_repositories, user_token
from app.github.schemas import RepositoryResponse
from app.github.service import GitHubError
from app.models import ConnectionStatus, MonitoredRepository, Repository
from app.repositories.schemas import (
    MonitoringPolicy, MonitoredRepositoriesRequest, MonitoredRepositoriesResponse, MonitoredRepositoryResponse,
)

GitHubRepositoryID = Annotated[int, Path(gt=0, le=9223372036854775807)]

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


def monitored_response(repositories: list[Repository]) -> MonitoredRepositoriesResponse:
    return MonitoredRepositoriesResponse(repositories=[MonitoredRepositoryResponse(
        id=repo.github_repository_id, name=repo.name, full_name=repo.full_name,
        owner_login=repo.owner_login, private=repo.is_private, html_url=repo.github_url,
        default_branch=repo.default_branch, language=repo.language, archived=repo.is_archived,
    ) for repo in repositories])


@router.get("/monitored", response_model=MonitoredRepositoriesResponse)
def get_monitored(user: github.CurrentUser, db: github.Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    result = monitored_response(github.verified_selection(db, user))
    db.commit()
    return result


@router.put("/monitored", response_model=MonitoredRepositoriesResponse)
def put_monitored(payload: MonitoredRepositoriesRequest, user: github.CurrentUser, db: github.Database,
                  response: Response):
    response.headers["Cache-Control"] = "no-store"
    requested = set(payload.repository_ids)
    # Hold the same user lock as connection lifecycle writes throughout verification
    # and replacement, so another worker cannot switch this user's installation.
    github.lock_user(db, user)
    connection = github.current_connection(db, user)
    if (connection is None or connection.status != ConnectionStatus.CONNECTED
            or connection.installation_id is None):
        raise HTTPException(409, "An active GitHub connection is required")
    try:
        verified = {}
        if requested:
            service = github.get_github_service()
            token = user_token(db, service, connection)
            verified = accessible_repositories(db, service, connection, requested, token)
    except GitHubError as exc:
        db.commit()
        if exc.status_code >= 500:
            raise HTTPException(503, "GitHub repository authorization is unavailable") from None
        raise github.api_error(exc) from None
    if requested - verified.keys():
        db.commit()
        raise HTTPException(403, "One or more repositories are not accessible through your GitHub connection")

    try:
        selections = {item.repository_id: item for item in db.scalars(
            select(MonitoredRepository).where(MonitoredRepository.user_id == user.id))}
        retained = set()
        repositories = []
        # Stable order also orders shared repository locks across different users.
        for github_id in sorted(requested):
            metadata = verified[github_id]
            repo = db.scalar(select(Repository).where(
                Repository.github_repository_id == github_id).with_for_update())
            if repo is None:
                try:
                    # Different users may select the same new repository concurrently.
                    with db.begin_nested():
                        repo = Repository(github_repository_id=github_id,
                                          **repository_fields(metadata))
                        db.add(repo)
                        db.flush()
                except IntegrityError:
                    repo = db.scalar(select(Repository).where(
                        Repository.github_repository_id == github_id).with_for_update())
                    if repo is None:
                        raise
            for field, value in repository_fields(metadata).items():
                setattr(repo, field, value)
            selection = selections.get(repo.id)
            if selection is None:
                selection = MonitoredRepository(user_id=user.id, repository_id=repo.id)
                db.add(selection)
            selection.github_connection_id = connection.id
            selection.is_active = True
            retained.add(repo.id)
            repositories.append(repo)
        for repository_id, selection in selections.items():
            if repository_id not in retained:
                db.delete(selection)
        result = monitored_response(repositories)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Repository metadata changed; retry your selection") from None
    return result


def repository_fields(metadata: RepositoryResponse) -> dict:
    # Only trusted GitHub metadata can populate shared repository records.
    return dict(owner_login=metadata.owner_login, name=metadata.name,
                full_name=metadata.full_name, github_url=metadata.html_url,
                default_branch=metadata.default_branch, language=metadata.language,
                is_private=metadata.private, is_archived=metadata.archived)


def own_policy(db, user, repository_id):
    github.lock_user(db, user)
    connection = github.current_connection(db, user)
    if connection is None or connection.status != ConnectionStatus.CONNECTED:
        raise HTTPException(404, "Monitoring settings are unavailable. Check your GitHub access.")
    selection = db.scalar(select(MonitoredRepository).join(Repository).where(
        Repository.github_repository_id == repository_id,
        MonitoredRepository.user_id == user.id,
        MonitoredRepository.github_connection_id == connection.id,
        MonitoredRepository.is_active.is_(True),
    ).execution_options(populate_existing=True))
    if selection is None:
        raise HTTPException(404, "Monitoring settings are unavailable. Check your GitHub access.")
    try:
        service = github.get_github_service()
        token = user_token(db, service, connection)
        if repository_id in accessible_repositories(db, service, connection, {repository_id}, token):
            return selection
    except GitHubError as exc:
        if exc.status_code not in (403, 404):
            db.commit()
            raise HTTPException(503, "GitHub repository authorization is unavailable.") from None
    db.commit()
    raise HTTPException(404, "Monitoring settings are unavailable. Check your GitHub access.")


def policy_response(selection):
    return MonitoringPolicy(enabled=selection.policy_enabled, branches=selection.branch_rules,
                            languages=selection.language_rules, version=selection.policy_revision or selection.id)


@router.get("/{repository_id}/monitoring-policy", response_model=MonitoringPolicy)
def get_policy(repository_id: GitHubRepositoryID, user: github.CurrentUser, db: github.Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    result = policy_response(own_policy(db, user, repository_id))
    db.commit()
    return result


@router.put("/{repository_id}/monitoring-policy", response_model=MonitoringPolicy)
def put_policy(repository_id: GitHubRepositoryID, payload: MonitoringPolicy, user: github.CurrentUser,
               db: github.Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    selection = own_policy(db, user, repository_id)
    if (selection.policy_revision or selection.id) != payload.version:
        db.commit()
        raise HTTPException(409, "Monitoring settings changed. Reload the saved settings and try again.")
    selection.policy_enabled = payload.enabled
    selection.branch_rules = payload.branches
    selection.language_rules = payload.languages
    selection.policy_revision = uuid4()
    result = policy_response(selection)
    db.commit()
    return result
