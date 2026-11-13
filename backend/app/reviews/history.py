"""Bounded history queries and event-sourced human decisions."""

import hashlib
import json
import re
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import String, case, cast, func, select, tuple_, update
from sqlalchemy.orm import aliased

from app.governance.audit import Event, record
from app.models import FindingDecision, PullRequest, Repository, Review, ReviewFinding, ReviewVersion
from app.reviews.recovery import utc
from app.security.screening import Screening, ScreeningError

Disposition = Literal["open", "acknowledged", "dismissed", "escalated", "resolved"]
Action = Literal["acknowledge", "dismiss", "escalate", "resolve", "reopen"]
TRANSITIONS = {
    "open": {"acknowledge": "acknowledged", "dismiss": "dismissed", "escalate": "escalated"},
    "acknowledged": {"dismiss": "dismissed", "escalate": "escalated"},
    "escalated": {"dismiss": "dismissed", "resolve": "resolved"},
    "dismissed": {"reopen": "open"},
    "resolved": {"reopen": "open"},
}


class ReviewCursor(BaseModel):
    created_at: AwareDatetime
    id: UUID


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    action: Action
    expected_revision: int = Field(ge=0, le=2_147_483_646, strict=True)
    request_id: UUID
    rationale: str | None = Field(None, max_length=1000, repr=False)


class DecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    finding_id: UUID
    review_id: UUID
    actor_id: UUID
    version_id: UUID | None = None
    created_at: datetime
    revision: int
    action: Action
    previous: Disposition
    disposition: Disposition
    rationale: str | None


class DecisionPage(BaseModel):
    disposition: Disposition
    revision: int
    events: list[DecisionResponse]
    next_before: int | None


def current_exists():
    current = aliased(ReviewVersion)
    return select(current.id).where(current.pull_request_id == PullRequest.id, current.is_current.is_(True)).exists()


def scope(authorized):
    return (select(Review, PullRequest, Repository.github_repository_id, ReviewVersion, current_exists())
            .join(PullRequest, Review.pull_request_id == PullRequest.id)
            .join(Repository, Repository.id == PullRequest.repository_id)
            .outerjoin(ReviewVersion, Review.version_id == ReviewVersion.id)
            .where(PullRequest.repository_id.in_(authorized)))


def review_date_column(db):
    if db.get_bind().dialect.name == "sqlite":
        # SQLite's server timestamps omit fractional seconds; SQLAlchemy's
        # datetime parameters always include them. Compare a canonical value.
        value = cast(Review.created_at, String)
        return case((func.length(value) == 19, value.concat(".000000")), else_=value)
    return Review.created_at


def date_bound(db, value):
    return (utc(value).strftime("%Y-%m-%d %H:%M:%S.%f")
            if db.get_bind().dialect.name == "sqlite" else value)


def paginate(db, query, limit, cursor):
    order = review_date_column(db)
    if cursor:
        try:
            date, identity = cursor.split("/", 1)
            parsed = ReviewCursor(created_at=date, id=identity)
        except ValueError:
            raise HTTPException(422, "Invalid history cursor.") from None
        query = query.where(tuple_(order, Review.id) < (date_bound(db, parsed.created_at), parsed.id))
    rows = db.execute(query.order_by(order.desc(), Review.id.desc()).limit(limit + 1)).all()
    page = rows[:limit]
    next_cursor = f"{utc(page[-1][0].created_at).isoformat()}/{page[-1][0].id}" if len(rows) > limit else None
    return page, next_cursor


def finding_identity(review, finding, provenance, anchor):
    """Match exact evidence within a snapshot, or with a trusted unchanged diff anchor."""
    if (review.version_id is None or provenance.finding_schema_version != 2
            or not finding.evidence or not finding.file_path or finding.start_line is None):
        return None, "unmatched"
    across = anchor and re.fullmatch(r"[0-9a-f]{64}", anchor) and provenance.review_mode == "diff-only"
    scope = "unchanged_diff" if across else "snapshot"
    key = [str(review.pull_request_id), anchor] if across else [str(review.version_id)]
    fields = [scope, *key, finding.category, finding.file_path, finding.start_line, finding.end_line,
              finding.title, finding.evidence, finding.explanation]
    if any("[REDACTED:" in part for part in fields if isinstance(part, str)):
        return None, "unmatched"
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest(), scope


def latest_decisions(db, review_ids):
    """One indexed, grouped query for all requested reports."""
    latest = (select(FindingDecision.id).where(FindingDecision.finding_id == ReviewFinding.id)
              .order_by(FindingDecision.revision.desc()).limit(1).correlate(ReviewFinding).scalar_subquery())
    return {event.finding_id: event for event in db.scalars(
        select(FindingDecision).select_from(ReviewFinding).join(FindingDecision, FindingDecision.id == latest)
        .where(ReviewFinding.review_id.in_(review_ids))
    )}


def decision_response(event, version_id):
    result = DecisionResponse.model_validate(event)
    result.version_id = version_id
    result.created_at = utc(result.created_at)
    if result.rationale:
        try:
            result.rationale = Screening().text(result.rationale).text
        except ScreeningError:
            result.rationale = "[Unavailable for safe display]"
    return result


def latest_for_finding(db, finding_id):
    return db.scalar(select(FindingDecision).where(FindingDecision.finding_id == finding_id)
                     .order_by(FindingDecision.revision.desc()).limit(1))


def decision_rationale(payload):
    value = (payload.rationale or "").strip()
    # Preserve multiline plain text; reject controls that cannot be displayed
    # safely. Never send an invalid rationale back in an error body.
    if any(not (char.isprintable() or char in "\t\r\n") for char in value):
        raise HTTPException(422, "Use plain text in the explanation.")
    try:
        safe = Screening().text(value).text
    except ScreeningError:
        raise HTTPException(422, "The explanation could not be saved safely.") from None
    if payload.action in {"dismiss", "escalate", "resolve"} and sum(
            char.isalnum() for char in value) < 8:
        raise HTTPException(422, "Enter a meaningful explanation with at least 8 letters or numbers.")
    if len(safe) > 1000:
        raise HTTPException(422, "The screened explanation is too long.")
    return safe or None


def append_decision(db, finding, actor_id, payload):
    rationale = decision_rationale(payload)
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(ReviewFinding).where(ReviewFinding.id == finding.id)
                   .values(id=ReviewFinding.id, updated_at=ReviewFinding.updated_at))
    else:
        db.execute(select(ReviewFinding.id).where(ReviewFinding.id == finding.id).with_for_update()).scalar_one()
    latest = latest_for_finding(db, finding.id)
    previous = latest.disposition if latest else "open"
    revision = latest.revision if latest else 0
    replay = db.scalar(select(FindingDecision).where(FindingDecision.finding_id == finding.id,
                                                     FindingDecision.request_id == payload.request_id))
    if replay:
        if (replay.actor_id, replay.action, replay.rationale, replay.revision) != (
                actor_id, payload.action, rationale, payload.expected_revision + 1):
            raise HTTPException(409, "That decision request was already used.")
        return latest
    if revision != payload.expected_revision:
        raise HTTPException(409, "Another decision was saved. Review the current status and try again.")
    destination = TRANSITIONS[previous].get(payload.action)
    if not destination:
        raise HTTPException(409, "That action is unavailable for the current disposition.")
    event = FindingDecision(review_id=finding.review_id, finding_id=finding.id, actor_id=actor_id,
                            action=payload.action, previous=previous, disposition=destination,
                            rationale=rationale, revision=revision + 1, request_id=payload.request_id)
    db.add(event)
    db.flush()
    repository_id = db.scalar(select(PullRequest.repository_id).join(
        Review, Review.pull_request_id == PullRequest.id).where(Review.id == finding.review_id))
    record(db, Event.DISPOSITION, actor_id=actor_id, repository_id=repository_id, target_id=finding.id,
           reason=event.action, correlation_id=event.request_id, related_event_id=event.id)
    return event
