"""Owner-scoped, authorized replacement of persisted monitoring selections."""

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.github import routes as github
from app.github.schemas import RepositoryResponse
from app.github.service import GitHubError, GitHubService
from app.models import ConnectionStatus, MonitoredRepository, Repository
from app.repositories.schemas import (
    MonitoredRepositoriesRequest, MonitoredRepositoriesResponse, MonitoredRepositoryResponse,
)

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


def monitored_response(db: github.Database, user: github.CurrentUser) -> MonitoredRepositoriesResponse:
    repositories = db.scalars(select(Repository).join(MonitoredRepository).where(
        MonitoredRepository.user_id == user.id,
        MonitoredRepository.is_active.is_(True),
    ).order_by(Repository.github_repository_id))
    return MonitoredRepositoriesResponse(repositories=[MonitoredRepositoryResponse(
        id=repo.github_repository_id, name=repo.name, full_name=repo.full_name,
        owner_login=repo.owner_login, private=repo.is_private, html_url=repo.github_url,
        default_branch=repo.default_branch, language=repo.language, archived=repo.is_archived,
    ) for repo in repositories])


def accessible_repositories(service: GitHubService, installation_id: int,
                            requested: set[int]) -> dict[int, RepositoryResponse]:
    found = {}
    if not requested:
        return found
    for page in range(1, 1001):
        repositories, total = service.repositories(installation_id, page, 100)
        found.update((repo.id, repo) for repo in repositories if repo.id in requested)
        if requested <= found.keys():
            return found
        if page * 100 >= total:
            raise HTTPException(403, "One or more repositories are not accessible through your GitHub installation")
        if not repositories:
            raise GitHubError(502, "Invalid response from GitHub")
    raise GitHubError(502, "GitHub repository list is too large")


@router.get("/monitored", response_model=MonitoredRepositoriesResponse)
def get_monitored(user: github.CurrentUser, db: github.Database):
    return monitored_response(db, user)


@router.put("/monitored", response_model=MonitoredRepositoriesResponse)
def put_monitored(payload: MonitoredRepositoriesRequest, user: github.CurrentUser, db: github.Database):
    requested = set(payload.repository_ids)
    # Hold the same user lock as connection lifecycle writes throughout verification
    # and replacement, so another worker cannot switch this user's installation.
    github.lock_user(db, user)
    connection = github.current_connection(db, user)
    if (connection is None or connection.status == ConnectionStatus.DISCONNECTED
            or connection.installation_id is None):
        raise HTTPException(409, "An active GitHub connection is required")
    try:
        service = github.get_github_service()
        installation = service.get_installation(connection.installation_id)
        if installation.suspended_at is not None:
            connection.status = ConnectionStatus.SUSPENDED
            db.commit()
            raise HTTPException(409, "An active GitHub connection is required")
        verified = accessible_repositories(service, connection.installation_id, requested)
    except GitHubError as exc:
        if exc.health == "disconnected":
            github.disconnect(connection)
            db.commit()
        raise github.api_error(exc) from None

    try:
        selections = {item.repository_id: item for item in db.scalars(
            select(MonitoredRepository).where(MonitoredRepository.user_id == user.id))}
        retained = set()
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
        for repository_id, selection in selections.items():
            if repository_id not in retained:
                db.delete(selection)
        connection.status = ConnectionStatus.CONNECTED
        connection.installation_account_login = installation.account.login
        connection.installation_account_type = installation.account.type
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Repository metadata changed; retry your selection") from None
    return monitored_response(db, user)


def repository_fields(metadata: RepositoryResponse) -> dict:
    # Only trusted GitHub metadata can populate shared repository records.
    return dict(owner_login=metadata.owner_login, name=metadata.name,
                full_name=metadata.full_name, github_url=metadata.html_url,
                default_branch=metadata.default_branch, language=metadata.language,
                is_private=metadata.private, is_archived=metadata.archived)
