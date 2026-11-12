"""Versioned validation records. Only bounded, normalized data crosses into reports."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.reviews.references import MAX_LINE, valid_path


class StrictResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


ToolId = Literal["ruff", "bandit"]
RunStatus = Literal["completed", "failed", "timed_out", "unavailable"]
StageStatus = Literal["disabled", "unavailable", "not_applicable", "completed", "incomplete"]
SHA = r"^[0-9a-f]{40}$"
MAX_DIAGNOSTICS = 12


class SnapshotIdentity(StrictResult):
    review_id: UUID
    repository_id: int = Field(gt=0)
    commit_sha: str = Field(pattern=SHA)
    base_sha: str = Field(pattern=SHA)


class Diagnostic(StrictResult):
    id: UUID
    rule: Literal["F821", "B506"]
    path: str
    line: int = Field(ge=1, le=MAX_LINE)
    severity: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    message: Literal["Ruff reported an undefined name.", "Bandit reported an unsafe YAML loader."]

    @field_validator("path")
    @classmethod
    def safe_path(cls, value):
        if not valid_path(value) or ":" in value or not value.endswith(".py"):
            raise ValueError("Invalid validation path")
        return value


class ToolRun(StrictResult):
    id: UUID
    tool: ToolId
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$", max_length=20)
    configuration: Literal["python-changed-v1"]
    executor_profile: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{0,63}$")
    status: RunStatus
    started_at: datetime
    completed_at: datetime
    exit_code: int | None = Field(default=None, ge=0, le=255)
    parsing_ms: int | None = Field(default=None, ge=0)
    truncated: bool = False
    diagnostics: list[Diagnostic] = Field(default_factory=list, max_length=MAX_DIAGNOSTICS)

    @model_validator(mode="after")
    def consistent(self):
        if (self.started_at.utcoffset() is None or self.completed_at.utcoffset() is None
                or self.completed_at < self.started_at
                or (self.status != "completed" and self.diagnostics)
                or (self.status == "completed" and self.exit_code not in (0, 1))):
            raise ValueError("Invalid validation run")
        return self


class FindingAssessment(StrictResult):
    status: Literal["validated", "unvalidated", "contradicted", "not_applicable"]
    reason: Literal["matching_rule", "disabled", "executor_unavailable", "snapshot_unavailable",
                    "outside_coverage", "no_matching_evidence", "tool_failed", "tool_timed_out",
                    "tool_unavailable", "incomplete_output"]
    applicable_tools: list[ToolId] = Field(default_factory=list, max_length=2)
    supporting_ids: list[UUID] = Field(default_factory=list, max_length=MAX_DIAGNOSTICS)
    contradictory_ids: list[UUID] = Field(default_factory=list, max_length=MAX_DIAGNOSTICS)


class ValidationExecution(StrictResult):
    snapshot: SnapshotIdentity
    policy: Literal["python-validation-v1"] = "python-validation-v1"
    status: StageStatus
    reason: Literal["disabled", "executor_unavailable", "snapshot_unavailable",
                    "outside_coverage", "tools_completed", "tool_incomplete"]
    preparation_ms: int | None = Field(default=None, ge=0)
    runs: list[ToolRun] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def consistent(self):
        expected = {
            "disabled": {"disabled"},
            "unavailable": {"executor_unavailable", "snapshot_unavailable"},
            "not_applicable": {"outside_coverage"},
            "completed": {"tools_completed"},
            "incomplete": {"tool_incomplete"},
        }
        if (self.reason not in expected[self.status]
                or bool(self.runs) != (self.status in {"completed", "incomplete"})
                or len({r.tool for r in self.runs}) != len(self.runs)
                or len({r.id for r in self.runs}) != len(self.runs)
                or self.runs and ((self.status == "completed") != all(
                    r.status == "completed" and not r.truncated for r in self.runs))):
            raise ValueError("Invalid validation execution")
        return self


class ValidationReport(ValidationExecution):
    assessments: dict[UUID, FindingAssessment] = Field(max_length=30)
    correlation_ms: int = Field(ge=0)
