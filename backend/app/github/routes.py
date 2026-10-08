"""Owner-scoped connection lifecycle using the existing authentication dependency."""

from datetime import datetime, timedelta, timezone
import hashlib
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import get_github_settings
from app.database import get_db
from app.github.schemas import (
    AuthorizationResponse, CallbackRequest, ConnectionMetadata, ConnectionResponse,
    RepositoriesResponse,
)
from app.github.service import GitHubError, GitHubService
from app.models import ConnectionStatus, GitHubAuthorizationState, GitHubConnection, User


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
    return list(db.scalars(select(GitHubConnection).where(
        GitHubConnection.user_id == user.id,
    ).order_by(GitHubConnection.updated_at.desc(), GitHubConnection.id.desc())))


def current_connection(db: Session, user: User) -> GitHubConnection | None:
    connections = user_connections(db, user)
    return next((item for item in connections if item.status != ConnectionStatus.DISCONNECTED),
                connections[0] if connections else None)


def connection_response(connection: GitHubConnection | None, health: str) -> ConnectionResponse:
    metadata = None
    if connection is not None:
        metadata = ConnectionMetadata(
            id=connection.id, github_user_id=connection.github_user_id, github_login=connection.github_login,
            installation_id=connection.installation_id,
            installation_account_login=connection.installation_account_login,
            installation_account_type=connection.installation_account_type,
            status=connection.status, disconnected_at=connection.disconnected_at,
        )
    return ConnectionResponse(connected=connection is not None and connection.status == ConnectionStatus.CONNECTED,
                              health=health, connection=metadata)


def disconnect(connection: GitHubConnection) -> None:
    connection.status = ConnectionStatus.DISCONNECTED
    connection.disconnected_at = datetime.now(timezone.utc)
    connection.credential_reference = None
    connection.credential_expires_at = None
    connection.credential_rotated_at = None


def refresh_health(db: Session, connection: GitHubConnection, service: GitHubService) -> str:
    if connection.installation_id is None:
        disconnect(connection)
        db.commit()
        return "disconnected"
    try:
        installation = service.get_installation(connection.installation_id)
    except GitHubError as exc:
        if exc.health == "disconnected":
            disconnect(connection)
            db.commit()
        raise
    connection.status = (ConnectionStatus.SUSPENDED if installation.suspended_at is not None
                         else ConnectionStatus.CONNECTED)
    connection.installation_account_login = installation.account.login
    connection.installation_account_type = installation.account.type
    db.commit()
    return "suspended" if connection.status == ConnectionStatus.SUSPENDED else "healthy"


@router.post("/authorization", response_model=AuthorizationResponse)
def authorize(user: CurrentUser, db: Database):
    state = secrets.token_urlsafe(32)
    try:
        authorization_url, installation_url = get_github_service().authorization_urls(state)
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
def callback(payload: CallbackRequest, user: CurrentUser, db: Database):
    lock_user(db, user)
    pending = db.get(GitHubAuthorizationState, user.id)
    now = datetime.now(timezone.utc)
    if (pending is None or pending.expires_at.replace(tzinfo=timezone.utc) <= now
            or not secrets.compare_digest(pending.state_hash,
                                          hashlib.sha256(payload.state.get_secret_value().encode()).hexdigest())):
        raise HTTPException(400, "Invalid or expired GitHub callback state")
    # Consume before external requests. Failed flows must restart authorization.
    db.delete(pending)
    db.commit()
    try:
        github_user, installation = get_github_service().verify_callback(
            payload.code.get_secret_value(), payload.installation_id,
        )
    except GitHubError as exc:
        raise api_error(exc) from None
    lock_user(db, user)
    connections = user_connections(db, user)
    connection = next((item for item in connections if item.github_user_id == github_user.id), None)
    if connection is None:
        connection = GitHubConnection(user_id=user.id, github_user_id=github_user.id)
        db.add(connection)
    for other in connections:
        if other is not connection and other.status != ConnectionStatus.DISCONNECTED:
            disconnect(other)
    connection.github_login = github_user.login
    connection.installation_id = installation.id
    connection.installation_account_login = installation.account.login
    connection.installation_account_type = installation.account.type
    connection.status = ConnectionStatus.CONNECTED
    connection.disconnected_at = None
    connection.credential_reference = None
    connection.credential_expires_at = None
    connection.credential_rotated_at = None
    db.commit()
    return connection_response(connection, "healthy")


@router.get("/connection", response_model=ConnectionResponse)
def get_connection(user: CurrentUser, db: Database):
    lock_user(db, user)
    connection = current_connection(db, user)
    if connection is None:
        return connection_response(None, "not_connected")
    if connection.status == ConnectionStatus.DISCONNECTED:
        return connection_response(connection, "disconnected")
    try:
        health = refresh_health(db, connection, get_github_service())
    except GitHubError as exc:
        health = exc.health
    return connection_response(connection, health)


@router.get("/repositories", response_model=RepositoriesResponse)
def get_repositories(user: CurrentUser, db: Database,
                     page: Annotated[int, Query(ge=1, le=1000000)] = 1,
                     per_page: Annotated[int, Query(ge=1, le=100)] = 100):
    lock_user(db, user)
    connection = current_connection(db, user)
    if connection is None or connection.status == ConnectionStatus.DISCONNECTED:
        raise HTTPException(409, "An active GitHub connection is required")
    try:
        service = get_github_service()
        health = refresh_health(db, connection, service)
        if health != "healthy":
            raise HTTPException(409, "An active GitHub connection is required")
        repositories, total = service.repositories(connection.installation_id, page, per_page)
    except GitHubError as exc:
        if exc.health == "disconnected":
            disconnect(connection)
            db.commit()
        raise api_error(exc) from None
    return RepositoriesResponse(repositories=repositories, total_count=total, page=page,
                                per_page=per_page, has_more=page * per_page < total)


@router.delete("/connection", response_model=ConnectionResponse)
def delete_connection(user: CurrentUser, db: Database):
    lock_user(db, user)
    connections = user_connections(db, user)
    for connection in connections:
        if connection.status != ConnectionStatus.DISCONNECTED:
            disconnect(connection)
    pending = db.get(GitHubAuthorizationState, user.id)
    if pending is not None:
        db.delete(pending)
    db.commit()
    return connection_response(connections[0] if connections else None,
                               "disconnected" if connections else "not_connected")
