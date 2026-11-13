"""Redis-backed Celery configuration shared by API publishers and workers."""

from celery import Celery
from celery.signals import worker_process_init

from app.config import get_redis_url


def celery_settings() -> dict:
    # Lazy configuration keeps public routes/imports independent of Redis setup.
    redis_url = get_redis_url()
    from app.reviews.recovery import setting

    schedule = {
        "recover-review-dispatch": {
            "task": "app.reviews.tasks.recover_reviews", "schedule": 60.0,
        },
    }
    schedule["recover-review-email"] = {
        "task": "app.notifications.tasks.dispatch_email", "schedule": 60.0, "options": {"expires": 60},
    }
    from os import getenv

    if getenv("REVIEW_RECONCILIATION_MODE", "off") != "off":
        schedule["reconcile-missed-reviews"] = {
            "task": "app.reviews.tasks.reconcile_reviews",
            "schedule": float(setting("RECONCILE_INTERVAL_SECONDS", 600, 120, 86400)),
        }
    if getenv("REVIEW_RETENTION_MODE") in {"preview", "execute"}:
        schedule["review-retention"] = {"task": "app.reviews.tasks.enforce_retention", "schedule": 3600.0}
    return {
        "broker_url": redis_url,
        "result_backend": redis_url,
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "timezone": "UTC",
        "enable_utc": True,
        "worker_prefetch_multiplier": 1,
        "beat_schedule": schedule,
        "task_routes": {"app.notifications.tasks.*": {"queue": "notifications"}},
        "task_publish_retry": False,
        "broker_connection_timeout": 3,
        "broker_transport_options": {
            "socket_connect_timeout": 3, "socket_timeout": 3, "retry_on_timeout": False,
        },
        "redis_socket_connect_timeout": 3,
        "redis_socket_timeout": 3,
        # Redis result subscription can reconnect during send_task, independently
        # of broker publish retries. Keep that path bounded during outages.
        "result_backend_transport_options": {"retry_policy": {"max_retries": 0}},
        "result_expires": 3600,
    }


celery_app = Celery("reviewpilot", include=["app.reviews.tasks", "app.notifications.tasks"])
celery_app.add_defaults(celery_settings)


@worker_process_init.connect
def reset_database_pool(**kwargs) -> None:
    """Each prefork child must create its own database connections."""
    from app.database import engine

    engine.dispose(close=False)
