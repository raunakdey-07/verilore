"""`check` lists the numbers it could not compare, and compares more of them."""

from __future__ import annotations

import pytest

from verilore.check import check_draft, render_check, render_feedback

HANDBOOK = [
    "Customers can ask for a refund within 30 days of paying.",
    "The money goes back to the card that paid within 5 business days.",
    "The Team plan costs $20 a month for each person.",
    "Backups are kept for 35 days on every plan.",
]
OPERATIONS = [
    "The API timeout is 30 seconds.",
    "Failed jobs are retried 8 times.",
    "We run PostgreSQL 16.",
    "Uploads are limited to 25 MB.",
    "Participants: 60 adults aged 21 to 50.",
    "Take a dose of 40 mg with food.",
    "The API allows 100 requests per minute.",
    "The Bistro pass costs 5 €.",
    "Teams can have up to 50 projects.",
    "The Trail 2 bike costs $900.",
    "The Trail 3 bike costs $1,200.",
]


def _check(draft, lines, **options):
    memory = {
        "current_memories": [
            {"id": str(number), "claim": line, "path": "handbook.md"}
            for number, line in enumerate(lines)
        ]
    }
    return check_draft(draft, memory, **options)


@pytest.mark.parametrize(
    "draft, quote, line",
    [
        ("Refunds are open for 60 days.", "60 days", 0),
        ("You have 60 days to request a refund.", "60 days", 0),
        ("Our refund window is 60 days.", "60 days", 0),
        ("We refund you for up to 60 days after payment.", "60 days", 0),
        ("Your money is back on your card in 10 business days.", "10 business days", 1),
        ("We keep backups for 90 days.", "90 days", 3),
    ],
)
def test_a_reworded_value_is_listed_with_the_approved_line(draft, quote, line):
    check = _check(draft, HANDBOOK)
    assert check.ok
    assert [(item["quote"], item["claim"]) for item in check.not_compared] == [
        (quote, HANDBOOK[line])
    ]
    item = check.not_compared[0]
    assert draft[item["start"] : item["end"]] == quote
    shown = render_check(check)
    assert "1 number could not be compared" in shown.splitlines()[0]
    assert HANDBOOK[line] in shown
    assert check.as_dict()["not_compared"][0]["quote"] == quote
    # A model is told only what is known to be wrong.
    assert render_feedback(check) == ""


@pytest.mark.parametrize(
    "draft",
    [
        "Customers can ask for a refund within 30 days.",
        "Refunds are open for 30 days.",
        "Refunds are open for 720 hours.",
        "The Team plan costs $20 a month.",
        "Meet our 3 new baristas.",
        "In 2026 we opened a second office.",
        "Step 2 is the refund form.",
    ],
)
def test_nothing_is_listed_when_the_value_is_approved_or_memory_is_silent(draft):
    check = _check(draft, HANDBOOK)
    assert check.ok and not check.not_compared
    assert "could not be compared" not in render_check(check)


@pytest.mark.parametrize(
    "draft, quote, expected",
    [
        ("The API timeout is 45 seconds.", "45 seconds", "30 seconds"),
        ("Failed jobs are retried 3 times.", "3 times", "8 times"),
        ("Uploads are limited to 100 MB.", "100 MB", "25 MB"),
        ("Take a dose of 80 mg with food.", "80 mg", "40 mg"),
        ("Participants: 48 adults aged 21 to 50.", "48 adults", "60 adults"),
        ("The Bistro pass costs 9 €.", "9 €", "5 €"),
    ],
)
def test_units_and_counts_are_compared(draft, quote, expected):
    check = _check(draft, OPERATIONS)
    assert [(f.kind, f.quote, f.expected) for f in check.findings] == [("number", quote, expected)]
    assert not check.not_compared


@pytest.mark.parametrize(
    "draft, quote",
    [
        ("We run PostgreSQL 14.", "PostgreSQL 14"),
        ("The API allows 500 per minute.", "500 per minute"),
        ("The study enrols 48 adults.", "48 adults"),
    ],
)
def test_versions_rates_and_loose_counts_are_listed(draft, quote):
    check = _check(draft, OPERATIONS)
    assert check.ok
    assert [item["quote"] for item in check.not_compared] == [quote]


@pytest.mark.parametrize(
    "draft",
    [
        "We run PostgreSQL 16.2.",
        "The API allows 100 requests/min.",
        "The API timeout is 0.5 minutes.",
        "Teams can have 12 projects.",
        "The Trail 2 bike costs $900.",
        "The Trail 3 bike costs $1,200.",
        "The dose of 0.04 g is taken with food.",
    ],
)
def test_the_same_amount_in_other_words_is_no_problem(draft):
    check = _check(draft, OPERATIONS)
    assert check.ok, check.findings
    assert not check.not_compared


def test_each_duration_keeps_its_own_unit():
    lines = ["Support replies within 2 days, or 4 hours for urgent tickets."]
    assert _check("Urgent support tickets get replies within 4 hours.", lines).ok
    wrong = _check("Urgent support tickets get replies within 4 days.", lines)
    assert [f.quote for f in wrong.findings] == ["4 days"]


def test_a_draft_that_copies_an_approved_line_is_not_wrong():
    lines = ["The trial for teams lasts 14 days.", "The trial for teams never lasts under 30 days."]
    assert _check(lines[0], lines).ok
    assert _check("The trial for teams lasts 7 days.", lines).findings


def test_a_value_in_the_request_or_a_finding_is_not_listed_again():
    asked = _check("Refunds are open for 60 days.", HANDBOOK, supported_by=["offer 60 days"])
    assert not asked.not_compared
    found = _check("Customers can ask for a refund within 60 days of paying.", HANDBOOK)
    assert found.findings and not found.not_compared


def test_an_amount_inside_another_is_not_read():
    assert _check("Backups on every plan use 13,8 GB.", ["Backups on every plan use 5 GB."]).ok


PRICES = [
    "A missed appointment costs $40, and we waive it once a year.",
    "Telehealth: Price: $60; Length: 15 min",
]


@pytest.mark.parametrize("draft", ["Your video visit costs $60.", "A no-show visit costs $60."])
def test_the_line_that_states_the_same_amount_is_shown_too(draft):
    """One of these is right by the second line and the other wrong by the first. The words
    do not say which, and with both lines a reader sees it at once."""
    check = _check(draft, PRICES)
    (item,) = check.not_compared
    assert item["claim"] == PRICES[0]
    assert item["same_amount"] == PRICES[1]
    shown = render_check(check)
    assert PRICES[0] in shown and PRICES[1] in shown


def test_an_amount_no_line_states_has_only_the_nearest():
    (item,) = _check("Refunds are open for 60 days.", HANDBOOK).not_compared
    assert "same_amount" not in item
