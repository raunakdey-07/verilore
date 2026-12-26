"""Times, days, months and durations in words are compared with the approved line.

"No problems found" was the whole report on a draft with the wrong closing time, the wrong
collection day or "four days" for 3: `check` read amounts in figures and nothing else.
"""

from __future__ import annotations

import pytest

from verilore.check import check_draft, render_check
from verilore.moments import moments


@pytest.mark.parametrize(
    "text, values",
    [
        ("Open until 8:30 pm.", [("clock", "20:30")]),
        ("Open 9 am to noon.", [("clock", "09:00"), ("clock", "12:00")]),
        ("We ship on Tuesdays.", [("weekday", "tuesday")]),
        ("Closed at weekends.", [("weekday", "saturday"), ("weekday", "sunday")]),
        ("Friday to Sunday", [("weekday", d) for d in ("friday", "saturday", "sunday")]),
        ("Reports go out in March.", [("month", "march")]),
        ("Paid on the 25th.", [("day of the month", "25")]),
        ("Billed on the first day of each month.", [("day of the month", "1")]),
        ("Within five business days.", [("duration:business day", "5")]),
        ("Report it within an hour.", [("duration:hour", "1")]),
        ("Three months' notice.", [("duration:month", "3")]),
    ],
)
def test_what_a_sentence_says_about_when(text, values):
    assert [(kind, value) for kind, value, _exact in moments(text)] == values


@pytest.mark.parametrize(
    "text",
    [
        "May we call you?",
        "March to the office and ask.",
        "It opens on 5 March 2026.",  # a date, which `check` reads already
        "A ratio of 3:15:20.",
        "The room is on the 3rd floor.",
        "One of us will call.",
        "Twice a day, and never more.",
    ],
)
def test_what_only_looks_like_it(text):
    assert not moments(text)


OFFICE = [
    "The office is open Monday to Friday, 8:00 to 18:00.",
    "Bins are emptied on Mondays and Thursdays.",
    "You can work from home 3 days a week.",
    "Salaries are paid on the 25th.",
    "Orders can be cancelled up to 48 hours before delivery.",
    "The notice period is one month.",
    "The API allows 100 requests a minute for each key.",
]


def _check(draft):
    lines = [{"id": str(n), "claim": line, "path": "a.md"} for n, line in enumerate(OFFICE)]
    return check_draft(draft, {"current_memories": lines})


@pytest.mark.parametrize(
    "draft, quote, line",
    [
        ("Our office is open until 20:00.", "20:00", 0),
        ("The office is open on Saturday.", "Saturday", 0),
        ("The bins are emptied on Tuesday.", "Tuesday", 1),
        ("You may work from home four days a week.", "four days", 2),
        ("Your salary arrives on the 28th.", "28th", 3),
        ("You may cancel 24 hours before delivery.", "24 hours", 4),
        ("Your notice is 14 days.", "14 days", 5),
    ],
)
def test_a_different_one_is_listed_beside_the_line_it_should_agree_with(draft, quote, line):
    check = _check(draft)
    assert check.ok, "listed for a person, never called wrong"
    assert [(i["quote"], i["claim"]) for i in check.not_compared] == [(quote, OFFICE[line])]
    assert "could not be compared" in render_check(check).splitlines()[0]


@pytest.mark.parametrize(
    "draft",
    [
        "The office is open on Wednesday from 8 am.",
        "The office is open on weekdays until 6 pm.",
        "The bins are emptied on Thursday.",
        "You may work from home three days a week.",
        "Your salary arrives on the 25th.",
        "See you on Sunday at 11:15 for the marathon in April.",
    ],
)
def test_the_right_one_and_an_unrelated_one_are_not(draft):
    check = _check(draft)
    assert check.ok and not check.not_compared, check.not_compared


def test_a_month_is_not_thirty_days():
    """Near enough not to be wrong, too far apart to pass over."""
    (item,) = _check("Your notice is 30 days.").not_compared
    assert item["claim"] == OFFICE[5]


def test_a_rate_is_a_rate_with_per_or_with_a():
    check = _check("The API allows 1,000 requests per minute for each key.")
    assert not check.ok or check.not_compared


def test_the_second_half_of_a_sentence_is_about_the_first():
    lines = [{"id": "1", "claim": "Tours start at 11:00 and 14:30.", "path": "a.md"}]
    check = check_draft("Tours begin at 11:00 and 15:30.", {"current_memories": lines})
    assert [item["quote"] for item in check.not_compared] == ["15:30"]


def test_a_day_is_called_a_value_and_not_a_number():
    text = render_check(_check("The bins are emptied on Tuesday."))
    assert "1 value could not be compared" in text
    assert "1 number could not" in render_check(_check("The office is open until 20:00."))


def test_the_figures_in_the_benchmark_hold():
    from benchmarks.everyday_words.measure import drafts

    checked = drafts()
    assert checked["silent"] <= 7, checked
    assert checked["right ones called wrong"] <= 2, checked
    assert checked["right ones with a value listed"] <= 3, checked
