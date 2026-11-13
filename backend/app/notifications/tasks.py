"""Celery transport for the independent review email queue."""

import logging
from uuid import UUID

from app.celery_app import celery_app
from app.database import SessionLocal
from app.notifications.delivery import deliver, due_ids

logger = logging.getLogger(__name__)


@celery_app.task(ignore_result=True, time_limit=100, soft_time_limit=90, rate_limit="60/m")
def deliver_email(notification_id):
    try:
        with SessionLocal() as db:
            deliver(db, UUID(notification_id))
    except Exception:
        raise RuntimeError("Review email delivery interrupted") from None


@celery_app.task(ignore_result=True, time_limit=30, soft_time_limit=25, rate_limit="12/m")
def dispatch_email():
    try:
        with SessionLocal() as db:
            pending = due_ids(db)
        logger.info("Review email dispatch due_batch=%d", len(pending))
        for identity in pending:
            deliver_email.apply_async(args=(str(identity),), expires=90)
    except Exception:
        raise RuntimeError("Review email dispatch interrupted") from None
