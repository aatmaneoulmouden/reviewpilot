"""Public monitoring payloads, using GitHub IDs rather than database IDs."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class MonitoredRepositoriesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_ids: list[Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]] = Field(
        min_length=1,
    )


class MonitoredRepositoryResponse(BaseModel):
    id: int
    name: str
    full_name: str
    owner_login: str
    private: bool
    html_url: str
    default_branch: str | None
    language: str | None
    archived: bool


class MonitoredRepositoriesResponse(BaseModel):
    repositories: list[MonitoredRepositoryResponse]
