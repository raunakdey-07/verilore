"""`history` calls a fact current only while `recall` could still answer with it."""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.cli.render import render_history

NOTHING = "current now: nothing in force"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"gone-{uuid.uuid4().hex[:8]}")


def _write(folder, name, *lines):
    (folder / name).write_text("# Notes\n\n" + "".join(f"- {line}\n" for line in lines))


def _history(client, question):
    return render_history(client.history(question))


def test_a_deleted_file(client, tmp_path):
    _write(tmp_path, "one.md", "The office is in Pune.")
    _write(tmp_path, "two.md", "Parking is free.")
    client.sync(str(tmp_path))
    (tmp_path / "one.md").unlink()
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert shown.endswith(NOTHING), shown
    assert "removed  The office is in Pune." in shown
    assert "one.md was deleted" in shown
    assert "memory unchanged" not in shown


def test_a_line_that_left_its_file(client, tmp_path):
    _write(tmp_path, "one.md", "The office is in Pune.", "Parking is free.")
    client.sync(str(tmp_path))
    _write(tmp_path, "one.md", "Parking is free.")
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert shown.endswith(NOTHING), shown
    assert "removed  The office is in Pune." in shown
    assert "one.md no longer says it" in shown
    assert _history(client, "parking").endswith("current now: Parking is free.")


def test_a_replaced_line_whose_file_was_then_deleted(client, tmp_path):
    _write(tmp_path, "one.md", "The cafeteria opens at 9 am.")
    _write(tmp_path, "two.md", "Parking is free.")
    client.sync(str(tmp_path))
    _write(tmp_path, "one.md", "The cafeteria opens at 10 am.")
    client.sync(str(tmp_path))
    assert _history(client, "cafeteria").endswith("current now: The cafeteria opens at 10 am.")
    (tmp_path / "one.md").unlink()
    client.sync(str(tmp_path))
    shown = _history(client, "cafeteria")
    assert "superseded by  The cafeteria opens at 10 am." in shown
    assert shown.endswith(NOTHING), shown


def test_a_file_that_came_back(client, tmp_path):
    _write(tmp_path, "one.md", "The office is in Pune.")
    _write(tmp_path, "two.md", "Parking is free.")
    client.sync(str(tmp_path))
    (tmp_path / "one.md").unlink()
    client.sync(str(tmp_path))
    _write(tmp_path, "one.md", "The office is in Pune.")
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert "one.md was deleted" in shown
    assert shown.endswith("current now: The office is in Pune."), shown


def test_a_fact_another_file_still_states(client, tmp_path):
    _write(tmp_path, "a.md", "The office is in Pune.")
    _write(tmp_path, "b.md", "The office is in Pune.")
    client.sync(str(tmp_path))
    (tmp_path / "b.md").unlink()
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert shown.endswith("current now: The office is in Pune."), shown


def test_an_edit_elsewhere_in_the_file_leaves_the_fact_current(client, tmp_path):
    _write(tmp_path, "one.md", "The office is in Pune.", "Parking is free.")
    client.sync(str(tmp_path))
    _write(tmp_path, "one.md", "The office is in Pune.", "Parking costs Rs 50 a day.")
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert "removed" not in shown
    assert shown.endswith("current now: The office is in Pune."), shown


def test_a_file_whose_name_is_the_subject(client, tmp_path):
    # The file's name matches the question, so both of its lines are shown.
    _write(tmp_path, "office.md", "The office is in Pune.", "Parking is free.")
    client.sync(str(tmp_path))
    _write(tmp_path, "office.md", "Parking is free.", "Lunch is at noon.")
    client.sync(str(tmp_path))
    shown = _history(client, "office")
    assert "removed  The office is in Pune." in shown
    assert "superseded by  Parking is free." not in shown
    assert not shown.endswith("current now: The office is in Pune."), shown


def test_a_file_that_became_a_draft(client, tmp_path):
    line = "# Notes\n\n- The office is in Pune.\n"
    (tmp_path / "one.md").write_text(line)
    client.sync(str(tmp_path))
    (tmp_path / "one.md").write_text("---\nstatus: draft\n---\n" + line)
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert "now draft  The office is in Pune." in shown
    assert shown.endswith(NOTHING), shown


def test_a_fact_whose_dates_have_passed(client):
    client.remember("The Diwali code is LIGHT20.", key="offer.code", valid_until="2020-11-15")
    assert _history(client, "Diwali code").endswith(NOTHING)


def test_two_files_that_disagree_are_both_named(client, tmp_path):
    _write(tmp_path, "one.md", "The office is in Pune.")
    _write(tmp_path, "two.md", "The office is in Delhi.")
    client.sync(str(tmp_path))
    shown = _history(client, "where is the office")
    assert shown.endswith(
        "current now: the sources disagree\n"
        "  The office is in Pune.  (one.md)\n"
        "  The office is in Delhi.  (two.md)"
    ), shown
