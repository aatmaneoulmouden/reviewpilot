"""Account-scoped notification settings with optimistic revisions."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.config import get_auth_settings
from app.github import routes as github
from app.governance.audit import Event, record
from app.models import NotificationPreference
from app.notifications.provider import settings

PATH = "/api/notification-preferences"
PRIVATE = {"Cache-Control": "private, no-store"}


class PreferenceRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def safe_handler(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid email preferences.", headers=PRIVATE) from None

        return safe_handler


router = APIRouter(tags=["notifications"], route_class=PreferenceRoute)


class PreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    completed: StrictBool
    partial: StrictBool
    failed: StrictBool
    revision: int = Field(strict=True, ge=0, lt=2_147_483_647)


class PreferenceResponse(PreferenceUpdate):
    updated_at: datetime | None
    delivery: Literal["available", "unavailable", "mock"]


def view(row):
    config = settings()
    delivery = "unavailable"
    if config and config.provider == "mock":
        delivery = "mock"
    if config and config.provider == "resend":
        try:
            auth = get_auth_settings()
        except ValueError:
            auth = None
        if auth and auth.provider == "clerk" and auth.clerk_secret_key:
            delivery = "available"
    if row is None:
        return PreferenceResponse(enabled=False, completed=True, partial=True, failed=True,
                                  revision=0, updated_at=None, delivery=delivery)
    return PreferenceResponse(enabled=row.enabled, completed=row.completed, partial=row.partial,
                              failed=row.failed, revision=row.revision, updated_at=row.updated_at,
                              delivery=delivery)


@router.get(PATH, response_model=PreferenceResponse)
def get_preferences(user: github.CurrentUser, db: github.Database, response: Response):
    response.headers.update(PRIVATE)
    return view(db.get(NotificationPreference, user.id))


@router.put(PATH, response_model=PreferenceResponse)
def update_preferences(body: PreferenceUpdate, user: github.CurrentUser, db: github.Database, response: Response):
    github.lock_user(db, user)
    row = db.get(NotificationPreference, user.id, populate_existing=True)
    if body.revision != (row.revision if row else 0):
        raise HTTPException(409, "Email preferences changed in another session. Load the saved settings.",
                            headers=PRIVATE)
    values = body.model_dump(exclude={"revision"})
    if row is None:
        row = NotificationPreference(user_id=user.id, revision=1, **values)
        db.add(row)
    elif any(getattr(row, key) != value for key, value in values.items()):
        row.revision += 1
        for key, value in values.items():
            setattr(row, key, value)
    else:
        response.headers.update(PRIVATE)
        return view(row)
    record(db, Event.EMAIL_PREFERENCES, actor_id=user.id, target_id=user.id,
           reason="enabled" if row.enabled else "disabled")
    db.commit()
    db.refresh(row)
    response.headers.update(PRIVATE)
    return view(row)
