"""GitHub authenticates this public route with an HMAC, never Clerk."""

import hashlib
import hmac
import json
import logging
import re
from time import monotonic
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import get_github_webhook_secret, get_review_protection_settings
from app.database import get_db
from app.models import Review
from app.reviews.queue import PURGED_DELIVERY_PREFIX
from app.reviews.tasks import review_pull_request, publish_review
from app.webhooks.schemas import InstallationChange, PullRequestWebhook
from app.webhooks.service import apply_installation_change, ingest_pull_request

logger = logging.getLogger(__name__)


async def read_webhook_body(request: Request) -> bytes:
    try:
        limit = get_review_protection_settings().webhook_max_body_bytes
    except ValueError:
        raise HTTPException(503, "Review protection configuration is invalid") from None
    lengths = request.headers.getlist("content-length")
    if lengths and (len(lengths) != 1 or re.fullmatch(r"[0-9]{1,20}", lengths[0]) is None
                    or request.headers.get("transfer-encoding") is not None):
        raise HTTPException(400, "Invalid webhook size headers")
    if lengths and int(lengths[0]) > limit:
        logger.info("Oversized webhook rejected outcome=declared_size")
        raise HTTPException(413, "Webhook payload too large")
    body = bytearray()
    async for chunk in request.stream():
        if len(chunk) > limit - len(body):
            logger.info("Oversized webhook rejected outcome=stream_size")
            raise HTTPException(413, "Webhook payload too large")
        body.extend(chunk)
    return bytes(body)


router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
INSTALLATION_ACTIONS = {"installation": {"deleted", "suspend", "unsuspend"},
                        "installation_repositories": {"removed", "added"}}
SUPPORTED_ACTIONS = {"opened", "synchronize", "reopened"}


def safe_webhook_operation(db: Session, operation, *args):
    try:
        return operation(db, *args)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        try:
            db.rollback()
        finally:
            logger.warning("Webhook processing failed outcome=storage")
            raise HTTPException(503, "Webhook storage is temporarily unavailable") from None


def ingest_and_dispatch(db: Session, payload: PullRequestWebhook, delivery: str) -> dict:
    result = ingest_pull_request(db, payload, delivery)
    if "review_id" in result:
        review = db.get(Review, UUID(result["review_id"]))
        if review is not None:
            try:
                publish_review(db, review.id)
            except Exception:
                raise HTTPException(503, "Review queue is temporarily unavailable") from None
    return result


@router.post("/github", status_code=202)
async def github_webhook(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    event: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
    delivery: Annotated[str | None, Header(alias="X-GitHub-Delivery")] = None,
    signature: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
):
    received_at = monotonic()
    body = await read_webhook_body(request)
    try:
        secret = get_github_webhook_secret()
    except ValueError:
        raise HTTPException(503, "GitHub webhook secret is not configured") from None
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if signature is None or not hmac.compare_digest(signature.encode(), expected.encode()):
        logger.info("Webhook rejected outcome=invalid_signature")
        raise HTTPException(401, "Invalid GitHub webhook signature")
    if not event or not delivery or len(delivery) > 255 or delivery.startswith(("reconciliation:", PURGED_DELIVERY_PREFIX)):
        raise HTTPException(400, "Missing or invalid GitHub event/delivery headers")
    if event != "pull_request" and event not in INSTALLATION_ACTIONS:
        return {"status": "ignored", "reason": "unsupported_event"}
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid GitHub webhook payload") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "Invalid GitHub webhook payload")
    action = data.get("action")
    if event in INSTALLATION_ACTIONS:
        if not isinstance(action, str) or action not in INSTALLATION_ACTIONS[event]:
            return {"status": "ignored", "reason": "unsupported_action"}
        try:
            change = InstallationChange.model_validate(data)
            if event == "installation_repositories" and f"repositories_{action}" not in data:
                raise HTTPException(400, "Invalid GitHub installation payload")
        except ValidationError:
            raise HTTPException(400, "Invalid GitHub installation payload") from None
        return await run_in_threadpool(safe_webhook_operation, db, apply_installation_change, action, change, delivery)
    changes = data.get("changes")
    base_change = changes.get("base") if isinstance(changes, dict) else None
    retargeted = action == "edited" and isinstance(base_change, dict) and "ref" in base_change
    if not isinstance(action, str) or (action not in SUPPORTED_ACTIONS and not retargeted):
        return {"status": "ignored", "reason": "unsupported_action"}
    try:
        payload = PullRequestWebhook.model_validate(data)
    except ValidationError:
        raise HTTPException(400, "Invalid GitHub pull request payload") from None
    result = await run_in_threadpool(safe_webhook_operation, db, ingest_and_dispatch, payload, delivery)
    logger.info("PR webhook response ready review_id=%s outcome=%s elapsed_ms=%s",
                result.get("review_id"), result["status"], int((monotonic() - received_at) * 1000))
    return result
