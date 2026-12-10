"""A rule that lists organisations to keep out of copy bans the names it lists.

"Do not mention competitors such as Revolut or Starling" banned nothing: a "such
as" list was read only after a word about language, because reading every list
after a prohibition banned people and campaigns ("Never target vulnerable
audiences, such as NHS patients"). A list now names things to avoid also when
the rule is about saying something (mention, name, compare) and names a kind of
organisation (competitors, brands). The rule still goes to a reviewer: "such as"
is an open list, and a draft can name a competitor it leaves out.
"""

from __future__ import annotations

import pytest

from verilore.check import banned_text, check_draft, open_list_of_names

MATRIX = [
    ("Do not mention competitors such as Revolut or Starling.", ["Revolut", "Starling"], True),
    (
        "Do not mention competitors such as Acme or Globex in paid social ads.",
        ["Acme", "Globex"],
        True,
    ),
    (
        "Never name rival banks, such as HDFC, ICICI and Axis Bank.",
        ["HDFC", "ICICI", "Axis Bank"],
        True,
    ),
    ("Don't compare us with other brands like Nike or Adidas.", ["Nike", "Adidas"], True),
    ("Avoid mentioning delivery partners such as Dunzo.", ["Dunzo"], True),
    (
        "Do not mention competitor apps such as Paytm or PhonePe on any channel.",
        ["Paytm", "PhonePe"],
        True,
    ),
    # Not lists of names to avoid: these must keep banning nothing new.
    ("Never target vulnerable audiences, such as NHS patients.", [], False),
    ("Retire legacy campaigns, such as Summer Sale 2025.", [], False),
    ("Do not mention competitors.", [], False),
    ("Never mention prices such as 99 rupees in headlines.", [], False),
    # A word list still works as it did.
    (
        "Retire clichés, such as leverage, synergy and game-changer.",
        ["leverage", "synergy", "game-changer"],
        False,
    ),
]


@pytest.mark.parametrize("rule,names,open_list", MATRIX)
def test_the_matrix(rule, names, open_list):
    assert [text for _kind, text in banned_text(rule)] == names
    assert open_list_of_names(rule) is open_list


def test_a_named_competitor_is_a_finding_and_the_rule_still_needs_a_reviewer():
    rule = "Do not mention competitors such as Revolut or Starling."
    claim = {
        "id": "c1",
        "claim": rule,
        "path": "brand.md",
        "section": "Voice",
        "version_id": "v",
        "key": "k",
        "value": rule,
        "status": "CURRENT",
        "evidence_ids": [],
    }
    checked = check_draft(
        "Switch from Revolut today.", {"corpus": "kit", "current_memories": [claim]}
    )
    assert [(f.kind, f.quote) for f in checked.findings] == [("banned", "Revolut")]
    assert [u["id"] for u in checked.as_dict()["needs_review"]] == ["c1"]
