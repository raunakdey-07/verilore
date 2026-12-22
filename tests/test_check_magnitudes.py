"""`check` reads an amount's size and currency, and a date in the ISO form."""

from __future__ import annotations

import pytest

from verilore.check import check_draft

RAISED = "We raised $5 million in 2024."
ENDS = "The offer ends on 31 December 2026."


def _check(rule: str, draft: str):
    claim = {
        "id": "a" * 64,
        "claim": rule,
        "path": "facts.md",
        "key": "k",
        "info_state": "approved",
    }
    return check_draft(draft, {"corpus": "c", "current_memories": [claim], "evidence": []})


@pytest.mark.parametrize(
    "amount",
    [
        "$5 million",
        "$5M",
        "$5m",
        "$5mn",
        "$5,000,000",
        "$5000k",
        "USD 5 million",
        "5 million dollars",
    ],
)
def test_the_same_amount_in_another_form_is_supported(amount):
    assert _check(RAISED, f"We raised {amount} in 2024.").ok


@pytest.mark.parametrize(
    "amount", ["$5 billion", "$5bn", "$5B", "$5 thousand", "$5k", "$5", "$50 million"]
)
def test_another_size_of_amount_is_a_finding(amount):
    result = _check(RAISED, f"We raised {amount} in 2024.")
    assert [f.quote for f in result.findings] == [amount]


@pytest.mark.parametrize("amount", ["₹1.5 lakh", "₹1.5L", "₹1,50,000", "₹150k"])
def test_lakh_and_thousand_agree(amount):
    assert _check("Orders above ₹1,50,000 ship free.", f"Orders above {amount} ship free.").ok


def test_a_letter_that_starts_a_word_is_not_a_scale():
    assert _check("Team is $5 monthly.", "Team is $5 monthly.").ok
    assert _check("Team is $5 a month.", "Team is $5 a month, billed yearly.").ok


@pytest.mark.parametrize("day", ["2026-12-31", "31 Dec 2026", "December 31, 2026"])
def test_an_iso_date_agrees_with_a_written_one(day):
    assert _check(ENDS, f"The offer ends on {day}.").ok
    assert _check(f"The offer ends on {day}.", ENDS).ok


def test_a_wrong_iso_date_is_a_finding():
    result = _check(ENDS, "The offer ends on 2026-12-30.")
    assert [f.quote for f in result.findings] == ["2026-12-30"]


def test_a_version_that_looks_like_a_date_is_not_one():
    assert _check(ENDS, "Built from release 2026-13-40.").ok


@pytest.mark.parametrize("amount", ["€20", "₹20", "£20", "20 euros"])
def test_the_right_number_in_another_currency_is_a_finding(amount):
    result = _check("The Team plan costs $20 a month.", f"The Team plan costs {amount} a month.")
    assert not result.ok
    assert "$20" in result.findings[0].detail


@pytest.mark.parametrize("amount", ["$20", "US$20", "USD 20", "20 dollars"])
def test_one_currency_written_another_way_agrees(amount):
    assert _check("The Team plan costs $20 a month.", f"The Team plan costs {amount} a month.").ok
