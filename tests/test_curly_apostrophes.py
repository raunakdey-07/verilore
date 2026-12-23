"""Word types "don’t" with a curly apostrophe, and it is the same word."""

from __future__ import annotations

import pytest

from verilore.brief import is_rule, render_brief
from verilore.check import check_draft
from verilore.review import _NEGATION


@pytest.mark.parametrize("mark", ["'", "\u2019"], ids=["straight", "curly"])
@pytest.mark.parametrize("line", ["Staff don{}t discount the tins.", "You can{}t return a tin."])
def test_a_line_with_either_apostrophe_is_a_rule(line, mark):
    line = line.format(mark)
    assert is_rule(line)
    assert _NEGATION.search(line)


@pytest.mark.parametrize("mark", ["'", "\u2019"], ids=["straight", "curly"])
def test_a_heading_with_either_apostrophe_marks_rules(mark):
    assert is_rule("Slang in captions.", f"Voice > Don{mark}t")
    assert is_rule("Slang in captions.", f"Do{mark}s and don{mark}ts")


def _current(mark: str) -> dict:
    facts = [f"The number {n} tin holds leaf from garden {n}." for n in range(1, 60)]
    lines = [*facts, f"Staff don{mark}t discount the tins."]
    return {
        "corpus": "tea",
        "current_memories": [
            {"id": f"c{n}", "claim": line, "path": "kit.md"} for n, line in enumerate(lines)
        ],
    }


@pytest.mark.parametrize("mark", ["'", "\u2019"], ids=["straight", "curly"])
def test_the_rule_is_in_a_short_brief_and_listed_for_the_reviewer(mark):
    current = _current(mark)
    rule = current["current_memories"][-1]["claim"]
    assert rule in render_brief(current, task="caption for tin 7", max_tokens=200).text
    assert rule in [line["claim"] for line in check_draft("A tin.", current).untested]
