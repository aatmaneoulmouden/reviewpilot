"""Reusable FastAPI authentication and local user synchronization."""

from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.providers import (
    AuthIdentity, AuthProvider, InvalidToken, OIDCProvider, ProviderUnavailable,
)
from app.config import get_auth_settings
from app.database import get_db
from app.models import User

bearer = HTTPBearer(auto_error=False)


def unauthorized() -> HTTPException:
    return HTTPException(401, "Invalid or missing authentication credentials",
                         headers={"WWW-Authenticate": "Bearer"})


def get_auth_provider(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AuthProvider:
    """Replace this factory (or override the dependency) to use another adapter."""
    if credentials is None or any(c.isspace() for c in credentials.credentials):
        raise unauthorized()
    try:
        return OIDCProvider(get_auth_settings())
    except ValueError:
        raise HTTPException(503, "Authentication provider is not configured") from None


def synchronize_user(db: Session, identity: AuthIdentity) -> User:
    """Link only unbound emails; a bound email cannot switch provider subjects."""
    for attempt in range(2):
        user = db.scalar(select(User).where(
            User.auth_provider == identity.provider, User.auth_subject == identity.subject,
        ).with_for_update())
        email_user = db.scalar(select(User).where(
            func.lower(User.email) == identity.email.lower(),
        ).with_for_update())
        if email_user is not None and email_user is not user:
            if user is not None or email_user.auth_provider is not None:
                raise unauthorized()
            user = email_user
        if user is None:
            user = User(email=identity.email.lower())
            db.add(user)
        user.auth_provider = identity.provider
        user.auth_subject = identity.subject
        user.email = identity.email.lower()
        if identity.display_name is not None:
            user.display_name = identity.display_name
        try:
            db.commit()
            db.refresh(user)
            return user
        except IntegrityError:
            db.rollback()
            if attempt:
                raise unauthorized() from None
    raise unauthorized()  # Unreachable; keeps the return contract explicit.


def get_verified_identity(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    provider: Annotated[AuthProvider, Depends(get_auth_provider)],
) -> AuthIdentity:
    # Check the header before loading configuration, making missing auth always 401.
    if credentials is None or any(c.isspace() for c in credentials.credentials):
        raise unauthorized()
    try:
        return provider.verify_token(credentials.credentials)
    except InvalidToken:
        raise unauthorized() from None
    except ProviderUnavailable:
        raise HTTPException(503, "Authentication provider is unavailable") from None


def get_current_user(
    identity: Annotated[AuthIdentity, Depends(get_verified_identity)],
    db: Annotated[Session, Depends(get_db)],
) -> User:
    return synchronize_user(db, identity)
