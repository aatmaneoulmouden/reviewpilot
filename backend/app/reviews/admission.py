"""Durable pending-work capacity shared by every admission path."""

import logging

from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import Review, ReviewStatus
from app.reviews.quotas import lock_owner
from app.reviews.recovery import setting

logger = logging.getLogger(__name__)


def check_pending(db, installation_id):
    # GitHub installation IDs are strictly positive. The reserved owner row
    # serializes count-and-insert globally, including the first admission.
    lock_owner(db, 0)
    active = select(func.count()).select_from(Review).where(
        Review.status.in_((ReviewStatus.QUEUED, ReviewStatus.RUNNING)))
    if (db.scalar(active.where(Review.quota_installation_id == installation_id))
            >= setting("PENDING_PER_INSTALLATION", 25, 1, 10000)
            or db.scalar(active) >= setting("PENDING_GLOBAL", 250, 1, 100000)):
        logger.info("Review admission deferred outcome=capacity installation_id=%s", installation_id)
        raise HTTPException(429, "Review capacity is temporarily full.", headers={"Retry-After": "60"})
