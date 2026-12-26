# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""When a sentence says something is: "8:30", "Mondays", "in March", "the 25th", "two weeks".

`verilore.check` compares amounts written in figures. A draft that says the office shuts at
20:00, or that bins go out on Tuesdays, had nothing in it to compare, so it passed under
"No problems found". These are the values it lists for a person beside the approved line.

They are listed and never called wrong. "On Monday we also met the board" is not about the
day the bins go out, and no word in it says so.

Standard library only, like `verilore.check`.
"""

from __future__ import annotations

import re

from verilore.memo import per_line

Value = tuple[str, str, str]

_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = (
    "january february march april may june july august september october november december"
).split()
_NUMBERS = {
    word: number
    for number, word in enumerate(
        "one two three four five six seven eight nine ten eleven twelve".split(), start=1
    )
}
_NUMBERS.update({"fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60})
_NUMBERS.update({"ninety": 90})

#: "8:30", "17.45" is left out (it is also an amount), "9 am", "9:30 pm", "noon".
_CLOCK = re.compile(
    r"(?<![\d:.])(?:(?P<h>[01]?\d|2[0-4]):(?P<m>[0-5]\d)(?:\s?(?P<half>[ap])\.?m\b\.?)?"
    r"|(?P<h2>1[0-2]|[1-9])\s?(?P<half2>[ap])\.?m\b\.?)(?![\d:])",
    re.IGNORECASE,
)
_NOON = re.compile(r"\b(noon|midday|midnight)\b", re.IGNORECASE)
_DAY_NAME = r"(?:" + "|".join(_DAYS) + r")s?"
_DAY_TO_DAY = re.compile(
    rf"\b({_DAY_NAME})\s?(?:to|through|until|till|-|\u2013|\u2014)\s?({_DAY_NAME})\b", re.IGNORECASE
)
_DAY = re.compile(rf"\b({_DAY_NAME}|weekdays?|weekends?)\b", re.IGNORECASE)
#: A month with no day beside it: "5 March" is a date, and read elsewhere. "May" and
#: "march" are other words unless they are written as the month.
_MONTH = re.compile(
    r"(?<!\d )(?<!\d)(?<!\dst )(?<!\dnd )(?<!\drd )(?<!\dth )\b("
    + "|".join(month.capitalize() for month in _MONTHS)
    + r")\b(?!\s+\d{1,2}\b)"
)
_DAY_OF_MONTH = re.compile(
    r"\b(?P<n>\d{1,2})(?:st|nd|rd|th)\b"
    r"(?!\s+(?:" + "|".join(m[:3] for m in _MONTHS) + r"|floor|century|grade|birthday|edition))"
    r"|\b(?P<first>first|last) day of (?:each|every|the) month\b",
    re.IGNORECASE,
)
_IN_WORDS = re.compile(
    r"\b(?P<n>" + "|".join(_NUMBERS) + r")(?:\s+(?:full|whole))?[\s-]+"
    r"(?P<business>(?:business|working)[\s-]+)?"
    r"(?P<unit>seconds?|minutes?|hours?|days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)


#: "Within an hour", "after a week". Without the word before it "a day" is a rate or nothing.
_ONE = re.compile(
    r"(?:(?<=within )|(?<=after )|(?<=for )|(?<=in ))an?\s+"
    r"(?P<business>(?:business|working)\s+)?(?P<unit>second|minute|hour|day|week|month|year)\b",
    re.IGNORECASE,
)


def _clock(hour: int, minute: int, half: str | None) -> str:
    if half and hour <= 12:
        hour = hour % 12 + (12 if half.lower() == "p" else 0)
    return f"{hour % 24:02}:{minute:02}"


def _days(name: str) -> list[str]:
    name = name.lower()
    if name.startswith("weekday"):
        return _DAYS[:5]
    if name.startswith("weekend"):
        return _DAYS[5:]
    return [name.removesuffix("s")]


@per_line
def moments(text: str) -> tuple[Value, ...]:
    """`(kind, value, exact text)` for each, as `verilore.check` keeps its values.

    A span of days is every day in it, so "Monday to Friday" states Wednesday.
    """
    found: list[Value] = []
    for match in _CLOCK.finditer(text):
        got = match.groupdict()
        hour, half = got["h"] or got["h2"], got["half"] or got["half2"]
        at = _clock(int(hour), int(got["m"] or 0), half)
        found.append(("clock", at, match.group(0)))
    for match in _NOON.finditer(text):
        at = "00:00" if match.group(0).lower() == "midnight" else "12:00"
        found.append(("clock", at, match.group(0)))
    spans = []
    for match in _DAY_TO_DAY.finditer(text):
        first, last = (_DAYS.index(_days(name)[0]) for name in match.groups())
        length = (last - first) % 7 + 1
        spans.append(match.span())
        found += [("weekday", _DAYS[(first + n) % 7], match.group(0)) for n in range(length)]
    for match in _DAY.finditer(text):
        if not any(start <= match.start() < end for start, end in spans):
            found += [("weekday", day, match.group(0)) for day in _days(match.group(0))]
    for match in _MONTH.finditer(text):
        opens = match.start() == 0 or text[: match.start()].rstrip().endswith((".", "!", "?", ":"))
        if not (opens and match.group(1) in ("May", "March")):
            found.append(("month", match.group(1).lower(), match.group(0)))
    for match in _DAY_OF_MONTH.finditer(text):
        day = match.group("n") or {"first": "1", "last": "last"}[match.group("first").lower()]
        found.append(("day of the month", day.lstrip("0"), match.group(0)))
    for match in (*_IN_WORDS.finditer(text), *_ONE.finditer(text)):
        unit = match.group("unit").lower().removesuffix("s")
        unit = "business day" if match.group("business") and unit == "day" else unit
        number = _NUMBERS[match.group("n").lower()] if "n" in match.re.groupindex else 1
        found.append((f"duration:{unit}", str(number), match.group(0)))
    return tuple(found)
