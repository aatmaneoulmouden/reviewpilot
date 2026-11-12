"""Persisted review reports scoped to the user's active subscriptions."""

import json
from datetime import datetime
import logging
from typing import Annotated, Literal
from uuid import UUID
from collections import Counter

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import load_only, selectinload

from app.github import routes as github
from app.models import FindingDecision, FindingSeverity, PullRequest, Repository, Review, ReviewFinding, ReviewStatus, ReviewVersion
from app.reviews.recovery import STAGES, utc
from app.reviews.history import (
    DecisionPage, DecisionRequest, DecisionResponse, Disposition, append_decision, decision_response,
    current_exists, date_bound, finding_identity, latest_decisions, latest_for_finding, paginate, review_date_column, scope,
)
from app.reviews.references import code_link
from app.reviews.results import ERRORS, FINDING_SCHEMA_VERSION, FindingCategory, PromptVersion, ReviewProvenance
from app.reviews.retry import stage_retry
from app.reviews.tasks import publish_review
from app.security.screening import Screening, ScreeningError, screen_model
from app.validation.contracts import FindingAssessment, SnapshotIdentity, ValidationExecution, ValidationReport
from app.validation.service import assess, evidence_integrity

logger = logging.getLogger(__name__)


class ReviewRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def sanitized_handler(request):
            try:
                if request.method == "POST" and request.url.path.endswith("/disposition"):
                    body = bytearray()
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > 16_384:
                            raise HTTPException(413, "The decision request is too large.",
                                                headers={"Cache-Control": "private, no-store"})
                        body.extend(chunk)

                    async def bounded_body():
                        return {"type": "http.request", "body": bytes(body), "more_body": False}

                    request = Request(request.scope, bounded_body)
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid review request.",
                                    headers={"Cache-Control": "private, no-store"}) from None

        return sanitized_handler


router = APIRouter(prefix="/api/reviews", tags=["reviews"], route_class=ReviewRoute)


class FindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    category: str
    severity: FindingSeverity
    file_path: str | None
    start_line: int | None
    end_line: int | None
    title: str
    explanation: str
    recommended_action: str
    confidence: float | None
    evidence: str | None
    impact: str | None
    code_url: str | None = None
    validation: FindingAssessment | None = None
    logical_finding_id: str | None = None
    identity_scope: Literal["snapshot", "unchanged_diff", "unmatched"] = "unmatched"
    disposition: Disposition = "open"
    decision_revision: int = 0


class ValidationResponse(ValidationExecution):
    enabled: bool
    attempted: bool
    incomplete_coverage: bool
    correlation_ms: int


class StageResponse(BaseModel):
    stage: str
    status: Literal["running", "completed", "retry_scheduled", "failed", "unavailable", "skipped"]
    retry_count: int = 0
    error_code: str | None = None
    failure_category: Literal["transient", "permanent", "ambiguous", "unknown"] | None = None


class RecoveryResponse(BaseModel):
    current_stage: str | None
    next_retry_at: datetime | None
    stages: list[StageResponse]
    unavailable_sections: list[Literal["validation"]]
    disposition: Literal["closed", "manual_retry_requires_live_authorization", "manual_retry_admitted"] | None
    recovery_review_id: UUID | None = None


def recovery_response(review):
    data = review.recovery or {}
    if not data:
        return None
    dead = data.get("dead_letter", {})
    current = data.get("stage")
    return RecoveryResponse(
        current_stage=current if current in STAGES else None, next_retry_at=utc(review.retry_at) if review.retry_at else None,
        stages=[StageResponse(stage=name, status=details["status"], retry_count=details.get("retry_count", 0),
                              error_code=details.get("code") if details.get("code") in ERRORS else None,
                              failure_category=details.get("category"))
                for name, details in data.get("stages", {}).items() if name in STAGES],
        unavailable_sections=["validation"] if review.status == ReviewStatus.PARTIAL else [],
        disposition=dead.get("disposition"), recovery_review_id=dead.get("recovery_review_id"),
    )


class VersionResponse(BaseModel):
    id: UUID
    head_sha: str
    base_sha: str
    created_at: datetime
    state: Literal["current", "superseded", "unclassified"]


class ReviewMetadata(BaseModel):
    id: UUID
    repository_id: UUID
    repository: str
    pull_request_number: int
    title: str
    status: ReviewStatus
    commit_sha: str
    base_sha: str | None
    created_at: datetime
    completed_at: datetime | None
    version: VersionResponse | None
    retry_of_review_id: UUID | None
    trigger_source: Literal["manual_retry", "webhook", "reconciliation", "legacy"]


class InboxReviewResponse(ReviewMetadata):
    analysis_verified: bool
    prompt_version: PromptVersion | None
    finding_schema_version: Literal[1, 2] | None
    review_mode: Literal["diff-only", "repository-aware"] | None
    summary: str | None
    findings: list[FindingResponse]
    error_message: str | None
    validation: ValidationResponse | None = None
    recovery: RecoveryResponse | None = None


class ReviewsResponse(BaseModel):
    reviews: list[InboxReviewResponse]


SEVERITY_PRIORITY = {severity: rank for rank, severity in enumerate(FindingSeverity)}


def verified_provenance(review: Review) -> ReviewProvenance | None:
    if review.status not in {ReviewStatus.COMPLETED, ReviewStatus.PARTIAL} or not review.summary or not review.summary.strip():
        return None
    try:
        provenance = ReviewProvenance.model_validate_json(json.dumps(review.analysis_provenance))
        pinned = review.base_commit_sha or review.pinned_base_sha
        if (provenance.commit_sha == review.commit_sha and provenance.finding_count == len(review.findings)
                and (pinned is None or pinned == provenance.base_sha)):
            return provenance
    except (ValidationError, ValueError, TypeError):
        pass
    return None


def safe_validation_report(review, provenance, github_id) -> ValidationReport | None:
    if provenance is None or review.validation_report is None:
        return None
    try:
        report = ValidationReport.model_validate_json(json.dumps(review.validation_report))
        if (report.snapshot != SnapshotIdentity(
                review_id=review.id, repository_id=github_id, commit_sha=review.commit_sha,
                base_sha=provenance.base_sha)
                or not evidence_integrity(report)
                or report.assessments != {finding.id: assess(report, finding) for finding in review.findings}
                or screen_model(report) != report):
            return None
        return report
    except (ValueError, TypeError, ScreeningError):
        return None


def version_metadata(version, pr_head, has_current):
    return VersionResponse(
        id=version.id, head_sha=version.head_sha, base_sha=version.base_sha,
        created_at=utc(version.created_at), state=("current" if version.is_current else
                                                  "superseded" if has_current or version.head_sha != pr_head else
                                                  "unclassified"),
    ) if version else None


def metadata(row, authorized):
    review, pr, _, version, has_current = row
    return ReviewMetadata(
        id=review.id, repository_id=pr.repository_id, repository=authorized[pr.repository_id],
        pull_request_number=pr.number, title=pr.title or f"Pull request #{pr.number}", status=review.status,
        commit_sha=review.commit_sha, base_sha=(version.base_sha if version else
                                               review.base_commit_sha or review.pinned_base_sha),
        created_at=utc(review.created_at), completed_at=utc(review.completed_at) if review.completed_at else None,
        version=version_metadata(version, pr.head_sha, has_current), retry_of_review_id=review.retry_of_review_id,
        trigger_source=("manual_retry" if review.retry_of_review_id else "reconciliation" if review.reconciliation_source
                        else "webhook" if review.github_delivery_id else "legacy"),
    )


def render_report(row, authorized, decisions):
    review, _, github_id, _, _ = row
    repository = metadata(row, authorized).repository
    provenance = verified_provenance(review)
    schema_version = (provenance.finding_schema_version or 1) if provenance else None
    try:
        findings = sorted(review.findings, key=lambda f: (
            SEVERITY_PRIORITY[f.severity], f.file_path or "", f.start_line or 0, str(f.id),
        )) if provenance else []
        details = metadata(row, authorized).model_dump()
        if provenance is not None and details["base_sha"] is None:
            details["base_sha"] = provenance.base_sha
        item = InboxReviewResponse(
            **details, analysis_verified=provenance is not None,
            prompt_version=provenance.prompt_version if provenance else None,
            finding_schema_version=schema_version, review_mode=provenance.review_mode if provenance else None,
            summary=review.summary if provenance else None,
            findings=[FindingResponse.model_validate(f) for f in findings],
            error_message=ERRORS.get(review.error_code, ERRORS["processing"]) if review.status == ReviewStatus.FAILED else None,
        )
        # Read-time protection also covers historical text and PR metadata.
        safe = screen_model(item)
        safe.recovery = recovery_response(review)
        if (schema_version == FINDING_SCHEMA_VERSION and safe.repository == repository
                and safe.commit_sha == review.commit_sha):
            for original, finding in zip(item.findings, safe.findings, strict=True):
                if finding.file_path == original.file_path:
                    finding.code_url = code_link(safe.repository, safe.commit_sha, finding.file_path,
                                                 finding.start_line, finding.end_line)
        report = safe_validation_report(review, provenance, github_id)
        if report is not None:
            # Attach only after screening the AI report. Validate each payload
            # separately so optional tool evidence cannot exhaust its budget.
            safe.validation = ValidationResponse(
                **report.model_dump(exclude={"assessments"}),
                enabled=report.status != "disabled", attempted=bool(report.runs),
                # v1 scans only changed Python files and two rules.
                incomplete_coverage=True,
            )
            for original, finding in zip(item.findings, safe.findings, strict=True):
                if finding.file_path == original.file_path and finding.title == original.title:
                    finding.validation = report.assessments[finding.id]
        fingerprints = [finding_identity(review, finding, provenance, original.source_anchor)
                        for finding, original in zip(safe.findings, findings, strict=True)]
        counts = Counter(identity for identity, _ in fingerprints)
        for finding, (identity, identity_scope) in zip(safe.findings, fingerprints, strict=True):
            if identity and counts[identity] == 1:
                finding.logical_finding_id = identity
                finding.identity_scope = identity_scope
            if event := decisions.get(finding.id):
                finding.disposition = event.disposition
                finding.decision_revision = event.revision
        return safe
    except (ValueError, TypeError, ScreeningError, KeyError):
        raise HTTPException(503, "Review content is unavailable for safe display.") from None


class HistoryRepository(BaseModel):
    id: UUID
    name: str


class HistoryResponse(BaseModel):
    reviews: list[ReviewMetadata]
    next_cursor: str | None
    repositories: list[HistoryRepository] | None = None


def grants(db, user, response):
    response.headers["Cache-Control"] = "no-store"
    return {repo.id: grant.full_name for repo, grant in github.verified_repository_grants(db, user)}


def metadata_columns():
    return load_only(Review.id, Review.version_id, Review.created_at, Review.completed_at, Review.status,
                     Review.commit_sha, Review.pinned_base_sha, Review.base_commit_sha, Review.retry_of_review_id,
                     Review.reconciliation_source, Review.github_delivery_id)


def scoped_review(db, authorized, review_id, *, findings=False):
    query = scope(authorized).where(Review.id == review_id)
    if findings:
        query = query.options(selectinload(Review.findings))
    row = db.execute(query).one_or_none()
    if row is None:
        db.commit()  # Keep any credential rotation on controlled rejection.
        raise HTTPException(404, "Review unavailable. Check your GitHub connection and repository access.",
                            headers={"Cache-Control": "private, no-store"})
    return row


@router.get("", response_model=ReviewsResponse | HistoryResponse)
def get_reviews(user: github.CurrentUser, db: github.Database, response: Response,
                limit: Annotated[int, Query(ge=1, le=100)] = 100,
                view: Literal["reports", "history"] = "reports",
                cursor: Annotated[str | None, Query(max_length=100)] = None,
                repository_id: UUID | None = None,
                pr_number: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
                status: ReviewStatus | None = None,
                version_state: Literal["current", "superseded", "unclassified"] | None = None,
                severity: FindingSeverity | None = None,
                category: FindingCategory | None = None,
                created_from: AwareDatetime | None = None, created_to: AwareDatetime | None = None,
                q: Annotated[str | None, Query(max_length=100, pattern=r"^[A-Za-z0-9#/_ .-]+$")] = None):
    if created_from and created_to and created_from >= created_to:
        raise HTTPException(422, "The start of the date range must precede the end.")
    authorized = grants(db, user, response)
    # Retain the original complete-report response when no history parameters
    # are sent. History pages fetch no findings or diagnostic payloads.
    history = view == "history" or any(v is not None for v in (
        cursor, repository_id, pr_number, status, version_state, severity, category, created_from, created_to, q))
    query = scope(authorized)
    if history:
        query = query.options(metadata_columns())
    else:
        query = query.options(selectinload(Review.findings))
    if repository_id is not None:
        query = query.where(PullRequest.repository_id == repository_id)
    if pr_number is not None:
        query = query.where(PullRequest.number == pr_number)
    if status:
        query = query.where(Review.status == status)
    if version_state == "current":
        query = query.where(ReviewVersion.is_current.is_(True))
    elif version_state == "superseded":
        query = query.where(ReviewVersion.is_current.is_(False),
                            or_(current_exists(), ReviewVersion.head_sha != PullRequest.head_sha))
    elif version_state == "unclassified":
        query = query.where(or_(Review.version_id.is_(None), and_(ReviewVersion.is_current.is_(False),
                            ReviewVersion.head_sha == PullRequest.head_sha, ~current_exists())))
    if created_from:
        query = query.where(review_date_column(db) >= date_bound(db, created_from))
    if created_to:
        query = query.where(review_date_column(db) < date_bound(db, created_to))
    if severity or category:
        evidence = select(ReviewFinding.id).where(ReviewFinding.review_id == Review.id)
        if severity:
            evidence = evidence.where(ReviewFinding.severity == severity)
        if category:
            evidence = evidence.where(ReviewFinding.category == category)
        query = query.where(Review.status.in_((ReviewStatus.COMPLETED, ReviewStatus.PARTIAL)),
                            Review.analysis_provenance.is_not(None), evidence.exists())
    if q and (term := q.strip().lower()):
        # Search only approved metadata. Legacy PR titles can contain secrets.
        matches = [PullRequest.repository_id.in_([key for key, name in authorized.items()
                                                  if term in Screening().text(name).text.lower()])]
        if term.removeprefix("#").isascii() and term.removeprefix("#").isdigit() and len(term) <= 11:
            number = int(term.removeprefix("#"))
            if 0 < number <= 2_147_483_647:
                matches.append(PullRequest.number == number)
        if 7 <= len(term) <= 40 and all(char in "0123456789abcdef" for char in term):
            matches.append(Review.commit_sha.startswith(term, autoescape=True))
        query = query.where(or_(*matches))
    rows, next_cursor = paginate(db, query, limit, cursor)
    if history:
        result = HistoryResponse(reviews=[screen_model(metadata(row, authorized)) for row in rows],
                                 next_cursor=next_cursor,
                                 repositories=[screen_model(HistoryRepository(id=identity, name=name))
                                               for identity, name in sorted(authorized.items(),
                                                                            key=lambda item: item[1].lower())])
    else:
        decisions = latest_decisions(db, [row[0].id for row in rows]) if rows else {}
        result = ReviewsResponse(reviews=[render_report(row, authorized, decisions) for row in rows])
    db.commit()
    return result


@router.get("/{review_id}", response_model=InboxReviewResponse)
def get_report(review_id: UUID, user: github.CurrentUser, db: github.Database, response: Response):
    authorized = grants(db, user, response)
    row = scoped_review(db, authorized, review_id, findings=True)
    result = render_report(row, authorized, latest_decisions(db, [review_id]))
    db.commit()
    return result


@router.get("/{review_id}/versions", response_model=HistoryResponse)
def get_versions(review_id: UUID, user: github.CurrentUser, db: github.Database, response: Response,
                 limit: Annotated[int, Query(ge=1, le=50)] = 20,
                 cursor: Annotated[str | None, Query(max_length=100)] = None):
    authorized = grants(db, user, response)
    _, pr, _, _, _ = scoped_review(db, authorized, review_id)
    rows, next_cursor = paginate(db, scope(authorized).options(metadata_columns()).where(
        Review.pull_request_id == pr.id), limit, cursor)
    result = HistoryResponse(reviews=[screen_model(metadata(row, authorized)) for row in rows],
                             next_cursor=next_cursor)
    db.commit()
    return result


def scoped_finding(db, user, response, review_id, finding_id):
    authorized = grants(db, user, response)
    row = scoped_review(db, authorized, review_id, findings=True)
    review = row[0]
    provenance = verified_provenance(review)
    finding = next((f for f in review.findings if f.id == finding_id), None)
    if provenance is None or finding is None:
        db.commit()
        raise HTTPException(404, "Finding unavailable.", headers={"Cache-Control": "private, no-store"})
    return finding, review.version_id


@router.get("/{review_id}/findings/{finding_id}/history", response_model=DecisionPage)
def get_decisions(review_id: UUID, finding_id: UUID, user: github.CurrentUser, db: github.Database,
                  response: Response, before: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None):
    _, version_id = scoped_finding(db, user, response, review_id, finding_id)
    query = select(FindingDecision).where(FindingDecision.finding_id == finding_id)
    # A single statement for the first page gives its head and history one view.
    if before is not None:
        query = query.where(FindingDecision.revision < before)
    events = list(db.scalars(query.order_by(FindingDecision.revision.desc()).limit(26)))
    latest = latest_for_finding(db, finding_id) if before is not None else events[0] if events else None
    result = DecisionPage(disposition=latest.disposition if latest else "open", revision=latest.revision if latest else 0,
                          events=[decision_response(event, version_id) for event in events[:25]],
                          next_before=events[24].revision if len(events) > 25 else None)
    db.commit()
    return result


@router.post("/{review_id}/findings/{finding_id}/disposition", response_model=DecisionResponse)
def change_disposition(review_id: UUID, finding_id: UUID, payload: DecisionRequest,
                       user: github.CurrentUser, db: github.Database, response: Response):
    finding, version_id = scoped_finding(db, user, response, review_id, finding_id)
    try:
        event = append_decision(db, finding, user.id, payload)
        result = decision_response(event, version_id)
        db.commit()
    except HTTPException:
        db.commit()  # No decision was staged on a controlled rejection.
        raise
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(503, "The decision could not be saved. Retry with the same request.") from None
    return result


MAX_EXPORT_EVENTS = 250
MAX_EXPORT_BYTES = 512_000


@router.get("/{review_id}/export", response_class=Response,
            responses={200: {"content": {"application/json": {}}}})
def export_review(review_id: UUID, user: github.CurrentUser, db: github.Database, response: Response):
    authorized = grants(db, user, response)
    row = scoped_review(db, authorized, review_id, findings=True)
    # Read history and derive its state from the same event query.
    events = list(db.scalars(select(FindingDecision).where(FindingDecision.review_id == review_id)
                             .order_by(FindingDecision.finding_id, FindingDecision.revision)
                             .limit(MAX_EXPORT_EVENTS + 1)))
    if len(events) > MAX_EXPORT_EVENTS:
        db.commit()
        raise HTTPException(413, "The report has too many decisions to export.")
    report = render_report(row, authorized, {event.finding_id: event for event in events})
    data = report.model_dump(mode="json", include={
        "id": True, "repository_id": True, "repository": True, "pull_request_number": True,
        "title": True, "status": True, "commit_sha": True, "base_sha": True, "created_at": True,
        "completed_at": True, "version": True, "retry_of_review_id": True, "trigger_source": True,
        "analysis_verified": True, "prompt_version": True, "finding_schema_version": True,
        "review_mode": True, "summary": True,
        "findings": {"__all__": {
            "id", "category", "severity", "file_path", "start_line", "end_line", "title",
            "explanation", "recommended_action", "confidence", "evidence", "impact", "code_url",
            "logical_finding_id", "identity_scope", "disposition", "decision_revision",
        }},
    })
    data["advisory"] = "AI findings are advisory. Review the supporting evidence before acting."
    data["validation_status"] = report.validation.status if report.validation else None
    history = {}
    for event in events:
        history.setdefault(event.finding_id, []).append(decision_response(event, row[0].version_id).model_dump(mode="json"))
    for item, finding in zip(data["findings"], report.findings, strict=True):
        item["validation_status"] = finding.validation.status if finding.validation else None
        item["decision_history"] = history.get(finding.id, [])
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_EXPORT_BYTES:
        raise HTTPException(413, "The report is too large to export.")
    db.commit()
    return Response(encoded, media_type="application/json", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'attachment; filename="review-{review_id}.json"',
    })


class RetryResponse(BaseModel):
    review_id: UUID
    retry_of_review_id: UUID
    status: ReviewStatus
    trigger_source: Literal["manual_retry"] = "manual_retry"


@router.post("/{review_id}/retry", status_code=202, response_model=RetryResponse,
             responses={200: {"model": RetryResponse, "description": "Existing retry attempt"}})
def retry_review(review_id: UUID, user: github.CurrentUser, db: github.Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        try:
            review, created = stage_retry(db, user.id, review_id, github.get_github_service)
        except HTTPException:
            db.commit()  # Preserve any GitHub credential rotation on controlled rejection.
            raise
        result = RetryResponse(review_id=review.id, retry_of_review_id=review_id, status=review.status)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.warning("Manual review admission storage unavailable")
        raise HTTPException(503, "Review admission is temporarily unavailable.") from None
    if result.status == ReviewStatus.QUEUED:
        try:
            publish_review(db, result.review_id)
        except (RuntimeError, SQLAlchemyError):
            db.rollback()
            logger.warning("Manual review dispatch deferred review_id=%s", result.review_id)
            raise HTTPException(
                503, "The retry was saved, but the queue is temporarily unavailable. "
                     "It will be dispatched when the queue recovers.",
            ) from None
    if not created:
        response.status_code = 200
    return result
