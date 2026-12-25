"""`check` on a value the approved lines themselves disagree about.

A draft that took one side was "No problems found", and lines that conflict under one key
were left out of the check altogether, so a value neither of them states passed as well.
"""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.check import check_draft, render_check

APPROVED = "---\nstatus: approved\n---\n"


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    files = {
        "protocol.md": "# Protocol\n- Samples are stored for 48 hours.\n- The dose is 5 mg.\n",
        "amendment.md": "# Amendment\n- Samples are stored for 60 hours.\n",
        # One key: the same heading and the same place under it.
        "eu/refunds.md": "# Refunds\n- Refunds are paid within 14 days.\n",
        "us/refunds.md": "# Refunds\n- Refunds are paid within 30 days.\n",
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(APPROVED + text)
    client = Verilore(f"disputed-{uuid.uuid4().hex[:12]}")
    assert client.sync(str(tmp_path)).failed == 0
    return client.memory


def _sides(check):
    return [(one["quote"], [side["path"] for side in one["sides"]]) for one in check.disputed]


def test_a_draft_that_takes_a_side_is_told_there_are_two(memory):
    check = memory.check("Samples are stored for 48 hours. The dose is 5 mg.")
    assert check.ok
    assert _sides(check) == [("48 hours", ["protocol.md", "amendment.md"])]
    text = render_check(check)
    assert "but the sources disagree on 1 of its numbers" in text
    assert "Samples are stored for 60 hours.  [amendment.md]" in text
    assert check.as_dict()["disputed"][0]["start"] == 23


def test_so_is_one_about_lines_that_conflict_under_one_key(memory):
    check = memory.check("Refunds are paid within 30 days.")
    assert check.ok and _sides(check) == [("30 days", ["us/refunds.md", "eu/refunds.md"])]
    for prefix in ("us", "eu"):
        scoped = memory.check("Refunds are paid within 30 days.", path_prefix=prefix)
        assert not scoped.disputed and scoped.ok is (prefix == "us")


@pytest.mark.parametrize(
    "draft, quote",
    [
        ("Refunds are paid within 21 days.", "21 days"),
        ("Samples are stored for 72 hours.", "72 hours"),
    ],
)
def test_a_value_neither_side_states_is_a_finding(memory, draft, quote):
    check = memory.check(draft)
    assert quote in {finding.quote for finding in check.findings} and not check.disputed


def test_a_settled_line_is_not_disputed(memory):
    (pair,) = memory.review().pairs
    old = next(side for side in (pair.left, pair.right) if "48" in side["claim"])
    memory.reject(claim_ids=[old["id"]])
    assert not memory.check("Samples are stored for 60 hours.").disputed
    assert not memory.check("Samples are stored for 48 hours.").ok


def test_two_facts_of_one_shape_are_not_a_disagreement():
    lines = [
        {"id": "a" * 64, "claim": "The Solo plan costs $9 a month.", "path": "plans.md"},
        {"id": "b" * 64, "claim": "The Team plan costs $20 a month.", "path": "plans.md"},
        {"id": "c" * 64, "claim": "Backups are kept for 35 days.", "path": "ops.md"},
        {"id": "d" * 64, "claim": "Logs are kept for 7 days.", "path": "logs.md"},
    ]
    draft = "The Team plan costs $20 a month. Backups are kept for 35 days."
    check = check_draft(draft, {"current_memories": lines})
    assert check.ok and not check.disputed
