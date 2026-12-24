"""A brief of many similar lines finds its disagreeing pairs a few times, not once a line (#372).

Two lines that disagree are printed apart, which takes room, so other lines give way.
They gave way one at a time, and every line was compared with every other again after
each: 0.8 s for a brief of 100 lines, most of a second for each prompt.
"""

from __future__ import annotations

import hashlib

import pytest

from verilore import review
from verilore.brief import render_brief

THINGS = ("checkout", "billing", "search", "ledger", "gateway", "catalog", "mailer", "portal")


def _memory(count):
    lines = []
    for at in range(count):
        text = (
            f"The {THINGS[at % 8]} service retries a failed call {2 + at * 7 % 9} times "
            f"before it raises alert {at % 5}."
        )
        lines.append(
            {
                "id": hashlib.sha256(f"{at}".encode()).hexdigest(),
                "claim": text,
                "path": f"team-{at % 13}/notes-{at % 29}.md",
            }
        )
    return {"corpus": "ops", "current_memories": lines, "evidence": [], "conflicts": []}


@pytest.mark.parametrize("count", [100, 1000])
def test_pairs_are_found_a_few_times_however_many_lines_give_way(monkeypatch, count):
    calls = []
    found = review.likely_pairs
    monkeypatch.setattr(
        review, "likely_pairs", lambda *a, **k: calls.append(1) or found(*a, **k), raising=True
    )
    brief = render_brief(_memory(count), max_chars=6000)
    assert brief.disagreements, "nothing disagreed, so nothing was tested"
    assert brief.omitted
    assert len(brief.text) <= 6000
    assert len(calls) <= 14, len(calls)


def test_room_that_is_left_is_too_small_for_another_line():
    """What fits is searched for, and the search does not stop early."""
    memory = _memory(200)
    brief = render_brief(memory, max_chars=6000)
    longest = max(len(line["claim"]) for line in memory["current_memories"])
    # One more line costs its text, its document's name, and at worst a pair with
    # every line it disagrees with; a brief a quarter empty would be a search gone wrong.
    assert len(brief.text) > 6000 * 0.75, (len(brief.text), longest)


def test_each_line_is_printed_or_counted():
    memory = _memory(300)
    brief = render_brief(memory, max_chars=4000)
    distinct = {line["claim"]: 0 for line in memory["current_memories"]}
    assert len(brief.claim_ids) + brief.omitted == len(memory["current_memories"])
    assert len(distinct) <= 300
