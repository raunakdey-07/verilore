"""`history` says which recorded lines were proposals, and which were replaced.

A folder with a policy, a proposal to change it and last year's version printed
three "recorded" lines alike, so the proposal read like a value that once held.
"""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.cli.render import render_history

LINE = "Customers can ask for a refund within {} days."


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"said-{uuid.uuid4().hex[:8]}")


def _write(folder, name, status, days):
    (folder / name).write_text(
        f"---\nstatus: {status}\n---\n\n# Refunds\n\n- {LINE.format(days)}\n"
    )


def test_a_draft_and_an_old_policy_are_named_as_such(client, tmp_path):
    _write(tmp_path, "now.md", "approved", 30)
    _write(tmp_path, "proposal.md", "draft", 14)
    _write(tmp_path, "old.md", "superseded", 60)
    client.sync(str(tmp_path))
    shown = render_history(client.history("how many days for a refund")).splitlines()
    assert any(row.endswith(f"{LINE.format(30)}") and "recorded" in row for row in shown), shown
    assert any(row.endswith(f"{LINE.format(14)}  (draft, proposal.md)") for row in shown), shown
    assert any(row.endswith(f"{LINE.format(60)}  (superseded, old.md)") for row in shown), shown
    assert shown[-1] == f"current now: {LINE.format(30)}"


def test_a_draft_that_is_approved_later_says_both(client, tmp_path):
    _write(tmp_path, "policy.md", "draft", 14)
    client.sync(str(tmp_path))
    _write(tmp_path, "policy.md", "approved", 14)
    client.sync(str(tmp_path))
    shown = render_history(client.history("how many days for a refund"))
    assert f"recorded  {LINE.format(14)}  (draft, policy.md)" in shown
    assert f"now approved  {LINE.format(14)}" in shown
