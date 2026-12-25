"""A command the background process answers does not load the database code (#460).

It took a quarter of a second, a third of what such a command needs, and nothing in the
command ever connected.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

#: The process's side of the socket, played by a canned reply.
_COMMAND = """
import json, sys
from verilore.api.models.memory import MemoryResponse, State
from verilore.sdk import MemoryClient

def reply(self, message):
    if message["op"] in ("query", "history"):
        request = message["request"]
        empty = MemoryResponse(query=request["query"], corpus=request["corpus"], state=State())
        return {"ok": True, "result": empty.model_dump(mode="json")}
    raise SystemExit("asked for " + message["op"])

MemoryClient._runtime_reply = reply
from verilore.cli.main import app
try:
    app(json.loads(sys.argv[1]))
except SystemExit as done:
    assert not done.code, done.code
heavy = {"sqlalchemy", "asyncpg", "psycopg2", "numpy", "onnxruntime", "fastapi"}
print(json.dumps(sorted(heavy & set(sys.modules))))
"""


@pytest.mark.parametrize("command", [["recall", "Who owns it?"], ["history", "owner"]])
def test_a_command_answered_by_the_process_loads_no_database_code(command, monkeypatch):
    monkeypatch.setenv("VERILORE_RUNTIME", "1")
    monkeypatch.delenv("VERILORE_LEXICAL", raising=False)
    monkeypatch.delenv("VERILORE_AUTH_MODE", raising=False)
    done = subprocess.run(
        [sys.executable, "-c", _COMMAND, json.dumps(command)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == []


def test_both_sides_of_the_socket_agree_on_the_default_database(monkeypatch):
    from verilore.api import runtime
    from verilore.api.services import db, db_url

    assert runtime.database_id() == runtime.database_id_for(db.DATABASE_URL)
    monkeypatch.delitem(sys.modules, "verilore.api.services.db")
    monkeypatch.setenv("DATABASE_URL", db.DATABASE_URL)
    assert runtime.database_id() == runtime.database_id_for(db.DATABASE_URL)
    monkeypatch.delenv("DATABASE_URL")
    assert db_url.configured_url().startswith("postgresql://")
