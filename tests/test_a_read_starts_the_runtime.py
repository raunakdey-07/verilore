"""A command that reads leaves a runtime behind it for the next one (#378).

Only `init` and `remember` started one, so somebody who reads all day paid for the model
on every command, and the documentation said otherwise.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from typer.testing import CliRunner

from verilore import Verilore
from verilore.api import runtime
from verilore.cli import main


@pytest.fixture
def kit(monkeypatch, tmp_path):
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    (tmp_path / "plans.md").write_text(
        "---\nstatus: approved\n---\n\n# Plans\n\n- The Pro plan costs 29 euros a month.\n"
    )
    memory = Verilore(f"starts-{uuid4().hex[:10]}")
    memory.sync(str(tmp_path))
    return memory


@pytest.fixture
def started(kit, monkeypatch):
    """The commands, with what they do about a runtime recorded instead of done."""
    monkeypatch.setenv("VERILORE_RUNTIME", "1")
    monkeypatch.delenv("VERILORE_LEXICAL")
    # Nothing here needs the model: every question is answered from the words.
    monkeypatch.setattr(
        "verilore.api.services.memory_query.outside_the_model", lambda _q: True, raising=False
    )
    begun = []
    monkeypatch.setattr(runtime, "enabled", lambda: True)
    monkeypatch.setattr(runtime, "spawn", lambda: begun.append(1) or True)

    def nobody(*_a, **_k):
        raise runtime.RuntimeError_("no runtime")

    monkeypatch.setattr(runtime, "call", nobody)
    return begun


def _run(kit, *command):
    return CliRunner().invoke(main.app, [*command, "--corpus", kit.name])


def test_a_read_that_found_no_runtime_starts_one_after_it_printed(kit, started, monkeypatch):
    printed = []
    monkeypatch.setattr(main.typer, "echo", lambda *a, **k: printed.append(len(started)))
    _run(kit, "brief")
    assert printed and set(printed) == {0}, "it was started before the answer"
    assert started == [1]


@pytest.mark.parametrize("command", [["review"], ["history", "Pro plan"]])
def test_every_command_that_reads_does(kit, started, command):
    assert _run(kit, *command).exit_code == 0
    assert started == [1]


def test_a_failed_read_starts_nothing(kit, started):
    result = CliRunner().invoke(main.app, ["brief", "--corpus", "nobody-made-this"])
    assert result.exit_code != 0
    assert started == []


def test_none_is_started_where_nothing_could_ask_it(kit, started, monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    assert _run(kit, "brief").exit_code == 0
    main._warm_runtime()
    monkeypatch.delenv("VERILORE_LEXICAL")
    monkeypatch.setenv("VERILORE_AUTH_MODE", "required")
    monkeypatch.delenv("VERILORE_RUNTIME_CREDENTIAL", raising=False)
    main._warm_runtime()
    assert started == []


def test_none_is_started_when_one_answered(kit, started, monkeypatch):
    monkeypatch.setattr(
        runtime, "call", lambda payload, **_k: {"ok": True, "result": _empty_brief()}
    )
    assert _run(kit, "brief").exit_code == 0
    assert started == []


def _empty_brief():
    from verilore.api.rendered import _plain
    from verilore.brief import render_brief

    return _plain(render_brief({"corpus": "x", "current_memories": []}))
