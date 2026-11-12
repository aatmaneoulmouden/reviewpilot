"""Live authorization for repository data, independent of stored visibility flags."""

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.github.schemas import RepositoryResponse
from app.github.service import GitHubError, GitHubService, UserCredentials
from app.models import (
    ConnectionStatus, GitHubConnection, GitHubInstallationDelivery, GitHubRemovedRepository,
    MonitoredRepository, Repository,
)


def disconnect(connection: GitHubConnection) -> None:
    connection.status = ConnectionStatus.DISCONNECTED
    connection.disconnected_at = datetime.now(timezone.utc)
    connection.encrypted_user_credentials = None
    connection.credential_reference = None
    connection.credential_expires_at = None
    connection.credential_rotated_at = None


def deactivate_selections(db: Session, connection: GitHubConnection) -> None:
    db.execute(update(MonitoredRepository).where(
        MonitoredRepository.github_connection_id == connection.id,
        MonitoredRepository.user_id == connection.user_id,
    ).values(is_active=False))


def store_credentials(connection: GitHubConnection, service: GitHubService,
                      credentials: UserCredentials) -> None:
    now = datetime.now(timezone.utc)
    connection.encrypted_user_credentials = service.encrypt_credentials(credentials)
    connection.credential_rotated_at = now
    connection.credential_expires_at = (
        now + timedelta(seconds=credentials.expires_in) if credentials.expires_in else None
    )


def check_installation_not_deleted(db: Session, installation_id: int) -> None:
    if db.scalar(select(GitHubInstallationDelivery.id).where(
        GitHubInstallationDelivery.installation_id == installation_id,
        GitHubInstallationDelivery.action == "deleted",
    ).limit(1)) is not None:
        raise GitHubError(404, "GitHub installation no longer exists", "disconnected")


def user_token(db: Session, service: GitHubService, connection: GitHubConnection) -> str:
    """Call under a connection row lock to serialize refresh and revocation."""
    if (connection.status != ConnectionStatus.CONNECTED or connection.installation_id is None
            or not connection.encrypted_user_credentials):
        raise GitHubError(403, "Connect GitHub to verify repository access", "forbidden")
    check_installation_not_deleted(db, connection.installation_id)
    installation = service.get_installation(connection.installation_id)
    if installation.suspended_at is not None:
        raise GitHubError(403, "GitHub installation is suspended", "suspended")
    credentials = service.decrypt_credentials(connection.encrypted_user_credentials)
    expires = connection.credential_expires_at
    if expires and expires.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc) + timedelta(seconds=30):
        if not credentials.refresh_token:
            raise GitHubError(403, "Reconnect GitHub to verify repository access", "disconnected")
        credentials = service.refresh_credentials(credentials.refresh_token)
        store_credentials(connection, service, credentials)
    return credentials.access_token


def removed_repository_ids(db: Session, installation_id: int) -> set[int]:
    return set(db.scalars(select(GitHubRemovedRepository.repository_id).where(
        GitHubRemovedRepository.installation_id == installation_id,
    )))


def repository_pages(service: GitHubService, installation_id: int, token: str) -> Iterator[list[RepositoryResponse]]:
    for page in range(1, 1001):
        repositories, total = service.repositories(installation_id, page, 100, token)
        yield repositories
        if page * 100 >= total:
            return
        if len(repositories) != 100:
            break
    raise GitHubError(503, "GitHub repository authorization is unavailable")


def listed_repositories(db: Session, service: GitHubService, connection: GitHubConnection,
                        token: str, page: int, per_page: int) -> tuple[list[RepositoryResponse], int]:
    installation_id = connection.installation_id
    removed = removed_repository_ids(db, installation_id)
    if not removed:
        return service.repositories(installation_id, page, per_page, token)
    # Apply signed removals before calculating the total or slicing the visible page.
    visible = {repo.id: repo for batch in repository_pages(service, installation_id, token)
               for repo in batch if repo.id not in removed}
    start = (page - 1) * per_page
    return list(visible.values())[start:start + per_page], len(visible)


def accessible_repositories(db: Session, service: GitHubService, connection: GitHubConnection,
                            requested: set[int], token: str) -> dict[int, RepositoryResponse]:
    requested = requested - removed_repository_ids(db, connection.installation_id)
    if not requested:
        return {}
    found = {}
    for repositories in repository_pages(service, connection.installation_id, token):
        found.update((repo.id, repo) for repo in repositories if repo.id in requested)
        if requested <= found.keys():
            break
    return found


def active_connections(db: Session, user_id: UUID | None = None,
                       repository_id: UUID | None = None) -> list[GitHubConnection]:
    query = select(GitHubConnection).where(
        GitHubConnection.status == ConnectionStatus.CONNECTED,
        GitHubConnection.installation_id.is_not(None),
        GitHubConnection.encrypted_user_credentials.is_not(None),
    )
    if user_id is not None:
        query = query.where(GitHubConnection.user_id == user_id)
    if repository_id is not None:
        query = query.where(select(MonitoredRepository.id).where(
            MonitoredRepository.repository_id == repository_id,
            MonitoredRepository.user_id == GitHubConnection.user_id,
            MonitoredRepository.github_connection_id == GitHubConnection.id,
            MonitoredRepository.is_active.is_(True),
        ).exists())
    return list(db.scalars(query.order_by(GitHubConnection.id)
                           .with_for_update().execution_options(populate_existing=True)))


def selected_repositories(db: Session, connection: GitHubConnection,
                          repository_id: UUID | None = None) -> list[Repository]:
    query = select(Repository).join(MonitoredRepository).where(
        MonitoredRepository.user_id == connection.user_id,
        MonitoredRepository.github_connection_id == connection.id,
        MonitoredRepository.is_active.is_(True),
    )
    if repository_id is not None:
        query = query.where(Repository.id == repository_id)
    return list(db.scalars(query.order_by(Repository.github_repository_id)))


def authorized_repositories(db: Session, user_id: UUID, service_factory: Callable[[], GitHubService]
                            ) -> list[tuple[Repository, RepositoryResponse]]:
    authorized = []
    for connection in active_connections(db, user_id=user_id):
        candidates = selected_repositories(db, connection)
        if not candidates:
            continue
        try:
            service = service_factory()
            token = user_token(db, service, connection)
            verified = accessible_repositories(db, service, connection,
                                               {repo.github_repository_id for repo in candidates}, token)
        except GitHubError as exc:
            if exc.status_code in {403, 404}:
                continue
            raise GitHubError(503, "GitHub repository authorization is unavailable") from None
        authorized.extend((repo, verified[repo.github_repository_id])
                          for repo in candidates if repo.github_repository_id in verified)
    return authorized
