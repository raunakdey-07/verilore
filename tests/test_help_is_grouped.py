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
def test_a_retired_command_still_runs_and_says_what_to_use(name, monkeypatch, tmp_path):
    import httpx

    def down(*_args, **_kwargs):
        raise httpx.ConnectError("no server")

    monkeypatch.setattr(httpx, "post", down)
    monkeypatch.setattr(httpx, "get", down)
    assert _commands()[name].hidden
    assert f"│ {name} " not in _help()
    given = {"timeline": [], "ingest": [str(tmp_path / "note.md")]}.get(name, ["x"])
    (tmp_path / "note.md").write_text("The cache is warm.\n", encoding="utf-8")
    monkeypatch.setenv("VERILORE_INGEST_ROOTS", str(tmp_path))
    result = run.invoke(app, [name, *given])
    assert f"`verilore {name}` goes away in 0.13. Use instead: " in result.stderr
    assert "none is running" in result.stderr and "verilore serve" in result.stderr
    assert result.exit_code == 1


def test_a_folder_given_to_ingest_is_told_the_command_for_folders(tmp_path, monkeypatch):
    """`verilore ingest docs` was a traceback, and it is the first thing people try."""
    monkeypatch.setenv("VERILORE_INGEST_ROOTS", str(tmp_path))
    result = run.invoke(app, ["ingest", str(tmp_path)])
    assert result.exit_code == 2
    assert f"verilore ingest-repo {tmp_path}" in result.stderr


def test_a_file_given_to_ingest_repo_is_told_its_folder(tmp_path, monkeypatch):
    """It said "Path not found" of a file that was there."""
    monkeypatch.setenv("VERILORE_INGEST_ROOTS", str(tmp_path))
    note = tmp_path / "note.md"
    note.write_text("The cache is warm.\n", encoding="utf-8")
    result = run.invoke(app, ["ingest-repo", str(note)])
    assert result.exit_code == 2
    assert f"verilore ingest-repo {tmp_path}" in result.stderr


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


def test_init_says_where_it_cannot_write(tmp_path, monkeypatch):
    """A service account has no home folder, and `init` ended there in a traceback."""
    where = tmp_path / "a-file" / "verilore"
    where.parent.write_text("not a folder")
    monkeypatch.setenv("VERILORE_DATA_DIR", str(where))
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    result = run.invoke(app, ["init"])
    assert result.exit_code == 1
    assert f"keeps its settings in {where}, and cannot write there" in result.stderr
    assert "VERILORE_DATA_DIR" in result.stderr
