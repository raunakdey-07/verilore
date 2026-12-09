"""Two ways `check` read a draft wrongly, from the 24 November review.

**Short plan names.** Copy drops the brand: "Perks is £10 cheaper than Max". A
statement named a line only by two of its subject words, so the difference
named no line and £10 was reported as made up -- while "Monzo Perks is £10
cheaper than Monzo Max" passed. A word only one priced line has now names that
line on its own. A word two lines share names neither.

**A coincidental value.** "Free shipping on orders over €30" passed in a kit
where free shipping starts at €50, because the Team plan costs €30. A value now
counts as stated only by the lines the sentence is about, and when one line is,
the finding says what that line's value is.
"""

from __future__ import annotations

from verilore.check import check_draft


def _found(draft: str, lines: list[str]) -> set[tuple[str, str, str]]:
    claims = [
        {
            "id": f"c{i}",
            "claim": line,
            "path": "kit.md",
            "section": "Plans",
            "version_id": "v",
            "key": f"k{i}",
            "value": line,
            "status": "CURRENT",
            "evidence_ids": [],
        }
        for i, line in enumerate(lines)
    ]
    result = check_draft(draft, {"corpus": "kit", "current_memories": claims})
    return {(f.kind, f.quote, f.expected) for f in result.findings}


MONZO = ["Monzo Perks costs £9 a month.", "Monzo Max costs £19 a month."]
SHOP = [
    "The Team plan costs €30 a month.",
    "Free shipping on orders over €50.",
    "Never offer more than 10% off any plan.",
    "Students get 5% off the Team plan.",
]
PRO = [
    "The Pro plan costs £29 a month.",
    "The Team plan costs £79 a month.",
    "Pro support is included in the Team plan.",
]


def test_a_true_difference_between_short_names_passes():
    assert _found("Perks is £10 cheaper than Max.", MONZO) == set()
    assert _found("Monzo Perks is £10 cheaper than Monzo Max.", MONZO) == set()


def test_a_wrong_difference_between_short_names_says_the_right_one():
    assert _found("Perks is £12 cheaper than Max.", MONZO) == {("number", "£12", "£10")}


def test_a_word_two_lines_share_names_neither():
    # "Pro" is a plan and a feature of the Team plan, but only one priced line has it.
    assert _found("Pro is £50 cheaper than Team.", PRO) == set()
    assert _found("Pro is £40 cheaper than Team.", PRO) == {("number", "£40", "£50")}


def test_a_value_from_another_line_is_not_the_answer():
    assert _found("Free shipping on orders over €30.", SHOP) == {("number", "€30", "€50")}
    assert _found("Free shipping on orders over €75.", SHOP) == {("number", "€75", "€50")}


def test_the_values_the_lines_state_still_pass():
    assert _found("Free shipping on orders over €50.", SHOP) == set()
    assert _found("The Team plan costs €30 a month.", SHOP) == set()
    assert _found("Join Team for €30 and get free shipping over €50.", SHOP) == set()


def test_a_discount_is_not_narrowed_to_a_price():
    # Allowed by the rule and stated by it, as before; over the rule, a bound.
    assert _found("Get 5% off the Team plan.", SHOP) == set()
    assert _found("Get 10% off the Team plan.", SHOP) == set()
    assert _found("Get 20% off the Team plan.", SHOP) == {("bound", "20%", "10% or less")}
