# Backend database setup

Install dependencies from this directory:

```sh
.venv/bin/python -m pip install -r requirements.txt
```

Set `DATABASE_URL` in `backend/.env` or export it in your shell. Exported
environment variables take precedence over `.env`. The `.env` path is resolved
relative to the backend directory, independent of your working directory.
The database must already exist and be reachable.

Use this URL format with your own credentials and database name:

```text
postgresql+psycopg://<username>:<password>@<host>:5432/<database>
```

Percent-encode special characters in URL credentials. Plain `postgresql://`
URLs also select the installed Psycopg 3 driver.

Apply migrations from the backend directory:

```sh
.venv/bin/python -m alembic upgrade head
```

The initial baseline is empty. Alembic creates its `alembic_version` tracking
table but no application tables.

Verify the connection with a read-only query from the backend directory:

```sh
.venv/bin/python -c 'from app.database import engine; from sqlalchemy import text; connection = engine.connect(); print(connection.execute(text("SELECT 1")).scalar_one()); connection.close()'
```

Success prints `1`. This checks the same configuration and engine used by the
backend. `/health` remains a liveness check and does not require a database.

Future FastAPI handlers can use `Depends(get_db)` from `app.database`. Each
request receives a session that closes on success or failure; handlers must
explicitly call `session.commit()` for writes. Define future SQLAlchemy models
using `Base` and import them in `alembic/env.py` before generating migrations.

Run tests:

```sh
.venv/bin/python -m pytest
```
