"""Strict output contract and controlled errors shared by processor and worker."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import FindingSeverity
from app.reviews.references import MAX_LINE, valid_path
from app.validation.contracts import ValidationExecution

FINDING_SCHEMA_VERSION = 2
FindingCategory = Literal["Correctness", "Security", "Reliability", "Test Adequacy"]
PromptVersion = Literal["review-diff-v2", "review-repository-v2"]

ERRORS = {
    "monitoring_policy": "The pull request no longer matches current monitoring settings or its eligibility could not be verified.",
    "dispatch": "The review queue is temporarily unavailable.",
    "validation": "Independent validation could not complete.",
    "quota": "Installation AI review quota exceeded. Review this commit manually.",
    "concurrency": "Installation AI concurrency limit reached. Review this commit manually.",
    "attempt": "This review already attempted AI execution or is no longer running.",
    "quota_storage": "AI quota storage is unavailable.",
    "abandoned": "Review worker stopped before completion. Paid attempts are not automatically retried.",
    "screening": "Review content could not be safely screened. No analysis results were saved. Review the PR manually or request a new review.",
    "configuration": "Review processing unavailable. Configure OPENAI_API_KEY, OPENAI_REVIEW_MODEL and GitHub App credentials on the worker.",
    "authorization": "Review processing unavailable. Reconnect an active GitHub installation with access to this repository.",
    "github": "GitHub review context could not be retrieved. Check App permissions and availability, then request a new review.",
    "snapshot": "The PR changed before context retrieval completed. Request a new review of the current commit.",
    "context": "The complete PR diff is unavailable or exceeds review limits. Split the PR or review unsupported files manually.",
    "provider": "The AI provider request failed. Check model access, quota and availability, then request a new review.",
    "output": "The AI response was incomplete or invalid. Request a new review; no analysis results were saved.",
    "persistence": "Review results could not be saved. Check database availability, then request a new review.",
    "processing": "Pull request review processing failed.",
}


class ReviewProcessingError(Exception):
    def __init__(self, code: str):
        self.code = code if code in ERRORS else "processing"
        super().__init__(ERRORS[self.code])


class StrictResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)

    @field_validator("*", mode="after")
    @classmethod
    def nonblank_text(cls, value):
        if isinstance(value, str) and (not value.strip() or any(ord(c) < 32 and c not in "\n\t" for c in value)):
            raise ValueError("Invalid text")
        return value


class FindingResult(StrictResult):
    category: str = Field(min_length=1, max_length=100)
    severity: FindingSeverity
    file_path: str = Field(min_length=1, max_length=512)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    explanation: str = Field(min_length=1, max_length=2000)
    recommended_action: str = Field(min_length=1, max_length=2000)
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def valid_location(self):
        if (self.end_line < self.start_line or self.end_line - self.start_line > 50
                or self.file_path.startswith("/") or "\\" in self.file_path
                or any(part in {"", ".", ".."} for part in self.file_path.split("/"))):
            raise ValueError("Invalid finding location")
        return self


class ReviewOutput(StrictResult):
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    summary: str = Field(min_length=1, max_length=4000)
    findings: list[FindingResult] = Field(max_length=30)


class FindingResultV2(FindingResult):
    category: FindingCategory
    start_line: int = Field(ge=1, le=MAX_LINE)
    end_line: int = Field(ge=1, le=MAX_LINE)
    evidence: str = Field(min_length=1, max_length=2000)
    impact: str = Field(min_length=1, max_length=2000)

    @field_validator("file_path")
    @classmethod
    def safe_repository_path(cls, path: str) -> str:
        if not valid_path(path):
            raise ValueError("Invalid repository path")
        return path


class ReviewOutputV2(ReviewOutput):
    findings: list[FindingResultV2] = Field(max_length=30)

    def without_duplicates(self) -> "ReviewOutputV2":
        unique = {}
        for finding in self.findings:
            key = (finding.file_path, finding.start_line, finding.end_line,
                   finding.category, " ".join(finding.title.casefold().split()))
            unique.setdefault(key, finding)
        return self.model_copy(update={"findings": list(unique.values())})


class ContextItem(StrictResult):
    path: str = Field(min_length=1, max_length=512)
    snapshot_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    side: Literal["base", "head"]
    context_type: Literal["nearby_source", "related_source", "test", "guidance", "dependency"]
    score: int = Field(ge=1, le=111)
    reason: Literal["changed_path", "module_import", "nearby_symbol_match", "applicable_guidance",
                    "associated_test", "test_configuration", "language_manifest"]
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    truncated: bool


class RepositoryContextProvenance(StrictResult):
    repository_id: int = Field(gt=0)
    review_id: str = Field(min_length=1, max_length=36)
    configuration: str = Field(pattern=r"^snapshot-v1:[0-9a-f]{64}$")
    status: Literal["complete", "partial", "fallback"]
    items: list[ContextItem] = Field(max_length=20)
    omissions: dict[str, int]


class ReviewProvenance(StrictResult):
    version: Literal[1]
    provider: Literal["openai"]
    model: str = Field(min_length=1, max_length=100)
    response_id: str = Field(min_length=1, max_length=200)
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    base_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    context_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    file_count: int = Field(ge=1, le=40)
    finding_count: int = Field(ge=0, le=30)
    review_mode: Literal["diff-only", "repository-aware"] = "diff-only"
    repository_context: RepositoryContextProvenance | None = None
    prompt_version: PromptVersion | None = None
    finding_schema_version: Literal[1, 2] | None = None

    @model_validator(mode="after")
    def context_matches_review(self):
        if (self.finding_schema_version == FINDING_SCHEMA_VERSION) != (self.prompt_version is not None):
            raise ValueError("Incomplete finding contract provenance")
        if self.prompt_version is not None and self.prompt_version != (
                "review-repository-v2" if self.review_mode == "repository-aware" else "review-diff-v2"):
            raise ValueError("Inconsistent review prompt")
        scope = self.repository_context
        if scope is None:
            if self.review_mode != "diff-only":
                raise ValueError("Missing repository context provenance")
            return self
        if (bool(scope.items) != (self.review_mode == "repository-aware")
                or bool(scope.items) != (scope.status != "fallback")
                or bool(scope.omissions) != (scope.status != "complete")):
            raise ValueError("Inconsistent context scope")
        if any(item.snapshot_sha != (self.commit_sha if item.side == "head" else self.base_sha)
               or item.start_line > item.end_line for item in scope.items):
            raise ValueError("Inconsistent context snapshot or range")
        return self


class ProcessingOutcome(StrictResult):
    output: ReviewOutputV2
    provenance: ReviewProvenance
    validation: ValidationExecution | None = None
    # Worker-generated, never part of the provider's output schema.
    finding_anchors: dict[str, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(
        default_factory=dict, max_length=30)

    @model_validator(mode="after")
    def consistent(self):
        if (self.output.commit_sha != self.provenance.commit_sha
                or len(self.output.findings) != self.provenance.finding_count
                or self.provenance.finding_schema_version != FINDING_SCHEMA_VERSION
                or not self.finding_anchors.keys() <= {finding.file_path for finding in self.output.findings}
                or self.finding_anchors and self.provenance.review_mode != "diff-only"):
            raise ValueError("Inconsistent processing outcome")
        if self.validation is not None and (
                self.validation.snapshot.commit_sha != self.provenance.commit_sha
                or self.validation.snapshot.base_sha != self.provenance.base_sha):
            raise ValueError("Inconsistent validation snapshot")
        return self
