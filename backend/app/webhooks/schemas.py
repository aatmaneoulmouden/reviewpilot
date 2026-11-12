"""Only the GitHub payload fields required to persist a review request."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field


class Branch(BaseModel):
    sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    ref: str = Field(min_length=1, max_length=255)


class Head(Branch):
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")


class RepositoryOwner(BaseModel):
    login: str = Field(min_length=1, max_length=255)


class GitHubRepository(BaseModel):
    id: int = Field(strict=True, gt=0, le=9223372036854775807)
    name: str = Field(min_length=1, max_length=255)
    full_name: str = Field(min_length=1, max_length=512)
    owner: RepositoryOwner
    html_url: str = Field(min_length=1)
    default_branch: str | None = Field(default=None, max_length=255)
    language: str | None = Field(default=None, max_length=100)
    private: bool = False
    archived: bool = False


class GitHubPullRequest(BaseModel):
    number: int = Field(strict=True, gt=0, le=2147483647)
    title: str | None = None
    updated_at: AwareDatetime | None = None
    base: Branch
    head: Head
    state: Literal["open", "closed"]
    merged: bool = False
    html_url: str = Field(min_length=1)


class InstallationReference(BaseModel):
    id: int = Field(strict=True, gt=0, le=9223372036854775807)


class PullRequestWebhook(BaseModel):
    installation: InstallationReference | None = None
    repository: GitHubRepository
    pull_request: GitHubPullRequest


class InstallationChange(BaseModel):
    installation: InstallationReference
    repositories_added: list[InstallationReference] = Field(default_factory=list)
    repositories_removed: list[InstallationReference] = Field(default_factory=list)
