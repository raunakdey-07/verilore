# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""What a person should look at before memory reaches a model.

Verilore detects a conflict only when two claims share a key, and two lines
from two different documents never do. So "Use Indian English spelling" in the
brand rules and "Use American spelling in all copy" in old workshop notes were
both served as approved, under a header that tells the model not to contradict
either. Deciding which is right is not something to guess at. Finding the pair
is, and that is what this module does:

* `likely_pairs` finds approved lines from different documents that are about
  the same thing and differ: two numbers for one fact, one line saying "not"
  where the other does not, the same instruction with different details, or
  nearly the same words twice. Each pair says why it was flagged.
* `render_review` lists those pairs with the drafts waiting for approval and the
  keyed conflicts, as plain text or as one static HTML page a brand owner can
  open without installing anything.

Nothing here resolves anything. A person settles each pair: reject or
supersede a line, or record that the two agree. Until then a brief prints a
pair that states a difference (two values of one kind for the same thing, or
nearly the same line with "not" in one) apart from its other lines, and tells
the model not to choose; see `verilore.brief._disagree`. The other pairs, such
as the same instruction with other details, stay in its list for a person.

Lexical and deterministic, like the brief: no model, the same answer on every
machine. That bounds what it finds. "Ship in two days" and "Delivery takes 48
hours" share no word and are not paired; with the embedding model loaded,
`remember` already reports such near neighbours when a line is written.

Standard library only, so it can run on the JSON of a `current` response.
"""

from __future__ import annotations

import html
import math
import posixpath
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Iterable

from verilore.memo import per_line
from verilore.words import INDIC_STOPWORDS, LETTERS, composed

__all__ = [
    "Pair",
    "Review",
    "build_review",
    "likely_pairs",
    "pairs_with",
    "pair_id",
    "render_review",
    "render_review_html",
]

#: Words that carry no subject. A sentence's subject is what is left.
_STOP = INDIC_STOPWORDS | frozenset(
    """a about after again all also always an and any are as at avoid be been before
    being both but by can can't cannot could did do does doesn't don't done each every
    few for from had has have here how i if in into is it its just may me might more
    most must my never no nor not now of on once only or other our over own per same
    shall should so some such than that the their them then there these they this those
    to too under us use used uses very was we well were what when where which who whom
    whose why will with within without won't would yes you your
    copy body content text word words phrase term""".split()
)
_WORD = LETTERS
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_NEGATION = re.compile(
    r"(?<![\w'])(?:not|no|never|nor|don['’]t|doesn['’]t|cannot|can['’]t|won['’]t|"
    r"avoid|without)(?![\w'])",
    re.IGNORECASE,
)
#: Verbs a brand or style rule opens with. "Use Indian English spelling" and
#: "Use American spelling" are one instruction given twice; "The gift box costs"
#: and "The gift box ships" are two facts, and "None of them" is neither.
_INSTRUCTION_VERBS = frozenset(
    """use write keep avoid include mention say call refer spell capitalise capitalize
    address add show put lead open close end start sign link tag post describe quote
    cite list mark send reply respond format limit prefer name credit translate
    publish price offer promise ship deliver mention""".split()
)
#: Words that may come before the verb of an instruction.
_LEAD_INS = frozenset("always never please do don't not only".split())

#: How much of two lines' combined informative weight they must share.
NEARLY_SAME = 0.6
NUMBERS_DIFFER = 0.4
#: The same for a line that says all the other says and more: "Retries are capped at
#: 5 with exponential back-off" and "Retries are capped at 8". Of the shorter line's
#: weight, and only when each line has a number the other does not.
SHORTER_CONTAINED = 0.8
POLARITY_DIFFERS = 0.35
SAME_INSTRUCTION = 0.15
#: A word in more claims than this says nothing about which two are related,
#: and pairing on it would make the work quadratic in the size of the corpus.
COMMON_WORD = 50
#: A line longer than this is a paragraph, not one rule, and two paragraphs
#: always share words. They are not paired.
MAX_WORDS = 40


def _stem(word: str) -> str:
    for suffix in ("ing", "es", "ed", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


@per_line
def _terms(text: str) -> frozenset[str]:
    return frozenset(
        _stem(word)
        for word in (word.casefold() for word in _WORD.findall(composed(text)))
        if word not in _STOP and len(word) > 1
    )


def _numbers(text: str) -> frozenset[str]:
    return frozenset(number.replace(",", "") for number in _NUMBER.findall(text))


def _label(text: str) -> str | None:
    """The row label of a table claim ("Instagram: Length: ..."), if it has one."""
    head, colon, _rest = text.partition(":")
    if colon and 0 < len(head.split()) <= 4:
        return head.strip().casefold()
    return None


def _instruction(text: str) -> str:
    """The verb an instruction opens with ("use" in "Never use ..."), or ""."""
    for match in _WORD.finditer(text):
        word = match.group(0).casefold()
        if word in _LEAD_INS:
            continue
        return word if word in _INSTRUCTION_VERBS else ""
    return ""


def _template_siblings(left: str, right: str) -> bool:
    """`campaigns/diwali/brief.md` and `campaigns/ny/brief.md`: one template, two uses.

    Two campaign briefs are meant to give different dates and offers. Pairing
    them would flag every field of every campaign against every other.
    """
    return (
        posixpath.basename(left) == posixpath.basename(right)
        and posixpath.dirname(left) != posixpath.dirname(right)
        and posixpath.dirname(posixpath.dirname(left))
        == posixpath.dirname(posixpath.dirname(right))
    )


def pair_id(left_id: str, right_id: str) -> str:
    """A stable name for a pair, the same whichever side is given first."""
    first, second = sorted((left_id, right_id))
    return f"{first[:12]}~{second[:12]}"


@dataclass(frozen=True)
class Pair:
    """Two approved lines a person should compare, and why."""

    id: str
    left: dict[str, str]
    right: dict[str, str]
    reasons: tuple[str, ...]
    score: float


@dataclass(frozen=True)
class Review:
    """Everything waiting for a person, for one corpus and scope."""

    corpus: str
    scope: tuple[str, ...] = ()
    pairs: tuple[Pair, ...] = ()
    drafts: tuple[dict[str, str], ...] = ()
    conflicts: tuple[dict[str, Any], ...] = ()
    #: Items a person already settled, not listed again: pairs marked as
    #: agreeing, by `pair_id`, and dated lines kept as history, by claim id.
    settled: int = 0
    approved: int = 0
    #: Approved lines whose latest full date has passed (`past_dates`). Still
    #: served: nothing ends a line but its `valid_until` or a person.
    past: tuple[dict[str, str], ...] = ()

    @property
    def open_items(self) -> int:
        return len(self.pairs) + len(self.drafts) + len(self.conflicts) + len(self.past)

    def as_dict(self) -> dict[str, Any]:
        return {
            "corpus": self.corpus,
            "scope": list(self.scope),
            "approved": self.approved,
            "pairs": [
                {
                    "id": p.id,
                    "left": p.left,
                    "right": p.right,
                    "reasons": list(p.reasons),
                    "score": p.score,
                }
                for p in self.pairs
            ],
            "drafts": list(self.drafts),
            "conflicts": list(self.conflicts),
            "past": list(self.past),
            "settled": self.settled,
        }


def _get(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _line(claim: Any) -> dict[str, str]:
    return {
        "id": str(_get(claim, "id", "")),
        "claim": " ".join(str(_get(claim, "claim", "")).split()),
        "path": str(_get(claim, "path", "")),
    }


@dataclass(frozen=True, slots=True)
class _Said:
    """What comparing one line with others needs to know, read from it once."""

    line: dict[str, str]
    words: frozenset[str]
    numbers: frozenset[str]
    label: str | None
    negated: bool
    verb: str
    own: bool


def _said(line: dict[str, str]) -> _Said:
    text = line["claim"]
    return _Said(
        line,
        _terms(text),
        _numbers(text),
        _label(text),
        bool(_NEGATION.search(text)),
        _verb(text),
        about_the_document(text) is not None,
    )


_verb = per_line(_instruction)

#: Lines about the document that states them. Every decision record has its own date.
_ABOUT_THE_DOCUMENT = re.compile(
    r"^\W*(date|status|state|version|revision|authors?|owners?|deciders?|reviewers?|"
    r"approvers?|approved by|created|(?:last )?updated|(?:effective|review) date|tags?|id)\W*:",
    re.IGNORECASE,
)


def about_the_document(text: str) -> str | None:
    """The field, when a line gives a document's own date, status, owner or number.

    Two documents that differ in one of these do not disagree about anything.
    """
    match = _ABOUT_THE_DOCUMENT.match(text)
    return match.group(1).lower() if match else None


def own_fields(claims: Iterable[Any]) -> set[str]:
    """The fields that each document fills in for itself: "Date", in a folder of decisions.

    One document that says "Date: 7 November" may be an event's brief, and a poster with
    another date is wrong. When several documents give one, it is about each of them.
    """
    stated: dict[str, set[str]] = {}
    for claim in claims:
        name = about_the_document(str(_get(claim, "claim", "")))
        if name:
            stated.setdefault(name, set()).add(str(_get(claim, "path", "")))
    return {name for name, paths in stated.items() if len(paths) > 1}


def _compared(a: _Said, b: _Said, weight) -> tuple[list[str], float]:
    """Why two lines should be compared, and how alike they are. No reason, no pair."""
    if a.label and b.label and a.label != b.label:
        # Two rows of a table, about two different things.
        return [], 0.0
    if a.own and b.own:
        # "Date: 2026-03-01" and "Date: 2026-04-12": each is about its own document.
        return [], 0.0
    shared = a.words & b.words
    if not shared:
        return [], 0.0
    common = sum(map(weight, shared))
    score = common / sum(map(weight, a.words | b.words))
    if score < SAME_INSTRUCTION and len(shared) < 2:
        # Below every bar a reason has: `contained` needs two shared words.
        return [], 0.0
    reasons: list[str] = []
    if score >= NEARLY_SAME:
        reasons.append("nearly the same words")
    if a.numbers and b.numbers and a.numbers != b.numbers:
        only_a, only_b = a.numbers - b.numbers, b.numbers - a.numbers
        if score >= NUMBERS_DIFFER or (
            len(shared) >= 2
            and only_a
            and only_b
            and common / min(sum(map(weight, a.words)), sum(map(weight, b.words)))
            >= SHORTER_CONTAINED
        ):
            left, right = ", ".join(sorted(only_a)) or "-", ", ".join(sorted(only_b)) or "-"
            reasons.append(f"different numbers: {left} / {right}")
    if a.negated != b.negated and score >= POLARITY_DIFFERS:
        reasons.append('one says "not" and the other does not')
    if not reasons and a.verb and a.verb == b.verb and score >= SAME_INSTRUCTION:
        reasons.append("the same instruction with different details")
    if reasons and (
        a.line["path"] == b.line["path"] or _template_siblings(a.line["path"], b.line["path"])
    ):
        return [], 0.0
    return reasons, score


def _weigher(lines: int, frequency: dict[str, int]):
    # At least a hundred, so a pair is flagged the same way in a five-line scope
    # as in the whole corpus: with a handful of lines every word is "rare" and
    # the weights swing. Below a hundred this is close to plain word overlap.
    total = max(lines, 100)

    weights: dict[str, float] = {}

    def weight(word: str) -> float:
        found = weights.get(word)
        if found is None:
            found = weights[word] = math.log((total + 1) / (frequency.get(word, 0) + 1)) + 1.0
        return found

    return weight


class Lines:
    """The lines a corpus holds, with their words, ready to compare one line with."""

    def __init__(self, claims: Iterable[Any]):
        lines = [_line(other) for other in claims]
        self.said = [
            _said(line)
            for line in lines
            if line["claim"] and len(line["claim"].split()) <= MAX_WORDS
        ]
        self.ids = {one.line["id"] for one in self.said}
        self.places: dict[str, list[int]] = {}
        for at, one in enumerate(self.said):
            for word in one.words:
                self.places.setdefault(word, []).append(at)
        self.frequency = {word: len(places) for word, places in self.places.items()}


def pairs_with(claim: Any, claims: "Lines | Iterable[Any]", *, limit: int = 3) -> list[Pair]:
    """The pairs `likely_pairs` would find with one line in them, most alike first.

    For an answer: comparing every line with every other takes seconds on a large
    corpus, and one line with the others takes milliseconds. Two lines that say the
    same thing word for word agree, and are left out.
    """
    lines = claims if isinstance(claims, Lines) else Lines(claims)
    me = _said(_line(claim))
    if me.line["id"] not in lines.ids:
        return []
    beside: set[int] = set()
    for word in me.words:
        places = lines.places.get(word, ())
        if len(places) <= COMMON_WORD:
            beside.update(places)
    weight = _weigher(len(lines.said), lines.frequency)

    def plain(text: str) -> str:
        return " ".join(re.findall(r"\w+", text.casefold()))

    found = []
    for at in sorted(beside):
        other = lines.said[at]
        if other.line["id"] == me.line["id"] or plain(other.line["claim"]) == plain(
            me.line["claim"]
        ):
            continue
        reasons, score = _compared(me, other, weight)
        if reasons:
            identity = pair_id(me.line["id"], other.line["id"])
            found.append(Pair(identity, me.line, other.line, tuple(reasons), round(score, 3)))
    found.sort(key=lambda pair: (-pair.score, pair.id))
    return found[:limit]


def likely_pairs(
    claims: Iterable[Any], *, settled: Iterable[str] = (), limit: int = 200
) -> tuple[list[Pair], int]:
    """Pairs of lines from different documents that a person should compare.

    Returns `(pairs, settled_count)`: the pairs, most alike first, at most
    `limit` of them, and how many were left out because `settled` names them.

    A pair is flagged only when the two lines share a subject word and also
    differ in a way that can be stated: different numbers for the same fact,
    one saying "not" where the other does not, the same instruction (same first
    word) with different details, or nearly the same words (a duplicate).
    Lines from one document are never paired: a document disagreeing with
    itself is its author's to fix, and the reader reads them together. Nor are
    lines from two uses of one template, such as two campaign briefs.
    """
    lines = [_line(claim) for claim in claims]
    lines = [line for line in lines if line["claim"] and len(line["claim"].split()) <= MAX_WORDS]
    said = [_said(line) for line in lines]
    words = [one.words for one in said]
    frequency: dict[str, int] = {}
    for bag in words:
        for word in bag:
            frequency[word] = frequency.get(word, 0) + 1
    weight = _weigher(len(lines), frequency)

    index: dict[str, list[int]] = {}
    for position, bag in enumerate(words):
        for word in bag:
            if frequency[word] <= COMMON_WORD:
                index.setdefault(word, []).append(position)
    candidates: set[tuple[int, int]] = set()
    for members in index.values():
        for i, left in enumerate(members):
            for right in members[i + 1 :]:
                candidates.add((left, right))

    settled_ids = set(settled)
    found: list[Pair] = []
    skipped = 0
    for left, right in sorted(candidates):
        reasons, score = _compared(said[left], said[right], weight)
        if not reasons:
            continue
        a, b = lines[left], lines[right]
        identity = pair_id(a["id"], b["id"])
        if identity in settled_ids:
            skipped += 1
            continue
        found.append(Pair(identity, a, b, tuple(reasons), round(score, 3)))
    found.sort(key=lambda pair: (-pair.score, pair.id))
    return found[:limit], skipped


_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _full_dates(text: str) -> list[tuple[date, str]]:
    """Every date with a day, a month and a year in `text`, with how it is written."""
    from verilore.check import _values

    found: list[tuple[date, str]] = []
    for kind, value, exact in _values(text):
        parts = value.split()
        if kind != "date" or len(parts) != 3 or parts[1] not in _MONTHS:
            continue
        try:
            found.append((date(int(parts[2]), _MONTHS.index(parts[1]) + 1, int(parts[0])), exact))
        except ValueError:
            continue
    for match in _ISO_DATE.finditer(text):
        try:
            year, month, day = (int(part) for part in match.groups())
            found.append((date(year, month, day), match.group(0)))
        except ValueError:
            continue
    return found


def past_dates(claims: Iterable[Any], *, today: date | None = None) -> list[dict[str, str]]:
    """Approved lines whose latest full date is before `today`, for a person.

    "Orders close on 5 November 2026" is still served on 17 November: only a
    `valid_until` ends a line, and campaign briefs rarely have one. Nothing here
    ends anything, because "Kaveri opened its first café on 12 June 1998" is
    history, not a deadline. A line that already has a `valid_until`, or names
    no year ("ends on 31 January"), is not listed. Nor is "Date: 2026-03-01" where every
    document has a date of its own (`own_fields`). Each item is the line's
    `{"id", "claim", "path"}` and the `date` as written.
    """
    today = today or datetime.now(timezone.utc).date()
    claims = list(claims)
    fields = own_fields(claims) - {"review date"}
    found: list[dict[str, str]] = []
    for claim in claims:
        if _get(claim, "valid_until"):
            continue
        if about_the_document(str(_get(claim, "claim", ""))) in fields:
            continue
        dates = _full_dates(str(_get(claim, "claim", "")))
        if not dates:
            continue
        latest, written = max(dates, key=lambda pair: pair[0])
        if latest < today:
            found.append({**_line(claim), "date": written})
    return found


def build_review(
    current: Any,
    with_drafts: Any = None,
    *,
    path_prefix: str | Iterable[str] | None = None,
    settled: Iterable[str] = (),
    today: date | None = None,
) -> Review:
    """A `Review` from a `current` response, and optionally one that kept drafts.

    `current` is what a brief is built from: approved, in scope. `with_drafts`
    is the same request with `include_states=["draft"]`, so the drafts waiting
    for a person can be listed. Either may be the model or its JSON. `settled`
    names pairs, by `pair_id`, and dated lines, by claim id, that a person has
    already looked at. `today` is the date lines are compared with (UTC today).
    """
    scope = (path_prefix,) if isinstance(path_prefix, str) else tuple(path_prefix or ())
    approved = list(_get(current, "current_memories", []) or [])
    settled = set(settled)
    pairs, skipped = likely_pairs(approved, settled=settled)
    past = []
    for line in past_dates(approved, today=today):
        if line["id"] in settled:
            skipped += 1
        else:
            past.append(line)
    drafts: list[dict[str, str]] = []
    if with_drafts is not None:
        for claim in _get(with_drafts, "current_memories", []) or []:
            if str(_get(claim, "info_state", "")) == "draft":
                drafts.append(_line(claim))
    conflicts = [
        {
            "key": str(_get(group, "key", "")),
            "sides": [_line(claim) for claim in _get(group, "claims", []) or []],
        }
        for group in _get(current, "conflicts", []) or []
    ]
    return Review(
        corpus=str(_get(current, "corpus", "")),
        scope=scope,
        pairs=tuple(pairs),
        drafts=tuple(drafts),
        conflicts=tuple(conflicts),
        settled=skipped,
        approved=len(approved),
        past=tuple(past),
    )


# ----------------------------------------------------------------- rendering


def render_review(review: Review) -> str:
    """The review as plain text, for a terminal or a message."""
    where = f', scope {" + ".join(review.scope)}' if review.scope else ""
    out = [f'Review for "{review.corpus}"{where}: {review.open_items} to look at.']
    if review.conflicts:
        out += ["", f"Conflicts on one key ({len(review.conflicts)}): the brief shows both sides."]
        for group in review.conflicts:
            out.append(f'  key {group["key"]}')
            for side in group["sides"]:
                out.append(f'    - {side["claim"]}  [{side["path"]}, {side["id"][:12]}]')
    if review.pairs:
        out += [
            "",
            f"Lines that may disagree ({len(review.pairs)}): a brief prints the ones that "
            "state a difference apart, and tells the model not to choose.",
        ]
        for pair in review.pairs:
            out.append(f'  {pair.id}  ({"; ".join(pair.reasons)})')
            for side in (pair.left, pair.right):
                out.append(f'    - {side["claim"]}  [{side["path"]}, {side["id"][:12]}]')
    if review.drafts:
        out += ["", f"Drafts waiting for approval ({len(review.drafts)}): not served."]
        for draft in review.drafts:
            out.append(f'  - {draft["claim"]}  [{draft["path"]}, {draft["id"][:12]}]')
    if review.past:
        out += ["", f"Dates that have passed ({len(review.past)}): still served as approved."]
        for line in review.past:
            out.append(f'  - {line["claim"]}  [{line["path"]}, {line["id"][:12]}]')
        out += [
            "  To end one, give its document `valid_until:` in its front matter (or remember",
            "  it with `valid_until`), or reject it. A line that is history can stay: list",
            "  its id in `review(settled=[...])` so it is not shown again.",
        ]
    if not review.open_items:
        out += ["", "Nothing to review."]
    if review.pairs or review.conflicts:
        out += [
            "",
            "To settle one: `verilore reject --claim <id>` withholds the wrong line. If one",
            "document replaced the other, write `supersedes: <the old file>` in the newer one,",
            "or `amends:` if only some lines changed, and sync. A pair that agrees can be left,",
            "or listed by its id in `review(settled=[...])` so it is not shown again.",
        ]
    if review.settled:
        out += ["", f"{review.settled} item(s) already settled are not listed."]
    return "\n".join(out)


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Memory review: {corpus}</title>
<style>
:root {{ --bg:#fbfaf7; --fg:#1d1d1b; --muted:#6b6a65; --line:#e3e0d8; --warn:#9a3412; }}
@media (prefers-color-scheme: dark) {{
  :root {{ --bg:#161614; --fg:#ecebe6; --muted:#a3a29b; --line:#33322e; --warn:#fb923c; }}
}}
body {{ margin:0; background:var(--bg); color:var(--fg);
  font:16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width:780px; margin:0 auto; padding:32px 16px 64px; }}
h1 {{ font-size:1.5rem; margin:0 0 4px; }} h2 {{ font-size:1.1rem; margin:32px 0 8px; }}
p.note {{ color:var(--muted); margin:0 0 8px; }}
ol, ul {{ padding-left:0; list-style:none; margin:0; }}
li.item {{ border-top:1px solid var(--line); padding:12px 0; }}
.why {{ color:var(--warn); font-size:.9rem; }}
.side {{ margin:6px 0 0; }} .src {{ color:var(--muted); font-size:.85rem; }}
code {{ font:.85rem ui-monospace, SFMono-Regular, Menlo, monospace; }}
</style></head><body><main>
<h1>Memory review: {corpus}</h1>
<p class="note">{summary}</p>
{sections}
<p class="note" style="margin-top:32px">Nothing on this page has been changed or resolved.
Each item needs a person: reject or replace the wrong line, approve a draft, or mark a
pair as agreeing.</p>
</main></body></html>
"""


def _side(side: dict[str, str]) -> str:
    return (
        f'<p class="side">{html.escape(side["claim"])}<br>'
        f'<span class="src">{html.escape(side["path"])} &middot; '
        f'<code>{html.escape(side["id"][:12])}</code></span></p>'
    )


def render_review_html(review: Review) -> str:
    """The review as one self-contained page: no script, no network, safe to email."""
    sections: list[str] = []
    if review.conflicts:
        items = "".join(
            f'<li class="item"><span class="why">key {html.escape(group["key"])}</span>'
            + "".join(_side(side) for side in group["sides"])
            + "</li>"
            for group in review.conflicts
        )
        sections.append(
            "<h2>Conflicts on one key</h2><p class='note'>The brief shows both sides.</p>"
            f"<ol>{items}</ol>"
        )
    if review.pairs:
        items = "".join(
            f'<li class="item"><span class="why">{html.escape("; ".join(pair.reasons))}</span>'
            f"{_side(pair.left)}{_side(pair.right)}"
            f'<span class="src">pair <code>{html.escape(pair.id)}</code></span></li>'
            for pair in review.pairs
        )
        sections.append(
            "<h2>Lines that may disagree</h2><p class='note'>A brief prints the ones that "
            "state a difference apart, and tells the model not to choose between them, "
            f"until one is rejected or replaced.</p><ol>{items}</ol>"
        )
    if review.drafts:
        items = "".join(f'<li class="item">{_side(draft)}</li>' for draft in review.drafts)
        sections.append(
            f"<h2>Drafts waiting for approval</h2><p class='note'>Not served.</p><ul>{items}</ul>"
        )
    if review.past:
        items = "".join(
            f'<li class="item"><span class="why">{html.escape(line["date"])} has passed</span>'
            f"{_side(line)}</li>"
            for line in review.past
        )
        sections.append(
            "<h2>Dates that have passed</h2><p class='note'>Still served as approved. "
            "Give an ended line a <code>valid_until</code>, or reject it; a line that is "
            f"history can stay.</p><ul>{items}</ul>"
        )
    if not sections:
        sections.append("<p>Nothing to review.</p>")
    where = f' in {" + ".join(review.scope)}' if review.scope else ""
    summary = (
        f"{review.open_items} item(s) to look at{where}, across {review.approved} "
        "approved lines."
    )
    return _PAGE.format(
        corpus=html.escape(review.corpus), summary=html.escape(summary), sections="".join(sections)
    )
