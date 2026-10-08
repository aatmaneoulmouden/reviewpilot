"""Explicit allowlists for GitHub request and response fields."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.models import ConnectionStatus


class CallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    installation_id: int = Field(gt=0, le=9223372036854775807, strict=True)
    code: SecretStr = Field(min_length=1, max_length=1024)
    state: SecretStr = Field(min_length=1, max_length=256)
    setup_action: Literal["install", "update"] | None = None


class AuthorizationResponse(BaseModel):
    authorization_url: str
    installation_url: str
    expires_at: datetime


class ConnectionMetadata(BaseModel):
    id: UUID
    github_user_id: int
    github_login: str
    installation_id: int | None
    installation_account_login: str | None
    installation_account_type: str | None
    status: ConnectionStatus
    disconnected_at: datetime | None


class ConnectionResponse(BaseModel):
    connected: bool
    health: Literal["not_connected", "healthy", "disconnected", "suspended", "unavailable", "forbidden", "invalid_credentials"]
    connection: ConnectionMetadata | None = None


class RepositoryResponse(BaseModel):
    id: int = Field(gt=0, strict=True)
    name: str
    full_name: str
    owner_login: str
    private: bool
    html_url: str
    default_branch: str | None = None
    description: str | None = None
    language: str | None = None
    archived: bool
    disabled: bool


class RepositoriesResponse(BaseModel):
    repositories: list[RepositoryResponse]
    total_count: int
    page: int
    per_page: int
    has_more: bool
