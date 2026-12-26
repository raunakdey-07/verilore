"""Alembic migration environment configuration."""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

# this is the Alembic Config object
config = context.config

# Interpret the config file for Python logging
if config.config_file_name is not None:
    # `verilore init` runs this inside its own process. By default `fileConfig` turns off
    # every logger that already exists, the application's own included, for good.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Set target metadata
target_metadata = None  # We'll use raw SQL migrations


def get_url():
    """Resolve DATABASE_URL to a sync driver for Alembic.

    The runtime app uses asyncpg; migrations run synchronously, so any
    async driver prefix is rewritten to psycopg2 (a repo dependency).
    """
    from verilore.api.services.db_url import sync_url

    url = os.getenv("DATABASE_URL", "postgresql://mpadmin:secret@localhost:5432/verilore")
    return sync_url(url)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    configuration = config.get_section(config.config_ini_section)
    configuration["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    from verilore.migrations.without_extras import stand_in

    with connectable.connect() as connection:
        stand_in(connection)
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
