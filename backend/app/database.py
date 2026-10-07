"""SQLAlchemy engine, model metadata, and per-request database sessions."""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_database_url


class Base(DeclarativeBase):
    """Shared metadata for future models; no application tables are defined yet."""


# Creating an engine does not connect until a session or connection is used.
engine = create_engine(get_database_url(), pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Use with FastAPI Depends(get_db); callers explicitly commit writes."""
    with SessionLocal() as session:
        yield session
