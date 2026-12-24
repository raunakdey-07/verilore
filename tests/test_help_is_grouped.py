"""`verilore --help` leads with the job, and five old commands are on their way out (#383).

Thirty-six commands came out in one list, health checks first, and five of them asked a
model on a running server to write something, which is not what Verilore is for.
"""

from __future__ import annotations

import re

import pytest
import typer
from typer.testing import CliRunner

from verilore.cli.main import COMMANDS, REMOVED_NEXT, WELCOME, app

run = CliRunner()


def _help() -> str:
    """`verilore --help` as it reads. Typer colours it on GitHub Actions, terminal or not."""
    return re.sub(r"\x1b\[[0-9;]*m", "", run.invoke(app, ["--help"]).output)


def _commands():
    return typer.main.get_command(app).commands


def test_every_command_that_is_shown_has_a_place():
    shown = {name for name, command in _commands().items() if not command.hidden}
    placed = [name for names in COMMANDS.values() for name in names]
    assert len(placed) == len(set(placed))
    assert shown == set(placed)


def test_the_everyday_commands_come_first(monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    out = _help()
    places = [out.index(panel) for panel in COMMANDS]
    assert places == sorted(places)
    for name in ("init", "ingest-repo", "brief", "check"):
        assert places[0] < out.index(f"│ {name} ") < places[1], name
    assert len(COMMANDS["Everyday"]) <= 9


@pytest.mark.parametrize("name", sorted(REMOVED_NEXT))
def test_a_retired_command_still_runs_and_says_what_to_use(name, monkeypatch):
    import httpx

    def down(*_args, **_kwargs):
        raise httpx.ConnectError("no server")

    monkeypatch.setattr(httpx, "post", down)
    monkeypatch.setattr(httpx, "get", down)
    assert _commands()[name].hidden
    assert f" {name} " not in _help()
    result = run.invoke(app, [name] if name == "timeline" else [name, "x"])
    assert f"`verilore {name}` goes away in 0.13. Use instead: " in result.stderr
    assert "API error: no server" in result.stderr


def test_what_to_use_instead_exists():
    commands = _commands()
    named = [
        word.split()[0] for use in REMOVED_NEXT.values() for word in use.split("verilore ")[1:]
    ]
    assert len(named) == len(REMOVED_NEXT)
    assert set(named) <= set(commands)


def test_a_bare_verilore_starts_with_a_folder():
    out = run.invoke(app, []).output
    assert out.strip() == WELCOME.strip()
    assert out.index("ingest-repo") < out.index("verilore brief") < out.index("verilore check")
