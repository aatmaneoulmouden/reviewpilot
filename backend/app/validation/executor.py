"""Credential-free execution contract. No production executor has been admitted."""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from app.validation.contracts import RunStatus, SnapshotIdentity
from app.validation.policy import Limits, Tool
from app.validation.snapshot import Snapshot


@dataclass(frozen=True)
class Job:
    id: UUID
    tool: Tool
    snapshot: Snapshot
    limits: Limits

    @property
    def targets(self) -> tuple[str, ...]:
        # Fixed absolute prefix prevents target strings from being interpreted as
        # command-line flags or argument files. Never concatenate into a shell.
        return tuple(f"/workspace/input/{path}" for path in self.snapshot.files)


@dataclass(frozen=True)
class Reply:
    job_id: UUID
    snapshot: SnapshotIdentity
    tool: str
    version: str
    status: RunStatus
    exit_code: int | None = None
    output: bytes = field(default=b"", repr=False)
    truncated: bool = False


class ExecutorUnavailable(Exception):
    """Transport or executor admission failed."""


class ValidationExecutor(Protocol):
    profile: str

    def execute(self, job: Job) -> Reply:
        """Return bounded output; timed_out requires the sandbox to have been terminated."""
        ...


def approved_executor() -> ValidationExecutor | None:
    # No environment variable, endpoint, container CLI or subprocess can enable
    # execution. Installing a verified boundary requires a reviewed code change.
    return None
