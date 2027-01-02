# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Check a draft against approved memory: a draft in, the rules it breaks out.

A brief controls what a model is given. Nothing controlled what it wrote. A
reviewer at Team 052 reads every generated post against the brand kit by eye;
this does the part a machine can do exactly, and nothing more:

* **Banned words.** An approved rule that says `Never use the word "premium"`,
  `Do not say "cheap"` or `Avoid "world-class"` names text the draft must not
  contain. So do rules about emojis, exclamation marks and hashtags.
* **Numbers that disagree.** An approved fact with a price, a weight, a
  percentage, a duration or a date ("The gift box costs Rs 1,499.") and a
  sentence of the draft about the same thing with a different value of the
  same kind ("Gift box, now Rs 999") is a finding.
* **Counts that disagree.** "Retried 3 times" where an approved line about the
  same thing says 8 times.
* **Values past a limit.** "Do not promise delivery in under 48 hours" allows
  48 hours or more; a draft that says "delivered in 24 hours" is a finding.

A number about something approved lines cover that none of these could settle is
listed with the nearest approved line, so a clean result never hides it.

Every finding names the claim it breaks, by id, with the quote from the draft,
so a reviewer can see why and an app can link to the source. Tone, voice and
whether a claim is implied are judgement, and are left to the reviewer: a
check that guesses would be ignored after its first wrong flag.

Standard library only, like `verilore.brief`. Feed it the JSON of a `current`
response, or use `vl.memory.check(draft, ...)`.
"""

from __future__ import annotations

import math
import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, Iterable

from verilore.memo import per_line
from verilore.moments import moments
from verilore.review import about_the_document, own_fields
from verilore.words import (
    INDIC_STOPWORDS,
    LETTERS,
    NOT_AFTER_WORD,
    NOT_BEFORE_WORD,
    composed,
    stem,
)

__all__ = [
    "Bound",
    "Finding",
    "Check",
    "bound_rule",
    "channel_limits",
    "channel_minimums",
    "check_draft",
    "fallback_channel",
    "render_check",
    "render_feedback",
]


@dataclass(frozen=True)
class Finding:
    """One way a draft breaks one approved claim."""

    #: "banned", "replaced" (states what a newer approved line replaced),
    #: "number" (differs from an approved value), "bound" (past a
    #: limit a rule sets, such as "under 48 hours"), "unsupported" (a price,
    #: percentage or date no approved line states) or "limit" (longer, or with
    #: more hashtags or emojis, than the channel allows).
    kind: str
    claim_id: str
    claim: str
    path: str
    #: What in the draft broke it, quoted exactly.
    quote: str
    #: One sentence a reviewer can act on.
    detail: str
    #: Other documents that state the same rule, word for word. A kit synced as
    #: Word and as PDF states every rule twice; the draft broke it once.
    also: tuple[str, ...] = ()
    #: For a "number" finding, the value approved memory states, as written
    #: there; for "bound", what the rule allows ("48 hours or more").
    expected: str = ""
    #: Where `quote` is in the draft, as character offsets: `draft[start:end] ==
    #: quote`, so a UI can underline the exact words. The occurrence the finding
    #: is about, not merely the first: a value written twice is underlined where
    #: it is wrong. None when the quote is not text of the draft (a channel limit
    #: quotes a count, "312 characters").
    start: int | None = None
    end: int | None = None
    #: The part of the draft the finding was read from, to place `quote` in it.
    near: str = field(default="", compare=False, repr=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "claim_id": self.claim_id,
            "claim": self.claim,
            "path": self.path,
            "quote": self.quote,
            "detail": self.detail,
            "also": list(self.also),
            "expected": self.expected,
            "start": self.start,
            "end": self.end,
        }


def _with_span(draft: str, finding: Finding) -> Finding:
    """The finding with `start` and `end` set, where its quote is text of the draft."""
    quote = finding.quote
    if not quote:
        return finding
    near = finding.near or draft
    at = draft.find(near)
    while at >= 0:
        inside = near.find(quote)
        if inside >= 0:
            return replace(finding, start=at + inside, end=at + inside + len(quote))
        at = draft.find(near, at + 1)
    if draft.count(quote) == 1:
        at = draft.find(quote)
        return replace(finding, start=at, end=at + len(quote))
    return finding


@dataclass(frozen=True)
class Check:
    """The findings for one draft, and what was checked."""

    corpus: str
    findings: tuple[Finding, ...] = ()
    #: Approved claims the draft was checked against.
    checked: int = 0
    #: Rules that name banned text, among those claims.
    banned_rules: int = 0
    #: Whether prices, percentages and dates were required to be in memory.
    unsupported_checked: bool = False
    #: Approved rules no exact check can test ("Never claim health benefits"),
    #: as `{"id", "claim", "path"}`: a clean result says nothing about them.
    #: Rules for another channel than `channel` are not among them.
    untested: tuple[dict[str, str], ...] = ()
    #: The channel whose rules were applied when `channel` is not listed and a
    #: rule says which to follow instead ("When a channel is not listed here,
    #: follow the email rules"); empty otherwise.
    rules_from: str = ""
    #: The numbers in the draft about something approved lines cover that were
    #: neither found right nor wrong, each with the approved line nearest to it:
    #: `{"quote", "statement", "start", "end", "claim_id", "claim", "path"}`.
    not_compared: tuple[dict[str, Any], ...] = ()
    #: The numbers in the draft that one approved line states and another contradicts:
    #: `{"quote", "statement", "start", "end", "sides": [{"id", "claim", "path"}, ...]}`,
    #: the side the draft took first. Nobody has said which is right, so they are
    #: neither a finding nor a clean result.
    disputed: tuple[dict[str, Any], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.findings

    def as_dict(self) -> dict[str, Any]:
        return {
            "corpus": self.corpus,
            "ok": self.ok,
            "checked": self.checked,
            "banned_rules": self.banned_rules,
            "unsupported_checked": self.unsupported_checked,
            "findings": [finding.as_dict() for finding in self.findings],
            "needs_review": list(self.untested),
            "rules_from": self.rules_from,
            "not_compared": [dict(item) for item in self.not_compared],
            "disputed": [dict(item) for item in self.disputed],
        }


def _get(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


# ------------------------------------------------------------- banned text

_QUOTED = re.compile(r"[\"“”'‘’`]([^\"“”'‘’`]{1,60})[\"“”'‘’`]")
#: An instruction not to use something. The rest of the sentence names it.
_PROHIBITION = re.compile(
    r"(?<![\w'])(?:never|do not|don['’]t|must not|should not|avoid|no|retire|"
    r"stop\s+(?:using|saying|writing))\s+"
    r"(?:(?:use|say|write|include|mention|call\s+\w+)\s+)?",
    re.IGNORECASE,
)
#: "Retire overused puns, such as Eggcellent and Hey presto": the examples a
#: rule names without quotes, each starting with a capital.
_SUCH_AS = re.compile(r"\b(?:such as|like|including|e\.g\.,?)\s+(.+)$", re.IGNORECASE)
#: A list after "such as" names words to avoid only when the rule is about
#: words. "Never target vulnerable audiences, such as NHS patients" and
#: "Retire legacy campaigns, such as Summer Sale 2025" name people and
#: campaigns, and banned them (Team 052, v0.12.1); "Retire clichés, such as
#: leverage, synergy and game-changer" names words in lower case, and banned
#: nothing.
_ABOUT_WORDS = re.compile(
    r"\b(?:words?|phrases?|terms?|clich[eé]s?|buzzwords?|jargon|slang|puns?|fillers?|"
    r"expressions?|superlatives?|language|copy|idioms?|contractions?|metaphors?)\b",
    re.IGNORECASE,
)
#: Where the list ends and the rest of the rule begins: "..., such as leverage
#: and synergy, in customer emails".
_LIST_END = re.compile(
    r",\s+(?=(?:in|from|on|for|across|when|unless|except|because|or\s+any)\b)|[.;:—–]\s|"
    r"[.;:—–]$|\s+-\s+",
    re.IGNORECASE,
)
#: A list of names to keep out of copy: "Do not mention competitors such as Revolut
#: or Starling". The rule speaks of saying (`_UTTERANCE`) and of a kind of
#: organisation (`_ENTITIES`) before "such as"; both are needed. "Never target
#: vulnerable audiences, such as NHS patients" says neither and bans nothing.
_UTTERANCE = re.compile(
    r"\b(?:mention|mentions|mentioning|name|names|naming|compare|comparing|reference|"
    r"referencing|cite|citing|promote|promoting|endorse|endorsing|praise|praising|"
    r"tag|tagging)\b",
    re.IGNORECASE,
)
_ENTITIES = re.compile(
    r"\b(?:competitors?|rivals?|brands?|companies|company|banks?|providers?|vendors?|"
    r"retailers?|apps?|platforms?|products?|airlines?|chains?|labels?|partners?|suppliers?|"
    r"agencies|agency|stores?|marketplaces?)\b",
    re.IGNORECASE,
)
#: Where a name in such a list ends: "Globex in paid social ads" is Globex.
_NAME_END = re.compile(
    r"\s+(?:in|on|for|across|within|when|unless|except|by|at|to|from|anywhere|ever)\b.*$",
    re.IGNORECASE,
)
#: What starts a description rather than an example: "such as those about eggs".
_NOT_AN_EXAMPLE = frozenset(
    "those these the a an any anything something ones that which words phrases terms".split()
)
_LIST_SPLIT = re.compile(r",\s*|\s+(?:and|or)\s+")
#: Where a ban turns to what to write instead: "Do not use 'click'; use
#: 'select'", "Never say "cheap" - say "affordable"", "... rather than ...".
_INSTEAD = re.compile(
    r"(?:[;:,.]|\s[-–—])\s*(?:and\s+|but\s+)?(?:instead\s*,?\s*)?"
    r"(?:use|say|write|try|prefer|choose|go\s+with)\b|\s(?:instead\s+of|rather\s+than)\b",
    re.IGNORECASE,
)
#: "Write email, not e-mail", "Write prices as Rs 520, never as ₹520.00 or INR
#: 520": the right form, then the wrong ones.
_NOT_THIS = re.compile(
    r"^(?:always\s+)?(?:write|use|say|spell)\b(?P<right>.+?),?\s+(?:not|never)\s+"
    r"(?:as\s+|use\s+|write\s+)?(?P<wrong>.+?)\s*[.;!]?$",
    re.IGNORECASE,
)
_CURRENCY = re.compile(r"(?<![\w])(rs\.?|inr|usd|eur|gbp|₹|\$|€|£)\s?\d", re.IGNORECASE)
#: "Never more than one exclamation point at a time", "No double exclamation marks".
_EXCLAMATION_RUN = re.compile(
    r"(?:more than one|two|double|multiple|repeated)\s+exclamation\s+(?:marks?|points?)"
    r"(?:\s+(?:at a time|in a row|together))?",
    re.IGNORECASE,
)
_RUN_WORDS = re.compile(r"\b(?:at a time|in a row|together|double|repeated)\b", re.IGNORECASE)
#: "the wand emoji": an emoji named in words.
_NAMED_EMOJI = re.compile(r"^(?:the\s+|an?\s+)?([a-z][a-z -]*?)\s+emojis?\b", re.IGNORECASE)
_WORD_LEAD = re.compile(
    r"^(?:the\s+)?(?:words?|phrases?|terms?)\s+(.+)$",
    re.IGNORECASE,
)
_CLASS_WORDS = {
    "emoji": "emoji",
    "emojis": "emoji",
    "emoticons": "emoji",
    "exclamation mark": "exclamation",
    "exclamation marks": "exclamation",
    "exclamation points": "exclamation",
    "exclamation point": "exclamation",
    "hashtag": "hashtag",
    "hashtags": "hashtag",
}
_HASHTAG = re.compile(r"(?<![\w&])#\w+")


def _is_emoji(char: str) -> bool:
    code = ord(char)
    return (
        0x1F300 <= code <= 0x1FAFF
        or 0x2600 <= code <= 0x27BF
        or 0x1F000 <= code <= 0x1F2FF
        or unicodedata.category(char) == "So"
        and code > 0x2000
    )


def _emoji_named(name: str) -> list[str]:
    """The emojis whose Unicode name has every word of `name`: "wand" is 🪄.

    Nothing when no emoji, or more than four, has them: "the face emoji" names
    no one emoji, and a check that guessed would flag a draft for the wrong one.
    """
    words = set(name.upper().replace("-", " ").split())
    if not words:
        return []
    found = [char for char, char_words in _emoji_names() if words <= char_words]
    return found if len(found) <= 4 else []


_EMOJI_NAMES: list[tuple[str, frozenset[str]]] = []


def _emoji_names() -> list[tuple[str, frozenset[str]]]:
    if not _EMOJI_NAMES:
        for start, end in ((0x2600, 0x27BF), (0x1F300, 0x1FAFF)):
            for code in range(start, end + 1):
                char = chr(code)
                name = unicodedata.name(char, "")
                if name and _is_emoji(char):
                    _EMOJI_NAMES.append((char, frozenset(name.replace("-", " ").split())))
    return _EMOJI_NAMES


def _currency(text: str) -> str | None:
    """The currency mark a price is written with: "rs" in "Rs 520", "₹" in "₹520"."""
    match = _CURRENCY.search(text)
    return match.group(1).lower().rstrip(".") if match else None


def _wrong_forms(rule: str) -> list[tuple[str, str]]:
    """What a "write X, not Y" rule bans: Y, when it is another way to write X.

    "Write email, not e-mail" bans "e-mail"; "Write Mailchimp, not MailChimp"
    bans "MailChimp" with its capitals, and not "Mailchimp". "Write prices as
    Rs 520, never as ₹520.00 or INR 520" bans a price written with ₹ or INR.
    "Use sentence case, not title case" names a style, not text, and gives
    nothing: only quoted forms, prices, and single words spelled alike count.
    """
    match = _NOT_THIS.match(rule.strip())
    if not match:
        return []
    right = match.group("right").strip()
    found: list[tuple[str, str]] = []
    for wrong in _LIST_SPLIT.split(match.group("wrong")):
        wrong = wrong.strip(" .;:!")
        quoted = _QUOTED.fullmatch(wrong)
        bare = quoted.group(1).strip() if quoted else wrong
        if not bare:
            continue
        mark = _currency(bare)
        if mark:
            if mark != _currency(right):
                found.append(("currency", mark))
            continue
        alike = right.strip("\"“”'‘’` ")
        if _joined(bare) == _joined(alike) and bare.lower() != alike.lower():
            # "Write sign-up, not sign up": only the hyphen tells them apart.
            found.append(("spelling", bare))
        elif quoted:
            found.append(("exact" if bare.lower() == alike.lower() else "text", bare))
        elif bare.lower() == alike.lower():
            found.append(("exact", bare))
        elif _spelled_alike(alike, bare):
            found.append(("text", bare))
    return found


#: What joins the words of one term: a space, a hyphen, or the non-breaking
#: hyphen Word puts in "world‑class".
_JOINER = re.compile(r"(?<=\w)(?:\s+|[-\u2010\u2011])(?=\w)")


def _joined(text: str) -> str:
    """A term with one joiner between its words: "World-class" is "world class"."""
    return _JOINER.sub(" ", text.lower())


def _skeleton(text: str) -> str:
    """A form without case, spaces, hyphens, apostrophes or full stops: "e-mail" is "email"."""
    return re.sub(r"[\s\-'’.]", "", text.lower())


#: Endings and infixes that stand for each other in English spelling: British
#: and American (colour, organise, centre, catalogue, programme, defence,
#: paediatric, judgement), past tenses (learnt, spelt), and -wards, -ser/-sor.
_ALTERNATIONS = [
    ("our", "or"),
    ("ou", "o"),
    ("ise", "ize"),
    ("isation", "ization"),
    ("ising", "izing"),
    ("ised", "ized"),
    ("yse", "yze"),
    ("ysed", "yzed"),
    ("ysing", "yzing"),
    ("tre", "ter"),
    ("tres", "ters"),
    ("ogue", "og"),
    ("ogues", "ogs"),
    ("mme", "m"),
    ("mmes", "ms"),
    ("ence", "ense"),
    ("ences", "enses"),
    ("ae", "e"),
    ("oe", "e"),
    ("gement", "gment"),
    ("nt", "ned"),
    ("lt", "lled"),
    ("rnt", "rned"),
    ("ards", "ard"),
    ("ser", "sor"),
    ("sers", "sors"),
    ("lor", "ler"),
]


def _spelled_alike(right: str, wrong: str) -> bool:
    """Whether `wrong` is another way to write `right`, not another word.

    The same letters once case, spaces, hyphens and full stops are gone
    ("e-mail", "sign up", "web site", "e.g."), or the same word in another
    spelling: one listed alternation in one place ("colour", "organise",
    "adviser", "travelled"). "Use bold, not cold", "Sound clear, not clever"
    and "Keep it simple, not simplistic" name a tone, and ban nothing.

    Measured on 66 pairs a rule should ban (GOV.UK's A to Z among them) and 57
    it should not: this bans 57 and none of the 57; a spelling-similarity
    ratio of 0.75 banned 46 and 27 of them; the skeleton alone, 25 and none.
    """
    a, b = _skeleton(right), _skeleton(wrong)
    if not a or not b:
        return False
    if a == b:
        return True
    if a[0] != b[0]:
        return False
    if a.replace("ll", "l") == b.replace("ll", "l"):
        # One l or two: "travelled", "enrol" and "enroll".
        return True
    for one, other in _ALTERNATIONS:
        for x, y in ((one, other), (other, one)):
            start = a.find(x, 1)
            while start != -1:
                if (
                    a[:start] == b[:start]
                    and b[start : start + len(y)] == y
                    and a[start + len(x) :] == b[start + len(y) :]
                ):
                    return True
                start = a.find(x, start + 1)
    return False


def banned_text(rule: str) -> list[tuple[str, str]]:
    """What a rule bans: `[("text", "premium"), ("class", "emoji")]`, or [].

    Only rules that say so: a prohibition (never, do not, avoid, no) followed
    by quoted text, by "the word X", or by emojis, exclamation marks or
    hashtags. "Never discount the house blend" bans an action, not a word, and
    gives nothing: a check that guessed would flag every draft that mentions a
    discount.
    """
    wrong = _wrong_forms(rule)
    if wrong:
        return wrong
    prohibition = _PROHIBITION.search(rule)
    if not prohibition:
        return []
    rest = rule[prohibition.end() :].strip()
    run = _EXCLAMATION_RUN.match(rest)
    if run and _RUN_WORDS.search(run.group(0)):
        # One "!" is allowed; two in a row are not.
        return [("class", "exclamation-run")]
    found: list[tuple[str, str]] = []
    # "Do not use 'click'; use 'select'": what to write instead is not banned.
    rest, *instead = _INSTEAD.split(rest, maxsplit=1)
    quoted = _QUOTED.findall(rest)
    if quoted:
        # "Never say "sign up"; use "sign-up"": only the hyphen tells them apart.
        right = {_joined(text.strip()) for text in _QUOTED.findall(" ".join(instead))}
        found += [
            ("spelling" if _joined(text.strip()) in right else "text", text.strip())
            for text in quoted
            if text.strip()
        ]
        return found
    head = rest.rstrip(" .;:!").lower()
    for words, kind in _CLASS_WORDS.items():
        if head == words or head.startswith(words + " "):
            return [("class", kind)]
    emojis = [char for char in dict.fromkeys(rest) if _is_emoji(char)]
    if emojis:
        # "Never use 🪄 or 🔥": the emojis themselves.
        return [("text", char) for char in emojis]
    named = _NAMED_EMOJI.match(rest)
    if named:
        return [("text", char) for char in _emoji_named(named.group(1))]
    lead = _WORD_LEAD.match(rest.rstrip(" .;:!"))
    if lead and not _SUCH_AS.match(lead.group(1)):
        # "the word premium in any copy": the word is the first token.
        first = re.match(r"[\w'-]+", lead.group(1))
        if first:
            found.append(("text", first.group(0)))
        return found
    examples = _SUCH_AS.search(rest)
    if examples and _names_to_avoid(rule, rest, examples):
        listed = _LIST_END.split(examples.group(1), maxsplit=1)[0]
        for item in _LIST_SPLIT.split(listed):
            item = _NAME_END.sub("", item.strip(" .;:!\"“”'‘’`")).strip(" .;:!\"“”'‘’`")
            words = item.split()
            if words and len(words) <= 3 and (item[0].isupper() or item[0].isdigit()):
                found.append(("text", item))
        return found
    if examples and _ABOUT_WORDS.search(rest[: examples.start()]):
        listed = _LIST_END.split(examples.group(1), maxsplit=1)[0]
        for item in _LIST_SPLIT.split(listed):
            item = item.strip(" .;:!\"“”'‘’`")
            words = item.split()
            if words and len(words) <= 3 and words[0].lower() not in _NOT_AN_EXAMPLE:
                found.append(("text", item))
        return found
    return [("name", name) for name in _names_not_to_mention(rule[: prohibition.end()] + rest)]


#: "Do not mention Initech", "Never name Globex or Initech in ads".
_NOT_TO_MENTION = re.compile(
    r"(?<![\w'])(?:[Nn]ever|[Dd]o not|[Dd]on['’]t|must not|should not|[Aa]void)\s+(?:ever\s+)?"
    r"(?:mention(?:ing)?|nam(?:e|ing)|cit(?:e|ing)|referenc(?:e|ing)|refer(?:ring)?\s+to)\s+"
    r"(?P<names>.+)$"
)
_NAME = r"[A-Z0-9][\w&.'’-]*(?:\s+(?:[A-Z0-9&][\w&.'’-]*)){0,2}"
#: The names, and then nothing but where the rule holds. A condition ("unless
#: Legal agrees", "before launch") leaves the rule to a reviewer.
_ONLY_NAMES = re.compile(
    rf"^(?P<list>{_NAME}(?:(?:,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+){_NAME})*)"
    r"(?:\s+(?:publicly|externally|by\s+name|anywhere|ever|at\s+all|"
    r"(?:in|on|across)\s+(?:(?!\b(?:unless|except|until|before|after|when|while|if|without)\b)"
    r"[^.,;:])+))?\s*[.!]?$"
)


def _names_not_to_mention(rule: str) -> list[str]:
    """The names a rule says not to mention, when it names nothing else.

    "Do not mention Initech." names a company. "Never mention Diwali discounts"
    and "Never mention the CEO" name a topic, and ban no text. A rule written in
    capitals throughout does not show which words are names.
    """
    match = _NOT_TO_MENTION.search(rule)
    if not match:
        return []
    names = _ONLY_NAMES.match(match.group("names").strip())
    if not names:
        return []
    return [name.strip(" .,") for name in _LIST_SPLIT.split(names.group("list")) if name.strip()]


def _names_to_avoid(rule: str, rest: str, examples: re.Match) -> bool:
    """Whether a "such as" list names organisations to keep out of copy."""
    before = rule[: len(rule) - len(rest) + examples.start()]
    return bool(_UTTERANCE.search(before) and _ENTITIES.search(rest[: examples.start()]))


def open_list_of_names(rule: str) -> bool:
    """A rule whose banned names are examples of a wider class ("competitors such as").

    Its names are checked, and the rule still goes to a reviewer: "such as" is an
    open list, and a draft can name a competitor the list leaves out.
    """
    prohibition = _PROHIBITION.search(rule)
    if not prohibition:
        return False
    rest = rule[prohibition.end() :]
    examples = _SUCH_AS.search(rest)
    return bool(examples and _names_to_avoid(rule, rest, examples))


#: "on LinkedIn", "for Instagram": a rule for one channel, named with a capital,
#: or one of the channels a brand writes in lower case ("in emails").
_QUALIFIER = re.compile(
    r"\b(?:on|in|for)\s+(?:the\s+)?([A-Z][\w-]+|emails?|newsletters?|blogs?|sms|websites?)\b"
)


def rule_channel(rule: str) -> str | None:
    """The channel a ban is limited to ("LinkedIn" in "...hashtags on LinkedIn"), if any."""
    prohibition = _PROHIBITION.search(rule)
    if not prohibition:
        return None
    match = _QUALIFIER.search(rule, prohibition.end())
    return match.group(1) if match else None


@lru_cache(maxsize=8192)
def _text_pattern(text: str, exact: bool, joined: bool = True) -> re.Pattern[str]:
    """The compiled whole-word pattern `_find_text` looks for.

    A term of two or more words is found however its words are joined: "world
    class" and "world‑class" are "world-class". Not with `joined` false, when the
    hyphen is what the rule is about.

    Compiled once per phrase. Built and searched per call, a corpus with more
    banned phrases than `re`'s own 512-entry cache recompiled every one of them
    on every check: 194 of 220 ms of regex compiling at 6,000 claims.
    """
    if len(text) > 3 and text[-1:].lower() == "y" and text[-2:-1].lower() not in "aeiou":
        # "synergy" and "synergies".
        body, plural = re.escape(text[:-1]), r"(?:y|ies)"
    else:
        body = re.escape(text)
        plural = r"(?:s|es)?" if len(text) > 3 and text[-1:].isalpha() else ""
    if joined:
        # `re.escape` writes a space and a hyphen with a backslash before them.
        body = re.sub(
            r"(?<=\w)\\?[\s\-\u2010\u2011](?=\w)", lambda _m: r"(?:\s+|[-\u2010\u2011])", body
        )
    pattern = NOT_AFTER_WORD + body + plural + NOT_BEFORE_WORD
    return re.compile(pattern, 0 if exact else re.IGNORECASE)


def _find_text(draft: str, text: str, exact: bool = False, joined: bool = True) -> str | None:
    """The first occurrence of `text` in the draft as a whole word, quoted exactly.

    A word's plural counts: a rule against "premium" is broken by "premiums".
    With `exact`, case counts too: "MailChimp" is banned, "Mailchimp" is not.
    """
    match = _text_pattern(text, exact, joined).search(draft)
    return match.group(0) if match else None


def _find_banned(draft: str, kind: str, target: str) -> str | None:
    if kind == "text":
        return _find_text(draft, target)
    if kind == "exact":
        return _find_text(draft, target, exact=True)
    if kind == "spelling":
        return _find_text(draft, target, joined=False)
    if kind == "name":
        # As a name is written, or in capitals: "Orange" is not the fruit.
        return _find_text(draft, target, exact=True) or _find_text(
            draft, target.upper(), exact=True
        )
    if kind == "currency":
        for match in re.finditer(_CURRENCY.pattern + r"[\d,]*(?:\.\d+)?", draft, re.IGNORECASE):
            if match.group(1).lower().rstrip(".") == target:
                return match.group(0)
        return None
    return _find_class(draft, target)


def _find_class(draft: str, kind: str) -> str | None:
    if kind == "emoji":
        for char in draft:
            if _is_emoji(char):
                return char
        return None
    if kind == "exclamation":
        return "!" if "!" in draft else None
    if kind == "exclamation-run":
        match = re.search(r"!(?:\s*!)+", draft)
        return match.group(0) if match else None
    if kind == "hashtag":
        match = _HASHTAG.search(draft)
        return match.group(0) if match else None
    return None


# ------------------------------------------------------------- numbers

_MONTHS = (
    "january february march april may june july august september october november december"
).split()
_MONTH = r"(?:" + "|".join(m[:3] + r"(?:" + m[3:] + r")?" for m in _MONTHS) + r")\.?"
_AMOUNT = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
#: Where an amount starts: not inside "13,8" or ".25", which are other amounts.
_START = r"(?<![\d.])(?<!\d,)"
#: Scale words after an amount of money: "Rs 1.5 lakh" is ₹1,50,000, "₹2 crore" is
#: ₹2,00,00,000, and "$5M" is $5,000,000. Unread, "$5 billion" agreed with an
#: approved "$5 million". A single letter counts only right after the number, so
#: "$5 m" stays $5. Read only with a currency, so "1.5 lakh users"
#: stays a count.
_SCALE = (
    r"lakhs?\b|lacs?\b|crores?\b|cr\b|thousands?\b|millions?\b|billions?\b|mn\b|bn\b"
    r"|(?<=\d)[klmb]\b"
)
_SCALES = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000}
_SCALES.update({"l": 100_000, "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000})
_SCALES.update(dict.fromkeys(("thousand", "thousands", "k"), 1_000))
_SCALES.update(dict.fromkeys(("million", "millions", "mn", "m"), 1_000_000))
_SCALES.update(dict.fromkeys(("billion", "billions", "bn", "b"), 1_000_000_000))
_WEIGHT_UNIT = r"kg|kilograms?|kilos?|mg|milligrams?|g|grams?|lbs?"
_VOLUME_UNIT = r"ml|millilitres?|milliliters?|l|litres?|liters?"
#: "5 business days" is its own unit: it is longer than 5 days.
_DURATION_UNIT = (
    r"(?:business|working)[ -]days?|milliseconds?|msecs?|ms|seconds?|secs?|minutes?|mins?"
    r"|hours?|hrs?|days?|weeks?|months?|years?"
)
#: "100 B" and "100 Mb" are left out: one also means billion, the other bits.
_SIZE_UNIT = r"bytes?|(?-i:[kKMGT]i?B)|(?-i:[mgt]b)|kilobytes?|megabytes?|gigabytes?|terabytes?"
#: Milligrams in a unit of weight, and millilitres in one of volume, so 1 kg is 1000 g.
_WEIGHTS_IN = {"mg": "1", "milligram": "1", "g": "1000", "gram": "1000"}
_WEIGHTS_IN.update(dict.fromkeys(("kg", "kilogram", "kilo"), "1000000"))
_WEIGHTS_IN.update(dict.fromkeys(("lb", "pound"), "453592.37"))
_VOLUMES_IN = dict.fromkeys(("ml", "millilitre", "milliliter"), "1")
_VOLUMES_IN.update(dict.fromkeys(("l", "litre", "liter"), "1000"))
_SIZE_NAMES = {"b": "byte", "k": "kb", "m": "mb", "g": "gb", "t": "tb"}
#: A value with the kind it is: the unit decides what it can be compared with.
_VALUES = [
    (
        "date",
        re.compile(
            rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH})(?:,?\s+(\d{{4}}))?\b|"
            rf"\b({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b|"
            r"(?<![\d-])(?P<y>\d{4})-(?P<m>0[1-9]|1[0-2])-(?P<d>0[1-9]|[12]\d|3[01])(?![\d-])|"
            # "30/12/2026" and "12/30/2026" have one reading, and "5/5/2026" too.
            # "5/11/2026" has two, so it is not read.
            r"(?<![\w./-])(?:"
            r"(?P<d1>1[3-9]|2\d|3[01])(?P<sep1>[/.-])(?P<m1>0?[1-9]|1[0-2])(?P=sep1)"
            r"|(?P<m2>0?[1-9]|1[0-2])(?P<sep2>[/.-])(?P<d2>1[3-9]|2\d|3[01])(?P=sep2)"
            r"|(?P<both>0?[1-9]|1[0-2])(?P<sep3>[/.-])(?P=both)(?P=sep3))"
            r"(?P<y1>(?:19|20)\d\d)(?![\w/-])",
            re.IGNORECASE,
        ),
    ),
    (
        "money",
        re.compile(
            rf"(?:(?:rs\.?|inr|₹|\$|usd|€|eur|£|gbp)\s?(?P<a1>{_AMOUNT})(?:\s?(?P<s1>{_SCALE}))?)"
            rf"|(?:(?P<a2>{_AMOUNT})\s?(?:(?P<s2>{_SCALE})\s?)?"
            r"(?:rupees|dollars|euros|pounds|inr|usd|eur|gbp)\b)"
            # "9 €", as much of Europe writes it. "5 €10" is not one.
            rf"|(?:(?P<a3>{_AMOUNT})\s?[₹$€£](?!\s?[\d$]))",
            re.IGNORECASE,
        ),
    ),
    ("percent", re.compile(rf"{_START}({_AMOUNT})\s?(?:%|percent\b|per cent\b)", re.IGNORECASE)),
    (
        "weight",
        re.compile(rf"{_START}({_AMOUNT})\s?({_WEIGHT_UNIT}|pounds)\b", re.I),
    ),
    (
        "duration",
        re.compile(rf"{_START}({_AMOUNT})\s?(?:{_DURATION_UNIT})\b", re.I),
    ),
    (
        "length",
        re.compile(rf"{_START}({_AMOUNT})\s?(?:characters?|chars?|words?)\b", re.I),
    ),
    ("volume", re.compile(rf"{_START}({_AMOUNT})\s?({_VOLUME_UNIT})\b", re.I)),
    ("size", re.compile(rf"{_START}({_AMOUNT})\s?(?:{_SIZE_UNIT})\b", re.I)),
]
_UNIT_FAMILY = {
    "ms": "millisecond",
    "msec": "millisecond",
    "msecs": "millisecond",
    "millisecond": "millisecond",
    "milliseconds": "millisecond",
    "sec": "second",
    "secs": "second",
    "second": "second",
    "seconds": "second",
    "min": "minute",
    "mins": "minute",
    "minute": "minute",
    "minutes": "minute",
    "hour": "hour",
    "hours": "hour",
    "hr": "hour",
    "hrs": "hour",
    "day": "day",
    "days": "day",
    "week": "week",
    "weeks": "week",
    "month": "month",
    "months": "month",
    "year": "year",
    "years": "year",
}
_STOP = INDIC_STOPWORDS | frozenset(
    """a an and are as at be by for from has have in is it its of on or our the their this
    to was we with will your you all any every now just only new more most""".split()
)
_WORD = LETTERS
_NEGATION = re.compile(
    r"(?<![\w'])(?:not|no|never|don['’]t|cannot|can['’]t|under|over)(?![\w'])", re.I
)


def _norm_amount(text: str) -> str:
    return text.replace(",", "").rstrip("0").rstrip(".") if "." in text else text.replace(",", "")


@per_line
def _values(sentence: str) -> tuple[tuple[str, str, str], ...]:
    """`(kind, normalised value, exact text)` for each value in a sentence.

    Cached: every remembered line is read for its facts and again for what it is
    about, and the result is a tuple so no caller can change a shared one.
    """
    if not any(map(str.isdigit, sentence)):
        return ()
    found: list[tuple[str, str, str]] = []
    taken: list[tuple[int, int]] = []
    for name, pattern in _VALUES:
        for match in pattern.finditer(sentence):
            span = match.span()
            # `taken` is in order and nothing in it overlaps, so only two can touch this one.
            at = bisect_left(taken, span)
            if (at and span[0] < taken[at - 1][1]) or (at < len(taken) and taken[at][0] < span[1]):
                continue
            taken.insert(at, span)
            text = match.group(0).strip()
            # Set again for every match: a duration's unit is part of its kind.
            kind = name
            if kind == "date":
                got = match.groupdict()
                both = got["both"]
                day = match.group(1) or match.group(5) or got["d"] or got["d1"] or got["d2"] or both
                month = (match.group(2) or match.group(4) or "").lower()[:3]
                number = got["m"] or got["m1"] or got["m2"] or both
                month = month or _MONTHS[int(number) - 1][:3]
                year = match.group(3) or match.group(6) or got["y"] or got["y1"] or ""
                value = f"{int(day)} {month} {year}".strip()
            elif kind == "duration":
                unit = re.search(r"[a-z]+$", text.lower())
                family = _UNIT_FAMILY.get(unit.group(0) if unit else "", "")
                if re.search(r"business|working", text, re.I):
                    family = "business day"
                kind = f"duration:{family}"
                value = _norm_amount(match.group(1))
            elif kind == "money":
                amount = match.group("a1") or match.group("a2") or match.group("a3")
                scale = (match.group("s1") or match.group("s2") or "").lower()
                value = _norm_amount(amount)
                if scale:
                    from decimal import Decimal

                    value = _norm_amount(format(Decimal(value) * _SCALES[scale], "f"))
            elif kind in ("weight", "volume"):
                from decimal import Decimal

                units = _WEIGHTS_IN if kind == "weight" else _VOLUMES_IN
                unit = match.group(2).lower()
                each = units.get(unit) or units[unit.rstrip("s")]
                value = _norm_amount(
                    format(Decimal(_norm_amount(match.group(1))) * Decimal(each), "f")
                )
            elif kind == "size":
                unit = re.search(r"[a-z]+$", text.lower()).group(0)
                kind = f"size:{_SIZE_NAMES[unit[0]]}"
                value = _norm_amount(match.group(1))
            else:
                amount = next(group for group in match.groups() if group)
                value = _norm_amount(amount)
            found.append((kind, value, text))
    return tuple(found)


#: Between the two ends of a range: "3-5 days", "Rs 500 to Rs 800".
_RANGE_TO = r"\s?(?:-|\u2010|\u2011|–|—|to|until|till|through)\s?"
_SIGN = r"(?:rs\.?|inr|₹|\$|usd|€|eur|£|gbp)\s?"
_MONEY_WORD = r"(?:rupees|dollars|euros|pounds|inr|usd|eur|gbp)\b"
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"


def _range_pattern(low: str, high: str) -> re.Pattern[str]:
    """ "3-5 days", "from 3 to 5 days" and "between 3 and 5 days"."""
    return re.compile(
        rf"(?:\bbetween\s+{low}\s+and\s+{high})"
        rf"|(?:(?:\bfrom\s+)?(?<![\w.,/-]){low.replace('?P<', '?P<x')}{_RANGE_TO}"
        rf"{high.replace('?P<', '?P<x')})",
        re.IGNORECASE,
    )


#: A range of each kind: the low end may leave out what the high end says ("3-5
#: days", "10 to 25%"), and a price's high end may leave out the sign ("$10-20").
_RANGES = [
    (
        "date",
        _range_pattern(
            rf"(?P<low>{_DAY}(?:\s+{_MONTH}(?:,?\s+\d{{4}})?)?)",
            rf"(?P<high>{_DAY}\s+{_MONTH}(?:,?\s+\d{{4}})?)\b",
        ),
    ),
    (
        "date",
        _range_pattern(
            rf"(?P<low>{_MONTH}\s+{_DAY}(?:,?\s+\d{{4}})?)",
            rf"(?P<high>(?:{_MONTH}\s+)?{_DAY}(?:,?\s+\d{{4}})?)\b",
        ),
    ),
    (
        "money",
        _range_pattern(
            rf"(?P<low>{_SIGN}(?:{_AMOUNT})(?:\s?(?:{_SCALE}))?)",
            rf"(?P<high>(?:{_SIGN})?(?:{_AMOUNT})(?:\s?(?:{_SCALE}))?)(?![\w%])",
        ),
    ),
    (
        "money",
        _range_pattern(
            rf"(?P<low>{_AMOUNT})(?:\s?{_MONEY_WORD})?",
            rf"(?P<high>(?:{_AMOUNT})\s?(?:(?:{_SCALE})\s?)?{_MONEY_WORD})",
        ),
    ),
    (
        "percent",
        _range_pattern(
            rf"(?P<low>{_AMOUNT})\s?(?:%|percent\b|per cent\b)?",
            rf"(?P<high>(?:{_AMOUNT})\s?(?:%|percent\b|per cent\b))",
        ),
    ),
    (
        "duration",
        _range_pattern(
            rf"(?P<low>{_AMOUNT})\s?(?P<unit>{_DURATION_UNIT})?",
            rf"(?P<high>(?:{_AMOUNT})\s?(?:{_DURATION_UNIT})\b)",
        ),
    ),
    (
        "weight",
        _range_pattern(
            rf"(?P<low>{_AMOUNT})\s?(?P<unit>{_WEIGHT_UNIT})?",
            rf"(?P<high>(?:{_AMOUNT})\s?(?:{_WEIGHT_UNIT})\b)",
        ),
    ),
    (
        "volume",
        _range_pattern(
            rf"(?P<low>{_AMOUNT})\s?(?P<unit>{_VOLUME_UNIT})?",
            rf"(?P<high>(?:{_AMOUNT})\s?(?:{_VOLUME_UNIT})\b)",
        ),
    ),
    (
        "size",
        _range_pattern(
            rf"(?P<low>{_AMOUNT})\s?(?P<unit>{_SIZE_UNIT})?",
            rf"(?P<high>(?:{_AMOUNT})\s?(?:{_SIZE_UNIT})\b)",
        ),
    ),
]
#: Words that make "from 10% to 25%" a change, not a range.
_CHANGED = re.compile(
    r"\b(?:grew|grown|rose|risen|rais(?:ed?|ing)|increas(?:ed?|es|ing)|fell|fallen|"
    r"drop(?:ped|ping|s)?|cut|reduc(?:ed?|es|ing)|chang(?:ed?|es|ing)|moved|went|improved|"
    r"extended|lowered|upgraded|doubled|up|down)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Range:
    """Two values a line gives as the ends of a range."""

    kind: str
    low: tuple[float, ...]
    high: tuple[float, ...]
    #: As written: "3-5 days".
    text: str
    #: The currency of a price range.
    money: str = ""

    def holds(self, value: str, exact: str) -> bool:
        if self.kind == "money" and self.money != _money_in(exact):
            return False
        at = _ordinal(self.kind, value)
        low, high = self.low, self.high
        if at is None:
            return False
        if self.kind == "date":
            if not (at[0] and low[0] and high[0]):
                # Without a year on every side, "20 December to 5 January" wraps.
                at, low, high = at[1:], low[1:], high[1:]
                if low > high:
                    return at >= low or at <= high
        return low <= at <= high


def _ordinal(kind: str, value: str) -> tuple[float, ...] | None:
    """A value as something to put in order: a date as (year or 0, month, day)."""
    if kind == "date":
        day, month, *year = value.split()
        months = [name[:3] for name in _MONTHS]
        return (int(year[0]) if year else 0, months.index(month) + 1, int(day))
    try:
        return (float(value),)
    except ValueError:
        return None


@per_line
def _ranges(text: str) -> tuple[_Range, ...]:
    """The ranges a text states: "3-5 days", "between 10% and 25%", "5 to 10 November"."""
    if not any(map(str.isdigit, text)):
        return ()
    found: list[_Range] = []
    for kind, pattern in _RANGES:
        for match in pattern.finditer(text):
            if match.group(0).lower().startswith("between"):
                low, high = match.group("low"), match.group("high")
                unit = match.groupdict().get("unit")
            else:
                low, high = match.group("xlow"), match.group("xhigh")
                unit = match.groupdict().get("xunit")
                if re.search(r"\sto\s", match.group(0), re.I) and _CHANGED.search(
                    text[max(0, match.start() - 40) : match.start()]
                ):
                    continue
            whole = _range_of(kind, low, high, unit, match.group(0).strip())
            if whole and not any(whole.text in other.text for other in found):
                found.append(whole)
    return tuple(found)


def _range_of(kind: str, low: str, high: str, unit: str | None, text: str) -> _Range | None:
    """The range between two ends as written, each read as `_values` reads it."""
    if kind == "date":
        if not re.search(r"[a-z]{3}", low, re.I):
            # "5 to 10 November": the month and year are the high end's.
            low = f"{low} {re.sub(r'^' + _DAY, '', high).strip()}"
        elif not re.search(r"[a-z]{3}", high, re.I):
            high = f"{re.match(_MONTH, low, re.I).group(0)} {high}"
    elif kind == "money":
        sign = re.match(_SIGN, low, re.I)
        if sign and not re.match(_SIGN, high, re.I):
            high = sign.group(0) + high
        elif not sign:
            low = re.sub(rf"^(?:{_AMOUNT})", lambda _m: low, high, count=1)
        scale = re.search(rf"(?:{_SCALE})$", high, re.I)
        if scale and not re.search(rf"(?:{_SCALE})$", low, re.I):
            # "Rs 1-2 lakh" is one lakh to two.
            low = f"{low} {scale.group(0)}" if len(scale.group(0)) > 1 else low + scale.group(0)
    else:
        low = (
            re.sub(rf"^(?:{_AMOUNT})", lambda _m: low, high, count=1)
            if not unit
            else (f"{low} {unit}")
        )
    ends = [_values(end) for end in (low, high)]
    if any(len(end) != 1 for end in ends) or ends[0][0][0] != ends[1][0][0]:
        return None
    full, first, exact = ends[0][0]
    _same, last, other = ends[1][0]
    a, b = _ordinal(full, first), _ordinal(full, last)
    if a is None or b is None or (full == "money" and _money_in(exact) != _money_in(other)):
        return None
    if full == "date" and b[0] and not a[0]:
        a = (b[0] - (a[1:] > b[1:]), *a[1:])
    elif full != "date" and a >= b:
        return None
    return _Range(full, a, b, text, _money_in(other) if full == "money" else "")


def _range_ends(text: str, kind: str) -> dict[str, _Range]:
    """The values of a kind in `text` that are the ends of a range, and their range."""
    return {
        exact: span
        for span in _ranges(text)
        if span.kind == kind
        for found, _value, exact in _values(span.text)
        if found == kind
    }


#: What comes right after a number that says how much something differs or
#: changes, not what it is: "£10 cheaper", "£2 more a month", "10% off".
_DELTA_AFTER = re.compile(
    r"(?:\s+(?:a|an|per|each|every)\s+(?:month|year|week|day)|\s*/\s*(?:month|mo|year|yr))?"
    r"\s+(?:cheaper|less|more|off|lower|higher)\b",
    re.IGNORECASE,
)
#: What comes right before one: "save £3", "a saving of £5", "cut by 10%", "an
#: extra £6". "Extra" and "Plus" with a capital are names ("Monzo Extra £3"),
#: so the words that can be either are read in lower case only.
_DELTA_BEFORE = re.compile(
    r"(?:\b(?i:save|saving|savings|discount|cashback)(?:\s+of)?"
    r"|\b(?i:cut|reduced|reduce|down|up|lower|higher|cheaper|more|less)\s+by"
    r"|\b(?:[Aa]n\s+)?(?:extra|additional))"
    r"\s+(?:(?i:up\s+to|just|only|another)\s+)?$"
)


@per_line
def _deltas(sentence: str) -> frozenset[str]:
    """The values in a sentence that state a difference or a change, not an amount.

    "Monzo Perks is £10 cheaper than Monzo Max" and "Save £3 on Perks" say how
    much one price differs from another, so comparing £10 or £3 with Perks's
    £9 calls a true sentence wrong. Read from the words right beside the value,
    so "Monzo Plus: £5" and "Monzo Extra £3" stay prices.
    """
    found: set[str] = set()
    for _kind, _value, exact in _values(sentence):
        at = sentence.find(exact)
        # The words right beside the value: the pattern searches from every one before it.
        beside = sentence[max(0, at - 200) : at]
        if _DELTA_AFTER.match(sentence, at + len(exact)) or _DELTA_BEFORE.search(beside):
            found.add(exact)
    return frozenset(found)


def _stem(word: str) -> str:
    for suffix in ("ing", "es", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


#: Words a value's kind already says. "The Trail 2 costs Rs 24,999" is about
#: the Trail 2; "costs" and "price" are what the rupees say, and a draft that
#: names the product and a price ("Trail 2, now Rs 22,999") need not repeat them.
_IMPLIED = {
    "money": frozenset({"cost", "price", "pric", "mrp", "priced"}),
    "weight": frozenset({"weigh", "weight"}),
    "date": frozenset({"date"}),
}
#: A number that is not a value: a model number, as in "Trail 2".
_BARE_NUMBER = re.compile(r"(?<![\w.,])\d+(?![\w.,])")


def _subject(text: str, kinds: Iterable[str] = ()) -> frozenset[str]:
    """The words a sentence is about, without the values and the glue.

    A bare number left once the values are gone is part of the subject, so the
    Trail 2 and the Trail 3 are different things. `kinds` drops the words that
    the remembered value's kind already implies.
    """
    words, numbers = _subject_words(text)
    implied = frozenset().union(*(_IMPLIED.get(kind.split(":")[0], ()) for kind in kinds))
    return (words - implied) | numbers


@per_line
def _subject_words(text: str) -> tuple[frozenset[str], frozenset[str]]:
    """`_subject`'s stemmed words and bare numbers, before `kinds` is applied."""
    stripped = text
    for span in _ranges(text):
        # Else "3-5 days" leaves a "3" that looks like a model number.
        stripped = stripped.replace(span.text, " ")
    for _kind, pattern in _VALUES:
        stripped = pattern.sub(" ", stripped)
    words = frozenset(
        _stem(word.lower())
        for word in _WORD.findall(composed(stripped))
        if word.lower() not in _STOP and len(word) > 1
    )
    return words, frozenset(_BARE_NUMBER.findall(stripped))


#: Where one statement ends: a sentence break (. ! or ? then space; "9.8" and
#: "Rs. 999" do not end one), a line break, a semicolon, or a comma or "and" /
#: "but" that joins two clauses. "The gift box costs Rs 1,499 and orders close
#: on 5 November" is two statements, and the price belongs to the first.
_UNIT_BREAK = re.compile(
    r"(?<=[.!?])\s+(?=[^\s\d])|\n+|;\s*|,\s+(?=[^\d])|\s+(?:and|but)\s+",
    re.IGNORECASE,
)


def _units(text: str) -> list[str]:
    """The statements of a text. "Between 10% and 25%" is one value, not two."""
    spans = [
        (at, at + len(span.text)) for span in _ranges(text) if (at := text.find(span.text)) >= 0
    ]
    parts: list[str] = []
    start = 0
    for match in _UNIT_BREAK.finditer(text):
        if any(low < match.start() and match.end() < high for low, high in spans):
            continue
        parts.append(text[start : match.start()])
        start = match.end()
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


#: Where one side of a comparison ends: "Monzo Perks (£9) is £10 cheaper than
#: Monzo Max (£19)" states Perks's price, a difference, and Max's price, and
#: each belongs to the words on its own side.
_COMPARISON_BREAK = re.compile(r"\s+(?:than|vs\.?|versus|compared\s+(?:with|to))\s+", re.IGNORECASE)


def _statements(draft: str) -> list[str]:
    units = _units(draft)
    return [
        part.strip() for unit in units for part in _COMPARISON_BREAK.split(unit) if part.strip()
    ]


def _windows(draft: str) -> list[tuple[str, str]]:
    """`(context, statement)`: each statement alone, and with the one before it.

    "Our gift box is back. Now just Rs 999." states the gift box's price across
    two statements, so the earlier one may supply the subject. The value must
    come from the later one, and only when the earlier one has no value of its
    own: "Shipping is Rs 99. Gift box delivery in 24 hours" says nothing about
    what the gift box costs.
    """
    units = _units(draft)
    return [("", u) for u in units] + [(a, b) for a, b in zip(units, units[1:])]


def _same_date(memory: str, draft: str) -> bool:
    """`5 nov` matches `5 nov 2026`: a draft often leaves the year out."""
    m, d = memory.split(), draft.split()
    return m[:2] == d[:2] and (len(m) < 3 or len(d) < 3 or m[2] == d[2])


#: The period a price is for, written after it: "£9 a month", "$20 per month",
#: "Rs 999/year", "£3 monthly". A price for another period is another price.
_PERIOD = re.compile(
    r"^\s*(?:(?:a|an|per|each|every|/)\s*(month|mo|year|yr|annum|week|wk|day)\b|"
    r"(monthly|annually|yearly|weekly|daily)\b)",
    re.IGNORECASE,
)
_PERIOD_NAME = {
    "month": "month",
    "mo": "month",
    "monthly": "month",
    "year": "year",
    "yr": "year",
    "annum": "year",
    "annually": "year",
    "yearly": "year",
    "week": "week",
    "wk": "week",
    "weekly": "week",
    "day": "day",
    "daily": "day",
}


def _period(sentence: str, exact: str) -> tuple[str, str]:
    """The period a money value is for, and the words that say it: ("month", " a month")."""
    at = sentence.find(exact)
    if at < 0:
        return "", ""
    match = _PERIOD.match(sentence[at + len(exact) :])
    if not match:
        return "", ""
    word = (match.group(1) or match.group(2)).lower()
    return _PERIOD_NAME[word], match.group(0).rstrip()


@dataclass(frozen=True)
class _Fact:
    """An approved line with values, and what it is about."""

    claim: dict[str, str]
    #: `(kind, normalised value, exact text, period)` for each value it states.
    values: tuple[tuple[str, str, str, str], ...]
    subject: frozenset[str]


#: One fact's parts: its `(kind, value, exact text, period)` values and its subject.
_Parts = tuple[tuple[tuple[str, str, str, str], ...], frozenset[str]]


@per_line
def _fact_parts(text: str, section: str) -> tuple[_Parts, ...]:
    """What `_facts` finds in a line, as values and subjects only.

    Cached by the line's text and section, the only inputs it reads. A check
    extracts the facts of every approved line on every call, and that was 3.2 s
    of an 8.6 s check at 25,000 claims; the lines change far less often than the
    drafts. The claim itself is not cached: `_facts` wraps these parts around the
    caller's own claim, so a finding always cites the claim it was given, never
    another one that happens to say the same words.
    """
    if _NEGATION.search(text):
        # "Do not promise delivery in under 48 hours" is a limit, not a value;
        # comparing 48 with a draft's 24 would get the direction wrong half the time.
        return ()
    remembered = _values(text)
    if not remembered:
        return ()
    subject = _subject(f"{section} {text}", [kind for kind, _v, _t in remembered])
    if not subject:
        return ()
    values = tuple(
        (kind, value, exact, _period(text, exact)[0] if kind == "money" else "")
        for kind, value, exact in remembered
    )
    found: list[_Parts] = [(values, subject)]
    clauses = _units(text)
    if len(clauses) < 2:
        return tuple(found)
    for clause in clauses:
        clause_values = _values(clause)
        if not clause_values:
            continue
        clause_subject = _subject(f"{section} {clause}", [kind for kind, _v, _t in clause_values])
        if len(clause_subject) < 2 or clause_subject == subject:
            continue
        kept = tuple(v for v in values if v[2] in {exact for _k, _v, exact in clause_values})
        if kept:
            found.append((kept, clause_subject))
    return tuple(found)


def _fact(claim: dict[str, str]) -> _Fact | None:
    parts = _fact_parts(claim["claim"], claim.get("section", ""))
    return _Fact(claim, *parts[0]) if parts else None


def _facts(claim: dict[str, str]) -> list[_Fact]:
    """The line as one fact, and each of its clauses that states a value as another.

    "Monzo Max costs £19 a month, with a 3-month minimum term": the price is
    about "Monzo Max costs £19 a month". Weighed over the whole line, the words
    of the other clause ("minimum", "term") outweighed "Max", and a draft's
    "Monzo Max costs £21 a month" named no line at all.
    """
    return [
        _Fact(claim, values, subject)
        for values, subject in _fact_parts(claim["claim"], claim.get("section", ""))
    ]


def _weights(facts: list[_Fact]) -> dict[str, dict[str, float]]:
    """How much each subject word tells facts of one kind apart, per kind.

    A word every price line shares ("Monzo", "month") says little about which
    plan a draft means; a word only one has ("Perks") says it. A word's weight
    is `log((n + 1) / df)`: `n` facts state a value of the kind, `df` of them
    have the word. With one fact every word weighs the same.
    """
    by_kind: dict[str, dict[tuple[str, frozenset[str]], frozenset[str]]] = {}
    for fact in facts:
        for kind in {kind for kind, *_rest in fact.values}:
            # One line stated in two documents is one fact, not two.
            key = (fact.claim["claim"].casefold(), fact.subject)
            by_kind.setdefault(kind, {})[key] = fact.subject
    weights: dict[str, dict[str, float]] = {}
    for kind, subjects in by_kind.items():
        count: dict[str, int] = {}
        for subject in subjects.values():
            for word in subject:
                count[word] = count.get(word, 0) + 1
        n = len(subjects)
        weights[kind] = {word: math.log((n + 1) / df) for word, df in count.items()}
    return weights


def _about(fact: _Fact, words: frozenset[str], weights: dict[str, float]) -> float:
    """How well a statement's words name a fact's subject: 0 when they do not.

    About the same thing: at least two of the fact's subject words (or its only
    one), and at least half of the subject's weight. Returns the share of the
    weight the statement names, so the best-named fact can be told apart.
    """
    shared = fact.subject & words
    if len(shared) < min(2, len(fact.subject)):
        return 0.0
    total = sum(weights.get(word, 0.0) for word in fact.subject)
    named = sum(weights.get(word, 0.0) for word in shared)
    if total <= 0 or named * 2 < total:
        return 0.0
    return named / total


_CURRENCIES = {
    "usd": re.compile(r"\$|usd|dollars", re.I),
    "eur": re.compile(r"€|eur", re.I),
    "gbp": re.compile(r"£|gbp|pounds", re.I),
    "inr": re.compile(r"₹|rs\b|inr|rupees", re.I),
}


def _money_in(exact: str) -> str:
    """The currency of a money value as written: "€20" is not the approved "$20"."""
    return next((name for name, sign in _CURRENCIES.items() if sign.search(exact)), "")


def _agrees(
    kind: str, fact_value: tuple[str, str, str, str], value: str, period: str, exact: str
) -> bool:
    _kind, mine, my_exact, my_period = fact_value
    if kind == "date":
        return _same_date(mine, value)
    if mine != value or (kind == "money" and _money_in(my_exact) != _money_in(exact)):
        return False
    # "£9" agrees with "£9 a month"; "£9 a year" does not.
    return not (my_period and period and my_period != period)


def _within(statement: str, kind: str, value: str, exact: str, approved: _Range) -> bool:
    """Whether a value of the draft, or the whole range it ends, is in an approved range."""
    said = _range_ends(statement, kind).get(exact)
    if said is None:
        return approved.holds(value, exact)
    return all(approved.holds(end, said.text) for end in _range_values(said))


def _range_values(span: _Range) -> list[str]:
    """Both ends of a range, each as `_values` writes a value."""
    ends = []
    for at in (span.low, span.high):
        if span.kind == "date":
            year, month, day = (int(part) for part in at)
            ends.append(f"{day} {_MONTHS[month - 1][:3]} {year or ''}".strip())
        else:
            ends.append(str(at[0]))
    return ends


def _number_findings(draft: str, claims: list[dict[str, str]]) -> list[Finding]:
    """Values in the draft that differ from what approved memory says about their subject.

    A statement can be about several approved lines: "Monzo Perks costs £9 a
    month" shares words with the Extra line and the Perks line. A value any of
    them states is correct. Otherwise the finding is against the line the
    statement names best, once per quote.
    """
    facts = [fact for claim in claims for fact in _facts(claim)]
    if not facts:
        return []
    weights = _weights(facts)
    fields = own_fields(claims)
    units = _statements(draft)
    findings: list[Finding] = []
    for index, statement in enumerate(units):
        # A difference is compared with differences (`_difference_findings`).
        deltas = _deltas(statement)
        written = [value for value in _values(statement) if value[2] not in deltas]
        if not written:
            continue
        # Where every document has its own date, a draft's is not another document's.
        own = about_the_document(statement)
        own = own if own in fields else None
        alone = _subject(statement)
        before = units[index - 1] if index else ""
        with_before = _subject(f"{before} {statement}") if before else frozenset()
        earlier = {k for k, _v, _t in _values(before)} if before else set()
        # Two back, when neither of the two states a value: "Meet Monzo Perks,
        # our favourite tier. It costs £5 a month."
        two_back = units[index - 2] if index > 1 else ""
        with_two = _subject(f"{two_back} {before} {statement}") if two_back else frozenset()
        earliest = earlier | ({k for k, _v, _t in _values(two_back)} if two_back else set())
        for kind, value, exact in written:
            # A statement says what its subject is, or the one before it does
            # when that one has no value of its own kind: "Our gift box is
            # back. Now just Rs 999."
            windows = [alone] + ([with_before] if with_before and kind not in earlier else [])
            if with_two and kind not in earliest:
                windows.append(with_two)
            period, period_text = _period(statement, exact) if kind == "money" else ("", "")
            # A fact can state two values of one kind ("Orders below Rs 999 pay
            # Rs 79"): a statement that repeats either one agrees with it.
            stated = [
                (v, _period(statement, t)[0] if kind == "money" else "", t)
                for k, v, t in written
                if k == kind
            ]
            matched: list[tuple[float, _Fact]] = []
            agreed = False
            for fact in facts:
                mine = [v for v in fact.values if v[0] == kind]
                if not mine or (own and about_the_document(fact.claim["claim"]) == own):
                    continue
                score = max(_about(fact, words, weights.get(kind, {})) for words in windows)
                if not score:
                    continue
                ends = _range_ends(fact.claim["claim"], kind)
                if any(
                    _agrees(kind, v, *said) for v in mine if v[2] not in ends for said in stated
                ) or any(
                    _within(statement, kind, value, exact, ends[v[2]]) for v in mine if v[2] in ends
                ):
                    agreed = True
                    break
                matched.append((score, fact))
            if agreed or not matched:
                continue
            top = max(score for score, _fact in matched)
            best = next(fact for score, fact in matched if score == top)
            same = [v for v in best.values if v[0] == kind]
            # Only the period differs ("£9 a year" for "£9 a month"): say both.
            only_period = any(v[1] == value for v in same)
            ends = _range_ends(best.claim["claim"], kind)
            only_period = only_period and not ends
            quote = exact + period_text if only_period else exact
            said_range = _range_ends(statement, kind).get(exact)
            if said_range and ends:
                quote = said_range.text
            if any(f.quote == quote for f in findings):
                continue
            label = kind.split(":")[0]
            expected = " or ".join(
                dict.fromkeys(
                    (
                        ends[t].text
                        if t in ends
                        else t + (_period(best.claim["claim"], t)[1] if only_period else "")
                    )
                    for _k, _v, t, _p in same
                )
            )
            # The same line in two documents (a kit synced as Word and as PDF)
            # is one finding that names both; `check_draft` merges them.
            for _score, fact in matched:
                if fact.claim["claim"].casefold() != best.claim["claim"].casefold():
                    continue
                findings.append(
                    Finding(
                        "number",
                        fact.claim["id"],
                        fact.claim["claim"],
                        fact.claim["path"],
                        quote,
                        f"The draft says {quote} where approved memory says {expected} ({label}).",
                        expected=expected,
                        near=statement,
                    )
                )
    return findings


#: Where a sentence ends: the two lines a difference compares are named
#: anywhere in it ("Monzo Extra costs £3 a month, £6 less than Perks").
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[^\s\d])|\n+")


def _difference_findings(
    draft: str, claims: list[dict[str, str]]
) -> tuple[list[Finding], frozenset[str]]:
    """Differences in the draft checked against the two approved values they compare.

    "Monzo Perks is £10 cheaper than Monzo Max" names two approved lines, £9 and
    £19, and £10 is the difference between them: it is supported, though no
    line states £10. "£12 more" for the same two is a finding that says £10.
    A difference in a sentence that names one line or three is left to the
    other checks ("Save £7 on Perks" states a price no line states).

    Returns the findings and the quotes of the differences that agree.
    """
    facts = [fact for claim in claims for fact in _facts(claim)]
    if len(facts) < 2:
        return [], frozenset()
    weights = _weights(facts)
    only_one = _words_of_one(facts)
    findings: list[Finding] = []
    agreed: set[str] = set()
    for sentence in (u.strip() for u in _SENTENCE_BREAK.split(draft) if u and u.strip()):
        deltas = _deltas(sentence)
        if not deltas:
            continue
        words = _subject(sentence)
        for kind, value, exact in _values(sentence):
            if exact not in deltas or kind not in ("money", "percent"):
                continue
            # The lines the sentence names, each once, that state one value of the kind.
            named: dict[str, tuple[_Fact, tuple[str, str, str, str]]] = {}
            for fact in facts:
                mine = [v for v in fact.values if v[0] == kind]
                if _range_ends(fact.claim["claim"], kind):
                    continue
                if len(mine) == 1 and (
                    _about(fact, words, weights.get(kind, {}))
                    or fact.subject & words & only_one.get(kind, frozenset())
                ):
                    named.setdefault(fact.claim["claim"].casefold(), (fact, mine[0]))
            if len(named) != 2:
                continue
            (first, a), (_second, b) = sorted(
                named.values(), key=lambda pair: _first_mention(sentence, pair[0], words)
            )
            if a[3] and b[3] and a[3] != b[3]:
                continue
            difference = abs(float(a[1]) - float(b[1]))
            if math.isclose(difference, float(value)):
                agreed.add(exact)
                continue
            shown = f"{difference:g}" if difference == int(difference) else f"{difference:.2f}"
            # The draft's own form with the right number: "£12" becomes "£10".
            # A scale word goes with the number it scaled ("Rs 1.5 lakh").
            expected = re.sub(
                rf"[\d,.]*\d(?:\s?(?:{_SCALE}))?", shown, exact, count=1, flags=re.IGNORECASE
            )
            findings.append(
                Finding(
                    "number",
                    first.claim["id"],
                    first.claim["claim"],
                    first.claim["path"],
                    exact,
                    f"The draft says {exact} where approved memory says {expected}: "
                    f"{a[2]} and {b[2]} ({'price' if kind == 'money' else 'percentage'} "
                    "difference).",
                    expected=expected,
                    near=sentence,
                )
            )
    return findings, frozenset(agreed)


_UP = r"grew|grown|grows|rose|risen|rises|increased|increases|climbed|climbs|gained|gains|up"
_DOWN = (
    r"fell|fallen|falls|dropped|drops|decreased|decreases|declined|declines|shrank|shrunk|"
    r"shrinks|down"
)
_RISE = r"increase|rise|growth|gain"
_FALL = r"decrease|fall|drop|decline|reduction"


@per_line
def _directions(statement: str) -> tuple[tuple[str, str, bool, str, frozenset[str]], ...]:
    """`(kind, value, whether it went up, exact phrase, subject)` for each change it states.

    "Revenue grew 12%" and "a 12% drop in returns". A sentence with a negation
    states no direction, and "up to 25%" is a limit.
    """
    if _NEGATION.search(statement):
        return ()
    found = []
    for kind, value, exact in _values(statement):
        at = statement.find(exact)
        before = re.search(
            rf"\b(?:(?P<up>{_UP})|(?P<down>{_DOWN}))\s+(?:by\s+|about\s+|around\s+|nearly\s+)*$",
            statement[:at],
            re.IGNORECASE,
        )
        after = re.match(
            rf"\s+(?:(?P<up>{_RISE})|(?P<down>{_FALL}))\b", statement[at + len(exact) :], re.I
        )
        if bool(before) == bool(after):
            continue
        match = before or after
        phrase = f"{match.group(0)}{exact}" if before else f"{exact}{match.group(0)}"
        words = _subject(statement.replace(phrase, " "))
        found.append((kind, value, bool(match.group("up")), phrase, words))
    return tuple(found)


def _direction_findings(draft: str, claims: list[dict[str, str]]) -> list[Finding]:
    """A change stated the wrong way round: "fell 12%" where memory says "grew 12%".

    The values agree, so no other check sees it. Read only when both sentences
    give the same value a direction and are about the same thing.
    """
    approved = [
        (claim, *change)
        for claim in claims
        for unit in _units(claim["claim"])
        for change in _directions(unit)
    ]
    if not approved:
        return []
    findings: list[Finding] = []
    for statement in _statements(draft):
        for kind, value, up, phrase, words in _directions(statement):
            same = [
                (claim, their_up, their_phrase)
                for claim, their_kind, their_value, their_up, their_phrase, theirs in approved
                if (kind, value) == (their_kind, their_value)
                and words & theirs
                and len(words & theirs) * 2 >= len(theirs)
            ]
            if not same or any(their_up == up for _claim, their_up, _phrase in same):
                continue
            claim, _up, expected = same[0]
            findings.append(
                Finding(
                    "number",
                    claim["id"],
                    claim["claim"],
                    claim["path"],
                    phrase,
                    f"The draft says {phrase} where approved memory says {expected}.",
                    expected=expected,
                    near=statement,
                )
            )
    return findings


def _words_of_one(facts: list[_Fact]) -> dict[str, frozenset[str]]:
    """Per kind, the subject words exactly one line stating one value of it has.

    Copy drops the brand: "Perks is £10 cheaper than Max" names the Perks and Max
    lines by one word each, and `_about` asks for two. A word no other priced line
    has names its line alone. A word two lines share ("Pro" for a plan and a
    feature of another plan) names neither, so it is never enough.
    """
    counts: dict[str, dict[str, int]] = {}
    for fact in facts:
        for kind in {v[0] for v in fact.values}:
            if sum(1 for v in fact.values if v[0] == kind) != 1:
                continue
            for word in fact.subject:
                if len(word) >= 3:
                    of_kind = counts.setdefault(kind, {})
                    of_kind[word] = of_kind.get(word, 0) + 1
    return {
        kind: frozenset(word for word, n in words.items() if n == 1)
        for kind, words in counts.items()
    }


def _first_mention(sentence: str, fact: _Fact, words: frozenset[str]) -> int:
    """Where the sentence first names the fact, to tell its two sides apart."""
    lowered = sentence.lower()
    found = [lowered.find(word) for word in fact.subject & words]
    found = [at for at in found if at >= 0]
    return min(found, default=len(sentence))


# ------------------------------------------------------------------ limits on values

#: The comparison a phrase before a value states, and the phrases that state a
#: limit on their own ("up to 25%"), without a "not" or "never" before them.
_BOUND_PHRASES = [
    ("lt", r"under|less than|fewer than|below|faster than|sooner than|shorter than"),
    ("le", r"within|at most|no more than|up to|maximum of"),
    ("gt", r"over|more than|above|exceeds?|exceeding|longer than|beyond|slower than"),
    ("ge", r"at least|no less than|minimum of"),
]
_BOUND = re.compile(
    r"(?<![\w'])(?:"
    + "|".join(f"(?P<{op}>{words})" for op, words in _BOUND_PHRASES)
    + r")(?![\w'])\s+(?:a\s+|of\s+)?",
    re.IGNORECASE,
)
_CAP_ON_ITS_OWN = re.compile(
    r"^(?:at most|no more than|up to|maximum of|at least|no less than|minimum of)$", re.I
)
_RULE_NEGATION = re.compile(
    r"(?<![\w'])(?:not|never|don['’]t|cannot|can['’]t|mustn['’]t|no(?!\s+(?:more|less|fewer)\b))"
    r"(?![\w'])",
    re.IGNORECASE,
)
_OPPOSITE = {"lt": "ge", "le": "gt", "gt": "le", "ge": "lt"}
_BOUND_KINDS = ("money", "percent", "duration")
_HOURS = {"hour": 1, "day": 24, "week": 168, "month": 720, "year": 8760}
_HOURS.update({"minute": 1 / 60, "second": 1 / 3600, "millisecond": 1 / 3_600_000})
#: Words a limit is phrased with, not what it is about.
_BOUND_GLUE = frozenset(
    """do not never no don dont must should always promise say state claim mention
    write use under over than least most more less fewer up within exceed exceeding
    beyond above below faster sooner longer shorter slower maximum minimum any take
    takes""".split()
)


#: What a limit on a discount is phrased with, and the words for "any of
#: them": with these gone, "Never offer more than 10% off any plan" names no
#: product and limits every discount.
_DISCOUNT_WORDS = frozenset(
    """offer off discount discounts save saving savings sale deal deals plan plans product
    products price prices tier tiers item items everything anything""".split()
)


@dataclass(frozen=True)
class Bound:
    """What an approved rule allows a value to be: `op` against `limit`."""

    kind: str
    op: str
    limit: float
    #: The rule's own value, as written ("48 hours").
    text: str
    subject: frozenset[str]
    #: The rule limits a discount or a difference ("more than 10% off"), so it
    #: is compared with the draft's discounts, not its prices.
    delta: bool = False

    @property
    def allowed(self) -> str:
        return {
            "lt": f"under {self.text}",
            "le": f"{self.text} or less",
            "gt": f"over {self.text}",
            "ge": f"{self.text} or more",
        }[self.op]

    def admits(self, value: float) -> bool:
        return {
            "lt": value < self.limit,
            "le": value <= self.limit,
            "gt": value > self.limit,
            "ge": value >= self.limit,
        }[self.op]


def _magnitude(kind: str, value: str) -> tuple[str, float] | None:
    """A value as a number comparable with others of its kind: durations in hours."""
    try:
        number = float(value.split()[0])
    except (ValueError, IndexError):
        return None
    if kind.startswith("duration:"):
        hours = _HOURS.get(kind.split(":", 1)[1])
        return ("duration", number * hours) if hours else None
    return (kind, number) if kind in _BOUND_KINDS else None


def _prefixes(words: Iterable[str]) -> frozenset[str]:
    return frozenset(word[:5] for word in words if not word.isdigit())


def bound_rule(rule: str, section: str = "") -> Bound | None:
    """The limit a rule puts on a price, a percentage or a duration, if it puts one.

    "Do not promise delivery in under 48 hours" allows 48 hours or more, and
    "Discounts never exceed 30%" allows 30% or less. A rule bounds a value only
    when it forbids one side ("not", "never") or caps it on its own ("up to",
    "at least"): "Orders below Rs 999 pay Rs 79" states a condition, not a
    limit. Lengths and counts of marks are a channel's limits, not these.
    """
    for match in _BOUND.finditer(rule):
        value = next(
            (
                found
                for found in _values(rule[match.end() :])
                if rule[match.end() :].startswith(found[2])
            ),
            None,
        )
        if value is None:
            continue
        measured = _magnitude(value[0], value[1])
        if measured is None:
            continue
        op = next(name for name in ("lt", "le", "gt", "ge") if match.group(name))
        phrase = match.group(op)
        negated = bool(_RULE_NEGATION.search(rule[: match.start()]))
        if not negated and not _CAP_ON_ITS_OWN.match(phrase):
            continue
        delta = value[2] in _deltas(rule)
        subject = _prefixes(
            word
            for word in _subject(f"{section} {rule}")
            if word not in _BOUND_GLUE and not (delta and word in _DISCOUNT_WORDS)
        )
        if not subject and not delta:
            continue
        return Bound(
            kind=measured[0],
            op=_OPPOSITE[op] if negated else op,
            limit=measured[1],
            text=value[2],
            subject=subject,
            delta=delta,
        )
    return None


def _bound_findings(draft: str, claim: dict[str, str]) -> list[Finding]:
    """Values in the draft on the wrong side of the claim's limit, about its subject.

    A limit on a discount that names no product ("Never offer more than 10% off
    any plan") is about every discount the draft offers, and only discounts:
    "Save 25% on Monzo Perks" breaks it, and "1% cashback" does not.
    """
    bound = bound_rule(claim["claim"], claim.get("section", ""))
    if bound is None:
        return []
    findings: list[Finding] = []
    for context, statement in _windows(draft):
        if bound.subject:
            shared = bound.subject & _prefixes(_subject(f"{context} {statement}"))
            if not shared or (len(bound.subject) >= 3 and len(shared) < 2):
                continue
        deltas = _deltas(statement) if bound.delta else frozenset()
        for kind, value, exact in _values(statement):
            if bound.delta and exact not in deltas:
                continue
            measured = _magnitude(kind, value)
            if measured is None or measured[0] != bound.kind or bound.admits(measured[1]):
                continue
            if any(f.quote == exact for f in findings):
                continue
            findings.append(
                Finding(
                    "bound",
                    claim["id"],
                    claim["claim"],
                    claim["path"],
                    exact,
                    f"The draft says {exact}, and an approved rule allows only {bound.allowed}.",
                    expected=bound.allowed,
                    near=statement,
                )
            )
    return findings


# ------------------------------------------------------------- unsupported values

#: The kinds of value a draft must not state unless approved memory does. A
#: made-up price, discount or date is the error a reader acts on, and the one a
#: model makes most when its context is silent. Weights, durations and lengths
#: are left out: "a 2-minute read" or "250 g of leaves" are rarely claims.
UNSUPPORTED_KINDS = ("money", "percent", "date")


def _supported(kind: str, value: str, known: list[tuple[str, str]]) -> bool:
    if kind == "date":
        return any(k == "date" and (_same_date(v, value) or _same_date(value, v)) for k, v in known)
    return any(k == kind and v == value for k, v in known)


@per_line
def _line_parts(text: str, section: str) -> _Parts | None:
    """Every value a line states, and what the line is about, limits included.

    Unlike `_fact_parts`, a line that states a threshold ("Free shipping on
    orders over €50") counts: it is what a draft about free shipping is about.
    """
    found = _values(text)
    if not found:
        return None
    subject = _subject(f"{section} {text}", [kind for kind, _v, _t in found])
    if not subject:
        return None
    return tuple((kind, value, exact, "") for kind, value, exact in found), subject


def _unsupported_findings(
    draft: str, claims: list[dict[str, str]], also: Iterable[str]
) -> list[Finding]:
    """Prices, percentages and dates in the draft that no approved line states.

    A value counts as stated by the lines the draft's sentence is about. "Free
    shipping on orders over €30" in a kit where free shipping starts at €50 and
    the Team plan costs €30 stated a value the kit has, about something else, and
    passed. When the sentence is about no line that states a value of its kind,
    any approved line stating it is enough, as before; so is a discount or a
    difference ("Save £7", "10% off"), which is not a price of what it is about.
    When exactly one line is about it, with one value of the kind, the finding
    is that line's value written wrong, and says what it should be.
    """
    also = list(also)
    given = [(kind, value) for text in also for kind, value, _exact in _values(text)]
    known = [
        (kind, value)
        for text in [*(claim["claim"] for claim in claims), *also]
        for kind, value, _exact in _values(text)
    ]
    lines = []
    for claim in claims:
        if _RULE_NEGATION.search(claim["claim"]):
            # A rule's value is a limit, not something a draft states: it can
            # stand behind a value (as before), never narrow which ones count.
            continue
        parts = _line_parts(claim["claim"], claim.get("section", ""))
        if parts is not None:
            lines.append(_Fact(claim, *parts))
    weights = _weights(lines)
    fields = own_fields(claims)
    statements = _statements(draft)
    findings: list[Finding] = []
    seen: set[str] = set()
    # In the order the draft says them, so the instructions read top to bottom.
    occurrence: dict[str, int] = {}
    for kind, value, exact in sorted(_values(draft), key=lambda found: draft.find(found[2])):
        # The k-th time a value is written is read in the k-th statement that
        # has it: "€30" as a price and again as a threshold are two values.
        nth = occurrence.get(exact, 0)
        occurrence[exact] = nth + 1
        if kind not in UNSUPPORTED_KINDS or exact.lower() in seen:
            continue
        having = [part for part in statements if exact in part]
        statement = having[min(nth, len(having) - 1)] if having else draft
        if about_the_document(statement) in fields:
            # When a draft was written is for its writer to say.
            continue
        about = []
        words = _subject(statement)
        delta = exact in _deltas(statement)
        if not delta:
            about = [
                line
                for line in lines
                if any(v[0] == kind for v in line.values)
                and _about(line, words, weights.get(kind, {}))
            ]
        stated = [(v[0], v[1]) for line in about for v in line.values] + given if about else known
        said = _range_ends(statement, kind).get(exact)
        if said is None and _supported(kind, value, stated):
            continue
        # A line that states the value on its own, not as one end of a range.
        if any(
            v[0] == kind and _supported(kind, value, [v[:2]])
            for line in about or lines
            for v in line.values
            if v[2] not in _range_ends(line.claim["claim"], kind)
        ):
            continue
        # "Discounts are between 10% and 25%" supports 15%: in a sentence about the
        # line, or one that shares a word with it, or for a discount ("15% off").
        spans = [
            span
            for line in about or lines
            if about
            or words & line.subject
            or (delta and line.subject & {_stem(word) for word in _DISCOUNT_WORDS})
            for span in _ranges(line.claim["claim"])
        ] + [span for text in also for span in _ranges(text)]
        if said is not None and not about:
            # As for a single value: any approved line stating it is enough.
            spans += [
                span
                for claim in claims
                for span in _ranges(claim["claim"])
                if (span.low, span.high) == (said.low, said.high)
            ]
        spans = [span for span in spans if span.kind == kind]
        if any(_within(statement, kind, value, exact, span) for span in spans):
            continue
        if said is not None:
            exact = said.text
        seen.add(exact.lower())
        theirs = []
        for line in about:
            ends = _range_ends(line.claim["claim"], kind)
            written = dict.fromkeys(
                ends[v[2]].text if v[2] in ends else v[2] for v in line.values if v[0] == kind
            )
            theirs += [(line, text) for text in written]
        if len(theirs) == 1:
            line, written = theirs[0]
            findings.append(
                Finding(
                    "number",
                    line.claim["id"],
                    line.claim["claim"],
                    line.claim["path"],
                    exact,
                    f"The draft says {exact} where approved memory says {written}.",
                    expected=written,
                    near=statement,
                )
            )
            continue
        label = {"money": "price", "percent": "percentage", "date": "date"}[kind]
        detail = f"The draft states the {label} {exact}, and no approved line does."
        if about and _supported(kind, value, known):
            detail = (
                f"The draft states the {label} {exact}; an approved line states it about "
                "something else, and none of the lines about this does."
            )
        findings.append(Finding("unsupported", "", "", "", exact, detail, near=statement))
    return findings


# ------------------------------------------------------- counts, rates and versions

#: The words a count follows: "about 60 adults". After a name ("Trail 2 costs") or
#: a label ("step 2 covers") a number says which one, not how many.
_BEFORE_COUNT = frozenset(
    """a about all almost and are around at by each every exactly for from had has have in
    includes including into is just least limit limited maximum minimum most nearly of on
    only or our over plus than the their to total under up was were with within""".split()
)
_LABELS = frozenset(
    """adr appendix article case chapter clause day example exhibit figure floor grade group
    issue item kep level line lot no node number option page paragraph part phase plan pod
    point pr question release rfc risk room round rule sample scenario section slide stage
    step table task team test tier type unit v version volume week year zone""".split()
)
_IRREGULAR = frozenset("children men people women".split())
#: Ends in "s" and is not a plural, or is a unit with a kind of its own.
_NOT_COUNTED = frozenset("""is was has does this its as us plus versus minus always perhaps
    hours days weeks months years minutes seconds
    adds allows applies becomes begins causes comes contains costs covers describes does
    explains fails follows gets gives goes has includes makes means needs requires says
    shows takes uses""".split())
_COUNT = re.compile(
    r"(?<![\w.,/#$€£₹:-])(?P<n>\d{1,3}(?:,\d{2,3})+|\d+)\+?\s+"
    r"(?P<first>[a-z][a-z-]*[a-z])(?:\s+(?P<second>[a-z][a-z-]*[a-z]))?"
)
_RATE_UNITS = {"s": "second", "sec": "second", "min": "minute", "h": "hour", "hr": "hour"}
_RATE = re.compile(
    rf"(?<![\w.,/$€£₹-])(?P<n>{_AMOUNT})\s?(?:[a-z]+\s+)?(?:[a-z]+\s*)?"
    r"(?:\b(?:per|an?|each|every)\s+|/\s?)"
    r"(?P<unit>second|sec|s|minute|min|hour|hr|h|day|week|month|year)\b"
)
_VERSION = re.compile(r"\b(?P<name>[A-Z][A-Za-z+#]*)\s+v?(?P<n>\d+(?:\.\d+)*)(?![\w%,.-]*\w)")


@per_line
def _tallies(text: str) -> tuple[tuple[str, str, str], ...]:
    """Counts, rates and versions, as `_values` gives values: "60 adults", "100 per minute".

    Kept apart from `_values`, whose text is cut out of what a line is about: "Trail
    2" and "Trail 3" are two things, and a 2 read as a value would make them one.
    """
    if not any(map(str.isdigit, text)):
        return ()
    found: list[tuple[str, str, str]] = []
    # Dates, prices and ranges are read elsewhere, and the 5 of "3-5 days" is no count.
    taken = [text.find(exact) for _k, _v, exact in _values(text)]
    taken_until = {at: at + len(v[2]) for at, v in zip(taken, _values(text))}

    def free(at: int) -> bool:
        return not any(start <= at < end for start, end in taken_until.items())

    for match in _RATE.finditer(text):
        if free(match.start()):
            taken_until[match.start()] = match.end()
            unit = match.group("unit")
            kind = f"rate:{_RATE_UNITS.get(unit, unit)}"
            found.append((kind, _norm_amount(match.group("n")), match.group(0)))
    for match in _COUNT.finditer(text):
        number = match.group("n")
        if not free(match.start()) or re.fullmatch(r"(?:19|20)\d\d", number):
            continue
        before = text[: match.start()].rstrip()
        word = re.search(r"[\w'’-]+$", before)
        if word and word.group(0).lower() not in _BEFORE_COUNT:
            if word.group(0)[0].isupper() or word.group(0).lower() in _LABELS:
                continue
        first, second = match.group("first"), match.group("second") or ""
        noun = end = ""
        for candidate, name in ((first, "first"), (second, "second")):
            plural = candidate in _IRREGULAR or (
                candidate.endswith("s") and not candidate.endswith(("ss", "us", "is"))
            )
            if plural and candidate not in _NOT_COUNTED:
                noun, end = candidate, match.end(name)
                break
            if candidate in _STOP or candidate in _BEFORE_COUNT:
                break
        if not noun and number == "1" and first not in _STOP | _BEFORE_COUNT:
            noun, end = first, match.end("first")
        if not noun:
            continue
        after = text[end:].split()[:1]
        if noun == "times" and after and after[0].lower() in ("as", "faster", "more", "the"):
            continue
        taken_until[match.start()] = end
        exact = text[match.start() : end]
        found.append((f"count:{_stem(noun)}", _norm_amount(number), exact))
    for match in _VERSION.finditer(text):
        name = match.group("name").lower()
        if free(match.start("n")) and not {name, name.rstrip("s")} & (_LABELS | _BEFORE_COUNT):
            found.append((f"version:{name}", match.group("n"), match.group(0)))
    return tuple(found)


def _without(text: str, tallies: Iterable[tuple[str, str, str]]) -> str:
    """A text with the numbers of its tallies taken out, and their nouns left in."""
    for kind, _value, exact in tallies:
        if not kind.startswith("version:"):
            text = text.replace(exact, re.sub(r"^[\d.,+]+", "", exact))
    return text


def _is_limit(text: str, exact: str) -> bool:
    """ "Up to 5 users" and "over 500 teams" allow other counts, so none differs from them."""
    before = text[: text.find(exact)]
    return bool(
        re.search(rf"(?:{'|'.join(words for _op, words in _BOUND_PHRASES)})\s+$", before, re.I)
        or re.search(rf"\d{_RANGE_TO}$", before)
        or re.search(r"\bbetween\s+\S+\s+and\s+$", before, re.I)
        or exact.split()[0].endswith("+")
    )


def _count_findings(draft: str, claims: list[dict[str, str]]) -> list[Finding]:
    """Counts of the same noun, about the same thing, that differ.

    "Failed jobs are retried 3 times" against an approved "retried 8 times". Rates
    and versions are only listed when they differ: "PostgreSQL 14" may be the one
    being replaced.
    """
    facts = []
    for claim in claims:
        text = claim["claim"]
        if _NEGATION.search(text):
            continue
        tallies = [t for t in _tallies(text) if t[0].startswith("count:")]
        firm = tuple((*t, "") for t in tallies if not _is_limit(text, t[2]))
        if firm:
            subject = _subject(f"{claim.get('section', '')} {_without(text, tallies)}")
            facts.append(_Fact(claim, firm, subject))
    if not facts:
        return []
    weights = _weights(facts)
    findings: list[Finding] = []
    for statement in _statements(draft):
        tallies = [t for t in _tallies(statement) if t[0].startswith("count:")]
        if not tallies or _NEGATION.search(statement):
            continue
        words = _subject(_without(statement, tallies))
        for kind, value, exact in tallies:
            if _is_limit(statement, exact):
                continue
            about = [
                (score, fact)
                for fact in facts
                if any(v[0] == kind for v in fact.values)
                and len(fact.subject & words) >= 2
                and (score := _about(fact, words, weights.get(kind, {})))
            ]
            if not about or any(
                v[0] == kind and v[1] == value for _score, fact in about for v in fact.values
            ):
                continue
            best = max(about, key=lambda found: found[0])[1]
            expected = " or ".join(
                dict.fromkeys(text for k, _v, text, _p in best.values if k == kind)
            )
            for _score, fact in about:
                if fact.claim["claim"].casefold() == best.claim["claim"].casefold():
                    findings.append(
                        Finding(
                            "number",
                            fact.claim["id"],
                            fact.claim["claim"],
                            fact.claim["path"],
                            exact,
                            f"The draft says {exact} where approved memory says {expected} "
                            "(count).",
                            expected=expected,
                            near=statement,
                        )
                    )
    return findings


# ------------------------------------------------------------- values not compared


def _same_amount(kind: str, value: str, other_kind: str, other: str) -> bool:
    """The same amount, in whatever unit: "60 minutes" is "1 hour"."""
    if kind == other_kind == "date":
        return _same_date(other, value) or _same_date(value, other)
    if kind.startswith("version:") and kind == other_kind:
        return f"{value}.".startswith(f"{other}.") or f"{other}.".startswith(f"{value}.")
    if kind == other_kind:
        return value == other
    if kind.startswith("duration:") and other_kind.startswith("duration:"):
        mine, theirs = _magnitude(kind, value), _magnitude(other_kind, other)
        return bool(mine and theirs and math.isclose(mine[1], theirs[1], rel_tol=1e-9))
    if kind.startswith("size:") and other_kind.startswith("size:"):
        steps = ("byte", "kb", "mb", "gb", "tb")
        apart = steps.index(kind[5:]) - steps.index(other_kind[5:])
        return any(
            math.isclose(float(value) * base**apart, float(other), rel_tol=1e-9)
            for base in (1000, 1024)
        )
    return False


def _measures(text: str) -> tuple[tuple[str, str, str], ...]:
    return _values(text) + _tallies(text)


def _stated(text: str) -> tuple[tuple[str, str, str], ...]:
    """Every value a person can compare: the amounts, and the times, days and months."""
    return _measures(text) + moments(text)


#: Words that say when and not what about: a line about a year's notice is not about
#: everything else that happens in a year.
_CALENDAR = frozenset(stem(word) for word in "day days week weeks month months year years".split())


def _topic(text: str, values: Iterable[tuple[str, str, str]]) -> frozenset[str]:
    """What a sentence is about once its values are gone, whatever form the words are in.

    `_subject` keeps "cancel" and "cancelled" apart, which is safe where a shared word
    makes a finding. Here it only brings a line to a reader.
    """
    values = tuple(values)
    for _kind, _value, exact in moments(text):
        text = text.replace(exact, " ")
    text = _without(text, [one for one in values if one[0].split(":")[0] in ("count", "rate")])
    for _kind, pattern in _VALUES:
        text = pattern.sub(" ", text)
    words = (word.lower() for word in _WORD.findall(composed(text)))
    kept = {stem(word) for word in words if word not in _STOP and len(word) > 1}
    return (frozenset(kept) - _CALENDAR) | frozenset(_BARE_NUMBER.findall(text))


@per_line
def _measured(text: str, section: str) -> tuple[tuple, frozenset[str]]:
    """An approved line's numbers, and the words that say what they are about."""
    values = _stated(text)
    return values, _topic(f"{section} {text}", values) if values else frozenset()


def _states(kind: str, value: str, other_kind: str, other: str) -> bool:
    """`_same_amount`, except that 30 days is not a month: one is near enough to the other
    not to be called wrong, and too far from it to be passed over in silence."""
    long = [one.removeprefix("duration:") in ("month", "year") for one in (kind, other_kind)]
    if kind.startswith("duration:") and long[0] != long[1]:
        return False
    return _same_amount(kind, value, other_kind, other)


def _not_compared(
    draft: str,
    claims: list[dict[str, str]],
    settled: Iterable[str],
    also: Iterable[str],
    unsupported: bool,
) -> list[dict[str, Any]]:
    """The draft's numbers about something approved lines cover that nothing settled.

    "Refunds are open for 60 days" shares one word with "Customers can ask for a
    refund within 30 days", too few to call it wrong, so it passed under "No
    problems found". It is listed with the approved line nearest to it, for a
    person, and with the line that states the same amount if there is one: "Your video
    visit costs $60" is nearest in words to the price of a missed appointment, and right
    by the price of telehealth.

    Times, days of the week, months, days of the month and durations in words are listed
    the same way (`verilore.moments`). A value is settled by a finding, by an approved line
    that shares a word and states it, by a limit it keeps to, or by the request. A value
    about something no approved line with such a value mentions is not listed: memory is
    silent on it.
    """
    settled = {quote.casefold() for quote in settled}
    given = [found for text in also for found in _stated(text)]
    lines = []
    count: dict[str, int] = {}
    for claim in claims:
        numbers, words = _measured(claim["claim"], claim.get("section", ""))
        if not numbers:
            continue
        lines.append((claim, numbers, words))
        for word in words:
            count[word] = count.get(word, 0) + 1
    if not lines:
        return []
    # A word most of the lines share ("plan" in a price list) names none of them.
    common = {word for word, n in count.items() if n > 3 and n * 2 > len(lines)}

    def weight(words: Iterable[str]) -> float:
        return sum(math.log((len(lines) + 1) / count[word]) for word in words)

    units = _statements(draft)
    found: list[dict[str, Any]] = []
    listed: set[str] = set()
    for index, statement in enumerate(units):
        numbers = _stated(statement)
        if not numbers:
            continue
        own = _topic(statement, numbers)
        earlier = " ".join(units[max(0, index - 2) : index])
        before = _topic(earlier, _stated(earlier))
        # The first half of the same sentence: "As a new patient, get here 10 minutes early".
        previous = units[index - 1].rstrip() if index else "."
        opening = frozenset() if previous.endswith((".", "!", "?")) else _topic(previous, ())
        deltas = _deltas(statement)
        for kind, value, exact in numbers:
            quote = exact.casefold()
            if quote in listed or exact in deltas:
                continue
            if any(quote in other or other in quote for other in settled):
                continue
            if kind in UNSUPPORTED_KINDS and not unsupported:
                continue
            if any(_states(kind, value, k, v) for k, v, _t in given):
                continue
            near = [(line, shared) for line in lines if (shared := line[2] & (own | before))]
            if any(
                _states(kind, value, k, v)
                for (_c, numbers_, _w), _s in near
                for k, v, _t in numbers_
            ):
                continue
            if any(
                _within(statement, kind, value, exact, span)
                for (claim, _n, _w), _s in near
                for span in _ranges(claim["claim"])
                if span.kind == kind
            ) or any(_kept_limit(kind, value, line[0]) for line, _shared in near):
                continue
            family = kind.split(":")[0]
            # Only a line with a number of the same sort helps a reader: a duration for
            # a duration, and a count of the same thing for a count. "Tours begin at
            # 11:00 and 15:30" is two statements, and the second is about the first's.
            for words in (own, opening):
                nearest = [
                    (any(k == kind for k in kinds), weight(shared), line[0])
                    for line in lines
                    if (shared := line[2].intersection(words) - common)
                    and (kinds := [k for k, _v, _t in line[1] if k.split(":")[0] == family])
                    and (kind in kinds or family not in ("count", "version"))
                ]
                if nearest:
                    break
            else:
                continue
            claim = max(nearest, key=lambda item: item[:2])[2]
            # The line that states this very amount, in other words than the draft's.
            same = next(
                (
                    line[0]
                    for line in lines
                    if line[0] is not claim
                    and any(_states(kind, value, k, v) for k, v, _t in line[1])
                ),
                None,
            )
            listed.add(quote)
            at = _with_span(draft, Finding("", "", "", "", exact, "", near=statement))
            found.append(
                {
                    "quote": exact,
                    "statement": statement,
                    "start": at.start,
                    "end": at.end,
                    "claim_id": claim["id"],
                    "claim": claim["claim"],
                    "path": claim["path"],
                    **({"same_amount": same["claim"], "same_path": same["path"]} if same else {}),
                }
            )
    return found


_AHEAD = re.compile(
    rf"(?:{_DURATION_UNIT})['’]?\s+(?:before|beforehand|in advance|ahead|prior|notice)\b", re.I
)


def _kept_limit(kind: str, value: str, claim: dict[str, str]) -> bool:
    """Whether a line sets a limit on values like this one, and it keeps to it."""
    if kind.startswith("count:"):
        text = claim["claim"]
        for other, limit, exact in _tallies(text):
            before = text[: text.find(exact)]
            if other == kind and re.search(r"(?:up to|at most|no more than|maximum of) $", before):
                return float(value) <= float(limit)
            if other == kind and re.search(r"(?:at least|no less than|minimum of) $", before):
                return float(value) >= float(limit)
        return False
    if kind.startswith("duration:") and _AHEAD.search(claim["claim"]):
        # "Cancel up to 48 hours before" is not kept to at 24 hours before.
        return False
    bound = bound_rule(claim["claim"], claim.get("section", ""))
    measured = _magnitude(kind, value)
    return bool(bound and measured and measured[0] == bound.kind and bound.admits(measured[1]))


# ------------------------------------------------------------- channel limits

#: What a channel line limits, and how to find the number.
_LIMITS = {
    "characters": re.compile(r"(\d[\d,]*)\s*(?:characters?|chars?)\b", re.I),
    "words": re.compile(r"(\d[\d,]*)\s*words?\b", re.I),
    "hashtags": re.compile(
        r"hashtags?\s*:?\s*(?:(\d+)\s*(?:at most|max(?:imum)?)|(?:at most|up to|max(?:imum)?)"
        r"\s*(\d+)|(none|no|0)\b)|(?:at most|up to|no more than)\s*(\d+)\s*hashtags?"
        r"|\bno hashtags\b",
        re.I,
    ),
    "emojis": re.compile(
        r"emojis?\s*:?\s*(?:(\d+)\s*(?:at most|max(?:imum)?)|(?:at most|up to|max(?:imum)?)"
        r"\s*(\d+)|(none|no|0)\b)|(?:at most|up to|no more than)\s*(\d+)\s*emojis?"
        r"|\bno emojis\b",
        re.I,
    ),
}
#: A length is a limit only when the line says so: "Length: 150 characters",
#: "at most 150 characters". "Blog posts run about 800 words" is a habit.
_LENGTH_IS_LIMIT = re.compile(
    r"\blength\s*:|\b(?:at most|up to|under|no more than|max(?:imum)?|within|fewer than"
    r"|less than|between|at least|min(?:imum)?|no fewer than|no less than)\b",
    re.I,
)
_UNIT = {
    "characters": r"(?:characters?|chars?)",
    "words": r"words?",
    "hashtags": r"hashtags?",
    "emojis": r"emojis?",
}
_N = r"(\d[\d,]*)"
_TO = r"\s*(?:-|–|—|to|and)\s*"


def _range(part: str, kind: str) -> tuple[int, int] | None:
    """`(least, most)` when a part states a range for `kind`: "Hashtags: 5 to 8",
    "5–8 hashtags", "between 100 and 150 characters"."""
    unit = _UNIT[kind]
    for pattern in (
        rf"\b{unit}\s*:?\s*(?:between\s+)?{_N}{_TO}{_N}\b",
        rf"(?:\bbetween\s+)?\b{_N}{_TO}{_N}\s*{unit}\b",
    ):
        match = re.search(pattern, part, re.I)
        if match:
            least, most = (int(group.replace(",", "")) for group in match.groups())
            if least <= most:
                return least, most
    return None


def _minimum(part: str, kind: str) -> int | None:
    """The least a part asks for: "at least 3 hashtags", "Hashtags: 3 or more"."""
    unit = _UNIT[kind]
    for pattern in (
        rf"(?:at least|min(?:imum)?(?: of)?|no fewer than|no less than)\s*{_N}\s*{unit}\b",
        rf"\b{unit}\s*:?\s*(?:at least|min(?:imum)?(?: of)?)\s*{_N}\b",
        rf"\b{unit}\s*:?\s*{_N}\s*or more\b",
        rf"\b{_N}\s*{unit}\s*or more\b",
    ):
        match = re.search(pattern, part, re.I)
        if match:
            return int(match.group(1).replace(",", ""))
    return None


#: A channel's own line: "Instagram: Length: 150 characters; Hashtags: 3 at most".
_CHANNEL_ROW = re.compile(r"^([A-Z][\w-]*(?: [A-Z][\w-]*){0,2}):\s")
#: A channel named inside a sentence: "on LinkedIn", "Instagram captions".
_CHANNEL_NAMED = re.compile(
    r"\b(Instagram|LinkedIn|WhatsApp|Facebook|Twitter|TikTok|YouTube|Threads|Email|SMS)\b"
)


@per_line
def _channel_bounds(claim: str) -> tuple[str | None, dict[str, tuple[int, int | None]]]:
    """The channel a line limits, and for each kind its `(least, most)`; `most`
    is None when the line sets only a minimum. Kinds keep the line's order.
    Remembered, so the caller must not change it."""
    row = _CHANNEL_ROW.match(claim)
    channel = row.group(1) if row else None
    if channel is None:
        named = _CHANNEL_NAMED.search(claim)
        channel = named.group(1) if named else None
    if channel is None:
        return None, {}
    bounds: dict[str, tuple[int, int | None]] = {}
    for part in claim.split(";"):
        for kind in ("characters", "words", "hashtags", "emojis"):
            if kind in bounds:
                continue
            length = kind in ("characters", "words")
            if length and not (row or _LENGTH_IS_LIMIT.search(part)):
                continue
            span = _range(part, kind)
            if span:
                bounds[kind] = span
                continue
            match = _LIMITS[kind].search(part)
            if match and length:
                bounds[kind] = (0, int(match.group(1).replace(",", "")))
                continue
            least = _minimum(part, kind)
            if match and not length:
                number = next((g for g in match.groups() if g and g.isdigit()), None)
                bounds[kind] = (least or 0, int(number) if number else 0)
            elif least is not None:
                bounds[kind] = (least, None)
    # A length in characters or words with a minimum and no maximum comes from
    # "at least 50 words", which `_LIMITS` reads as at most 50: the minimum wins.
    for kind in ("characters", "words"):
        if kind in bounds:
            for part in claim.split(";"):
                least = _minimum(part, kind)
                if least is not None and _range(part, kind) is None:
                    bounds[kind] = (least, None)
    bounds = {kind: span for kind, span in bounds.items() if span != (0, None)}
    return (channel, bounds) if bounds else (None, {})


def channel_limits(claim: str) -> tuple[str | None, dict[str, int]]:
    """The channel a line limits and its limits: ("Instagram", {"characters": 150}).

    Read from a table row ("Instagram: Length: 150 characters; Hashtags: 5 to
    8") or a sentence naming the channel ("Keep LinkedIn posts under 120
    words"). A range gives its upper end here; `channel_minimums` gives the
    lower. A line with no channel, or no limit, gives `(None, {})`.
    """
    channel, bounds = _channel_bounds(claim)
    most = {kind: high for kind, (_low, high) in bounds.items() if high is not None}
    return (channel, most) if most else (None, {})


def channel_minimums(claim: str) -> tuple[str | None, dict[str, int]]:
    """The least a channel line asks for: ("Instagram", {"hashtags": 5}) from
    "Hashtags: 5 to 8" or "at least 5 hashtags". `(None, {})` when none."""
    channel, bounds = _channel_bounds(claim)
    least = {kind: low for kind, (low, _high) in bounds.items() if low}
    return (channel, least) if least else (None, {})


def _counts(draft: str) -> dict[str, int]:
    text = draft.strip()
    return {
        "characters": len(text),
        "words": len(text.split()),
        "hashtags": len(_HASHTAG.findall(text)),
        "emojis": sum(1 for char in text if _is_emoji(char)),
    }


def _limit_findings(draft: str, claims: list[dict[str, str]], channel: str) -> list[Finding]:
    """Where the draft is longer or shorter, or has more or fewer hashtags or
    emojis, than its channel allows."""
    counts = _counts(draft)
    findings: list[Finding] = []
    seen: set[str] = set()
    for claim in claims:
        named, bounds = _channel_bounds(claim["claim"])
        if not named or not _for_channel(named, channel):
            continue
        for kind, (least, most) in bounds.items():
            count = counts[kind]
            over = most is not None and count > most
            under = count < least
            if not (over or under) or kind in seen:
                continue
            seen.add(kind)
            unit = kind if count != 1 else kind[:-1]
            if most is not None and least:
                allows = f"{least} to {most}"
            elif most is not None:
                allows = f"at most {most}" if most else f"no {kind}"
            else:
                allows = f"at least {least}"
            verb = "allows" if over else "asks for"
            findings.append(
                Finding(
                    "limit",
                    claim["id"],
                    claim["claim"],
                    claim["path"],
                    f"{count} {unit}",
                    f"The draft has {count} {unit}; {named} {verb} {allows}.",
                    expected=str(most if over else least),
                )
            )
    return findings


#: The short names people give a channel. Read in the channel a draft is
#: checked for ("IG", "X (Twitter)", "LI post") and in a channel's own line
#: ("IG: 2,200 characters"), never in a sentence: "X" in prose is a letter.
_CHANNEL_ALIASES = {
    "ig": "instagram",
    "insta": "instagram",
    "x": "twitter",
    "tweet": "twitter",
    "tweets": "twitter",
    "fb": "facebook",
    "li": "linkedin",
    "yt": "youtube",
    "tt": "tiktok",
}


def _channel_words(name: str) -> str:
    return re.sub(
        r"[a-z]+", lambda word: _CHANNEL_ALIASES.get(word.group(0), word.group(0)), name.lower()
    )


def _for_channel(name: str, channel: str) -> bool:
    """Whether a line for the channel `name` is for a draft for `channel`.

    Whole words, either one singular: "email" is for "Emails", "Instagram" for
    "Instagram Reels", "Twitter" for "X" and "IG" for "Instagram"; "Instagram
    Reels" is not for "Instagram", and "X" is not for "Inbox".
    """
    wanted = _channel_words(name).strip()
    if not wanted:
        return False
    wanted = wanted[:-1] if wanted.endswith("s") and len(wanted) > 3 else wanted
    return re.search(rf"\b{re.escape(wanted)}s?\b", _channel_words(channel)) is not None


#: "When a channel is not listed here, follow the email rules", "Other
#: channels follow the Instagram rules": the channel whose rules apply to one
#: no line names.
_FALLBACK = re.compile(
    r"(?:(?:when|if|where)\s+a\s+channel\s+(?:is\s+not|isn't)\s+(?:listed|named|covered)"
    r"\b[^,]*,\s*|(?:any\s+|every\s+)?(?:other\s+)?channels?\s+(?:that\s+(?:is|are)\s+)?"
    r"(?:not\s+(?:listed|named)\s+(?:here\s+|above\s+|below\s+)?)?)"
    r"(?:follows?|uses?|applies|apply)\s+(?:the\s+)?(?P<channel>[A-Za-z][\w-]*?)(?:'s)?\s+rules?\b",
    re.IGNORECASE,
)


def fallback_channel(claims: Iterable[Any], channel: str | None) -> str | None:
    """The channel whose rules a draft for `channel` follows, when no line names `channel`.

    A kit that says "When a channel is not listed here, follow the email rules"
    checks a TikTok draft against the email rules: its length, and the bans
    limited to email. None when `channel` is named by a line, or no line says
    what to follow, or what it says to follow is not a channel a line names.
    """
    if not channel:
        return None
    fallback: str | None = None
    named: set[str] = set()
    for claim in claims:
        text = claim["claim"] if isinstance(claim, dict) else str(claim)
        match = _FALLBACK.search(text)
        if match:
            fallback = fallback or match.group("channel")
            continue
        for name in (_channel_bounds(text)[0], rule_channel(text), _channel_in(text)):
            if name:
                named.add(name)
    if fallback is None or any(_for_channel(name, channel) for name in named):
        return None
    if _for_channel(fallback, channel):
        return None
    # "All channels follow the house rules" names no channel to follow.
    return fallback if any(_for_channel(fallback, name) for name in named) else None


# ------------------------------------------------------------- the check


#: Longer runs of blanks or digits than any sentence has. Each pattern that looks for "blanks,
#: and then a word" tries them from every blank, so 10,000 took seconds.
_NOT_WRITING = re.compile(r"\s{64,}|\d{64,}")


def _readable(draft: str) -> str:
    """The draft as the checks read it: the same text, but for such a run."""
    return _NOT_WRITING.sub(
        lambda run: "\u2026" if run[0].isdigit() else "\n\n" if "\n" in run[0] else "  ", draft
    )


def check_draft(
    draft: str,
    current: Any,
    *,
    channel: str | None = None,
    extra_rules: Iterable[Any] = (),
    unsupported: bool = True,
    supported_by: Iterable[str] = (),
) -> Check:
    """Check a draft against the approved claims of a `current` response.

    `current` is the model or its JSON; its `current_memories` are approved and
    in scope already. Returns every finding, banned text first, each once per
    claim and quote.

    `channel` is where the draft will appear ("Instagram", "LinkedIn post"). A
    ban limited to one channel ("Never use hashtags on LinkedIn") is skipped
    for a draft for another one. Without `channel` such a ban is still checked,
    and its finding names the channel so a reviewer can dismiss it. With
    `channel`, the channel's own limits are checked too: its length in
    characters or words, and how many hashtags and emojis it allows.

    With `unsupported` (the default), a price, percentage or date in the draft
    that no approved line states is a finding too: memory is silent on it, so
    the draft made it up. `supported_by` adds text whose values count as
    stated, such as the task a person typed ("announce 20% off").
    """
    written, draft = draft, _readable(draft)
    # The section a claim sits under names what it is about when the claim does
    # not: "Price: Rs 520 for a 250 g tin." under "Products > Assam Gold".
    groups = _get(current, "conflicts", []) or []
    sections: dict[str, str] = {}
    headings: dict[str, str] = {}
    for evidence in _get(current, "evidence", []) or []:
        heading = str(_get(evidence, "heading", "") or "")
        headings.setdefault(str(_get(evidence, "claim_id", "")), heading)
        parts = heading.split(" > ")
        if len(parts) > 1:
            sections.setdefault(str(_get(evidence, "claim_id", "")), " ".join(parts[1:]))
    claims = [
        {
            "id": str(_get(claim, "id", "")),
            "claim": " ".join(str(_get(claim, "claim", "")).split()),
            "path": str(_get(claim, "path", "")),
            "section": sections.get(str(_get(claim, "id", "")), ""),
        }
        for claim in [
            *(_get(current, "current_memories", []) or []),
            # Lines that conflict under one key are approved too, and no longer listed
            # with the others. Left out, a value neither of them states passed.
            *(claim for group in groups for claim in _get(group, "claims", []) or []),
            *extra_rules,
        ]
    ]
    claims = [claim for claim in claims if claim["claim"]]
    rules_from = fallback_channel(claims, channel)
    if rules_from:
        channel = rules_from
    findings: list[Finding] = []
    seen: set[tuple[str, str, str]] = set()
    # One finding per rule and quote, however many documents state the rule.
    by_text: dict[tuple[str, str, str], int] = {}

    def add(finding: Finding) -> None:
        same = (finding.kind, finding.claim.casefold(), finding.quote.casefold())
        if finding.kind == "banned" and len(finding.quote) > 1 and finding.quote[0] != "#":
            # One word banned by two rules worded differently ('the word
            # "premium"' and 'the word premium') is one thing to remove.
            same = ("banned", "", finding.quote.casefold())
        if same in by_text:
            index = by_text[same]
            first = findings[index]
            if finding.path != first.path and finding.path not in first.also:
                findings[index] = replace(first, also=(*first.also, finding.path))
            return
        by_text[same] = len(findings)
        findings.append(finding)

    banned_rules = 0
    for claim in claims:
        banned = banned_text(claim["claim"])
        if banned:
            banned_rules += 1
        limited_to = rule_channel(claim["claim"]) if banned else None
        if limited_to and channel and not _for_channel(limited_to, channel):
            continue
        for kind, target in banned:
            quote = _find_banned(draft, kind, target)
            if quote is None:
                continue
            key = ("banned", claim["id"], quote.lower())
            if key in seen:
                continue
            seen.add(key)
            label = "two exclamation marks in a row" if target == "exclamation-run" else target
            what = f"{label} ({quote})" if kind == "class" else f'"{quote}"'
            where = f" (the rule is for {limited_to})" if limited_to and not channel else ""
            add(
                Finding(
                    "banned",
                    claim["id"],
                    claim["claim"],
                    claim["path"],
                    quote,
                    f"The draft uses {what}, which an approved rule bans{where}.",
                    near=written,
                )
            )
    numbers = _number_findings(draft, claims)
    for finding in _replaced_findings(draft, claims, _get(current, "replaced", []) or []):
        # "3 times" where the line now says "5 times" is told as a number, once.
        if not any(
            other.quote in finding.quote or finding.quote in other.quote for other in numbers
        ):
            add(finding)
    for finding in numbers:
        add(finding)
    for finding in _count_findings(draft, claims):
        add(finding)
    for finding in _direction_findings(draft, claims):
        add(finding)
    differences, agreed = _difference_findings(draft, claims)
    for finding in differences:
        add(finding)
    for claim in claims:
        for finding in _bound_findings(draft, claim):
            if not any(f.quote == finding.quote for f in findings if f.kind == "number"):
                add(finding)
    if channel:
        for finding in _limit_findings(written, claims, channel):
            add(finding)
    if unsupported:
        # A value already shown to differ from an approved one, or to break a
        # limit, is not reported twice; that finding says what it should be.
        differing = {f.quote.lower() for f in findings if f.kind in ("number", "bound")}
        # A difference between two approved values is supported by them.
        differing |= {quote.lower() for quote in agreed}
        for finding in _unsupported_findings(draft, claims, supported_by):
            if finding.quote.lower() not in differing:
                add(finding)
    findings = [f for f in findings if f.kind == "banned" or not _repeats(f, claims)]
    settled = [f.quote for f in findings if f.kind != "banned"] + list(agreed)
    return Check(
        corpus=str(_get(current, "corpus", "")),
        findings=tuple(_with_span(written, finding) for finding in findings),
        checked=len(claims),
        banned_rules=banned_rules,
        unsupported_checked=unsupported,
        untested=tuple(_nearest_first(draft, _untested(claims, headings, channel))),
        rules_from=rules_from or "",
        not_compared=tuple(_not_compared(draft, claims, settled, list(supported_by), unsupported)),
        disputed=tuple(
            _disputed(
                draft,
                claims,
                [[str(_get(c, "id", "")) for c in _get(group, "claims", [])] for group in groups],
            )
        ),
    )


#: A sentence that tells what used to be so, or that it is not so now, states nothing old.
_PAST = re.compile(
    r"(?<![\w'])(?:not|no longer|never|instead of|rather than|was|were|had|used to|until|"
    r"formerly|previously|originally|earlier|before|old|legacy|former|history|historical|"
    r"replac\w+|supersed\w+|retir\w+|deprecat\w+|migrat\w+|mov(?:e|ed|ing) (?:from|off|away)|"
    r"switch\w*|chang\w+|dropp?\w*|remov\w+|to be|isn['’]t|aren['’]t|don['’]t|"
    r"won['’]t|if|unless|whether|versus|vs|compared)(?![\w'])",
    re.IGNORECASE,
)


def _replaced_findings(draft: str, claims: list[dict[str, str]], replaced: Any) -> list[Finding]:
    """Statements of the draft that repeat a line a newer one replaced.

    "Orders are stored in MySQL 8" has no number that differs from an approved one, and a
    person who knows the decision was replaced sees at once that it is wrong. The archive
    knows too. A statement repeats the old line when it says what only the old line said
    (MySQL), about the same thing (orders, stored), and nothing that only the new one says
    (PostgreSQL). One that no approved line contradicts by itself is left alone: the words
    may still hold somewhere else.
    """
    from verilore.review import _numbers, _terms

    if not replaced:
        return []
    by_id = {claim["id"]: claim for claim in claims}
    bags = {claim["id"]: _terms(claim["claim"]) for claim in claims}
    stated = [
        (statement, _terms(statement), _numbers(statement))
        for statement in _statements(draft)
        if not _PAST.search(statement)
    ]
    found = []
    for one in replaced:
        now = by_id.get(str(_get(one, "now_id", "")))
        if now is None:
            continue
        was = str(_get(one, "was", ""))
        before, after = _terms(was), bags[now["id"]]
        only_before, only_after, shared = before - after, after - before, before & after
        # Words have to differ on both sides: a line that only grew still holds, and one
        # whose number changed is found as a number.
        if not only_before or not only_after or not shared:
            continue
        old_numbers = _numbers(was) - _numbers(now["claim"])
        # What the line is about comes first in it: "Orders are stored in MySQL" says
        # nothing about where events are stored.
        subject = next(term for word in was.split() for term in _terms(word) if term in shared)
        for statement, words, numbers in stated:
            if subject not in words or not only_before <= words or only_after & words:
                continue
            about = shared & words
            said = len(only_before) + bool(old_numbers & numbers)
            if 2 * len(about) < len(shared) or len(about) + said < 3:
                continue
            if any(only_before | about <= bag for bag in bags.values()):
                continue  # another approved line says it
            quote = _span(statement, only_before, old_numbers)
            found.append(
                Finding(
                    "replaced",
                    now["id"],
                    now["claim"],
                    now["path"],
                    quote,
                    f'The draft says "{quote}", from a line that has been replaced: "{was}"',
                    expected=now["claim"],
                    near=statement,
                )
            )
    return found


def _span(statement: str, words: frozenset[str], numbers: frozenset[str]) -> str:
    """The part of a statement that holds these words: "MySQL 8"."""
    from verilore.review import _WORD, _terms

    places = [match for match in _WORD.finditer(statement) if _terms(match.group(0)) & words]
    if not places:
        return statement
    start, end = places[0].start(), places[-1].end()
    after = re.match(r"\s+(\d+(?:[.,]\d+)*)", statement[end:])
    if after and after.group(1).replace(",", "") in numbers:
        end += after.end()
    return statement[start:end]


@per_line
def _named(text: str) -> frozenset[str]:
    """What a line is about, its numbers aside."""
    return _subject(_without(text, _values(text) + _tallies(text)))


def _one_says_less(one: str, other: str) -> bool:
    """Whether two lines name the same thing, one of them perhaps in more words."""
    mine, theirs = _named(one), _named(other)
    fewer = min(mine, theirs, key=len)
    return mine == theirs or len(fewer) >= 2 and fewer <= mine & theirs


def _disputed(
    draft: str, claims: list[dict[str, str]], groups: list[list[str]]
) -> list[dict[str, Any]]:
    """The draft's numbers that took one side where approved lines disagree.

    "Samples are stored for 48 hours" was a clean result beside an approved 48 and an
    approved 60. A brief tells the model not to choose between them, and a reader of
    the check has to be told that the draft did. `groups` holds the ids of lines that
    conflict under one key.
    """
    from verilore.review import Lines, pairs_with

    def measures(text: str) -> tuple[tuple[str, str, str], ...]:
        # Two versions are two things ("PostgreSQL 14" may be the one being replaced).
        return tuple(
            found for found in _values(text) + _tallies(text) if not found[0].startswith("version:")
        )

    stated = [(statement, measures(statement)) for statement in _statements(draft)]
    if not any(numbers for _statement, numbers in stated):
        return []
    lines = [(claim, found) for claim in claims if (found := measures(claim["claim"]))]
    by_id = {claim["id"]: (claim, numbers) for claim, numbers in lines}
    beside: dict[str, set[str]] = {}
    for group in groups:
        for one in group:
            beside.setdefault(one, set()).update(other for other in group if other != one)
    found: list[dict[str, Any]] = []
    listed: set[str] = set()
    for statement, numbers in stated:
        own = _subject(_without(statement, numbers))
        for kind, value, exact in numbers:
            if exact.casefold() in listed:
                continue
            sides = []
            for claim, theirs in lines:
                if not any(_same_amount(kind, value, k, v) for k, v, _t in theirs):
                    continue
                about = _subject(f"{claim.get('section', '')} {_without(claim['claim'], theirs)}")
                shared = len(about & own)
                if shared and shared >= min(2, len(about)):
                    sides.append((shared, claim))
            if not sides:
                continue
            took = max(sides, key=lambda side: side[0])[1]
            family = kind.split(":")[0]
            # The few lines that name the same thing with another number: comparing with
            # every line took most of a second on a corpus of 25,000.
            alike = [
                claim
                for claim, theirs in lines
                if any(k.split(":")[0] == family for k, _v, _t in theirs)
                and not any(_same_amount(kind, value, k, v) for k, v, _t in theirs)
                # "Backups are kept" and "Logs are kept" each name a thing of their own.
                # The review lists such a pair for a person; a draft did not take a side.
                and _one_says_less(took["claim"], claim["claim"])
            ]
            against = beside.get(took["id"], set()) | {
                pair.right["id"] if pair.left["id"] == took["id"] else pair.left["id"]
                for pair in (pairs_with(took, Lines([took, *alike])) if alike else [])
                if any(reason.startswith("different numbers") for reason in pair.reasons)
            }
            others = [
                by_id[one][0]
                for one in sorted(against)
                if one in by_id
                and any(k.split(":")[0] == kind.split(":")[0] for k, _v, _t in by_id[one][1])
                and not any(_same_amount(kind, value, k, v) for k, v, _t in by_id[one][1])
            ]
            if not others:
                continue
            listed.add(exact.casefold())
            at = _with_span(draft, Finding("", "", "", "", exact, "", near=statement))
            found.append(
                {
                    "quote": exact,
                    "statement": statement,
                    "start": at.start,
                    "end": at.end,
                    "sides": [
                        {"id": side["id"], "claim": side["claim"], "path": side["path"]}
                        for side in [took, *others]
                    ],
                }
            )
    return found


def _repeats(finding: Finding, claims: list[dict[str, str]]) -> bool:
    """Whether the draft's statement is in another approved line, word for word.

    Two approved lines can disagree, and `review` says so. A draft that copies one of
    them is not wrong for differing from the other.
    """
    said = " ".join(finding.near.split()).rstrip(".!?")
    return len(said.split()) > 2 and any(
        said in claim["claim"] for claim in claims if claim["id"] != finding.claim_id
    )


#: How many untested rules a printed report lists. `needs_review` has them all.
UNTESTED_SHOWN = 20


def _untested(
    claims: list[dict[str, str]], headings: dict[str, str], channel: str | None
) -> list[dict[str, str]]:
    """The rules among `claims` that no check here can test exactly.

    A rule is what a brief calls one (`verilore.brief.is_rule`), or a line that
    opens with an instruction ("Use Indian English spelling", "Keep sentences
    under 20 words"). It is tested when it bans text or a kind of mark, sets a
    limit on a value, or states values a draft is compared with. A channel's
    line ("Instagram: Length: 150 characters") is tested when `channel` names
    it, and untested without `channel`. A rule for another channel than
    `channel` is not listed: it cannot apply.
    """
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for claim in claims:
        text = claim["claim"]
        rule, named, mentioned = _reviewed(
            text, headings.get(claim["id"]), claim.get("section", "")
        )
        if not rule or text.casefold() in seen:
            continue
        if channel and mentioned and not _for_channel(mentioned, channel):
            continue
        if named and channel:
            continue
        seen.add(text.casefold())
        found.append({"id": claim["id"], "claim": text, "path": claim["path"]})
    return found


@per_line
def _reviewed(text: str, heading: str | None, section: str) -> tuple[bool, bool, str | None]:
    """Whether a line is a rule for a reviewer, whether it sets a channel's limits, and
    the channel it names."""
    from verilore.brief import is_rule
    from verilore.review import _instruction

    if _FALLBACK.search(text):
        return False, False, None
    named, _bounds = _channel_bounds(text)
    mentioned = named or rule_channel(text) or _channel_in(text)
    if named:
        return True, True, mentioned
    rule = is_rule(text, heading) or bool(_instruction(text))
    if (
        not rule
        or (banned_text(text) and not open_list_of_names(text))
        or bound_rule(text, section)
        or (_values(text) and not _NEGATION.search(text))
    ):
        return False, False, mentioned
    return True, False, mentioned


def _nearest_first(draft: str, untested: list[dict[str, str]]) -> list[dict[str, str]]:
    """The untested rules, those sharing the most words with the draft first.

    Only when there are more than a report prints, so a small kit keeps the order
    of its documents. A rule can matter and share no word with the draft ("Never
    claim health benefits"), so none is dropped here: `needs_review` holds all.
    """
    if len(untested) <= UNTESTED_SHOWN:
        return untested
    said = _subject_words(draft)[0]
    return sorted(untested, key=lambda line: -len(said & _subject_words(line["claim"])[0]))


_CHANNEL_IN = re.compile(
    r"\b(Instagram|LinkedIn|WhatsApp|Facebook|Twitter|TikTok|YouTube|Threads|emails?|"
    r"newsletters?|blogs?|SMS|websites?)\b",
    re.IGNORECASE,
)


def _channel_in(text: str) -> str | None:
    """The first channel a line names anywhere, "Instagram" or "emails"."""
    match = _CHANNEL_IN.search(text)
    return match.group(1) if match else None


def _needs_review(check: Check) -> list[str]:
    if not check.untested:
        return []
    count = len(check.untested)
    lines = [
        f"Needs a reviewer: check cannot test {'these' if count != 1 else 'this'} "
        f"{count} rule{'s' if count != 1 else ''} exactly."
    ]
    lines += [f'- {line["claim"]}  [{line["path"]}]' for line in check.untested[:UNTESTED_SHOWN]]
    if count > UNTESTED_SHOWN:
        lines.append(
            f"- and {count - UNTESTED_SHOWN} more, less like this draft. "
            "The JSON result lists all of them under needs_review."
        )
    return lines


def _values_named(items: tuple[dict[str, Any], ...]) -> str:
    """ "2 numbers", or "2 values" when one of them is a day or a time in words."""
    figures = all(any(map(str.isdigit, item["quote"])) for item in items)
    return f"{len(items)} {'number' if figures else 'value'}{'s' if len(items) != 1 else ''}"


def _left_to_compare(check: Check) -> list[str]:
    if not check.not_compared:
        return []
    lines = [
        f"Not compared: {_values_named(check.not_compared)} in the draft. "
        "Read each against the approved line nearest to it."
    ]
    for item in check.not_compared:
        lines.append(f'- {item["quote"]}, in "{item["statement"]}"')
        lines.append(f"    approved: {item['claim']}  [{item['path']}]")
        if item.get("same_amount"):
            lines.append(f"    or this:  {item['same_amount']}  [{item['same_path']}]")
    return lines


def _sources_disagree(check: Check) -> list[str]:
    if not check.disputed:
        return []
    count = len(check.disputed)
    lines = [
        f"Sources disagree: {count} number{'s' if count != 1 else ''} in the draft "
        f"take{'' if count != 1 else 's'} one side. Settle it with `verilore review`, or "
        "leave it out."
    ]
    for item in check.disputed:
        lines.append(f'- {item["quote"]}, in "{item["statement"]}"')
        lines += [f"    approved: {side['claim']}  [{side['path']}]" for side in item["sides"]]
    return lines


def render_check(check: Check) -> str:
    """The result for a person: the findings, then the rules nothing tested."""
    if check.ok:
        left, sides = len(check.not_compared), len(check.disputed)
        buts = [
            *([f"{_values_named(check.not_compared)} could not be compared"] if left else []),
            *([f"the sources disagree on {sides} of its numbers"] if sides else []),
        ]
        but = f", but {' and '.join(buts)}" if buts else ""
        return "\n".join(
            [
                f"No problems found against {check.checked} approved lines{but} "
                f"({check.banned_rules} name banned text). Tone and voice are a reviewer's call.",
                *(
                    [f"(The channel is not listed, so the {check.rules_from} rules applied.)"]
                    if check.rules_from
                    else []
                ),
                *_sources_disagree(check),
                *_left_to_compare(check),
                *_needs_review(check),
            ]
        )
    out = [f"{len(check.findings)} problem(s) against {check.checked} approved lines:"]
    if check.rules_from:
        out.append(f"(The channel is not listed, so the {check.rules_from} rules applied.)")
    for finding in check.findings:
        also = f"; also {', '.join(finding.also)}" if finding.also else ""
        out.append(f"- {finding.detail}")
        if finding.claim_id:
            out.append(
                f"    rule: {finding.claim}  [{finding.path}, {finding.claim_id[:12]}{also}]"
            )
        else:
            out.append("    rule: none; state it only if a person approves it")
    return "\n".join(
        out + _sources_disagree(check) + _left_to_compare(check) + _needs_review(check)
    )


_CLASS_NAMES = {
    "emoji": "every emoji",
    "exclamation": "every exclamation mark",
    "hashtag": "every hashtag",
}


def render_feedback(check: Check) -> str:
    """The findings as an instruction a model can follow to revise its draft.

    One line per problem, each saying what to change and the approved line that
    says so, and nothing else: a weak model given a vague "fix the problems"
    rewrites everything, and a model told exactly what to change mostly changes
    only that. Empty when the draft has no findings.
    """
    if check.ok:
        return ""
    lines = [
        "Revise the draft. Change only what is listed below and keep everything else as it is."
    ]
    for finding in check.findings:
        if finding.kind == "banned":
            what = f'"{finding.quote}"'
            classes = {target for kind, target in banned_text(finding.claim) if kind == "class"}
            kind = (
                "exclamation"
                if finding.quote == "!"
                else ("hashtag" if finding.quote.startswith("#") else "emoji")
            )
            if "exclamation-run" in classes and finding.quote.startswith("!"):
                lines.append(
                    f"- Replace {what} with a single exclamation mark. "
                    f"Approved rule: {finding.claim}"
                )
                continue
            if kind in classes and (len(finding.quote) == 1 or finding.quote.startswith("#")):
                # Every one, not only the one quoted: told "remove #tea", a
                # model removes #tea and keeps the other three.
                what = f"{_CLASS_NAMES[kind]} (such as {finding.quote})"
            lines.append(f"- Remove {what}. Approved rule: {finding.claim}")
        elif finding.kind == "replaced":
            lines.append(f'- Correct "{finding.quote}": it was replaced. Approved: {finding.claim}')
        elif finding.kind == "limit":
            count, unit = finding.quote.split(" ", 1)
            plural = unit if unit.endswith("s") else unit + "s"
            wanted = plural if finding.expected != "1" else plural[:-1]
            fewer = int(count) < int(finding.expected)
            if plural in ("characters", "words"):
                change = (
                    f"Lengthen the draft to at least {finding.expected} {wanted}"
                    if fewer
                    else f"Shorten the draft to at most {finding.expected} {wanted}"
                )
            elif finding.expected == "0":
                change = f"Remove every {plural[:-1]}"
            else:
                change = f"Use {'at least' if fewer else 'at most'} {finding.expected} {wanted}"
            lines.append(f"- {change}; it has {count}. Approved: {finding.claim}")
        elif finding.kind == "bound":
            lines.append(
                f"- Remove {finding.quote}, or change it to a value the rule allows "
                f"({finding.expected}). Approved rule: {finding.claim}"
            )
        elif finding.kind == "number":
            lines.append(
                f"- Replace {finding.quote} with {finding.expected}. Approved: {finding.claim}"
            )
        else:
            lines.append(
                f"- Remove {finding.quote}: no approved line states it. Do not replace it "
                "with another value unless an approved line states that value."
            )
    lines.append("Return only the revised draft.")
    return "\n".join(lines)
