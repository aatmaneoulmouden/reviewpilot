"""Public monitoring payloads, using GitHub IDs rather than database IDs."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.repositories.policy import Language, valid_branch_rule


class MonitoredRepositoriesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_ids: list[Annotated[int, Field(strict=True, gt=0, le=9223372036854775807)]]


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


class MonitoringPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(strict=True)
    branches: list[Annotated[str, Field(strict=True, min_length=1, max_length=255)]] | None = Field(
        min_length=1, max_length=32)
    languages: list[Language] | None = Field(min_length=1, max_length=5)
    version: UUID

    @field_validator("branches")
    @classmethod
    def valid_branches(cls, rules):
        if rules is not None and (len(set(rules)) != len(rules) or not all(valid_branch_rule(r) for r in rules)):
            raise ValueError("Use unique Git branch names or a trailing /* prefix rule")
        return rules

    @field_validator("languages")
    @classmethod
    def unique_languages(cls, languages):
        if languages is not None and len(set(languages)) != len(languages):
            raise ValueError("Use unique languages")
        return languages
