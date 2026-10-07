"""Database configuration and lifecycle checks that need no PostgreSQL server."""

import importlib
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock

import pytest

from app import config


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+psycopg"])
def test_database_url_uses_psycopg(monkeypatch, scheme):
    monkeypatch.setattr(config, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("DATABASE_URL", f"{scheme}://user:p%40ss%25@localhost/db")

    url = config.get_database_url()

    assert url.drivername == "postgresql+psycopg"
    assert url.password == "p@ss%"
    assert url.database == "db"


@pytest.mark.parametrize("value", ["", " ", "not-a-url", "sqlite:///test.db"])
def test_database_url_rejects_missing_or_invalid_values(monkeypatch, value):
    monkeypatch.setattr(config, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("DATABASE_URL", value)

    with pytest.raises(ValueError, match="DATABASE_URL"):
        config.get_database_url()


def test_dotenv_loading_and_environment_precedence(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "__file__", str(tmp_path / "app" / "config.py"))
    (tmp_path / ".env").write_text("DATABASE_URL=postgresql://localhost/from_file\n")
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/from_environment")
    assert config.get_database_url().database == "from_environment"

    monkeypatch.delenv("DATABASE_URL")
    assert config.get_database_url().database == "from_file"


@pytest.mark.parametrize("fail", [False, True])
def test_database_dependency_closes_sessions(monkeypatch, fail):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/test")
    database = importlib.import_module("app.database")
    tables_before = set(database.Base.metadata.tables)
    session = MagicMock()
    session.__enter__.return_value = session
    monkeypatch.setattr(database, "SessionLocal", lambda: session)

    dependency = database.get_db()
    assert next(dependency) is session
    if fail:
        with pytest.raises(RuntimeError, match="handler failed"):
            dependency.throw(RuntimeError("handler failed"))
    else:
        with pytest.raises(StopIteration):
            next(dependency)

    session.__exit__.assert_called_once()
    assert set(database.Base.metadata.tables) == tables_before


def test_baseline_generates_only_alembic_tracking_sql():
    backend = Path(__file__).resolve().parents[1]
    environment = dict(os.environ, DATABASE_URL="postgresql://user:p%40ss%25@localhost/test")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(backend / "alembic.ini"),
         "upgrade", "0001", "--sql"],
        cwd=backend.parent,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "CREATE TABLE alembic_version" in result.stdout
    assert result.stdout.count("CREATE TABLE") == 1
    assert "'0001'" in result.stdout
    assert "p@ss%" not in result.stdout
