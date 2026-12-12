"""`verilore approve` and `verilore reject` settle what `verilore review` lists."""

from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")


def test_a_held_note_is_approved_from_the_command_line(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from verilore import Verilore
    from verilore.cli import main as cli

    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "brand.md").write_text("---\nstatus: approved\n---\n# Brand\n\n- Tone is warm.\n")
    (folder / "spring.md").write_text("# Spring\n\n- The spring launch is on 14 March.\n")
    name = f"cli-settle-{uuid4().hex[:12]}"
    corpus = Verilore(name)
    corpus.sync(str(folder))
    runner = CliRunner()

    nothing = runner.invoke(cli.app, ["approve", "--corpus", name])
    assert nothing.exit_code == 2 and "--claim" in nothing.output

    done = runner.invoke(cli.app, ["approve", "--corpus", name, "--path", "spring.md", "--json"])
    assert done.exit_code == 0, done.output
    assert [line["path"] for line in json.loads(done.output)["settled"]] == ["spring.md"]
    served = {c.claim for c in corpus.memory.current().current_memories}
    assert "The spring launch is on 14 March." in served

    again = runner.invoke(cli.app, ["reject", "--corpus", name, "--path", "spring.md"])
    assert again.exit_code == 0, again.output
    # Named as `review` names it: the line, its document and its claim id.
    assert "rejected: The spring launch is on 14 March.  [spring.md, " in again.output
    served = {c.claim for c in corpus.memory.current().current_memories}
    assert "The spring launch is on 14 March." not in served


def test_the_id_review_prints_approves_its_line(tmp_path, monkeypatch):
    """The flow the guide gives: copy an id from `verilore review`, pass it to --claim."""
    import re

    from typer.testing import CliRunner

    from verilore import Verilore
    from verilore.cli import main as cli

    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "brand.md").write_text("---\nstatus: approved\n---\n# Brand\n\n- Tone is warm.\n")
    (folder / "spring.md").write_text("# Spring\n\n- The spring launch is on 14 March.\n")
    name = f"cli-short-{uuid4().hex[:12]}"
    Verilore(name).sync(str(folder))
    runner = CliRunner()

    listed = runner.invoke(cli.app, ["review", "--corpus", name])
    assert listed.exit_code == 0, listed.output
    shown = re.search(
        r"The spring launch is on 14 March\.  \[spring\.md, ([0-9a-f]{12})\]", listed.output
    )
    assert shown, listed.output

    done = runner.invoke(cli.app, ["approve", "--corpus", name, "--claim", shown.group(1)])
    assert done.exit_code == 0, done.output
    assert "approved: The spring launch is on 14 March." in done.output
