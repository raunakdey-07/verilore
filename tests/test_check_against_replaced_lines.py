"""`check` finds a statement that repeats a line a newer one replaced.

Only numbers used to be compared, so "Orders are stored in MySQL 8" had no problems
beside an approved "Orders are stored in PostgreSQL 17", in a corpus that knew the first
had been replaced by the second.
"""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.check import check_draft, render_check, render_feedback

OLD = """---
status: approved
---
# Orders
- Orders are stored in MySQL 8.
- Refunds are paid by card.
- A failed payment call is retried 3 times.
- Sessions are kept in Redis.
"""
NEW = """---
status: approved
supersedes: 0001-orders.md
---
# Orders
- Orders are stored in PostgreSQL 17.
- Refunds are paid by transfer.
- A failed payment call is retried 5 times.
- Sessions are kept in Redis.
"""


@pytest.fixture(scope="module")
def memory(tmp_path_factory):
    patch = pytest.MonkeyPatch()
    patch.setenv("VERILORE_LEXICAL", "1")
    patch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path_factory.mktemp("decisions")
    client = Verilore(f"replaced-{uuid.uuid4().hex[:12]}")
    (folder / "0001-orders.md").write_text(OLD)
    assert client.sync(str(folder)).failed == 0
    (folder / "0002-orders.md").write_text(NEW)
    assert client.sync(str(folder)).failed == 0
    yield client.memory
    patch.undo()


@pytest.mark.parametrize(
    "draft, quote, now",
    [
        ("Orders are stored in MySQL 8.", "MySQL 8", "Orders are stored in PostgreSQL 17."),
        ("We keep it simple: orders go to MySQL 8.", "MySQL 8", "PostgreSQL 17."),
        ("Refunds are paid by card within a week.", "card", "Refunds are paid by transfer."),
    ],
)
def test_a_replaced_line_is_a_finding(memory, draft, quote, now):
    check = memory.check(draft)
    (finding,) = check.findings
    assert finding.kind == "replaced" and finding.quote == quote
    assert draft[finding.start : finding.end] == quote
    assert finding.claim.endswith(now) and finding.path == "0002-orders.md"
    assert "from a line that has been replaced" in render_check(check)
    assert f'Correct "{quote}": it was replaced. Approved: {finding.claim}' in render_feedback(
        check
    )


@pytest.mark.parametrize(
    "draft",
    [
        "Orders are stored in PostgreSQL 17.",
        "Orders moved from MySQL 8 to PostgreSQL 17.",
        "Orders are no longer stored in MySQL 8.",
        "Until March, orders were stored in MySQL 8.",
        # About something else that approved memory does not cover.
        "The analytics team stores events in MySQL 8.",
        "Have your card ready for the refund call.",
        "Sessions are kept in Redis.",
    ],
)
def test_history_and_other_subjects_are_not(memory, draft):
    assert memory.check(draft, unsupported=False).ok


def test_a_changed_number_is_told_once_and_as_a_number(memory):
    check = memory.check("A failed payment call is retried 3 times.")
    assert [(one.kind, one.expected) for one in check.findings] == [("number", "5 times")]


def test_two_problems_in_one_statement_are_both_named(memory):
    check = memory.check("Refunds are paid by card, and a failed payment call is retried 3 times.")
    assert [(one.kind, one.quote) for one in check.findings] == [
        ("replaced", "card"),
        ("number", "3 times"),
    ]


def test_an_old_line_that_another_document_still_states_is_not_old():
    lines = [
        {"id": "a" * 64, "claim": "Orders are stored in PostgreSQL 17.", "path": "new.md"},
        {"id": "b" * 64, "claim": "Archived orders are stored in MySQL 8.", "path": "other.md"},
    ]
    replaced = [{"was": "Orders are stored in MySQL 8.", "now_id": "a" * 64}]
    current = {"current_memories": lines[:1], "replaced": replaced}
    assert not check_draft("Orders are stored in MySQL 8.", current).ok
    current = {"current_memories": lines, "replaced": replaced}
    assert check_draft("Orders are stored in MySQL 8.", current).ok


def test_the_answer_itself_does_not_change(memory):
    """What was replaced is for `check`. `current` says what it said, to the byte."""
    current = memory.current()
    assert current.replaced and "replaced" not in current.model_dump()
    assert "MySQL" not in current.canonical_json()
