"""`verilore init` on a database an earlier Verilore made.

It applied the schema only when the tables were missing, so an upgrade's new
migrations were never applied, while `doctor` named `verilore init` as the fix.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg2
import pytest

import session_database
from verilore.cli import doctor

ROOT = Path(__file__).resolve().parent.parent
HEAD = doctor._heads()
[BEFORE] = doctor._revisions()[HEAD]


def _run(url: str, state: Path, *command: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", *command],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(ROOT),
            "DATABASE_URL": url,
            "VERILORE_LEXICAL": "1",
            "VERILORE_RUNTIME": "0",
            "VERILORE_STATE_DIR": str(state),
            "VERILORE_DATA_DIR": str(state / "data"),
        },
        timeout=180,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _sql(url: str, statement: str) -> list[tuple]:
    connection = psycopg2.connect(url)
    try:
        with connection, connection.cursor() as cursor:
            cursor.execute(statement)
            return cursor.fetchall() if cursor.description else []
    finally:
        connection.close()


@pytest.fixture
def older(tmp_path):
    """A database one migration behind, with a fact in it."""
    base = os.environ["DATABASE_URL"].replace("+asyncpg", "")
    name = f"verilore_init_{uuid4().hex[:10]}"
    url = session_database._with_database(base, name)
    session_database._database_statement(base, f'CREATE DATABASE "{name}"')
    try:
        ini = str(ROOT / "verilore" / "migrations" / "alembic.ini")
        _run(url, tmp_path, "alembic", "-c", ini, "upgrade", BEFORE)
        _run(url, tmp_path, "verilore.cli.main", "remember", "The datastore is PostgreSQL.")
        yield url
    finally:
        session_database._database_statement(base, f'DROP DATABASE "{name}" WITH (FORCE)')


def _version(url: str) -> str:
    return _sql(url, "SELECT version_num FROM alembic_version")[0][0]


def test_init_applies_the_migrations_an_upgrade_brought(older, tmp_path):
    assert _version(older) == BEFORE
    assert "Applied the memory schema" in _run(older, tmp_path, "verilore.cli.main", "init")
    assert _version(older) == HEAD
    answer = _run(older, tmp_path, "verilore.cli.main", "recall", "What is the datastore?")
    assert "The datastore is PostgreSQL." in answer
    # Safe to run again, and it says nothing it did not do.
    again = _run(older, tmp_path, "verilore.cli.main", "init")
    assert "Applied" not in again and "Verilore is ready." in again


def test_init_leaves_a_newer_database_alone(older, tmp_path):
    _sql(older, "UPDATE alembic_version SET version_num = '999_from_a_newer_verilore'")
    assert "Applied" not in _run(older, tmp_path, "verilore.cli.main", "init")
    assert _version(older) == "999_from_a_newer_verilore"
