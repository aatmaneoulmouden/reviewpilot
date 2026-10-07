"""Run migrations with the backend's DATABASE_URL and model metadata."""

from logging.config import fileConfig

from alembic import context

from app.database import Base, engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Import future model modules here so their tables populate Base.metadata.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL without opening a database connection."""
    context.configure(
        url=engine.url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply migrations using the same engine configuration as the API."""
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
