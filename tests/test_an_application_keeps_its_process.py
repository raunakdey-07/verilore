"""What an application that imports Verilore, or drives its CLI, gets back unchanged."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parent.parent

needs_database = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")


@needs_database
def test_a_call_uses_one_event_loop(monkeypatch):
    from verilore import Verilore

    client = Verilore(f"one-loop-{uuid4().hex[:12]}")
    runs = []
    run = asyncio.run

    def counted(coro, **kwargs):
        runs.append(coro)
        return run(coro, **kwargs)

    monkeypatch.setattr(asyncio, "run", counted)
    client.remember("The primary datastore is PostgreSQL.", key="datastore")
    assert len(runs) == 1


@needs_database
def test_a_call_does_not_close_connections_it_did_not_open(monkeypatch):
    """An application may give the module a pooled engine and use it on its own loop."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from verilore import Verilore
    from verilore.api.services import db

    engine = create_async_engine(db.ASYNC_DATABASE_URL, pool_size=1)
    monkeypatch.setattr(db, "async_engine", engine)

    async def backend():
        async with engine.connect() as connection:
            return (await connection.execute(text("SELECT pg_backend_pid()"))).scalar_one()

    async def nothing():
        return "done"

    loop = asyncio.new_event_loop()
    try:
        first = loop.run_until_complete(backend())
        assert Verilore._run(nothing()) == "done"
        assert loop.run_until_complete(backend()) == first, "the pooled connection was closed"
        loop.run_until_complete(engine.dispose())
    finally:
        loop.close()


def test_the_sdk_leaves_sqlalchemys_logging_alone():
    from verilore import Verilore

    logger = logging.getLogger("sqlalchemy.pool.impl.AsyncAdaptedQueuePool")
    level = logger.level

    async def nothing():
        return "done"

    logger.setLevel(logging.INFO)  # an application watching its own pool
    try:
        assert Verilore._run(nothing()) == "done"
        assert logger.level == logging.INFO
    finally:
        logger.setLevel(level)


def test_many_commands_in_one_process_add_one_handler():
    from typer.testing import CliRunner

    from verilore.cli import main as cli

    logger = logging.getLogger("verilore.api.services.ingestion")
    for _ in range(3):
        assert CliRunner().invoke(cli.app, []).exit_code == 0
    assert len([h for h in logger.handlers if isinstance(h, logging.NullHandler)]) == 1


@needs_database
def test_applying_the_schema_does_not_switch_other_loggers_off():
    """In a process of its own: a migration also sets up the root logger."""
    code = (
        "import json, logging\n"
        "theirs = logging.getLogger('their.application')\n"
        "ours = logging.getLogger('verilore.api.services.ingestion')\n"
        "from verilore.cli.main import _apply_migrations\n"
        "result = _apply_migrations()\n"
        "print(json.dumps([str(result), theirs.disabled, ours.disabled]))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    result, theirs, ours = json.loads(done.stdout.splitlines()[-1])
    assert "upgrade head" in result, result
    assert (theirs, ours) == (False, False)
