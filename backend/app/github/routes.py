"""Owner-scoped connection lifecycle using the existing authentication dependency."""

from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import get_github_settings
from app.database import get_db
from app.governance.audit import Event, record
from app.github.access import (
    authorized_repositories, check_installation_not_deleted, deactivate_selections, disconnect,
    listed_repositories, store_credentials, user_token,
)
from app.github.schemas import (
    AuthorizationResponse, CallbackRequest, ConnectionMetadata, ConnectionResponse,
    RepositoriesResponse, RepositoryResponse,
)
from app.github.service import GitHubError, GitHubService
from app.models import ConnectionStatus, GitHubAuthorizationState, GitHubConnection, Repository, User


class SafeValidationRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request):
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI's default validation detail can echo callback codes/secrets.
                raise HTTPException(422, "Invalid GitHub request parameters") from None

        return safe_handler


router = APIRouter(prefix="/api/github", tags=["github"], route_class=SafeValidationRoute)
CurrentUser = Annotated[User, Depends(get_current_user)]
Database = Annotated[Session, Depends(get_db)]


def get_github_service() -> GitHubService:
    try:
        return GitHubService(get_github_settings())
    except ValueError:
        raise GitHubError(503, "GitHub App credentials are not configured", "invalid_credentials") from None


def api_error(exc: GitHubError) -> HTTPException:
    return HTTPException(exc.status_code, exc.detail)


def lock_user(db: Session, user: User) -> None:
    # Serialize lifecycle changes across workers without changing the existing model.
    db.scalar(select(User).where(User.id == user.id).with_for_update())


def user_connections(db: Session, user: User) -> list[GitHubConnection]:
    connections = db.scalars(select(GitHubConnection).where(
        GitHubConnection.user_id == user.id,
    ).order_by(GitHubConnection.id).with_for_update().execution_options(populate_existing=True))
    return sorted(connections, key=lambda item: (item.updated_at, item.id), reverse=True)


def current_connection(db: Session, user: User) -> GitHubConnection | None:
    connections = user_connections(db, user)
    return next((item for item in connections if item.status != ConnectionStatus.DISCONNECTED),
                connections[0] if connections else None)


def connection_response(connection: GitHubConnection | None, health: str) -> ConnectionResponse:
    metadata = None
    if connection is not None and health == "healthy":
        metadata = ConnectionMetadata(
            id=connection.id, github_user_id=connection.github_user_id, github_login=connection.github_login,
            installation_id=connection.installation_id,
            installation_account_login=connection.installation_account_login,
            installation_account_type=connection.installation_account_type,
            status=connection.status, disconnected_at=connection.disconnected_at,
        )
    return ConnectionResponse(connected=connection is not None and connection.status != ConnectionStatus.DISCONNECTED
                              and bool(connection.encrypted_user_credentials),
                              health=health, connection=metadata)


def verified_selection(db: Session, user: User) -> list[Repository]:
    return [repository for repository, _ in verified_repository_grants(db, user)]


def verified_repository_grants(db: Session, user: User) -> list[tuple[Repository, RepositoryResponse]]:
    try:
        return authorized_repositories(db, user.id, get_github_service)
    except GitHubError as exc:
        db.commit()  # Keep any rotated credential even if GitHub's next call failed.
        raise api_error(exc) from None


@router.post("/authorization", response_model=AuthorizationResponse)
def authorize(user: CurrentUser, db: Database):
    state = secrets.token_urlsafe(32)
    try:
        service = get_github_service()
        service.credential_cipher()
        authorization_url, installation_url = service.authorization_urls(state)
    except GitHubError as exc:
        raise api_error(exc) from None
    lock_user(db, user)
    pending = db.get(GitHubAuthorizationState, user.id)
    if pending is None:
        pending = GitHubAuthorizationState(user_id=user.id)
        db.add(pending)
    pending.state_hash = hashlib.sha256(state.encode()).hexdigest()
    pending.expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.commit()
    return AuthorizationResponse(authorization_url=authorization_url, installation_url=installation_url,
                                 expires_at=pending.expires_at)


@router.post("/callback", response_model=ConnectionResponse)
def callback(payload: CallbackRequest, user: CurrentUser, db: Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    lock_user(db, user)
    pending = db.get(GitHubAuthorizationState, user.id)
    now = datetime.now(timezone.utc)
    if (pending is None or pending.expires_at.replace(tzinfo=timezone.utc) <= now
            or not secrets.compare_digest(pending.state_hash,
                                          hashlib.sha256(payload.state.get_secret_value().encode()).hexdigest())):
        raise HTTPException(400, "Invalid or expired GitHub callback state")
    # Serialize callback verification with disconnect and existing installation changes.
    connections = user_connections(db, user)
    db.delete(pending)
    try:
        service = get_github_service()
        check_installation_not_deleted(db, payload.installation_id)
        github_user, installation, credentials = service.verify_callback(
            payload.code.get_secret_value(), payload.installation_id,
        )
        check_installation_not_deleted(db, installation.id)
        service.credential_cipher()
    except GitHubError as exc:
        db.commit()
        raise api_error(exc) from None
    connection = next((item for item in connections if item.github_user_id == github_user.id), None)
    if connection is None:
        connection = GitHubConnection(user_id=user.id, github_user_id=github_user.id)
        db.add(connection)
    for other in connections:
        if other is not connection and other.status != ConnectionStatus.DISCONNECTED:
            disconnect(other)
            deactivate_selections(db, other)
            record(db, Event.DISCONNECT, actor_id=user.id, installation_id=other.installation_id,
                   target_id=other.id)
    if connection.installation_id is not None and connection.installation_id != installation.id:
        deactivate_selections(db, connection)
        record(db, Event.DISCONNECT, actor_id=user.id, installation_id=connection.installation_id,
               target_id=connection.id)
    connection.github_login = github_user.login
    connection.installation_id = installation.id
    connection.installation_account_login = installation.account.login
    connection.installation_account_type = installation.account.type
    connection.status = ConnectionStatus.CONNECTED
    connection.disconnected_at = None
    connection.credential_reference = None
    store_credentials(connection, service, credentials)
    db.flush()
    record(db, Event.CONNECT, actor_id=user.id, installation_id=installation.id, target_id=connection.id)
    db.commit()
    return connection_response(connection, "healthy")


@router.get("/connection", response_model=ConnectionResponse)
def get_connection(user: CurrentUser, db: Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    lock_user(db, user)
    connection = current_connection(db, user)
    if connection is None:
        return connection_response(None, "not_connected")
    if connection.status == ConnectionStatus.DISCONNECTED or not connection.encrypted_user_credentials:
        return connection_response(None, "disconnected")
    if connection.status == ConnectionStatus.SUSPENDED:
        return connection_response(connection, "suspended")
    try:
        service = get_github_service()
        token = user_token(db, service, connection)
        service.repositories(connection.installation_id, 1, 1, token)
    except GitHubError as exc:
        if exc.health == "disconnected":
            disconnect(connection)
            deactivate_selections(db, connection)
        db.commit()
        return connection_response(
            None if connection.status == ConnectionStatus.DISCONNECTED else connection, exc.health)
    db.commit()
    return connection_response(connection, "healthy")


@router.get("/repositories", response_model=RepositoriesResponse)
def get_repositories(user: CurrentUser, db: Database, response: Response,
                     page: Annotated[int, Query(ge=1, le=1000000)] = 1,
                     per_page: Annotated[int, Query(ge=1, le=100)] = 100):
    response.headers["Cache-Control"] = "no-store"
    lock_user(db, user)
    connection = current_connection(db, user)
    if connection is None or connection.status == ConnectionStatus.DISCONNECTED:
        raise HTTPException(409, "An active GitHub connection is required")
    try:
        service = get_github_service()
        token = user_token(db, service, connection)
        repositories, total = listed_repositories(db, service, connection, token, page, per_page)
    except GitHubError as exc:
        db.commit()
        if exc.status_code >= 500:
            raise HTTPException(503, "GitHub repository authorization is unavailable") from None
        raise api_error(exc) from None
    db.commit()
    return RepositoriesResponse(repositories=repositories, total_count=total, page=page,
                                per_page=per_page, has_more=page * per_page < total)


@router.delete("/connection", response_model=ConnectionResponse)
def delete_connection(user: CurrentUser, db: Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    lock_user(db, user)
    connections = user_connections(db, user)
    for connection in connections:
        if connection.status != ConnectionStatus.DISCONNECTED:
            disconnect(connection)
            deactivate_selections(db, connection)
            record(db, Event.DISCONNECT, actor_id=user.id, installation_id=connection.installation_id,
                   target_id=connection.id)
    pending = db.get(GitHubAuthorizationState, user.id)
    if pending is not None:
        db.delete(pending)
    db.commit()
    return connection_response(None,
                               "disconnected" if connections else "not_connected")
