"""A brief too small for its scope still carries the rules every task has to keep.

The lines a task is about came first, and a corpus with a hundred of them filled the
brief: "Write about the Pro plan" got 134 features and not "never promise a delivery
date". The last line said three rules were left out, which a model cannot follow.
"""

from __future__ import annotations

import pytest

from verilore.brief import RULES_SHARE, render_brief

RULES = [
    "Never promise a delivery date.",
    "Do not use exclamation marks.",
    "Never name a customer without written consent.",
]


def _response(facts: int, rules=RULES):
    lines = [(f"Feature {n} is included in the Pro plan.", "features.md") for n in range(facts)]
    lines += [(rule, "rules.md") for rule in rules]
    return {
        "current_memories": [
            {"id": f"{n:064x}", "claim": claim, "path": path}
            for n, (claim, path) in enumerate(lines)
        ]
    }


@pytest.mark.parametrize("limit", [{"max_chars": 1000}, {"max_chars": 6000}, {"max_tokens": 400}])
@pytest.mark.parametrize("facts", [50, 5000])
def test_the_rules_are_there_beside_what_the_task_is_about(facts, limit):
    brief = render_brief(_response(facts), task="Write about the Pro plan", **limit)
    assert all(rule in brief.text for rule in RULES)
    assert brief.text.count("is included in the Pro plan") > 5
    assert brief.omitted_rules == 0


def test_many_rules_take_no_more_than_their_share():
    rules = [f"Never use the word number{n}." for n in range(500)]
    text = render_brief(_response(500, rules), task="Write about the Pro plan").text
    taken = sum(len(line) for line in text.splitlines() if line.startswith("- Never"))
    assert 0 < taken <= 6000 // RULES_SHARE
    assert text.count("is included in the Pro plan") > 80


def test_a_path_that_must_be_kept_still_comes_first():
    response = _response(500)
    must = [f"Quote clause {n} of the offer." for n in range(200)]
    response["current_memories"] += [
        {"id": f"{10_000 + n:064x}", "claim": claim, "path": "offer.md"}
        for n, claim in enumerate(must)
    ]
    text = render_brief(response, task="Write about the Pro plan", must="offer.md").text
    assert "Quote clause" in text and "Pro plan" not in text.split("Left out")[0]


def test_a_brief_with_room_for_everything_is_the_one_it_was():
    text = render_brief(_response(10), task="Write about the Pro plan").text
    assert text.index("Feature 9 ") < text.index(RULES[0])
    assert "Left out" not in text
