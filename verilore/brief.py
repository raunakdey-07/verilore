# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""A brief: approved memory as a few plain lines, ready for a model's prompt.

`pack` is the interchange format. It carries every id, offset and quote a
receiving system needs to verify a claim, and that costs room: fifty one-line
rules measured 98,644 characters as a pack and 5,066 as the lines themselves.
A model writing copy needs the lines, not the proof.

A brief is those lines. It asks no question, so there is no wording to get
wrong: it is everything current and approved inside the scope the caller named.
Drafts, rejected statements and replaced versions are already withheld by
`current`, which is where a brief gets its claims, so nothing here decides what
is true. This module only renders, and when the scope holds more than fits it
decides what to keep, in an order anyone can predict:

1. Every line under a path the caller named in `must`, before anything else.
2. With `task="Instagram caption for Diwali"`, the lines the task is about,
   ranked by how close the embedding model puts them to it and by the words
   they share with it, their heading and their file; then rules that hold for
   any task; then the rest. A rule is a line that says never, must, always or
   do not, or sits under a heading such as "Never" or "Legal". However many
   lines the task is about, a sixth of the room is kept for those rules: a
   post about the Pro plan has 500 lines to quote and is still bound by
   "never promise a delivery date".
3. Without a task, rules, then the rest, in the order the documents list them.

Each line in that order is kept if it still fits, and the last line counts
what was left out, including any line under `must`.

Two kept lines from different documents that state a difference ("Do not
promise delivery in under 48 hours", "We guarantee delivery within 24 hours")
are printed apart, under a line telling the model not to choose between them:
the header says every other line is to be followed. A line under `must` holds
against one that is not.

    from verilore import Verilore

    vl = Verilore("trailhead", base_url=URL, api_key=KEY)
    brief = vl.memory.brief(
        path_prefix=["brand", "campaigns/spring"],
        must=["brand"],
        task="Instagram caption for the spring launch",
    )
    prompt = f"{brief.text}\\n\\nWrite an Instagram caption for the spring launch."

The proof is not lost. `brief.claim_ids` names every claim the text carries, in
order, so the same answer can be fetched with evidence (`evidence`), frozen
(`snapshot`) or checked later (`revalidate`).

Standard library only, like `verilore.pack`, so it can be copied into another
project and fed the JSON of a `current` response.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from verilore.memo import per_line
from verilore.words import INDIC_STOPWORDS, PLAIN_WORD, composed, stem

__all__ = [
    "Brief",
    "render_brief",
    "approx_tokens",
    "is_rule",
    "DEFAULT_MAX_CHARS",
    "MIN_MAX_CHARS",
]

#: Room for roughly sixty one-line rules. About 1,500 tokens of English.
DEFAULT_MAX_CHARS = 6000

#: One part in this many of the room is for rules that hold for any task, before the lines
#: the task is about. Without it a brief for "a post about the Pro plan" was a list of
#: features, and none of the four rules every post has to keep.
RULES_SHARE = 6

#: Below this there is no room for the header, one line and the footer.
MIN_MAX_CHARS = 400

#: The label remembered statements are filed under, instead of a generated path.
SAVED = "Saved decisions"


@dataclass(frozen=True)
class Brief:
    """Approved memory, rendered. `str(brief)` is the text."""

    text: str
    corpus: str
    scope: tuple[str, ...] = ()
    #: The claims the text carries, in the order their lines appear.
    claim_ids: tuple[str, ...] = ()
    #: Current claims left out because the size limit was reached.
    omitted: int = 0
    #: How many of the omitted lines were rules. Not zero means the limit is too
    #: small for this scope: narrow the scope or raise the limit.
    omitted_rules: int = 0
    #: How many of the omitted lines are under a path in `must`. Not zero means
    #: a line the caller required is not in the text: raise the limit or narrow
    #: `must`. The last line of the text says so too.
    omitted_must: int = 0
    #: Claims the corpus holds but does not vouch for, by state.
    withheld: dict[str, int] = field(default_factory=dict)
    #: Keys whose sources disagree. Both sides are shown, neither is chosen.
    conflicts: int = 0
    #: Approved lines whose `valid_until` has passed. Counted, never quoted.
    expired: int = 0
    #: What the brief was ranked for, when a task was given.
    task: str | None = None
    #: Pairs of lines in this brief, from different documents, that may disagree
    #: (`verilore.review.likely_pairs`), for a person to settle with `verilore
    #: review`. Only those in `disagreements` change the text: a pair flagged for
    #: repeating itself, or two bans, can both be followed.
    possible_conflicts: tuple = ()
    #: The pairs among those that state a difference (two values for one thing,
    #: one saying "not", two different instructions). Their lines are printed
    #: apart, in a block that tells the model not to choose between them.
    disagreements: tuple = ()
    #: Approved lines left out because they may disagree with a line under
    #: `must`: the caller said which line holds. Counted in the last line.
    overruled: int = 0

    @property
    def kept(self) -> int:
        return len(self.claim_ids)

    @property
    def approx_tokens(self) -> int:
        """An estimate of the text's size in model tokens. See `approx_tokens`."""
        return approx_tokens(self.text)

    def __str__(self) -> str:
        return self.text


def approx_tokens(text: str) -> int:
    """Roughly how many model tokens a text is. An estimate, on the safe side.

    Four characters to a token for ASCII, which is what English averages across
    current tokenizers, and one token for every other character, which
    overstates most scripts. No tokenizer is installed or needed: every model
    family counts differently, and a budget should err towards fitting.
    """
    ascii_chars = sum(1 for char in text if ord(char) < 128)
    return math.ceil(ascii_chars / 4) + (len(text) - ascii_chars)


def _get(item: Any, name: str, default: Any = None) -> Any:
    """Read a field from a pydantic model or from the JSON it serializes to."""
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _one_line(text: Any) -> str:
    """A claim is one sentence; a wrapped source line must not break the list."""
    return " ".join(str(text).split())


def _scope(path_prefix: str | Iterable[str] | None) -> tuple[str, ...]:
    if path_prefix is None:
        return ()
    if isinstance(path_prefix, str):
        return (path_prefix,)
    return tuple(path_prefix)


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    """Whether a path is one of these folders or files, or inside one."""
    for prefix in prefixes:
        clean = prefix.strip("/")
        if clean and (path == clean or path.startswith(clean + "/")):
            return True
    return False


# --------------------------------------------------------------------- rules

#: Words that make a sentence a rule rather than a fact or a remark. Matched
#: whole, so "do not" is one phrase and "notable" is nothing.
_RULE_WORDS = re.compile(
    r"(?<![\w'])(?:never|must(?: not)?|always|do not|don['’]t|cannot|can['’]t|may not|"
    r"not allowed|prohibited|forbidden|required|avoid)(?![\w'])",
    re.IGNORECASE,
)
#: A heading that opens with one of these puts every line under it first.
_RULE_HEADINGS = (
    "never",
    "must",
    "always",
    "do not",
    "don't",
    "dos and don'ts",
    "do's and don'ts",
    "rules",
    "mandatory",
    "required",
    "non-negotiable",
    "legal",
    "compliance",
)


@per_line
def is_rule(text: str, heading: str | None = None) -> bool:
    """Whether a line is a rule: by its own words, or by the heading above it."""
    if _RULE_WORDS.search(text or ""):
        return True
    for part in (heading or "").split(" > "):
        low = " ".join(part.strip().lower().replace("’", "'").split())
        if any(low == word or low.startswith(word + " ") for word in _RULE_HEADINGS):
            return True
    return False


# ------------------------------------------------------------------- ranking

#: Words a task is phrased in, which say nothing about what it is about.
_STOP = INDIC_STOPWORDS | frozenset(
    "a an and are as at be by for from i in into is it its me my of on or our "
    "please that the their them this to us we with you your "
    "write writing draft create make generate give new one some short long "
    # How a task asks, not what it is about: "describe our brand voice in one
    # sentence, using the exact words from the brand rules" is about voice.
    "describe explain tell answer using use exact sentence sentences word words line "
    "lines brand rule rules copy".split()
)


@per_line
def _terms(text: str) -> frozenset[str]:
    """The stemmed words of `text`, without stop words.

    Cached, because a brief asks this of every line of the corpus on every call,
    and most of what it asks is the same text: every line under one heading in
    one file shares its heading-and-path string. At 25,000 claims this was 1.8 s
    of a 5.5 s brief. A pure function of a string, so a cached answer can never
    be stale; frozen, so no caller can change it for the next one.
    """
    return frozenset(
        stem(word)
        for word in (word.lower() for word in PLAIN_WORD.findall(composed(text or "")))
        if word not in _STOP and (len(word) > 1 or word.isdigit())
    )


#: The most of a task that is compared by its meaning. The model reads less than this.
ABOUT = 2000
#: How much the shared words count beside a likeness of up to 1, and what a line has to
#: score to be about the task: this alone, or less when it also shares a word with it.
WORDS, ALIKE, ALIKE_WITH_A_WORD = 0.2, 0.30, 0.20


def ranked_by(
    task: str, entries: list[dict[str, Any]], likeness: dict[str, float] | None
) -> list[tuple[bool, float]]:
    """For each entry, whether the task is about it, and how much.

    `likeness` is what `current` says when the task went with the request: how close the
    embedding model puts each claim to it. "Help someone who erased their workspace" and
    "Deleted workspaces can be restored" share one word, and so does every other line
    about a workspace. Without a model the shared words decide alone.
    """
    shared = _scores(task, entries)
    if not likeness:
        return [(score > 0, score) for score in shared]
    most = max(shared, default=0.0) or 1.0
    ranked = []
    for entry, score in zip(entries, shared):
        alike = max((likeness.get(claim_id, 0.0) for claim_id in entry["ids"]), default=0.0)
        about = alike >= ALIKE or (score > 0 and alike >= ALIKE_WITH_A_WORD)
        ranked.append((about, alike + WORDS * score / most))
    return ranked


def _scores(task: str, entries: list[dict[str, Any]]) -> list[float]:
    """How much each entry has to do with the task: shared words, rare ones count more.

    An entry is its sentence, its heading and its path, so "Instagram" in the
    task finds the Instagram row of a channel table and every line of a file
    under `channels/instagram`. Lexical on purpose: it needs no model, runs
    where the brief is rendered, and is the same on every machine.
    """
    wanted = _terms(task)
    if not wanted or not entries:
        return [0.0] * len(entries)
    own = [_terms(entry["sentence"]) for entry in entries]
    around = [_terms(f'{entry["heading"] or ""} {" ".join(entry["paths"])}') for entry in entries]
    bags = [mine | context for mine, context in zip(own, around)]
    frequency = {term: sum(1 for bag in bags if term in bag) for term in wanted}
    total = len(bags)
    weight = {term: math.log(1 + total / count) for term, count in frequency.items() if count}
    # A word the line says counts in full; a word only its heading or file name
    # says counts half. Otherwise every line of `voice.md` ties with the one
    # line that says what the voice is.
    return [
        sum(
            weight[term] * (1.0 if term in mine else 0.5) for term in wanted & bag if term in weight
        )
        for mine, bag in zip(own, bags)
    ]


# ------------------------------------------------------------------ subjects

#: A heading that reads as a name: every word capitalized ("Assam Gold",
#: "Instagram", "WhatsApp"), at most four words.
_NAME = re.compile(r"^[A-Z0-9][\w'&.-]*(?: [A-Z0-9][\w'&.-]*){0,3}$")
#: A capitalized word that does not start a sentence, a quote or a label.
_MID_CAPITAL = re.compile(r"(?<![.!?:\"“(]\s)(?<!^)\b[A-Z][a-z]+[A-Z]?\w*")


def _sections(heading: str | None) -> list[str]:
    """A heading path's sections below the document's title."""
    parts = [part.strip() for part in (heading or "").split(" > ") if part.strip()]
    return parts[1:] if len(parts) > 1 else []


def _subjects(entries: list[dict[str, Any]]) -> dict[str, set[str]]:
    """The named things a corpus has sections about, as each name's terms.

    A subject is a section heading that is a name ("Instagram", "Assam Gold")
    and that the corpus also writes as a name inside a sentence ("never tag a
    competitor on Instagram", "steep Assam Gold for 4 minutes"). That second
    test is what keeps "Punctuation" and "Shipping" from being subjects: a
    section about a topic is not a thing a task is written for. A language
    ("Indian English") or a brand named in a rule is not a section, so a rule
    that names it stays a rule for every task.
    """
    capitalized = {
        match.group(0).lower()
        for entry in entries
        for match in _MID_CAPITAL.finditer(entry["sentence"])
    }
    names: dict[str, set[str]] = {}
    for entry in entries:
        for section in _sections(entry["heading"]):
            if _NAME.match(section) and any(
                word.lower() in capitalized for word in section.split()
            ):
                names.setdefault(section.lower(), _terms(section))
    if names:
        names.update(_entries_beside(entries, names))
    return names


def _entries_beside(
    entries: list[dict[str, Any]], names: dict[str, set[str]]
) -> dict[str, set[str]]:
    """Sections beside a subject that are entries of the same list.

    "Perks" and "Max" are two plans, and only "Max" happens to be named inside a
    sentence. So Perks' "Includes one bag of coffee" printed without its name, beside
    Max's lines. A section counts when it has the same parent as a subject and a line
    that follows one of the subject's: the same field ("Price: ..."), or most of the
    same words. "Voice" beside "Instagram" has neither, and stays a topic.
    """
    under: dict[tuple[str, ...], dict[str, list[str]]] = {}
    for entry in entries:
        parts = [part.strip() for part in (entry["heading"] or "").split(" > ") if part.strip()]
        if len(parts) > 1 and _NAME.match(parts[-1]):
            under.setdefault(tuple(parts[:-1]), {}).setdefault(parts[-1], []).append(
                entry["sentence"]
            )
    found: dict[str, set[str]] = {}
    for sections in under.values():
        known = [
            line for name, lines in sections.items() if name.lower() in names for line in lines
        ]
        if not known:
            continue
        for name, lines in sections.items():
            if name.lower() not in names and any(
                _alike(line, other) for line in lines[:40] for other in known[:200]
            ):
                found[name.lower()] = _terms(name)
    return found


def _alike(left: str, right: str) -> bool:
    """Whether two lines say the same kind of thing about two things."""
    if is_rule(left) or is_rule(right):
        return False
    field, other = _FIELD.match(left), _FIELD.match(right)
    if field and other:
        return field.group(0).lower() == other.group(0).lower()
    # "One bag" and "two bags": the numbers differ, and so do the plurals.
    mine, theirs = (
        {word.rstrip("s") for word in _terms(line) if not word.isdigit()} for line in (left, right)
    )
    shared = mine & theirs
    return len(shared) >= 3 and len(shared) * 2 >= len(mine | theirs)


def _about(entry: dict[str, Any], subjects: dict[str, set[str]]) -> set[str]:
    """The subjects a line is about: named in its sentence or its section."""
    bag = _terms(f'{entry["sentence"]} {entry["heading"] or ""}')
    return {name for name, terms in subjects.items() if terms and terms <= bag}


# ----------------------------------------------------------------- rendering


def _label(path: str) -> str:
    """What a group of lines is headed with: the document, or "Saved decisions".

    A remembered statement lives in a generated file whose name is a hash. It
    is about eighty characters the model cannot use, so its lines are grouped
    under one plain label, with the scope it was filed under when it has one.
    """
    parts = path.split("/")
    if len(parts) >= 2 and parts[-2] == "memory":
        scope = "/".join(parts[:-2])
        return f"{SAVED} ({scope})" if scope else SAVED
    return path or "(no source)"


def _expired(claim: Any, now: datetime) -> bool:
    until = _get(claim, "valid_until")
    if until is None:
        return False
    if isinstance(until, str):
        try:
            until = datetime.fromisoformat(until.replace("Z", "+00:00"))
        except ValueError:
            return False
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return until <= now


#: A line that is a label and a value: "Price: Rs 520 for a 250 g tin."
_FIELD = re.compile(r"^[\w][\w '&-]{0,30}: ")


def _shown(entry: dict[str, Any], subjects: dict[str, set[str]]) -> str:
    """A line as printed: with its section's name when the line leaves it out.

    "Price: Rs 520 for a 250 g tin." under "Assam Gold" is a price for nothing
    once it is out of its document; printed as "Assam Gold: Price: Rs 520 for
    a 250 g tin." it is a price for something. The section is added only when
    it is a name, the line does not already say it, and the line is a field or
    the section is a subject (`_subjects`): "Facts" before every fact is noise.
    """
    sections = _sections(entry["heading"])
    sentence = entry["sentence"]
    if not sections or not _NAME.match(sections[-1]):
        return sentence
    section = sections[-1]
    if _terms(section) <= _terms(sentence):
        return sentence
    if section.lower() not in subjects and not _FIELD.match(sentence):
        return sentence
    return f"{section}: {sentence}"


#: What the model is told about lines printed apart (`Brief.disagreements`).
DISAGREE = (
    "These lines come from different documents and may disagree. Do not choose "
    "between them; where the task depends on one, leave that point out:"
)

_CHANNEL_WORD = re.compile(
    r"\b(instagram|linkedin|whatsapp|facebook|twitter|tiktok|youtube|threads|emails?"
    r"|newsletters?|blogs?|sms|websites?)\b",
    re.IGNORECASE,
)


def _channels(text: str) -> set[str]:
    return {match.group(1).lower().rstrip("s") for match in _CHANNEL_WORD.finditer(text)}


def _values_by_kind(text: str) -> dict[str, set[str]]:
    from verilore.check import _tallies, _values

    found: dict[str, set[str]] = {}
    counts = [tally for tally in _tallies(text) if tally[0].startswith("count:")]
    for kind, value, _exact in [*_values(text), *counts]:
        found.setdefault(kind, set()).add(value)
    return found


def _disagree(left: dict[str, Any], right: dict[str, Any], reasons: Iterable[str]) -> bool:
    """Whether a pair `likely_pairs` flagged states a difference a model must not
    resolve: two values of one kind for the same thing ("Rs 1499" and "Rs
    1299"), or nearly the same line with "not" in one and not the other.

    Narrower than `review`, which is for a person. Not a disagreement here:
    lines flagged only for sharing their words (a rule written twice), the same
    verb with different details ("Mention the estate name", "Mention the
    price": words cannot tell those from "Use Indian English spelling" and "Use
    American spelling", so both stay with `review`), lines whose other values
    differ too (a 250 g tin and a 100 g tin are two things), a line that only
    says less than the other, and lines about two channels or two named things.
    """
    reasons = tuple(reasons)
    channels = _channels(left["sentence"]), _channels(right["sentence"])
    if channels[0] and channels[1] and not channels[0] & channels[1]:
        return False
    if left["about"] and right["about"] and not left["about"] & right["about"]:
        return False
    for one, other in ((left, right), (right, left)):
        if one["shown"] != one["sentence"]:
            # Its section names what it is about; the other line must say it too.
            section = _sections(one["heading"])[-1]
            if not _terms(section) <= _terms(other["shown"]):
                return False
    # One kind of value differs, and every other kind both state is the same.
    mine, theirs = _values_by_kind(left["sentence"]), _values_by_kind(right["sentence"])
    shared = [kind for kind in mine if kind in theirs]
    differing = [kind for kind in shared if mine[kind] - theirs[kind] and theirs[kind] - mine[kind]]
    same = [kind for kind in shared if mine[kind] == theirs[kind]]
    differ = len(differing) == 1 and len(same) == len(shared) - 1
    if differ and any(r.startswith("different numbers") for r in reasons):
        return True
    nearly = any(r == "nearly the same words" for r in reasons)
    return any(r.startswith("one says") for r in reasons) and (nearly or differ)


def _within(lines: list[str], room: int, size) -> list[str]:
    """The disagreements that fit in `room`, and a line counting the rest.

    They come before any approved line is chosen, so without a limit of their
    own enough of them leave no room for a single rule. `lines` is a blank line,
    the heading and one line per disagreement. The last line says the statements
    are missing, because a disputed line is printed nowhere else.
    """
    if size("\n".join(lines)) <= room:
        return lines
    disagreements = lines[2:]

    def shortened(count: int) -> list[str]:
        left = len(disagreements) - count
        return [
            *lines[: 2 + count],
            f"- {left} {'more ' if count else ''}disagreement{'s' if left != 1 else ''} "
            "left out for length. "
            "What they are about is not in this brief.",
        ]

    count = 0
    while count + 1 < len(disagreements) and size("\n".join(shortened(count + 1))) <= room:
        count += 1
    return shortened(count)


def brief_of(ask, task: str | None, **options: Any) -> Brief:
    """The brief of what `ask` returns, asked again about the task if it did not all fit.

    `ask(about)` returns a `current` response. Saying how close each line is to the task
    takes the embedding model, and a brief that carries every line has no use for it.
    """
    made = render_brief(ask(""), task=task, **options)
    if not task or not task.strip() or not made.omitted:
        return made
    return render_brief(ask(task[:ABOUT]), task=task, **options)


def _and(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else names[0]


def render_brief(
    response: Any,
    *,
    path_prefix: str | Iterable[str] | None = None,
    max_chars: int | None = None,
    max_tokens: int | None = None,
    task: str | None = None,
    must: str | Iterable[str] | None = None,
    now: datetime | None = None,
) -> Brief:
    """Render a `current` response (the model, or its JSON as a dict) as a brief.

    `path_prefix` is only named in the header. Scoping already happened in the
    request that produced `response`; passing a different value here changes
    the label, not the contents.

    Lines are grouped under the document they come from, in the order the
    response lists them. The same sentence held by two documents is one line.
    The size limit is `max_chars` (6,000 by default) or `max_tokens`, an
    estimate (see `approx_tokens`); give one, not both. When the limit is
    reached the lines left out are counted and the last line says so: a brief
    never ends mid-sentence, and it never drops lines silently.

    What is kept when not everything fits: every line under a path in `must`
    first; then, with a `task`, the lines most related to it, with a sixth of
    the room kept for rules (`is_rule`) that hold for any task; then the other
    rules, and the rest in document order. Each line in that order is kept if it still
    fits, so a short line after a long one that did not fit is still kept. A
    line under `must` that does not fit is counted in `omitted_must`, and the
    last line says so. A line whose `valid_until` has passed is left out and
    counted in `expired`.

    Two kept lines from different documents that state a difference (see
    `_disagree`) are printed apart, under a line telling the model not to
    choose between them (`disagreements`). When only one of them is under
    `must`, that one holds: the other is left out and counted in `overruled`.
    """
    if max_chars is not None and max_tokens is not None:
        raise ValueError("give max_chars or max_tokens, not both")
    if max_tokens is not None:
        limit = int(max_tokens)
        floor = math.ceil(MIN_MAX_CHARS / 4)
        if limit < floor:
            raise ValueError(f"max_tokens must be at least {floor}")
        size = approx_tokens
    else:
        limit = DEFAULT_MAX_CHARS if max_chars is None else int(max_chars)
        if limit < MIN_MAX_CHARS:
            raise ValueError(f"max_chars must be at least {MIN_MAX_CHARS}")
        size = len

    corpus = str(_get(response, "corpus", ""))
    scope = _scope(path_prefix)
    always = _scope(must)
    moment = now or datetime.now(timezone.utc)
    conflicts = list(_get(response, "conflicts", []) or [])
    disputed = {_get(claim, "id") for group in conflicts for claim in _get(group, "claims", [])}
    withheld = {
        str(state): int(count)
        for state, count in sorted((_get(response, "withheld_counts", None) or {}).items())
        if count
    }
    headings: dict[str, str] = {}
    for evidence in _get(response, "evidence", []) or []:
        heading = _get(evidence, "heading")
        if heading:
            headings.setdefault(str(_get(evidence, "claim_id")), str(heading))

    # "The tool ships as a Node bundle" was so when the team decided to rewrite it, and is
    # not to be followed now. Only in a record that has a section for what it decided.
    from verilore.api.services.markdown_claims import (
        is_before_a_decision,
        is_decided_heading,
        is_own_status,
    )

    records = {
        str(_get(one, "path", ""))
        for one in _get(response, "evidence", []) or []
        if is_decided_heading(_get(one, "heading"))
    }
    background = 0

    # One entry per distinct sentence, in first-seen order.
    entries: list[dict[str, Any]] = []
    by_sentence: dict[str, dict[str, Any]] = {}
    # The service leaves out what had expired when it answered and counts it;
    # anything that expired between then and now is counted here.
    expired = int(_get(response, "expired_count", 0) or 0)
    for claim in _get(response, "current_memories", []) or []:
        claim_id = str(_get(claim, "id"))
        if claim_id in disputed:
            continue
        sentence = _one_line(_get(claim, "claim", ""))
        if not sentence:
            continue
        if _expired(claim, moment):
            expired += 1
            continue
        path = str(_get(claim, "path", ""))
        if path in records and not _under(path, always):
            heading = headings.get(claim_id)
            if is_own_status(sentence):
                continue
            if is_before_a_decision(heading) and not is_rule(sentence, heading):
                background += 1
                continue
        entry = by_sentence.get(sentence)
        if entry is None:
            entry = by_sentence[sentence] = {
                "sentence": sentence,
                "paths": [],
                "ids": [],
                "heading": headings.get(claim_id),
                "position": len(entries),
            }
            entries.append(entry)
        if path and path not in entry["paths"]:
            entry["paths"].append(path)
        entry["ids"].append(claim_id)

    # "Accepted; the choice of model is superseded by 0014": the record holds, and a line of
    # it may not. Which one, the reader can see beside the other document's lines.
    later: dict[str, list[str]] = {}
    for one in _get(response, "changed_later", None) or []:
        names = later.setdefault(_label(str(_get(one, "path"))), [])
        names.append(str(_get(one, "by")).rsplit("/", 1)[-1])

    subjects = _subjects(entries)
    for entry in entries:
        entry["label"] = _label(entry["paths"][0] if entry["paths"] else "")
        entry["must"] = any(_under(path, always) for path in entry["paths"])
        entry["rule"] = is_rule(entry["sentence"], entry["heading"]) or entry["must"]
        entry["about"] = _about(entry, subjects)
        entry["shown"] = _shown(entry, subjects)

    where = f', scope {" + ".join(scope)}' if scope else ""
    header = [
        f'Approved memory for "{corpus}"{where}.',
        "Every line below is current and approved. Do not contradict these lines.",
    ]
    # The order lines are offered room in. Not the order they are printed in.
    if task:
        relevance = ranked_by(task, entries, _get(response, "likeness", None))
        named = {name for name, terms in subjects.items() if terms and terms <= _terms(task)}

        def rank(entry: dict[str, Any]) -> tuple:
            """Lines under `must`; then lines the task is about, most related
            first; then rules that hold for any task (some of them come sooner,
            see `RULES_SHARE`); then the rest. A rule
            about another named thing ("never tag a competitor on Instagram",
            for an email) is "the rest": it cannot be broken by this task."""
            related, score = relevance[entry["position"]]
            elsewhere = bool(entry["about"]) and not entry["about"] & named
            if entry["must"]:
                band = 0
            elif related and not elsewhere:
                band = 1
            elif entry["rule"] and not elsewhere:
                band = 2
            else:
                band = 3
            return (band, -score, not entry["rule"], entry["position"])

        ranked = sorted((rank(entry), entry["position"]) for entry in entries)
        required = [entries[at] for order, at in ranked if order[0] == 0]
        room = (limit - size("\n".join(header))) // RULES_SHARE
        sooner, others = [], []
        for order, at in ranked[len(required) :]:
            need = size(entries[at]["shown"]) + 3 if order[0] == 2 else 0
            if need and need <= room:
                room -= need
                sooner.append(entries[at])
            else:
                others.append(entries[at])
        offered = [*required, *sooner, *others]
    else:
        offered = sorted(
            entries, key=lambda entry: (not entry["must"], not entry["rule"], entry["position"])
        )

    conflict_lines: list[str] = []
    if conflicts:
        conflict_lines = ["", "Sources disagree on these. Do not pick a side; say they disagree:"]
        for group in conflicts:
            sides = "  |  ".join(
                f'{_one_line(_get(claim, "claim", ""))} [{_get(claim, "path", "")}]'
                for claim in _get(group, "claims", [])
            )
            conflict_lines.append(f"- {sides}")
        conflict_lines = _within(conflict_lines, limit // 2, size)

    total = sum(len(entry["ids"]) for entry in entries)
    total_rules = sum(len(entry["ids"]) for entry in entries if entry["rule"])
    total_must = sum(len(entry["ids"]) for entry in entries if entry["must"])

    def counted(kept: list[dict[str, Any]]) -> tuple[int, int, int]:
        """How many claims, rules and claims under `must` the kept lines carry."""
        return (
            sum(len(entry["ids"]) for entry in kept),
            sum(len(entry["ids"]) for entry in kept if entry["rule"]),
            sum(len(entry["ids"]) for entry in kept if entry["must"]),
        )

    def closing(
        kept_claims: int,
        kept_rules: int,
        kept_must: int,
        overruled: tuple[int, int, int] = (0, 0, 0),
    ) -> list[str]:
        """The last line. `overruled` is the claims, rules and claims under
        `must` left out for disagreeing with a line under `must`."""
        omitted = total - kept_claims - overruled[0]
        parts = []
        if withheld or expired or background or overruled[0]:
            held = [f"{count} {state.replace('_', ' ')}" for state, count in withheld.items()]
            if expired:
                held.append(f"{expired} expired")
            if background:
                held.append(f"{background} on how things stood before a decision")
            if overruled[0]:
                held.append(f"{overruled[0]} that may disagree with a line marked must")
            parts.append(f'Not included: {", ".join(held)}.')
        if omitted:
            rules = total_rules - kept_rules - overruled[1]
            which = f", {rules} of them rules" if rules else ""
            required = total_must - kept_must - overruled[2]
            if required:
                which += f", including {required} marked must"
            parts.append(f"Left out for length: {omitted} more approved lines{which}.")
        return ["", " ".join(parts)] if parts else []

    def footer(kept: list[dict[str, Any]]) -> list[str]:
        return closing(*counted(kept))

    def body(kept: list[dict[str, Any]]) -> list[str]:
        """The kept lines under their documents, both in the response's own order."""
        groups: dict[str, list[dict[str, Any]]] = {}
        for entry in sorted(kept, key=lambda entry: entry["position"]):
            groups.setdefault(entry["label"], []).append(entry)
        lines: list[str] = []
        for label, members in groups.items():
            since = later.get(label)
            lines += ["", label]
            lines += [f"(a part of it was changed later by {_and(since)})"] if since else []
            lines += [f'- {entry["shown"]}' for entry in members]
        return lines

    def render(
        kept: list[dict[str, Any]],
        apart: list[tuple[dict[str, Any], dict[str, Any]]] = (),
        overruled: list[dict[str, Any]] = (),
    ) -> str:
        moved = {id(entry) for pair in apart for entry in pair}
        lines = body([entry for entry in kept if id(entry) not in moved])
        block: list[str] = []
        if apart:
            block = ["", DISAGREE]
            block += [
                f'- {a["shown"]} [{a["label"]}]  |  {b["shown"]} [{b["label"]}]' for a, b in apart
            ]
        if not lines and not conflict_lines and not block:
            lines = ["", "(no approved memory in this scope)"]
        end = closing(*counted(kept), counted(overruled)) if overruled else footer(kept)
        return "\n".join(header + lines + conflict_lines + block + end)

    def without_footer(kept: list[dict[str, Any]]) -> str:
        return "\n".join(header + body(kept) + conflict_lines)

    # Every line in `offered` order is kept if it still fits: one that does not
    # fit is passed over, not the end of the brief. Rendering a candidate costs
    # the size of what is kept, so a line that cannot fit is passed over without
    # it: the text it would join is at least what is kept, footer aside, plus
    # its own line. That line is at least a quarter of its characters in tokens
    # (less one, as `approx_tokens` rounds each part up), and all of them in
    # characters; counting is left to the render that decides.
    if size is len:
        cost = [len(entry["shown"]) + 3 for entry in offered]
    else:
        cost = [(len(entry["shown"]) + 3 + 3) // 4 - 1 for entry in offered]
    cheapest_after = [0] * (len(offered) + 1)
    cheapest_after[len(offered)] = limit + 1
    for index in range(len(offered) - 1, -1, -1):
        cheapest_after[index] = min(cost[index], cheapest_after[index + 1])
    kept: list[dict[str, Any]] = []
    floor = size(without_footer(kept))
    claims_kept = rules_kept = must_kept = 0
    for index, entry in enumerate(offered):
        if floor + cheapest_after[index] > limit:
            break
        if floor + cost[index] > limit:
            continue
        ids = len(entry["ids"])
        after = (
            claims_kept + ids,
            rules_kept + (ids if entry["rule"] else 0),
            must_kept + (ids if entry["must"] else 0),
        )
        # The footer it would end with is known without rendering anything.
        if floor + cost[index] + size("\n".join(closing(*after))) - 1 > limit:
            continue
        if size(render(kept + [entry])) > limit:
            continue
        kept.append(entry)
        floor = size(without_footer(kept))
        claims_kept, rules_kept, must_kept = after

    # Pairs among the kept lines that state a difference. A line under `must`
    # holds against one that is not: that one is left out. Any other pair is
    # printed apart. Both cost room, so the lowest-ranked kept lines give way
    # until the text fits again.
    from verilore.review import likely_pairs

    rank = {id(entry): index for index, entry in enumerate(offered)}

    def pairs_in(chosen: list[dict[str, Any]]) -> list[tuple[Any, dict, dict]]:
        first = {entry["ids"][0]: entry for entry in chosen}
        found, _settled = likely_pairs(
            {"id": entry["ids"][0], "claim": entry["sentence"], "path": path}
            for entry in chosen
            for path in entry["paths"][:1]
        )
        return [(pair, first[pair.left["id"]], first[pair.right["id"]]) for pair in found]

    def settle(chosen: list[dict[str, Any]]):
        overruled: list[dict[str, Any]] = []
        found = pairs_in(chosen)
        for _pair, a, b in found:
            if a["must"] != b["must"] and _disagree(a, b, _pair.reasons):
                loser = b if a["must"] else a
                if loser not in overruled:
                    overruled.append(loser)
        served = [entry for entry in chosen if entry not in overruled]
        if overruled:
            found = pairs_in(served)
        apart = [
            (pair, a, b)
            for pair, a, b in found
            if a["must"] == b["must"] and _disagree(a, b, pair.reasons)
        ]
        return served, apart, overruled, found

    def fits(settled) -> bool:
        served, apart, overruled, _found = settled
        if not served:
            return True
        return size(render(served, [(a, b) for _p, a, b in apart], overruled)) <= limit

    # How many lines give way is searched for, not counted up to: each try finds the
    # pairs of what is left again, and a hundred similar lines took a hundred tries.
    kept.sort(key=lambda entry: rank[id(entry)])
    settled = settle(kept)
    if not fits(settled):
        too_many, enough = len(kept), 0
        settled = settle([])
        while too_many - enough > 1:
            middle = (too_many + enough) // 2
            tried = settle(kept[:middle])
            if fits(tried):
                enough, settled = middle, tried
            else:
                too_many = middle
        # A dropped line can put two others side by side again, so a few more lines
        # can fit where one more did not.
        for more in range(enough + 5, enough + 1, -1):
            if more < len(kept) and fits(tried := settle(kept[:more])):
                enough, settled = more, tried
                break
        del kept[enough:]
    served, apart, overruled, found = settled

    moved = {id(entry) for _pair, a, b in apart for entry in (a, b)}
    printed = sorted(
        (entry for entry in served if id(entry) not in moved), key=lambda entry: entry["position"]
    )
    order: dict[str, list[dict[str, Any]]] = {}
    for entry in printed:
        order.setdefault(entry["label"], []).append(entry)
    kept_ids = [
        claim_id for members in order.values() for entry in members for claim_id in entry["ids"]
    ]
    for _pair, a, b in apart:
        kept_ids += [claim_id for claim_id in a["ids"] + b["ids"] if claim_id not in kept_ids]
    pairs = [pair for pair, _a, _b in found]
    gone = counted(overruled)
    return Brief(
        text=render(served, [(a, b) for _p, a, b in apart], overruled),
        corpus=corpus,
        scope=scope,
        claim_ids=tuple(kept_ids),
        omitted=total - len(kept_ids) - gone[0],
        omitted_rules=total_rules - sum(len(e["ids"]) for e in served if e["rule"]) - gone[1],
        omitted_must=total_must - sum(len(e["ids"]) for e in served if e["must"]) - gone[2],
        withheld=withheld,
        conflicts=len(conflicts),
        expired=expired,
        task=task or None,
        possible_conflicts=tuple(pairs),
        disagreements=tuple(pair for pair, _a, _b in apart),
        overruled=gone[0],
    )
