"""Unticked, undecided and struck-out lines are not served, and nested items stand alone."""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.api.services.markdown_claims import _chunks, extract


def _lines(body):
    claims, _warnings = extract(body, _chunks(body), path="plan.md")
    return {claim["claim"]: claim.get("info_state", "approved") for claim in claims}


def test_a_task_is_a_draft_until_it_is_ticked():
    assert _lines("# Plan\n\n- [x] Move to Fly.io\n- [ ] Put a CDN in front\n") == {
        "Move to Fly.io": "approved",
        "Put a CDN in front": "draft",
    }


@pytest.mark.parametrize(
    "line",
    [
        "- TBD: pricing for Enterprise",
        "- TODO: decide the region.",
        "- **TODO** decide the region.",
        "Primary region: TBD",
        "- Primary region: to be decided",
        "TODO: ask the operations team about the region.",
    ],
)
def test_what_nobody_decided_is_a_draft(line):
    assert set(_lines(f"# Plan\n\n{line}\n").values()) == {"draft"}


@pytest.mark.parametrize(
    "line",
    ["- The todo app syncs every hour.", "- Write TODO in capitals so that it is found."],
)
def test_a_line_about_todos_is_an_ordinary_line(line):
    assert set(_lines(f"# Plan\n\n{line}\n").values()) == {"approved"}


def test_struck_out_text_is_not_read():
    lines = _lines(
        "# Plan\n\n- ~~Backups run weekly.~~\n- The plan costs ~~$20~~ $25 a month.\n"
        "- Write `~~text~~` to strike it out.\n- <del>We ship on Fridays.</del>\n\n"
        "~~We deploy on Fridays.~~ We deploy on Mondays.\n"
    )
    assert set(lines) == {
        "The plan costs $25 a month.",
        "Write `~~text~~` to strike it out.",
        "We deploy on Mondays.",
    }


def test_a_question_states_nothing():
    assert _lines("# Plan\n\n- Should we drop Python 3.11?\n") == {}


@pytest.mark.parametrize("indent", ["  ", "    ", "\t"])
def test_each_nested_item_is_read_with_its_parent(indent):
    body = (
        "# Limits\n\n- Uploads:\n"
        f"{indent}- Free users get 5 GB.\n{indent}- Pro users get\n{indent}  100 GB.\n"
        "- Backups are kept for 35 days.\n"
    )
    assert _lines(body) == {
        "Uploads: Free users get 5 GB.": "approved",
        "Uploads: Pro users get 100 GB.": "approved",
        "Backups are kept for 35 days.": "approved",
    }


def test_a_parent_that_states_something_is_a_line_too():
    assert set(_lines("# Plan\n\n- We deploy on Tuesdays only.\n  - Except in December.\n")) == {
        "We deploy on Tuesdays only.",
        "We deploy on Tuesdays only. Except in December.",
    }


def test_deeper_items_blank_lines_and_questions_as_parents():
    assert set(
        _lines(
            "# Plan\n\n1. Uploads\n\n    - Pro users:\n\n        - Get 100 GB on monthly plans.\n\n"
            "2. How long do refunds take?\n    - Five business days.\n"
        )
    ) == {
        "Uploads: Pro users: Get 100 GB on monthly plans.",
        "How long do refunds take? Five business days.",
    }


def test_what_is_under_an_undecided_or_struck_line_is_a_draft():
    assert _lines(
        "# Plan\n\n- [ ] New plan:\n  - Costs $12 a month.\n- ~~Old plan~~\n  - Costs $9 a month.\n"
    ) == {"New plan: Costs $12 a month.": "draft", "Costs $9 a month.": "draft"}


def test_code_and_a_table_of_contents_are_left_out():
    assert (
        _lines(
            "# Plan\n\n- [Design](#design)\n  - [Risks](#risks)\n\n"
            "Run this:\n\n    - flag --all of it\n"
        )
        == {}
    )


def test_an_item_with_nothing_special_is_read_as_before():
    assert _lines(
        "# Plan\n\n- One item that\n  goes on here.\n* Another item: with a colon.\n"
    ) == {
        "One item that\n  goes on here.": "approved",
        "Another item: with a colon.": "approved",
    }


def test_a_synced_plan_serves_only_what_was_decided(tmp_path, monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    (tmp_path / "plan.md").write_text(
        "# Plan\n\n- [x] Move to Fly.io\n- [ ] Put a CDN in front\n- TBD: pricing for Enterprise\n"
        "- ~~Backups run weekly.~~\n- Uploads:\n  - Free users get 5 GB.\n"
        "  - Pro users get 100 GB.\n"
    )
    client = Verilore(f"plan-{uuid.uuid4().hex[:8]}")
    assert client.sync(str(tmp_path)).failed == 0
    brief = client.memory.brief(task="Describe the plan").text
    assert [line for line in brief.splitlines() if line.startswith("- ")] == [
        "- Move to Fly.io",
        "- Uploads: Free users get 5 GB.",
        "- Uploads: Pro users get 100 GB.",
    ]
    assert "2 draft" in brief
    # Two facts that `check` can tell apart.
    wrong = client.memory.check("Pro users get 50 GB for uploads.")
    assert wrong.checked == 3
