"""An approved range, a numeric date and a direction are compared (#417)."""

from __future__ import annotations

import pytest

from verilore.check import check_draft, render_feedback


def _check(rule, draft: str, **options):
    rules = [rule] if isinstance(rule, str) else rule
    lines = [{"id": f"r{n}", "claim": text, "path": "kit.md"} for n, text in enumerate(rules)]
    check = check_draft(draft, {"current_memories": lines}, **options)
    assert all(draft[f.start : f.end] == f.quote for f in check.findings)
    return check


def _found(rule, draft: str, **options) -> list[tuple[str, str]]:
    return [(f.quote, f.expected) for f in _check(rule, draft, **options).findings]


DELIVERY = "Delivery takes 3-5 days."
DISCOUNTS = "Discounts are between 10% and 25%."
SALE = "The sale runs 5 to 10 November 2026."


@pytest.mark.parametrize(
    "rule,draft",
    [
        (DELIVERY, "Delivery takes 4 days."),
        (DELIVERY, "Delivery takes 3 days."),
        (DELIVERY, "Delivery takes 3-5 days."),
        (DELIVERY, "Delivery takes 3 to 4 days."),
        ("Delivery takes from 3 to 5 days.", "Delivery takes 4 days."),
        ("Delivery takes 3 – 5 days.", "Delivery takes 4 days."),
        (DISCOUNTS, "Get a 15% discount."),
        (DISCOUNTS, "Get 15% off today."),
        (DISCOUNTS, "Discounts are between 10% and 25%."),
        (SALE, "The sale runs until 7 November."),
        ("The shop is closed 20 December to 5 January.", "The shop is closed on 2 January."),
        ("Gift boxes cost $10-20.", "Gift boxes cost $15."),
        ("Gift boxes cost Rs 500 to Rs 800.", "Gift boxes cost Rs 650."),
        ("The fund holds $1-2 million.", "The fund holds $1.5 million."),
        ("Delivery takes 3-5 days, or 1 day with express.", "Delivery takes 1 day with express."),
    ],
)
def test_a_value_inside_an_approved_range_is_supported(rule, draft):
    assert _found(rule, draft) == []


@pytest.mark.parametrize(
    "rule,draft,quote,expected",
    [
        (DELIVERY, "Delivery takes 7 days.", "7 days", "3-5 days"),
        (DELIVERY, "Delivery takes 3-7 days.", "3-7 days", "3-5 days"),
        (DELIVERY, "Delivery takes 1-5 days.", "1-5 days", "3-5 days"),
        (DISCOUNTS, "Get a 30% discount.", "30%", "between 10% and 25%"),
        ("Gift boxes cost $10-20.", "Gift boxes cost $25.", "$25", "$10-20"),
        ("Gift boxes cost $10-20.", "Gift boxes cost €15.", "€15", "$10-20"),
        (
            "The fund holds $1-2 million.",
            "The fund holds $3 million.",
            "$3 million",
            "$1-2 million",
        ),
    ],
)
def test_a_value_outside_it_is_a_finding_that_names_both_ends(rule, draft, quote, expected):
    assert _found(rule, draft) == [(quote, expected)]


def test_a_range_supports_only_what_it_is_about():
    assert _found(DISCOUNTS, "Get 40% off today.") == [("40%", "")]
    assert _found(DISCOUNTS, "15% of riders choose us.") == [("15%", "")]


def test_a_line_with_a_negation_agrees_with_itself():
    line = "There was no drop in throughput and latency fell by up to 20-30% for some calls."
    assert _found(line, line) == []


def test_a_change_from_one_value_to_another_is_not_a_range():
    assert _found("Prices were raised from $20 to $30.", "Prices were $25.") == [("$25", "")]


OFFER = "The offer ends on 31 December 2026."


@pytest.mark.parametrize("date", ["30/12/2026", "12/30/2026", "30.12.2026", "30-12-2026"])
def test_a_numeric_date_with_one_reading_is_compared(date):
    assert _found(OFFER, f"The offer ends on {date}.") == [(date, "31 December 2026")]


def test_a_line_agrees_with_itself_whatever_verb_comes_before_its_range():
    line = "Latency increases by 10-20% (except for SMP requests, which are 5% slower)."
    assert _found([line, "Requests are 30-40% of the load."], line) == []


@pytest.mark.parametrize("date", ["31/12/2026", "12/31/2026"])
def test_a_numeric_date_that_agrees_is_supported(date):
    assert _found(OFFER, f"The offer ends on {date}.") == []


def test_a_numeric_date_with_two_readings_is_never_guessed():
    assert _found(OFFER, "The offer ends on 5/11/2026.") == []


@pytest.mark.parametrize(
    "rule,draft,quote,expected",
    [
        ("Revenue grew 12% in 2025.", "Revenue fell 12% in 2025.", "fell 12%", "grew 12%"),
        ("Revenue grew 12%.", "We saw a 12% drop in revenue.", "12% drop", "grew 12%"),
        (
            "Revenue grew 12% and costs fell 8%.",
            "Revenue grew 12% and costs rose 8%.",
            "rose 8%",
            "fell 8%",
        ),
    ],
)
def test_the_opposite_direction_is_a_finding(rule, draft, quote, expected):
    assert _found(rule, draft) == [(quote, expected)]
    assert f"Replace {quote} with {expected}." in render_feedback(_check(rule, draft))


@pytest.mark.parametrize(
    "draft",
    [
        "Revenue rose by 12% in 2025.",
        "Costs fell 12% in 2024.",
        "Revenue did not fall 12% in 2025.",
        "Revenue was up 12% in 2025.",
    ],
)
def test_the_same_direction_or_another_subject_is_not(draft):
    assert _found("Revenue grew 12% in 2025.", draft) == []
