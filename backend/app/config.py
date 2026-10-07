"""Environment configuration shared by the API and migration runner."""

import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def get_database_url() -> URL:
    """Read backend/.env without overriding variables supplied by the process."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise ValueError("DATABASE_URL must be set in the environment or backend/.env")

    try:
        url = make_url(value)
    except ArgumentError:
        raise ValueError("DATABASE_URL must be a valid PostgreSQL connection URL") from None

    # Plain PostgreSQL URLs should use the installed Psycopg 3 driver.
    if url.drivername in {"postgres", "postgresql", "postgresql+psycopg"}:
        return url.set(drivername="postgresql+psycopg")
    raise ValueError("DATABASE_URL must use postgresql:// or postgresql+psycopg://")
