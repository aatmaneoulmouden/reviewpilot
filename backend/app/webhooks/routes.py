"""GitHub authenticates this public route with an HMAC, never Clerk."""

import hashlib
import hmac
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.config import get_github_webhook_secret
from app.database import get_db
from app.webhooks.schemas import PullRequestWebhook
from app.webhooks.service import ingest_pull_request

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
SUPPORTED_ACTIONS = {"opened", "synchronize", "reopened"}


@router.post("/github", status_code=202)
async def github_webhook(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    event: Annotated[str | None, Header(alias="X-GitHub-Event")] = None,
    delivery: Annotated[str | None, Header(alias="X-GitHub-Delivery")] = None,
    signature: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
):
    body = await request.body()
    try:
        secret = get_github_webhook_secret()
    except ValueError:
        raise HTTPException(503, "GitHub webhook secret is not configured") from None
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if signature is None or not hmac.compare_digest(signature.encode(), expected.encode()):
        raise HTTPException(401, "Invalid GitHub webhook signature")
    if not event or not delivery or len(delivery) > 255:
        raise HTTPException(400, "Missing or invalid GitHub event/delivery headers")
    if event != "pull_request":
        return {"status": "ignored", "reason": "unsupported_event"}
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Invalid GitHub webhook payload") from None
    if not isinstance(data, dict):
        raise HTTPException(400, "Invalid GitHub webhook payload")
    action = data.get("action")
    if not isinstance(action, str) or action not in SUPPORTED_ACTIONS:
        return {"status": "ignored", "reason": "unsupported_action"}
    try:
        payload = PullRequestWebhook.model_validate(data)
    except ValidationError:
        raise HTTPException(400, "Invalid GitHub pull request payload") from None
    return await run_in_threadpool(ingest_pull_request, db, payload, delivery)
