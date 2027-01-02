# SPDX-License-Identifier: Apache-2.0
"""Deterministic claim extraction from plain Markdown, with no model involved.

A document that carries no authored `claims:` block used to be archived as text and
contributed nothing to memory, so `recall` abstained on it. That is the shape most
decisions and runbooks actually arrive in: an ADR, a runbook, a `DECISIONS.md`,
a `README.md`. Nothing about those files is missing that a structural reader
cannot recover.

This module is that reader. It produces the same claim dictionaries an author
would have written by hand, so they take exactly the same path through
`memory._prepare`: exact-substring evidence, real character offsets, real
supersession. Nothing here infers, summarises or paraphrases. Every claim is a
line that was in the file, quoted back.

## What becomes a claim

Under a heading path, in this order:

* `- `, `* ` and `+ ` bullets whose text is a declarative sentence.
* `1. ` numbered items, which is how a decision log writes its entries.
* `Key: Value` lines -- `Status: Accepted`, `Superseded-by: ADR-003`. These are
  the field an ADR is read for, and they are the line most worth keeping exact.
* Markdown pipe tables, one claim per data row. The row's first cell is the
  label the row is about and every other cell is named by the header above it,
  so `| 6.15 s | 0.40 s |` under a `sentence-transformers | onnxruntime` header
  becomes two facts that say what they measure.

## One statement, however many lines it is wrapped over

A writer who keeps a source narrow wraps a long sentence:

    - A machine that will not take a model at all. The default install is 216 MB and a
      cold recall is about 1.4 s, so this is a narrower case than it was at v0.9.1,
      when a 1.35 GB install and a 6 s first recall were the price of ranking.

That is one statement, and it is the statement that carries the fact. Reading it
as three lines and archiving the first one as a claim kept "The default install
is 216 MB and a" -- the number and nothing that says what it is. The
continuation lines are part of the claim, so the extractor reads a statement as
its first line plus every continuation line that belongs to it.

A statement ends at a blank line, at the next statement, at a heading, at a
table, at a fenced code block, or at a declaration. Those are the places where
the writer stopped writing one thing and started writing another.

The `claim` text and the `value` are the statement with its line breaks
collapsed to single spaces, because a claim is a sentence and a sentence does
not carry the source's column layout. The `evidence` quote is the raw slice,
with its line breaks and its indentation intact, because evidence has to be
verifiable against the file byte for byte.

## What does not

Fenced code, indented code, HTML comments, link reference definitions,
horizontal rules, and block quotes. A code block holds example commands that are
not decisions; quoting one as a claim would put an unverified line into the
archive with the same standing as a signed-off decision.

A table is read, but only when it is a table. The separator row under the
header is what makes it one, so a paragraph that happens to hold a pipe is left
alone rather than read as a row of columns that was never there.

A bare heading is the context for what follows it, not a claim on its own, and
the first `# title` of a document is its name rather than a statement.

## Identity: positional first, then aligned with the previous version

On a document's first version a claim's key is `md:<heading path>:<ordinal>`,
where the ordinal counts the extracted claims under that heading path from zero.

Not derived from the text, and that is the point. A key derived from the text
would change when the text changed, and the old claim would then never be
superseded -- it would simply be joined by a second, unrelated claim under a
second key. Editing a bullet has to supersede it in place, which is what
`history` shows and what a reader expects.

Purely positional keys had the opposite problem (#160): inserting one bullet
renumbered every bullet after it, so on re-ingest each of them "superseded" its
neighbour and history recorded edits nobody made. So on every later version,
`align_keys` matches the new claims against the previous version's before they
are archived: unchanged text keeps its key wherever it moved, an item changed in
place keeps the key of the item it replaced, and a genuinely new item gets an
ordinal no version of the document has used. Keys stay scoped by heading path, so
a bullet that moves to a different section still gets a different key.

## When it does not run

Only as a fallback. A document with an authored `claims:` block is archived
exactly as written, and the extractor never sees it -- an author's key is a
decision the tool has no business second-guessing.
"""

from __future__ import annotations

import hashlib
import os
import re
from functools import lru_cache
from typing import Any, Iterable, NamedTuple

from verilore.api.services import okf

#: How much of a claim's own text is quoted when the line is too long to quote
#: whole. Long enough to identify the claim, short enough to keep a pack readable.
QUOTE_LIMIT = 240

#: What an author should do when a document carried prose that produced no
#: claim. Stated as an instruction, not as an apology.
_PROSE_NOT_EXTRACTED_HINT = "write rules and facts as bullets or 'Field: value' lines"
_PROSE_RULES_HINT = (
    "this document reads prose in `rules` mode, which keeps only sentences with a "
    "word such as must, never or always; remove `prose: rules` to keep every sentence"
)
_PROSE_UNQUOTABLE_HINT = (
    "too long to keep whole as one statement; shorten it or write it as bullets"
)

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
#: One item of a list, at any depth: its indent, the box of a task, and its text.
_ITEM = re.compile(
    r"^(?P<indent>[ \t]*)(?:[-*+]|\d{1,3}[.)])\s+(?:\[(?P<box>[ xX])\]\s+)?(?P<text>\S.*)$"
)
#: Nothing but links: "[Design](#design)", "[Modules]".
_ONLY_LINKS = re.compile(r"^(?:\W*\[[^\]]*\](?:\([^)]*\)|\[[^\]]*\])?)+\W*$")
#: What nobody has decided yet: a line that starts with TODO or TBD, and a field whose
#: whole value is one ("Region: TBD").
_UNDECIDED = re.compile(
    r"^\W*(?:TODO|TBD|TBC|TBA|FIXME)\b"
    r"|^[^:.]{1,60}:\s*(?:TODO|TBD|TBC|TBA|(?i:to be (?:decided|confirmed|announced)))\W*$"
)
#: Struck-out text, and inline code, where two tildes are only two tildes.
_STRUCK = re.compile(
    r"(?P<code>`[^`\n]*`)|~~(?=\S).+?(?<=\S)~~|<(?P<tag>del|s|strike)>.*?</(?P=tag)>",
    re.DOTALL | re.IGNORECASE,
)
_FIELD = re.compile(r"^(?P<key>[A-Za-z][A-Za-z0-9 _-]{0,40}):\s*(?P<value>\S.*)$")
_RULE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
_FENCE = re.compile(r"^\s{0,3}(?:```|~~~)")
_TABLE = re.compile(r"^\s*\|")
_DEFINITION = re.compile(r"^\s*\[[^\]]+\]:\s*\S")

#: A line too short to be a statement. A lone "Yes." or "N/A" carries no fact.
MIN_CLAIM_CHARS = 12

#: Two kinds of line say something in fewer: a rule ("No emojis") and a labelled
#: number ("Price: $20"). A list of names ("Grafana") is what the length is for.
_SHORT_STATEMENT = re.compile(
    r"\W*(?:(?:no|not|never|don['\u2019]t|avoid|always|use|only|say)\s+\S*\w" r"|\w[\w ]*:\W*\d)",
    re.I,
)

#: A bullet is declarative when it reads as an assertion rather than a pointer.
#: Short fragments, pure links and pure code references are structure, not facts.
_MAX_LINKS = 2

#: What a document may say about another one, in frontmatter or on a line of its own.
#: `supersedes` replaces the whole of it and `amends` only the lines this one restates;
#: the other two say the same from the side of the document that was replaced. All four
#: are read, because an ADR that has already been replaced is exactly the one whose
#: history should say so. adr-tools writes "Supercedes".
_LINK_NAMES = ("supersedes", "superseded_by", "amends", "amended_by")
_SUPERSEDES, _SUPERSEDED_BY, _AMENDS, _AMENDED_BY = _LINK_NAMES
_LINK_WORDS = r"super[sc]edes|super[sc]eded[\s_-]?by|amends|amended[\s_-]?by"

#: A declaration, and only a declaration. Anchored at the start of
#: the line after an optional list marker, optionally bold, and with no inline
#: code in the pattern at all. An earlier version tolerated a backtick around the
#: directive so that `` `Supersedes:` `` would read as one; that is what let the
#: documentation of this feature break it. `docs/authoring.md` explains the
#: syntax in running prose, so a line there begins with a literal
#: `` `supersedes:` `` and the scanner took the rest of the sentence as a reference
#: to retire, then refused to ingest the document. Inline code is prose here, so
#: the pattern no longer recognizes it, and a mid-sentence mention never matches.
#: Indentation is allowed because a nested list item carries some.
_DECLARATION = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?"
    rf"(?P<name>{_LINK_WORDS})"
    r"(?:\*\*|__)?\s*:\s*(?:\*\*|__)?\s*(?P<value>\S.*?)\s*$",
    re.IGNORECASE,
)
_LINK_TARGET = re.compile(r"^\[[^\]]*\]\(([^)]+)\)\s*$")
#: A decision by its number: `ADR-0001`, `ADR 1`, `0001`.
_NUMBER = re.compile(r"^(?:[a-z]{2,6}[-_ #]*)?0*(?P<number>\d{1,5})$", re.IGNORECASE)
_ANY_LINK = re.compile(r"\[[^\]]*\]\(\s*<?([^)>\s]+)>?[^)]*\)")
#: The same without a colon, as adr-tools writes it: "Amends [3. Pool](0003-pool.md)".
#: Only with a link to a file: "Amends the contract" is a sentence.
_LINKED_DECLARATION = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?"
    rf"(?P<name>{_LINK_WORDS})"
    r"(?:\*\*|__)?\s+(?P<value>\[[^\]]*\]\([^)]+\).*)$",
    re.IGNORECASE,
)
#: "This decision is superseded by" at the end of a line, and the document on the next.
_BY_ON_THE_NEXT_LINE = re.compile(
    r"\b((?:super[sc]eded|replaced|obsoleted)(?:\s+\([^)\n]*\))?\s+by)[ \t]*\n[ \t>]*"
    r"(?=\[|`?(?:ADR|RFC)[-_ #]*\d)",
    re.IGNORECASE,
)
#: And inside a status: "Accepted, supersedes ADR-0003".
_STATUS_LINK = re.compile(
    rf"\b(?P<name>{_LINK_WORDS}|(?:replaced|obsoleted)\s+by)\s+"
    r"(?:the\s+)?`?(?P<value>\[[^\]]*\]\([^)]+\)|[\w./-]+\.md\b|(?:ADR|RFC)[-_ #]*\d{1,5}\b"
    r"|0\d{2,3}\b)",
    re.IGNORECASE,
)
#: "Parts of this were superseded by ADR-0020", "Superseded in part by ADR-0020": the rest
#: of the document still holds, which is what an amendment says.
_IN_PART = re.compile(r"\b(?:in\s+part|parts?|half|partly|partial|partially|some)\b", re.IGNORECASE)
#: What limits the reference before it: "for default routing", "concerning access rules",
#: "in two ways". Not "for the reasons below", which limits nothing.
_LIMITED = re.compile(
    r"^[\s`*_)\]]*(?:\([^()]*\)\s*)?(?:concerning|regarding|as\s+regards|as\s+far\s+as|"
    r"with\s+(?:respect|regard)\s+to|"
    r"in\s+(?:\w+\s+)?(?:ways|respects|places|points)|"
    r"for\s+(?!(?:the\s+|this\s+|these\s+)?(?:reasons?|good|details?|more|now|context|clarity|"
    r"history|reference|current|latest|full|further|information|rationale|why|what|project|"
    r"any|anything|all|everything|ongoing|active|future|scope\s+clarity)\b))\b"
    r"|^['\u2019]s\s+(?!decision\b)"
    r"|\bthe\s+rest\s+(?:of\b[^.;]*\s)?(?:stands?|holds?|remains?|stays?|applies|still)\b",
    re.IGNORECASE,
)
#: "Supersedes ADR-0012 \u00a713", "supersedes ADR 13 D13": one rule of it. After "superseded by"
#: the same words say where in the newer document to look.
_RULES_OF_IT = re.compile(
    r"^[\s`*_)\]]*(?:\([^()]*\)\s*)?"
    r"(?:\u00a7|(?:D|R|(?:decision|rule|point|section|item|clause)s?\s)\s*\d)",
    re.IGNORECASE,
)
#: What says so in front of it: "Accepted, except the DMA rule, which was superseded by".
_EXCEPT = re.compile(r"\b(?:except|apart\s+from|sub-?decision)\b", re.IGNORECASE)
#: "Its frontend sections are superseded by", "(§3's empty field superseded by": something in
#: the document was replaced, and not the document. Without "are", only what begins as such.
_SOMETHING_IS = re.compile(
    r"(?P<what>\S.*?)\s+(?:is|are|was|were|(?:has|have)\s+been)"
    r"(?:\s+(?:now|since|later|also))?\W*$",
    re.IGNORECASE,
)
_SOMETHING = re.compile(
    r"^\W*(?:(?:and|but)\s+)?(?:(?:the|its|both)\s+\S|"
    r"(?:decision|section|rule|point|clause|item)s?\s+\d|[\w-]+['\u2019]s\s)|^[\s*_]*\u00a7",
    re.IGNORECASE,
)
_HOLDS = re.compile(
    r"[\s>*_-]*(?:status[*_]*\s*:[\s*_]*)?"
    r"(?:accepted|approved|implemented|active|current|decided)\b",
    re.IGNORECASE,
)
#: "Accepted (the cadence note superseded by ADR-011)": what stands in the bracket before it.
_IN_A_BRACKET = re.compile(r"\((?P<what>[^()]*[A-Za-z][^()]*)$")
_ONLY_WHEN = re.compile(
    r"^\W*(?:(?:now|later|since|then|but|and|was|is|been|has|already|originally|formerly|accepted|"
    r"approved|implemented|deprecated|amended|status|on|in|as\s+of|\d[\d-]*)\b\W*)*$",
    re.IGNORECASE,
)
#: "This decision", "the original ADR", "it", "all of it".
_ITSELF = re.compile(
    r"^\W*(?:(?:and|but|now|note|warning|important|update|archived|deprecated|superseded)\W+)*"
    r"(?:(?:this|it|which|that|all|every\w*)\b(?!['\u2019])|(?:adr|rfc)[-_ #]*\d+\b(?!['\u2019])|"
    r"(?:the\s+)?(?:(?:whole|entire|original|above|earlier|current|present|same)\s+)*"
    r"(?:adr|rfc|decision|record|document|doc|page|proposal|policy|plan|spec|specification|"
    r"standard|guide|design|note|version|status|approach|file)\b(?!s?\s+(?:\d|point|gating)))",
    re.IGNORECASE,
)
#: "This document has been superseded by the roadmap for planning" is about the document.
_ALL_OF_IT = re.compile(
    r"\bthis\s+(?:[\w-]+\s+){1,3}(?:is|was|has\s+been)\b(?:\s+(?:now|since))?\W*$", re.IGNORECASE
)
#: "This decision supersedes [ADR 8](8.md)", at the top of the newer document. "Supersedes the
#: second rule of [ADR 8]" is about a part, so nothing may stand between but its name.
_REPLACES_ANOTHER = re.compile(
    r"\bthis(?:\s+[\w-]+){0,3}?\s+(?:super[sc]edes|replaces|obsoletes)\s+"
    r"(?:(?!(?:of|in|for|from|on|all|any|sections?|rules?|parts?)\b)[\w'-]+:?\s+){0,4}\W{0,2}?"
    r"(?P<value>\[[^\]]*\]\([^)]+\)|(?:ADR|RFC)[-_ #]*\d{1,5}\b|\[(?:ADR|RFC)[-_ #]*\d{1,5}\]\[\])",
    re.IGNORECASE,
)
_LINK_ROW = re.compile(
    rf"^\s*\|\W*(?P<name>{_LINK_WORDS}|replaced\s+by|obsoleted\s+by)\W*\|"
    r"\s*(?P<value>[\[(*_`]*(?!none\b|n/a\b|no\b)\w[^|]*(?:\d|\.md)[^|]*)\|\s*$",
    re.IGNORECASE,
)
#: A line that opens a new sentence. Used to end a `Key: Value` statement.
_NEW_SENTENCE = re.compile(r"^[A-Z]")
#: A reference that names a document rather than a claim key.
_PATHISH = re.compile(r"[/\\]|\.(?:md|markdown|docx|pptx|pdf|txt)\b", re.IGNORECASE)

#: Words a sentence cannot end on.
#:
#: A line that stops on one of these is not finished. The writer wrapped the
#: sentence and the rest of it is on the next line, so the next line continues
#: the statement even when it opens with a capital: "PDF and" is followed by
#: "DOCX export cost", and reading the second line as a new statement archived
#: the half of the sentence that carries no fact.
#:
#: Determiners are here for the same reason: "the default install is 216 MB and
#: a" is unfinished too.
_CONTINUATION_WORDS = frozenset(
    """a an the and or but nor so yet for of in on at by with from to into onto
    over under as than about after before between through during without within
    upon per via""".split()
)

#: Characters a status cell is made of. A tick, a cross, a dash, a dot.
_STATUS_MARKS = frozenset("✓✔☑☐✗✘✕×⨯-–—_.*·•")

#: Values that mean "there is no such document". An ADR template almost always
#: carries `Superseded-by: none`, and treating that as a reference would fail
#: every decision record that has not been replaced yet -- which is all of them,
#: at the moment it matters most.
_NO_REFERENCE = frozenset({"none", "n/a", "na", "-", "--", "null", "nil", "tbd", "unknown"})
#: "None ([ADR-0014](0014.md) adds a format beside it)": none, whatever the note names.
_NONE_AND_A_NOTE = re.compile(
    r"^[\s*_`(]*"
    r"(?:(?:none|n/a|nil|nothing|tbd|not\s+yet|no\s+(?:one|adr|decision))\b(?![\w/.-]*\.\w)"
    r"|\u306a\u3057|\u65e0|~|[-\u2013\u2014]+(?=\W*$|\s))|^[\s*_`()]*$",
    re.IGNORECASE,
)
#: "adr/0001-storage.md#drivers" is one section of it. An anchor on its own title is not.
_ONLY_A_PART = re.compile(
    r"\d[\])]*(?:\([^)]*\))?\W*(?:only|partial|partly|partially|in\s+part)\b", re.IGNORECASE
)
_ONE_SECTION = re.compile(r"\.(?:md|markdown)#(?!(?:[a-z]{1,6})?[-_]?\d)[\w-]", re.IGNORECASE)


def _uncommented(body: str) -> str:
    """The text without its HTML comments. One that is never closed stays."""
    if "<!--" not in body:
        return body
    kept, at = [], 0
    while (start := body.find("<!--", at)) >= 0 and (end := body.find("-->", start + 4)) >= 0:
        kept.append(body[at:start])
        at = end + 3
    return "".join(kept) + body[at:]


#: More of a line than anybody needs to say what a document is or what replaced it.
_LINE_LIMIT = 2000
_WIDE_GAP = re.compile(r"(?<=\S)[^\S\n]{3,}")


#: "Superseded by [[0015-remove-oauth]]", as Obsidian and Foam link the notes of a folder.
_WIKI_LINK = re.compile(
    r"\[\[(?P<name>[^\[\]|#\n]+)(?:#[^\[\]|\n]*)?(?:\|(?P<label>[^\[\]\n]+))?\]\]"
)


def _linked(link: re.Match) -> str:
    """A wiki link as Markdown writes one. "[[ADR-9]]" is a number, not a file."""
    name = link["name"].strip()
    if _NUMBER.match(name):
        return name
    return f"[{link['label'] or name}]({name}{'' if name.endswith('.md') else '.md'})"


@lru_cache(maxsize=4)
def _plainly(body: str) -> str:
    """A document as the readers of its status see it: no comments, one way to write a link,
    no runs of blanks, and no line so long that matching a sentence against it takes seconds."""
    return "\n".join(
        _WIKI_LINK.sub(_linked, _WIDE_GAP.sub("  ", line[:_LINE_LIMIT]))
        for line in _uncommented(body).split("\n")
    )


class Links(NamedTuple):
    """The other documents one names, by what it says about them, as written."""

    supersedes: list[str]
    superseded_by: list[str]
    amends: list[str]
    amended_by: list[str]


def document_links(metadata: dict, body: str) -> Links:
    """The documents this one replaces or amends, and the ones that do so to it.

    A reference is a path (`adr/0001-use-pg15.md`, or just `0001-use-pg15.md`), a
    claim key (`architecture.postgres`) or a decision's number (`ADR-0001`); which one
    it is does not matter here, only whether the reference resolves.

    Read from frontmatter, and from a body line of the same name. Frontmatter accepts a
    YAML list; the body takes one reference per line, or several Markdown links,
    because a comma is a legal character in a path and splitting on it would resolve
    to two documents that do not exist.

    No model, no inference. A number is kept as it is written, and names a file only
    when one file beside this document has that number (`replacements.resolve`).
    """
    out: dict[str, list[str]] = {name: [] for name in _LINK_NAMES}
    limited: set[str] = set()
    body = _BY_ON_THE_NEXT_LINE.sub(r"\1 ", _plainly(body))

    def add(name: str, value: str) -> None:
        if _NONE_AND_A_NOTE.match(value):
            return
        target = _canonical_name(name)
        if _about_a_part(value) or (target == _SUPERSEDES and _ONE_SECTION.search(value)):
            target = _AS_AMENDMENT.get(target, target)
        links = _ANY_LINK.findall(value)
        listed = None if links else _LISTED.match(value)
        if listed:
            links = re.findall(r"(?:ADR|RFC)[-_ #]*\d{1,5}", listed.group(0), re.IGNORECASE)
        for one in links if links else [value]:
            cleaned = _clean(one)
            if target and cleaned and "://" not in cleaned and cleaned not in out[target]:
                out[target].append(cleaned)
                if _ONLY_A_PART.search(value):
                    limited.add(cleaned)

    for name, raw in metadata.items():
        if _canonical_name(str(name)) is None:
            continue
        for value in raw if isinstance(raw, list) else [raw]:
            add(str(name), str(value))

    in_status, above, headings = False, "", 0
    # A file of several decisions has a status for each, and none of them is the file's.
    several = sum(bool(_STATUS_LINE.match(line)) for line in body.splitlines()) > 1
    for _number, raw, kind in _scan(body):
        before, above = above, raw if kind == "prose" else ""
        if kind == "heading":
            headings += 1
            level, title = _HEADING.match(raw).groups()
            in_status = len(level) <= 2 and title.strip("*_ ").lower().rstrip(":") == "status"
        if kind != "prose" and kind != "heading":
            continue
        declaration = _declaration(raw)
        if (
            raw.lstrip()[:1].islower()
            and not _DECLARATION.match(raw)
            and (in_status or declaration or _STATUS_LINE.match(before))
            and before.strip()
            and before.rstrip()[-1] not in ".:;!"
        ):
            # "Accepted, except the DMA rule, which was" / "superseded by [25](25.md)".
            for link in _STATUS_LINK.finditer(raw):
                name, said = link.group("name"), f"{before.strip()} {raw[: link.start()]}"
                rules = _canonical_name(name) == _SUPERSEDES and _RULES_OF_IT.search(
                    raw[link.end() :]
                )
                if rules or _of_a_part(said, raw[link.end() :]):
                    add(_AS_AMENDMENT.get(_canonical_name(name), name), link["value"])
                elif (
                    in_status
                    or (declaration and not _goes_on(raw, before))
                    or not re.split(r"[.;]\s", said)[-1].strip()
                ):
                    add(name, link["value"])
        elif declaration and (in_status or not _goes_on(raw, before)):
            add(*declaration)
        elif in_status or (
            any(map(_STATUS_LINE.match, _fields(raw))) and not (several and headings > 1)
        ):
            for link in _STATUS_LINK.finditer(raw):
                add(_partly(link, raw), link.group("value"))
    for _headings, line, kind in _top(body):
        if kind == "table":
            # "| **Superseded by** | ADR-026 |"
            for row in map(_LINK_ROW.match, line.splitlines()):
                if row:
                    add(row["name"], row["value"].strip())
        found = _REPLACES_ANOTHER.search(line) if kind in ("prose", "heading") else None
        if found and not _IN_PART.search(line[: found.end()]):
            add(
                _SUPERSEDES,
                (
                    re.sub(r"\]\[\]$", "", found["value"]).lstrip("[")
                    if found["value"].endswith("[]")
                    else found["value"]
                ),
            )
        for one in _replaced_by_name(line, kind) if kind in ("prose", "heading") else ():
            add(_SUPERSEDES, one)
    for _said, line in _notices(body):
        for link in _STATUS_LINK.finditer(line):
            add(_partly(link, line), link.group("value"))
    status = metadata.get("status")
    if isinstance(status, str):
        for link in _STATUS_LINK.finditer(status):
            add(_partly(link, status), link.group("value"))
    # "Status: accepted, supersedes ADR-0020" and, below it, "Supersedes: ADR-0020 (only its
    # queue)": the line that says how much is the one that knows.
    if any(map(_ONLY_THAT.match, _own_status(body))):
        out[_AMENDED_BY] += out[_SUPERSEDED_BY]
    for whole, part in _AS_AMENDMENT.items():
        out[whole] = [one for one in out[whole] if not (one in out[part] and one in limited)]
    return Links(**out)


#: "Supersedes ADR-0002 (kinds), ADR-0003 and ADR-0008." or "Supersedes 0002" as a sentence of
#: its own, or in brackets in the title.
_BY_NAME = re.compile(
    r"(?:^[\s>*_-]*(?-i:S)uper[sc]edes|\(super[sc]edes)[*_]*\s+"
    r"(?P<named>(?:(?:,|and|&|\s)*(?:(?:ADR|RFC)[-_ #]*\d{1,5}\b|"
    r"0\d{2,3}\b)(?:\s*\([^()]*\))?)+)[*_]*\s*(?:$|[.;)]|,\s+which\b)",
    re.IGNORECASE,
)


def _replaced_by_name(line: str, kind: str) -> list[str]:
    """The decisions a sentence at the top replaces, by number, when it says no more of them."""
    found = _BY_NAME.search(line)
    if found and found.group(0).startswith("(") and kind != "heading":
        return []
    if found and re.search(r"\b(?:keeps?|kept|except|rest|stands?)\b", line[found.end() :], re.I):
        # "Supersedes ADR-0054. It keeps ADR-0054 in full except the last sentence."
        return []
    if not found or _IN_PART.search(found["named"]) or _ONE_PART.search(found["named"]):
        return []
    named = re.sub(r"\([^()]*\)", " ", found["named"])
    return re.findall(r"(?:ADR|RFC)[-_ #]*\d{1,5}|0\d{2,3}", named, re.IGNORECASE)


_AS_AMENDMENT = {_SUPERSEDES: _AMENDS, _SUPERSEDED_BY: _AMENDED_BY}


def _partly(link: re.Match, line: str) -> str:
    """The link a status names, as an amendment when it is only about a part."""
    name, after = link.group("name"), line[link.end() :]
    rules = _canonical_name(name) == _SUPERSEDES and _RULES_OF_IT.search(after)
    if not rules and not _of_a_part(line[: link.start()], after):
        return name
    return _AS_AMENDMENT.get(_canonical_name(name), name)


def _of_a_part(before: str, after: str) -> bool:
    """Does the sentence around "superseded by ADR-9" say that only a part was replaced?"""
    before = re.split(r"[.;]\s", before)[-1]
    if _IN_PART.search(before) or _EXCEPT.search(before):
        return True
    limited = _LIMITED.search(after)
    if limited and not (_ALL_OF_IT.search(before) and re.search(r"\bfor\s", limited.group(0))):
        return True
    said = re.split(r"\s[-\u2013\u2014]\s|\s\((?![^()]*\))|:[*_]*\s", before)[-1]
    bracket = _IN_A_BRACKET.search(before)
    if bracket and not _ONLY_WHEN.match(bracket["what"]) and not _ITSELF.search(bracket["what"]):
        return True
    # "Accepted \u2014 mechanism superseded by ADR-90": a decision that holds, and what does not.
    last = re.split(r"[,;:(]|\s[-\u2013\u2014]\s", before)[-1]
    if (
        _HOLDS.match(before)
        and "|" not in before
        and not _ONLY_WHEN.match(last)
        and not _ITSELF.search(last)
    ):
        return True
    what = _SOMETHING_IS.match(said)
    if what:
        return not _ITSELF.search(what["what"])
    return bool(_SOMETHING.search(said)) and not _ITSELF.search(said)


def _goes_on(raw: str, above: str) -> bool:
    """Is this line the rest of a list item, and so about that item?

    "- Marks key on the group's hash." with "  Superseded by [ADR 25](25.md)" below it
    replaces that rule. Below "- Status: accepted" it is still about the document.
    """
    if raw[:1] not in " \t" or not above.strip() or re.match(r"\s*[-*+]\s", raw):
        return False
    return not re.match(r"\s*(?:[-*+]\s+)?\W*[\w ]{1,30}\W*:", above)


def supersession_references(metadata: dict, body: str) -> tuple[list[str], list[str]]:
    """The documents this one replaces, and the documents that replace it."""
    links = document_links(metadata, body)
    return links.supersedes, links.superseded_by


def is_declaration(raw: str) -> bool:
    """Is this line about which document replaces which, rather than a claim?

    Used by `extract` to keep `Supersedes: adr-001.md` out of the claim set. It
    states a fact about the document, not about the world, and the same way the
    document's own `#` title is context: a caller recalling "what does the ADR
    decide" should not be handed the line saying which ADR it replaces.
    """
    return _declaration(raw) is not None


def _declaration(raw: str) -> tuple[str, str] | None:
    """The name and the value of a line that declares what a document replaces."""
    match = _DECLARATION.match(raw)
    if match:
        name, value = match.group("name"), match.group("value")
        if _canonical_name(name) in (_SUPERSEDES, _SUPERSEDED_BY):
            return name, value
        # "Amends: the 2024 contract" is a fact, unless it names a file or a number.
        named = _clean(value)
        if not named or looks_like_path(value) or _NUMBER.match(named):
            return name, value
        return None
    match = _LINKED_DECLARATION.match(raw)
    if match and any("://" not in link for link in _ANY_LINK.findall(match.group("value"))):
        return match.group("name"), match.group("value")
    return None


def looks_like_path(reference: str) -> bool:
    """Does this reference name a document rather than a claim key?

    A key cannot contain a slash or end in a file's `.md`, and an authored key never does.
    The test is on the shape rather than on whether the document exists, because
    a reference that does not resolve has to fail as a missing reference and not
    as an unknown key.
    """
    return bool(_PATHISH.search(reference))


def _canonical_name(name: str) -> str | None:
    """One of `_LINK_NAMES`, or None when the name is none of them.

    None rather than a default, because a default here is how `title:` ends up
    read as a supersession reference.
    """
    folded = re.sub(r"[\s-]+", "_", name.strip().casefold()).replace("superce", "superse")
    if folded in ("replaced_by", "obsoleted_by"):
        return _SUPERSEDED_BY
    for link in (_SUPERSEDED_BY, _AMENDED_BY, _SUPERSEDES, _AMENDS):
        if folded.startswith(link):
            return link
    return None


#: "ADR-0005 (expansion via CLI)", "[ADR-014], whose decision excluded ...": a number, and what
#: the author says about it. "ADR-0005 for the public surface" is about a part.
_NUMBERED = re.compile(
    r"^\[?(?P<reference>(?:ADR|RFC)[-_ #]*\d{1,5})\]?\s*(?:[,;:(]|[-\u2013\u2014]\s|\.\s)",
    re.IGNORECASE,
)
#: What says that the rest of the other document still holds. "Supersedes: ADR-143 (its key
#: list; the principle stands)" amends it, and taking all of ADR-143 out would be wrong.
_ONE_PART = re.compile(
    r"\b(?:only|portion|half|clauses?|sections?|rules?|points?|items?|its|it's|where|when|"
    r"stands?|stays?|remains?|rest|carry|carries|except|still|until|not|direction|structure|"
    r"position|wording|mechanism|timeline|branch|scope|decisions?\s+\d|D\d+)\b|\u00a7|['\u2019]s\b",
    re.IGNORECASE,
)


def _about_a_part(value: str) -> bool:
    if _SOLE_REFERENCE.match(value.strip()):
        return False
    link = _ANY_LINK.search(value)
    named = link or re.search(r"\b(?:ADR|RFC)[-_ #]*\d+", value, re.IGNORECASE)
    if named and re.search(r"\w\s+(?:in|of|from)\s+(?:the\s+)?$", value[: named.start()]):
        # "Supersedes: the synchronous store access in [0002](0002.md)".
        return True
    if named and _LIMITED.search(value[named.end() :]):
        return True
    said = _ANY_LINK.sub(" ", re.sub(r"\[[^\]]*\](?=\()", " ", value))
    return bool(_IN_PART.search(said) or _ONE_PART.search(said))


#: A path, a key or a number and nothing said about it.
_SOLE_REFERENCE = re.compile(
    r"^\S+$|^(?:ADR|RFC)[-_ #]*\d{1,5}$|^\[[^\]]*\]\([^)]*\)$", re.IGNORECASE
)
#: "ADR-0206, ADR-0208 and ADR-0210".
_LISTED = re.compile(r"^(?:(?:ADR|RFC)[-_ #]*\d{1,5}(?:\s*(?:,|&|and)\s*|$)){2,}", re.IGNORECASE)


def _clean(value: str) -> str:
    value = value.strip().strip("`").strip()
    link = _LINK_TARGET.match(value)
    if link:
        value = link.group(1).strip()
    value = value.strip("<>\"'`").strip()
    numbered = _NUMBERED.match(value)
    if numbered:
        value = numbered.group("reference")
    return "" if value.casefold() in _NO_REFERENCE else value


class ExtractionWarning:
    """One line that looked like a claim but could not be archived.

    The contract is the same as `parser.FrontmatterWarning`: path, line, reason
    code. No content, because a line of somebody's document is theirs, and an
    ingestion report is not a place to echo it back.

    `NO_QUOTE` is the one that matters most. It fires when the extracted line
    could not be located in an archived chunk, which happens when a chunk
    boundary falls inside the line. The claim is dropped rather than stored with
    evidence nobody can verify, and this says which line was lost.

    `PROSE_NOT_EXTRACTED` fires when prose produced no claim at all: paragraphs
    that were not part of a statement, or sentences the prose reader could not
    use. `count` says how many, and `hint` says what would have worked.
    """

    NO_QUOTE = "claim_extraction_no_quote"
    PROSE_NOT_EXTRACTED = "prose_not_extracted"
    UNKNOWN_PROSE_MODE = "unknown_prose_mode"
    __slots__ = ("path", "line", "field", "code", "count", "hint")

    def __init__(
        self,
        code: str,
        *,
        path: str = "",
        line: int | None = None,
        field: str = "",
        count: int | None = None,
        hint: str | None = None,
    ) -> None:
        self.code = code
        self.path = path
        self.line = line
        self.field = field
        self.count = count
        self.hint = hint

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "path": self.path, "line": self.line}
        if self.count is not None:
            out["count"] = self.count
        if self.hint is not None:
            out["hint"] = self.hint
        return out

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        where = f" {self.path}" if self.path else ""
        if self.line:
            where += f":{self.line}"
        return f"<ExtractionWarning {self.code}{where}>"


def _slug(heading_path: str) -> str:
    """A readable, filesystem-safe stem for a heading path.

    The digest keeps two headings that reduce to the same slug distinct, so
    moving a claim cannot silently merge it with an unrelated one.
    """
    import re as _re

    stem = _re.sub(r"[^a-z0-9]+", "-", heading_path.casefold()).strip("-")[:48].strip("-")
    digest = hashlib.sha256(heading_path.encode("utf-8")).hexdigest()[:8]
    return f"{stem or 'section'}-{digest}"


def _key_stem(heading_path: str, path: str) -> str:
    """The subject part of a derived key: what a line is about.

    A heading names a subject, so lines under the same heading path in two
    documents share a key, and a difference between them is a conflict a person
    should see. A line under no heading names no subject but its own document:
    without one, every heading-less note in a corpus shared one key, and two
    unrelated notes were paired line by line as conflicts.
    """
    if heading_path or not path:
        return _slug(heading_path)
    return f"file-{_slug(path)}"


def _prose_key_base(path: str) -> str:
    """The key base for a document's prose sentences.

    Prose is never paired with another document's prose by position: the first
    sentence of a voice guide and the first sentence of an FAQ are not about the
    same thing. Keyed `md:prose` in every document, they were, and both were
    served as a conflict instead of as current.
    """
    return f"md:file-{_slug(path)}:prose" if path else "md:prose"


def _declarative(text: str) -> bool:
    """Whether a line reads as a statement rather than as structure."""
    stripped = text.strip()
    if len(stripped) < MIN_CLAIM_CHARS and not _SHORT_STATEMENT.match(stripped):
        return False
    if stripped.startswith("```") or stripped.startswith("~~~"):
        return False
    return stripped.count("](") <= _MAX_LINKS or _says_more_than_its_links(stripped)


#: "**Related:** [ADR-5](5.md), [ADR-7](7.md)": what a document has to do with others.
_RELATION = re.compile(
    r"^[\W_]*(?:status|date|accepted|approved|implemented|decided|depends|dependencies|builds|"
    r"related|relates|extends|amend|super[sc]ed|replaces|refines|keeps|see|links?|references?|"
    r"findings|evidence|sources?|background|context|requirements|specifications?|tickets?|"
    r"issues?|backlog|reframes|narrows|affected|preserves|composes|adopts|revises|updates)",
    re.IGNORECASE,
)
_A_LINK = re.compile(r"!?\[((?:[^\[\]]|\[[^\]]*\])*)\]\([^)]*\)")


def _says_more_than_its_links(line: str) -> bool:
    """Whether a line with many links is a statement that cites, or a list of links.

    Every line with three links or more was taken for navigation and left out without a
    word, and a decision that cites three others is an ordinary one.
    """
    if _RELATION.match(line):
        return False
    own = len(re.findall(r"[^\W_]+", _A_LINK.sub(" ", line)))
    return own >= 8 and own >= len(re.findall(r"[^\W_]+", " ".join(_A_LINK.findall(line))))


def _iter_lines(body: str):
    """Yield `(line_number, line)` for lines that are prose.

    Everything structural is skipped here rather than by the caller, so a fenced
    block cannot contribute a bullet that happens to look like a decision.
    """
    for number, line, kind in _scan(body):
        if kind == "prose":
            yield number, line


def _struck(text: str) -> list[tuple[int, int]]:
    """Where the struck-out parts of a text are."""
    if "~~" not in text and "<" not in text:
        return []
    return [match.span() for match in _STRUCK.finditer(text) if match.group("code") is None]


def _unstruck(text: str) -> str:
    """A text without what its writer struck out, unchanged when nothing was."""
    spans = _struck(text)
    for start, end in reversed(spans):
        text = text[:start] + " " + text[end:]
    if not spans:
        return text
    kept = " ".join(text.split())
    kept = re.sub(r"\s+([.,;:!?)])", r"\1", kept).strip(" ,;:")
    return kept if re.search(r"\w", kept) else ""


def _indent(line: str) -> int:
    """The width of a line's indentation, a tab reaching the next multiple of four."""
    width = 0
    for character in line:
        if character == " ":
            width += 1
        elif character == "\t":
            width += 4 - width % 4
        else:
            break
    return width


def _under(parents: list[str], text: str) -> str:
    """A nested item read with the items above it: "Uploads: Free users get 5 GB."."""
    for parent in reversed([parent for parent in parents if parent]):
        text = f"{parent} {text}" if parent[-1:] in ".:!?" else f"{parent}: {text}"
    return text


#: `!!! warning "Before you start"`: MkDocs' note, whose text is indented under it.
_NOTE = re.compile(r"^\s*(?:!!!|\?\?\?\+?)\s+[\w-]+")


def _scan(body: str):
    """Yield `(line_number, line, kind)` for every physical line of the body.

    `kind` is `prose` for a line that could be part of a statement, `heading`
    for a Markdown heading, `table` for a whole Markdown table, and `block` for
    everything structural: a fenced code block, an indented code block, a
    horizontal rule, or a link reference definition.

    The kinds exist so a statement can *end* at a block instead of running over
    it. A bullet that wraps across a table is two things, and the second one is
    not a continuation of the first.
    """
    from verilore.api.services.parser import is_table_row, opens_table

    lines = body.splitlines()
    in_fence = False
    fence_marker = ""
    # Four leading spaces make a block of code, but not on the line after a line of text,
    # and not under a list item, whose text begins `inside` columns in: there they make a
    # nested item or go on with this one, and code begins four columns further.
    in_list = in_nested = after_text = in_note = False
    inside = 0
    index = 0
    while index < len(lines):
        line = lines[index]
        number = index + 1
        fence = _FENCE.match(line)
        if fence:
            marker = fence.group(0).strip()[:3]
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif line.strip().startswith(fence_marker):
                in_fence, fence_marker = False, ""
            after_text = False
            yield number, line, "block"
            index += 1
            continue
        if in_fence:
            yield number, line, "block"
            index += 1
            continue
        if _RULE.match(line) or _DEFINITION.match(line):
            after_text = False
            yield number, line, "block"
            index += 1
            continue
        # A table: a header row, the separator under it, and the rows after.
        # The separator is what makes it a table, so a line that opens with a
        # pipe and nothing else is a paragraph that happens to hold one.
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if opens_table(line, following):
            block = [line, following]
            index += 2
            while index < len(lines) and is_table_row(lines[index]):
                block.append(lines[index])
                index += 1
            after_text = False
            yield number, "\n".join(block), "table"
            continue
        if _TABLE.match(line):
            yield number, line, "block"
            index += 1
            continue
        if _NOTE.match(line):
            in_note, in_list, after_text = True, False, False
            yield number, line, "block"
            index += 1
            continue
        item = _ITEM.match(line)
        deep = line.startswith("    ") or line.startswith("\t")
        in_note = in_note and (deep or not line.strip())
        if in_note and (item or not line.startswith(("        ", "\t\t"))):
            # What a note says is indented to be in it, and is text like any other.
            yield number, line, "prose"
            index += 1
            continue
        if deep:
            goes_on = bool(line.strip()) and (
                (after_text and not item)
                or (in_list and bool(item or in_nested or _indent(line) < inside + 4))
            )
            if goes_on and item:
                in_nested = True
                inside = _indent(line) + item.start("text") - item.end("indent")
            after_text = goes_on
            yield number, line, "prose" if goes_on else "block"
            index += 1
            continue
        after_text = bool(line.strip())
        in_nested = bool(item and item.group("indent"))
        in_list = bool(item) or (in_list and (not line.strip() or line[:1].isspace()))
        if item:
            inside = item.start("text")
        if _HEADING.match(line):
            after_text = False
            yield number, line, "heading"
            index += 1
            continue
        yield number, line, "prose"
        index += 1


def _starts_statement(line: str, current: list[tuple[int, str]] | None) -> bool:
    """Whether this line opens a statement rather than continuing one.

    A bullet, a numbered item and a `Key: Value` field each open one. A field
    counts because a document that writes `Status:` and `Owner:` on consecutive
    lines is making two statements, and joining them would produce a claim that
    says neither.

    The exception is a field-shaped line *inside* a wrapped bullet. Prose in a
    bullet holds colons -- "Row-level security does not contain this: the
    process is the thing that sets the tenant scope" -- and reading that as a
    field would cut the bullet in half and throw away the rest of the
    sentence. An indented line under a bullet belongs to that bullet.
    """
    if _ITEM.match(line):
        return True
    if not _FIELD.match(line.strip()):
        return False
    if current and _is_list_item(current) and line[:1].isspace():
        return False
    return True


def _is_list_line(line: str) -> bool:
    """Whether this line is a bullet or a numbered item."""
    return bool(_ITEM.match(line))


def _closes_a_sentence(line: str) -> bool:
    """Whether a paragraph line ends where a sentence does, or on a lead-in colon."""
    stripped = line.rstrip()
    return bool(_TERMINATED.search(stripped) or _QUESTION_END.search(stripped)) or (
        stripped.rstrip("*_ ").endswith(":")
    )


def _is_list_item(lines: list[tuple[int, str]]) -> bool:
    """Whether this statement is a bullet or a numbered item."""
    return bool(_ITEM.match(lines[0][1]))


def _is_field_statement(lines: list[tuple[int, str]]) -> bool:
    """Whether this statement is a `Key: Value` field."""
    first = lines[0][1]
    if _ITEM.match(first):
        return False
    return bool(_FIELD.match(first.strip()))


def _opens_a_sentence(line: str) -> bool:
    """Whether this line starts a new sentence.

    A `Key: Value` field is a sentence inside a paragraph, not a list entry,
    so it ends where its sentence ends. A line that opens a new sentence is
    the next statement, and folding it into the field would turn one fact
    into a paragraph.
    """
    return bool(_NEW_SENTENCE.match(line))


def _ends_with_continuation_word(line: str) -> bool:
    """Whether this line stops on a word the sentence cannot end on.

    The writer wrapped the sentence and the rest of it is on the next line.
    Reading the next line as a new statement because it happens to begin with
    a capital is what cut "the measured baseline: bundle sizes, first-paint
    and keystroke latency, PDF and" off mid-sentence.
    """
    words = re.findall(r"[A-Za-z]+", line)
    return bool(words) and words[-1].casefold() in _CONTINUATION_WORDS


def _carries_no_fact(cell: str) -> bool:
    """Whether a table cell holds nothing but a status mark.

    Blank, a dash, a tick, a cross. A row made of these says that everything
    is fine and names nothing.
    """
    text = cell.strip()
    if not text:
        return True
    return all(character in _STATUS_MARKS for character in text)


def _is_degenerate_row(header: list[str], cells: list[str]) -> bool:
    """Whether a table row says nothing beyond its own label.

    Two shapes produce one. A row whose header cell is empty has no column to
    name its value by, so the value is dropped and the row reads as its label
    alone: a navigation table with an empty header row produces one claim per
    link and says nothing about what any of them is. And a row whose values are
    all status marks says that everything is fine and names nothing.

    Neither is a decision, and both inflate the claim count: a repository's own
    README carried sixteen of them, one per link in a table of documents.
    """
    values = cells[1:]
    if not values:
        return True
    named = [
        (header[position] if position < len(header) else "", value)
        for position, value in enumerate(values, 1)
    ]
    if not any(name.strip() for name, _value in named):
        # No column can name a value, so the row renders as its label alone.
        return True
    spoken = [value for _name, value in named if value.strip()]
    return bool(spoken) and all(_carries_no_fact(value) for value in spoken)


def _statement(lines: list[tuple[int, str]]) -> tuple[str, str, str] | None:
    """The `(claim, value, raw)` of one logical statement, or None.

    `lines` is the statement's first line followed by its continuation lines.

    `claim` is the statement as the writer wrote it, with the source's line
    breaks and indentation intact, because the first line is where the writer
    put the topic and the relevance gate embeds that line rather than the whole
    paragraph. `value` is the same statement with its line breaks collapsed to
    single spaces, because a value is a short form and a short form does not
    carry the source's layout. `raw` is the verbatim slice, which is the
    evidence.

    None means the statement is not a claim: a declaration, or a line that is
    not shaped like one.
    """
    first = lines[0][1]
    if is_declaration(first):
        # A statement about this document, not about the world. Keeping it would let
        # `recall` answer "which ADR replaces this one" and call the answer a decision.
        return None
    item = _ITEM.match(first)
    field = None
    if item:
        offset = item.start("text")
    else:
        field = _FIELD.match(first.strip())
        if not field:
            return None
        offset = first.find(f"{field.group('key').strip()}: {field.group('value').strip()}")

    pieces = [line[offset:] if index == 0 else line for index, (_n, line) in enumerate(lines)]
    raw = "\n".join(pieces).rstrip()
    normalized = [" ".join(piece.split()) for piece in pieces]
    flat = " ".join(piece for piece in normalized if piece)
    if not flat:
        return None
    if field is None:
        return raw, flat, raw
    # `Key: Value`: the value is the statement, the key says which one it is.
    head = normalized[0]
    value = head.split(": ", 1)[1] if ": " in head else head
    tail = [piece for piece in normalized[1:] if piece]
    value = " ".join([value] + tail) if tail else value
    return raw, value, raw


def _limit_quote(quote: str) -> str:
    """The quote, bounded so a pack stays readable, and still exact.

    A statement wrapped over several lines is cut on a line boundary, so the
    evidence is a whole number of source lines. A single line is cut on a word
    boundary. Either way the result is a substring of the source, which is the
    only property that matters: evidence that cannot be located in the document
    is not evidence.
    """
    if len(quote) <= QUOTE_LIMIT:
        return quote
    window = quote[:QUOTE_LIMIT]
    if "\n" in window:
        cut = window.rfind("\n")
        if cut > QUOTE_LIMIT // 2:
            return window[:cut]
    cut = window.rfind(" ")
    return window[:cut] if cut > QUOTE_LIMIT // 2 else window


def _table_claims(
    block: str,
    heading_path: str,
    start: int,
    ordinals: dict[str, int],
    seen_claims: set[str],
    seen_quotes: set[tuple[str, str]],
    haystacks: list[str],
    path: str,
    warnings: list[ExtractionWarning],
    subject: str | None = None,
) -> list[dict]:
    """One claim per data row of a Markdown table.

    The row's first cell is the label the row is about, and every other cell is
    named by the header above it. A row of pipes is not a sentence: `| 6.15 s |
    0.40 s |` says two numbers and nothing about what they measure, and the
    name of the column is the whole of what turns the row into a fact.

    The evidence is the row exactly as the document wrote it, so a reader can
    find it byte for byte. The claim is the row read out, which is why the
    chunker puts that reading beside the row: the archive will not hold a claim
    whose own wording is nowhere in the chunk it was quoted from.
    """
    from verilore.api.services.parser import read_table, render_table_row

    lines = block.split("\n")
    header, rows = read_table(lines)
    out: list[dict] = []
    for index, cells in enumerate(rows):
        raw = lines[2 + index]
        text = render_table_row(header, cells)
        if not _declarative(text):
            continue
        if _is_degenerate_row(header, cells):
            # The row says nothing beyond its own label, or says that
            # everything is fine. Keeping it would inflate the claim count
            # with a claim that answers no question.
            continue
        signature = (heading_path, text)
        if signature in seen_quotes:
            continue
        if not raw or not any(raw in hay for hay in haystacks):
            warnings.append(
                ExtractionWarning(ExtractionWarning.NO_QUOTE, path=path, line=start + 1 + index)
            )
            continue
        seen_quotes.add(signature)
        key_base = f"md:{_key_stem(heading_path, path)}:table"
        ordinal = ordinals.get(key_base, 0)
        ordinals[key_base] = ordinal + 1
        key = f"{key_base}:{ordinal}"
        if key in seen_claims:
            continue
        seen_claims.add(key)
        claim = {"key": key, "claim": text, "value": text, "evidence": _limit_quote(raw)}
        claim_state = _heading_path_state(heading_path, subject)
        if claim_state is not None:
            claim["info_state"] = claim_state
        out.append(claim)
    return out


def _paragraph_line(raw: str) -> bool:
    """Whether this line may hold ordinary prose.

    Headings, tables, fences, rules, definitions and indented code never
    reach here: `_scan` classifies them before this runs. Quotes and list
    items are prose lines to the scanner but are not prose paragraphs to the
    reader -- a quote is somebody else's words and a list item opens its own
    statement.
    """
    stripped = raw.strip()
    if not stripped:
        return False
    if stripped.startswith(">"):
        return False
    if _ITEM.match(raw):
        return False
    return not is_declaration(raw)


#: How a document's ordinary paragraphs are read.
#:   all    every declarative sentence becomes a claim (the default)
#:   rules  only sentences with a word such as must, never or always
#:   off    paragraphs are not read; only bullets, fields and tables are
PROSE_MODES = ("all", "rules", "off")
PROSE_ENV = "VERILORE_PROSE"


def prose_mode(value: Any = None) -> tuple[str, str | None]:
    """Resolve the prose mode: `(mode, value that was not understood or None)`.

    A document's own `prose:` frontmatter wins; without one, `VERILORE_PROSE`
    sets it for the whole server; without either it is `all`. YAML reads a bare
    `off` as False and `on` as True, so both spellings mean what they say.
    """
    if value is None or value == "":
        value = os.getenv(PROSE_ENV, "")
    if value is False:
        return "off", None
    if value is True:
        return "all", None
    low = str(value).strip().lower()
    if not low:
        return "all", None
    if low in PROSE_MODES:
        return low, None
    return "all", low


def extract(
    body: str,
    chunks: list[dict],
    *,
    path: str = "",
    prose: Any = None,
    readings: list[tuple[str, str]] | None = None,
    subject: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return `(claims, warnings)` for a Markdown body.

    `chunks` are the archived chunks, in order. Each claim is verified to be
    quotable from one of them before it is returned, because a claim whose
    evidence does not resolve is not a claim: the archive rejects it, and a
    rejection at this point is silent, which is the failure this exists to avoid.

    Bullets, numbered items, `Key: Value` fields and table rows are read as
    they always were. Ordinary paragraphs are read too, in every document: a
    brand's voice and a campaign's message are written as sentences, and a
    reader that keeps only the bullets beside them loses the lines that matter
    most without saying so. `prose` is the document's own `prose:` frontmatter
    value; see `prose_mode`. `readings` collects what `list_readings` returns.
    `subject` is described at `_heading_path_state`.
    """
    mode, unknown_mode = prose_mode(prose)
    haystacks = [c.get("text") or "" for c in chunks]
    on_one_line = [(hay, " ".join(hay.split())) for hay in haystacks]
    claims: list[dict] = []
    warnings: list[ExtractionWarning] = []
    headings: list[tuple[int, str]] = []
    ordinals: dict[str, int] = {}
    seen_claims: set[str] = set()
    seen_quotes: set[tuple[str, str]] = set()

    pending: list[tuple[int, str]] = []
    pending_path = ""
    # The list items above the current line, outermost first. Each is given its text
    # and state when it closes, which is before any item under it does.
    above: list[dict[str, Any]] = []
    scanned = list(_scan(_uncommented(body)))
    # The items with an item under them, by line number.
    has_nested: set[int] = set()
    last_item: tuple[int, int] | None = None
    for number, raw, kind in scanned:
        if kind == "prose" and _ITEM.match(raw):
            if last_item and _indent(raw) > last_item[1]:
                has_nested.add(last_item[0])
            last_item = (number, _indent(raw))
        elif kind != "prose" or (raw.strip() and not raw[:1].isspace() and last_item is None):
            last_item = None
    # Paragraphs: runs of prose lines that no statement claimed, each with the
    # heading path it sits under, so a paragraph below "## Draft" is a draft.
    paragraphs: list[tuple[str, list[str]]] = []
    paragraph: list[str] = []
    paragraph_path = ""

    def close_paragraph() -> None:
        nonlocal paragraph
        if paragraph:
            paragraphs.append((paragraph_path, paragraph))
            paragraph = []

    def close() -> None:
        """Turn the statement that just ended into a claim, if it is one."""
        nonlocal pending
        if not pending:
            return
        lines = pending
        pending = []
        is_item = _is_list_item(lines)
        statement = _statement(lines)
        if statement is None:
            return
        text, value, raw = statement
        state = "draft" if _UNDECIDED.match(value if is_item else text.strip()) else None
        if is_item:
            item = above[-1]
            parents = above[:-1]
            own = _unstruck(value)
            if _ITEM.match(lines[0][1]).group("box") == " ":
                state = "draft"
            if not own and lines[0][0] in has_nested:
                # What is under a struck-out line may be struck out with it.
                state = "draft"
            for parent in parents:
                state = state or parent["state"]
            item.update(text=own, state=state)
            if not own or _QUESTION_END.search(own) and len(_sentences(own)) == 1:
                # Struck out, or a question, which states nothing.
                return
            if (parents or lines[0][0] in has_nested) and _ONLY_LINKS.match(own):
                # A table of contents, one entry in another.
                return
            if lines[0][0] in has_nested and (
                own.endswith(":")
                or (not _TERMINATED.search(own) and len(own.split()) < MIN_UNTERMINATED_WORDS)
            ):
                # "Uploads:" names what is under it and states nothing itself.
                return
            read = _under([parent["text"] for parent in parents], own)
            if len(read) > QUOTE_LIMIT and len(parents) > 1:
                read = _under([parents[-1]["text"]], own)
            if read != " ".join(text.split()):
                # The chunker writes this reading beside the line (`list_readings`),
                # because the archive takes no claim whose wording is not in its chunk.
                if readings is not None:
                    readings.append((_limit_quote(raw), read))
                if any(raw in hay and read in flat for hay, flat in on_one_line):
                    text, value = read, own
                elif own != value:
                    return
        elif _struck(text):
            text = value = _unstruck(text)
            if text and readings is not None:
                readings.append((_limit_quote(raw), text))
            if not text or not any(raw in hay and text in flat for hay, flat in on_one_line):
                return
        if not _declarative(text):
            return
        # Two identical statements under one heading are one statement written
        # twice, not two facts. Keep one so re-ingesting an unchanged file is a
        # no-op.
        signature = (pending_path, text)
        if signature in seen_quotes:
            return
        # The whole statement has to be quotable, not just the part that fits
        # the quote limit: a statement that straddles two chunks has no
        # evidence anybody can check, and a claim whose evidence does not
        # resolve is a claim the archive rejects.
        if not raw or not any(raw in hay for hay in haystacks):
            # A point longer than a chunk is read by its sentences, as a paragraph is. One
            # under another point needs the words above it too, so it stays a warning.
            if raw and not (is_item and above[:-1]) and not _struck(raw):
                before = len(claims)
                _, lost = _prose_claims(
                    [(pending_path, raw.split("\n"))],
                    haystacks,
                    "all",
                    claims,
                    seen_claims,
                    seen_quotes,
                    ordinals,
                    f"md:{_key_stem(pending_path, path)}:long",
                    subject,
                )
                for claim in claims[before:] if state is not None else ():
                    claim["info_state"] = _most_restrictive(claim.get("info_state") or state, state)
                if len(claims) > before and not lost:
                    return
            warnings.append(
                ExtractionWarning(ExtractionWarning.NO_QUOTE, path=path, line=lines[0][0])
            )
            return
        seen_quotes.add(signature)

        key_base = f"md:{_key_stem(pending_path, path)}"
        ordinal = ordinals.get(key_base, 0)
        ordinals[key_base] = ordinal + 1
        key = f"{key_base}:{ordinal}"
        if key in seen_claims:
            return
        seen_claims.add(key)
        claim = {
            "key": key,
            "claim": text,
            "value": value,
            "evidence": _limit_quote(raw),
            "extraction_mode": "deterministic",
            "provenance_state": "direct_claim",
        }
        claim_state = _heading_path_state(pending_path, subject)
        if claim_state is not None or state is not None:
            claim["info_state"] = _most_restrictive(claim_state or state, state or claim_state)
        claims.append(claim)

    for number, raw, kind in scanned:
        opens = kind == "prose" and bool(raw.strip()) and _starts_statement(raw, pending)
        if opens and paragraph and not _is_list_line(raw) and not _closes_a_sentence(paragraph[-1]):
            # A `word: rest` line in the middle of a sentence is the sentence
            # wrapping past a colon, not a field. Reading it as one cut the
            # sentence in half and kept the second half as the claim.
            opens = False
        if kind != "prose" or not raw.strip() or opens:
            close_paragraph()
        if kind == "heading":
            close()
            above = []
            heading = _HEADING.match(raw)
            level = len(heading.group(1))
            title = heading.group(2).strip()
            if level == 1 and not headings and not claims:
                # The document's own name. It scopes everything below it and
                # states nothing, so it is context rather than a claim.
                headings = [(level, title)]
                continue
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, title))
            continue
        if kind == "block":
            close()
            continue
        if kind == "table":
            close()
            heading_path = " > ".join(title for _level, title in headings)
            claims.extend(
                _table_claims(
                    raw,
                    heading_path,
                    number,
                    ordinals,
                    seen_claims,
                    seen_quotes,
                    haystacks,
                    path,
                    warnings,
                    subject,
                )
            )
            continue
        if not raw.strip():
            close()
            continue
        if opens:
            close()
            if _ITEM.match(raw):
                depth = _indent(raw)
                while above and above[-1]["indent"] >= depth:
                    above.pop()
                above.append({"indent": depth, "text": "", "state": None})
            else:
                above = []
            pending = [(number, raw)]
            pending_path = " > ".join(title for _level, title in headings)
            continue
        if pending:
            if (
                _is_field_statement(pending)
                and _opens_a_sentence(raw)
                and not _ends_with_continuation_word(pending[-1][1])
            ):
                # The field's sentence ended. What follows is a new sentence,
                # and a field is one sentence, not a paragraph.
                #
                # Unless the field stopped on a word the sentence cannot end
                # on. "PDF and" is not a finished sentence, and the line that
                # completes it is not the next statement even when it opens
                # with a capital.
                close()
            else:
                # A wrapped continuation of the statement above it.
                pending.append((number, raw))
                continue
        # A prose line no statement claimed: part of a paragraph. A quote is
        # somebody else's words, so it ends a paragraph and joins none.
        if not raw[:1].isspace():
            above = []
        if _paragraph_line(raw):
            if not paragraph:
                paragraph_path = " > ".join(title for _level, title in headings)
            paragraph.append(raw)
        else:
            close_paragraph()
    close()
    close_paragraph()

    if unknown_mode is not None:
        warnings.append(
            ExtractionWarning(ExtractionWarning.UNKNOWN_PROSE_MODE, path=path, field="prose")
        )
    if mode != "off":
        skipped, unquotable = _prose_claims(
            paragraphs,
            haystacks,
            mode,
            claims,
            seen_claims,
            seen_quotes,
            ordinals,
            _prose_key_base(path),
            subject,
        )
        # Every sentence either became a claim or is counted here. In `all`
        # mode that is only a sentence with no evidence anybody could check;
        # in `rules` mode it is also every sentence without a rule word.
        if skipped or unquotable:
            if mode == "rules" and skipped:
                hint = (
                    _PROSE_RULES_HINT
                    if any(c.get("extraction_mode") != "prose" for c in claims)
                    else _PROSE_NOT_EXTRACTED_HINT
                )
            else:
                hint = _PROSE_UNQUOTABLE_HINT
            warnings.append(
                ExtractionWarning(
                    ExtractionWarning.PROSE_NOT_EXTRACTED,
                    path=path,
                    count=skipped + unquotable,
                    hint=hint,
                )
            )

    claims.sort(key=lambda claim: claim["key"])
    return claims, warnings


#: Words and phrases that mark a sentence as a rule, for `prose: rules`.
#: Phrases are matched whole: "do not" is one signal, and neither "do" nor
#: "not" is one by itself, which is how a sentence about what customers are not
#: used to become a rule.
_PROSE_SIGNALS = (
    "must",
    "must not",
    "never",
    "always",
    "should",
    "should not",
    "avoid",
    "do not",
    "don't",
    "cannot",
    "can't",
    "won't",
    "prohibit",
    "prohibited",
    "require",
    "requires",
    "required",
    "prefers",
    "believes",
    "positions",
    "targets",
)
_PROSE_SIGNAL = re.compile(
    r"(?<![\w'])(?:" + "|".join(re.escape(s) for s in _PROSE_SIGNALS) + r")(?![\w'])",
    re.IGNORECASE,
)

#: Where a sentence ends: a full stop, an exclamation or question mark (ASCII
#: or full-width) or a danda, then any closing quote or bracket, then space.
_SENTENCE_END = re.compile(r"([.!?\u0964\uff01\uff1f]+[\"'\u201d\u2019~)\]]*)(\s+)")
_QUESTION_END = re.compile(r"[?\uff1f][\"'\u201d\u2019)\]*_]*$")
_TERMINATED = re.compile(r"[.!\u0964\uff01][\"'\u201d\u2019)\]*_]*$")
#: A full stop after one of these does not end a sentence.
_ABBREVIATIONS = frozenset("e.g i.e etc vs mr mrs ms dr prof no approx inc ltd co st fig".split())
#: A sentence shorter than this is a fragment: a label, a caption, a sign-off.
MIN_PROSE_WORDS = 3
#: A paragraph with no closing punctuation is read only when it is this long.
MIN_UNTERMINATED_WORDS = 6
#: With no full stop at its end, text longer than this is not one statement: it is a
#: pasted block or a list with its marks lost. It is counted and reported instead. A
#: sentence that ends is one statement at any length that fits a chunk: contracts and
#: policies state their terms in sentences of 60 to 160 words.
MAX_UNTERMINATED_WORDS = 60


def _sentences(paragraph: str) -> list[str]:
    """Split a paragraph into sentences, each an exact slice of the paragraph.

    Exact, because a sentence is its own evidence: it has to be found byte for
    byte in an archived chunk, internal line breaks included.
    """
    out: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(paragraph):
        following = paragraph[match.end() : match.end() + 1]
        if following.islower():
            # "e.g. the", "approx. two": the sentence has not ended.
            continue
        if match.group(1).startswith("."):
            # The last word is enough, and a sentence can have a thousand stops in it.
            before = paragraph[max(start, match.start() - 80) : match.start()].split()
            word = before[-1].lower().strip("(\"'") if before else ""
            if word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha()):
                continue
        out.append(paragraph[start : match.end(1)])
        start = match.end()
    if paragraph[start:].strip():
        out.append(paragraph[start:])
    return [sentence.strip() for sentence in out if sentence.strip()]


def _reads_as_statement(sentence: str) -> bool:
    """Whether a prose sentence states something, rather than asking or labelling."""
    words = sentence.split()
    if len(sentence) < MIN_CLAIM_CHARS or len(words) < MIN_PROSE_WORDS:
        return False
    if _QUESTION_END.search(sentence):
        # A question states nothing. "What do our customers want most?" is not
        # a rule, whatever words it contains.
        return False
    if sentence.rstrip("*_ ").endswith(":"):
        # A lead-in: "The following apply to every channel:".
        return False
    if not _TERMINATED.search(sentence) and len(words) < MIN_UNTERMINATED_WORDS:
        return False
    return _declarative(sentence)


#: "[Describe the change we are making]:"
_TEMPLATE = re.compile(r"^\W*[\[{<]")
#: What is left of "We will use the following:" when nobody has said what.
_SAYS_NOTHING_YET = frozenset(
    """a all an and are as at be been below by decided decision decisions do each following
    follows for have here in is it its make means must now of on our rules should specifically
    steps that the them there these they things this three to two use used using we what when
    which will with""".split()
)


def _opens_a_decision(sentence: str) -> bool:
    """ "We will store orders in PostgreSQL, with:" says what was decided, before a list of how.

    Elsewhere what ends in a colon only announces a list. In one decision record of six it was
    the decision itself, and no line held it.
    """
    if not sentence.rstrip("*_ ").endswith(":") or _TEMPLATE.match(sentence):
        return False
    said = [word for word in re.findall(r"\w+", sentence.casefold()) if not word.isdigit()]
    return len(set(said) - _SAYS_NOTHING_YET) >= 3 and _declarative(sentence)


def _prose_claims(
    paragraphs,
    haystacks,
    mode,
    claims,
    seen_claims,
    seen_quotes,
    ordinals,
    key_base="md:prose",
    subject=None,
):
    """Turn paragraphs into claims. Returns `(skipped, unquotable)`.

    `paragraphs` are `(heading path, raw lines)`: the lines exactly as written.
    Each sentence that states something becomes a claim whose evidence is the
    sentence itself, and it takes the state its heading declares, so prose
    under "## Draft" is a draft like the bullets beside it.

    `skipped` counts sentences `rules` mode left out for having no rule word.
    `unquotable` counts unfinished ones longer than `MAX_UNTERMINATED_WORDS`, and
    sentences not found whole in one archived chunk.
    Questions, lead-ins and fragments are neither: nothing was lost.
    """
    skipped = unquotable = 0
    for heading_path, lines in paragraphs:
        written = "\n".join(lines)
        struck = _struck(written)
        at = 0
        for sentence in _sentences(written):
            at = written.find(sentence, at)
            until = at + len(sentence)
            if any(start < until and at < end for start, end in struck):
                # Struck out, whole or in part. What is left of a sentence is not a
                # sentence its writer wrote.
                at = until
                continue
            at = until
            if not _reads_as_statement(sentence) and not (
                is_decided_heading(heading_path) and _opens_a_decision(sentence)
            ):
                continue
            if mode == "rules" and not _PROSE_SIGNAL.search(sentence):
                skipped += 1
                continue
            endless = len(sentence.split()) > MAX_UNTERMINATED_WORDS and not (
                _TERMINATED.search(sentence)
            )
            if endless or not any(sentence in hay for hay in haystacks):
                unquotable += 1
                continue
            text = " ".join(sentence.split())
            signature = ("prose", text)
            if signature in seen_quotes:
                continue
            seen_quotes.add(signature)
            ordinal = ordinals.get(key_base, 0)
            ordinals[key_base] = ordinal + 1
            key = f"{key_base}:{ordinal}"
            if key in seen_claims:
                continue
            seen_claims.add(key)
            claim = {
                "key": key,
                "claim": text,
                "value": text,
                "evidence": _limit_quote(sentence),
                "extraction_mode": "prose",
                "provenance_state": "direct_claim",
            }
            state = _heading_path_state(heading_path, subject)
            if _UNDECIDED.match(text):
                state = _most_restrictive(state or "draft", "draft")
            if state is not None:
                claim["info_state"] = state
            claims.append(claim)
    return skipped, unquotable


#: A list item that may be read otherwise than it is written: nested, or struck out.
_READ_DIFFERENTLY = re.compile(
    r"^[ \t]+(?:[-*+]|\d{1,3}[.)])\s|~~|<(?:del|s|strike)>", re.MULTILINE | re.IGNORECASE
)


def list_readings(content: str) -> list[tuple[str, str]]:
    """`(line, how it is read)` for the list items not read as they are written.

    A nested item is read with the item above it, and an item without its struck-out
    words. The chunker puts each reading beside its line, as it does for the rows of a
    table: the archive keeps no claim whose own wording is not in its chunk.
    """
    if not _READ_DIFFERENTLY.search(content):
        return []
    readings: list[tuple[str, str]] = []
    extract(content, [{"text": content}], prose="off", readings=readings)
    return readings


_STATE_RANK = {
    "rejected": 5,
    "superseded": 4,
    "draft": 3,
    "historical_observation": 2,
    "inferred_insight": 1,
    "approved": 0,
}


def _most_restrictive(*states: str) -> str:
    """The most restrictive of the given states; `approved` when given none."""
    best = "approved"
    for state in states:
        if _STATE_RANK[state] > _STATE_RANK[best]:
            best = state
    return best


#: Whole frontmatter values, lowercased, that place a document in a state.
#: Only `status`, `state` and `tags` are consulted; `title` and every other key
#: are silent, and of the body only a `Status` that withdraws the document counts
#: (`stated_state`).
_FRONTMATTER_STATE_VALUES = {
    "approved": {
        "approved",
        "accepted",
        "final",
        "published",
        "live",
        "current",
        "active",
        "stable",
        "implemented",
        # Kubernetes: the change is agreed, and the code may still be on its way.
        "implementable",
        "publish",
        "public",
        "released",
        "activated",
        "enabled",
        "deployed",
        "continuous",
        "adopted",
        "agreed",
        "ratified",
        "confirmed",
        "signed off",
        "effective",
        "in force",
        "in effect",
        "in use",
        "valid",
        "living",
        "ready",
        "done",
        "complete",
        "completed",
        # Material for MkDocs marks a page that was added lately with it.
        "new",
    },
    "draft": {
        "draft",
        "wip",
        "work in progress",
        "brainstorm",
        "unapproved",
        "proposed",
        "pending",
        "in review",
        "review",
    },
    "rejected": {"rejected"},
    "superseded": {"superseded", "deprecated", "obsolete", "archived"},
    "historical_observation": {"historical", "past campaign"},
    "inferred_insight": {"inferred", "unreviewed"},
}

#: Heading words that declare a state, per state.
_HEADING_STATE_WORDS = {
    "draft": {"draft", "drafts", "brainstorm", "brainstorming", "work in progress", "wip"},
    # Copy a kit shows as what not to write is rejected, so it is never served
    # as an approved line. "Avoid" and "Do not use" head rules, and stay out.
    "rejected": {
        "rejected",
        "not like this",
        "bad example",
        "bad examples",
        "examples to avoid",
        "don't write like this",
        "don\u2019t write like this",
        "do not write like this",
    },
    "superseded": {"superseded", "deprecated", "obsolete", "archive", "archived"},
    "historical_observation": {"past campaigns", "lessons learned", "performance report"},
}


#: What a document, or a remembered statement, is when it declares no state.
#: Unset or `approved` is the default: what is written counts. `draft` is strict
#: mode: nothing reaches a brief, a pack or a search until someone says
#: `status: approved`.
DEFAULT_STATE_ENV = "VERILORE_DEFAULT_STATE"


def default_state() -> str:
    """The state of anything that declares none: `approved`, or `draft` in strict mode.

    A value that is neither is read as `draft`. Whoever set the variable wanted
    review before use, and a typo must not quietly approve a whole corpus.
    """
    raw = os.getenv(DEFAULT_STATE_ENV, "").strip().lower()
    return "approved" if raw in ("", "approved") else "draft"


#: Set by a folder sync on a document that declares no status, in a folder
#: where another document declares `status: approved`. A team that marks what
#: it approved did not approve what it left unmarked: in Team 052's kit,
#: `brand/` said `status: approved` and `notes/2025-pricing.md` said nothing,
#: and its old price was served as approved. The key is stored with the
#: version, so a document whose folder changes is re-versioned on the next sync.
DEFAULT_STATUS_KEY = "default_status"


#: The state a document's own text gives it, stored with the version like
#: `default_status`: "superseded" for a decision record whose Status section says
#: "Superseded by ADR 4". Only when its frontmatter says nothing.
STATED_STATUS_KEY = "stated_status"
#: What other documents of the folder replaced in this one, worked out by the sync and
#: stored with the version (`replacements.plan`):
#: `{"document": [{"by", "since"?}], "lines": {line: {"by", "since"?}}}`.
REPLACED_KEY = "replaced_by_documents"
#: `Status: Deprecated`, `**Status:** Deprecated`, `- Status: Deprecated`.
_STATUS_LINE = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:\*\*|__)?status(?:\*\*|__)?\s*:\s*(?:\*\*|__)?\s*(?P<value>\S.*)$",
    re.IGNORECASE,
)
#: A document's particulars kept as a header of their own instead of in frontmatter: a code
#: block, a `<pre>` or indented lines. Only the first thing in the file, or the first thing
#: under "Preamble": anywhere else a block is an example. The parser has taken the
#: indentation off the first line by then.
_HEADER_BLOCK = re.compile(
    r"\A\s*(?:(?:#\s+[^\n]+\n\s*)?#{1,3}\s+(?:preamble|metadata|header)[ \t]*\n(?:[ \t]*\n)*)?"
    r"(?:(?P<fence>```|~~~)(?:ya?ml|text)?[ \t]*\n(?P<fenced>.*?)\n[ \t]*(?P=fence)"
    r"|<pre>(?P<pre>.*?)</pre>"
    r"|(?P<indented>[\w ()-]+:[^\n]*\n(?:(?:[ ]{4}|\t)[^\n]*(?:\n|\Z))+))",
    re.IGNORECASE | re.DOTALL,
)
_HEADER_FIELD = re.compile(r"\s*(?P<key>[A-Za-z][\w ()*-]{0,40}?)\s*:(?:\s+(?P<value>\S.*))?$")
#: What withdraws a document, at the start of a status. adr-tools writes "Superceded".
#: "Superseded in part" and "Deprecated for new projects" still hold for something.
_WITHDRAWN = re.compile(
    r"^(?:(?:accepted|approved|decided|implemented|proposed)\b"
    r"[\s,;:.\u2013\u2014-]*(?:but\s+|now\s+|then\s+)?)?"
    r"(?:\d{4}-\d\d-\d\d[\s:,-]*)?"
    r"(?P<word>super[sc]eded(?:\s+entirely)?|deprecated|obsolete|archived|retired|inactive|"
    r"discontinued|defunct|expired|(?:replaced|obsoleted)(?=\s+by\b|\W*$)|"
    r"(?P<refused>rejected|declined|abandoned|withdrawn|cancell?ed|reverted|revoked|"
    r"not\s+(?:accepted|approved|adopted)(?!\s+yet)))"
    r"(?:$|[.,:;!()\u2013\u2014]|"
    r"\s+(?:by|on|as\s+of|in\s+favou?r|"
    r"because|due|since|with|see|\d|\(|\[|-|\u2013|\u2014)|-)",
    re.IGNORECASE,
)


#: What says that nobody has decided yet: "Proposed", "Draft 3", "Pending approval".
_UNDECIDED_STATUS = re.compile(
    r"^(?:(?:draft|proposed|proposal|wip|work\s+in\s+progress|unapproved|"
    r"(?:in|under|peer)\s+(?:review|discussion|consideration|implementation)|"
    r"active\s+review|last\s+call|returned\s+for\s+revision|"
    r"stagnant|stalled|speculative|candidate|experimental|provisional|"
    r"final\s+comment\s+period|incomplete|"
    r"on\s+hold|deferred|postponed|parked|undecided|"
    r"to\s+be\s+(?:decided|discussed)|"
    r"not\s+yet\s+(?:approved|accepted|decided|adopted)|not\s+decided|"
    r"(?:approved|accepted|decided|adopted)\s+not\s+yet|"
    r"(?:pending|awaiting|waiting\s+for|needs)\s+(?:approval|review|a\s+decision|sign-?off))\b"
    r"|(?:pending|review|new)\s*(?:$|[.,;(]))",
    re.IGNORECASE,
)
#: What says that it was decided.
_DECIDED_STATUS = re.compile(
    r"^(?:accepted|approved|adopted|ratified|decided|final(?!\s+comment)|implemented|released|"
    r"activated|enabled|deployed|active|agreed|living|stable|"
    r"in\s+(?:force|effect))\b"
    r"(?!\s*[/|])"
    r"(?!\s+(?:in\s+(?:part|principle)|if|when|once|until|pending|draft|against|not)\b)",
    re.IGNORECASE,
)


def _plain_status(value: str) -> str:
    """A status without its strike-through, its links and its emphasis."""
    value = re.sub(r"~~.*?~~", " ", value)
    return re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", value).strip("*_` \t")


_REPLACED_IN_BRACKETS = re.compile(
    r"^\w+\s*\((?P<said>super[sc]eded\s+by\s+[\w. -]*\d[\w-]*)\)\W*$", re.IGNORECASE
)


def _status_of(value: str) -> str | None:
    """The state a status written in a document's text gives it, if it is one."""
    if _replaced_in_part(value):
        # The rest holds as far as it did: a proposal is still a proposal.
        undecided = _UNDECIDED_STATUS.match(re.sub(r"^[^\w(]+", "", _plain_status(value)))
        return "draft" if undecided else "approved"
    value = _plain_status(value)
    # "Accepted (superseded by ADR-026)". With "for the retry rule" after it, it is accepted.
    value = _REPLACED_IN_BRACKETS.sub(r"\g<said>", value)
    if value[:1] in ("[", "{", "<") or "|" in value:
        # A template's list of choices: "[proposed, rejected, deprecated]".
        return None
    # An emoji or a mark in front, and emphasis around it: "\U0001f914 Proposed", "*Deprecated*".
    value = re.sub(r"^[^\w(]+", "", value).replace("**", "").replace("__", "").rstrip("*_` ")
    if " / " in value:
        # "Proposed / Deferred" is one state said twice. With "Accepted" among them it is
        # the template's list again.
        said = [_status_of(part) for part in value.split(" / ")]
        return None if "approved" in said else said[0]
    match = _WITHDRAWN.match(value)
    if match:
        return "rejected" if match.group("refused") else "superseded"
    if _UNDECIDED_STATUS.match(value):
        return "draft"
    return "approved" if _DECIDED_STATUS.match(value) else None


#: "Superseded (layout only)". Not "Superseded (kept for reference only)".
_ONLY_THAT = re.compile(
    r"^\W*super[sc]eded\s*\((?!.*\b(?:reference|record|history|historical|read|archive|"
    r"information|context|docs?)\b)(?:[^()]*\bonly|partial(?:ly)?\b[^()]*|in\s+part|partly)\)\W*$",
    re.IGNORECASE,
)


def _replaced_in_part(status: str) -> bool:
    """Does a status say that something newer replaced a part, so that the rest holds?"""
    if re.match(r"\W*(?:status\W+)?super[sc]eded\W*(?:[.;]|$)", status, re.IGNORECASE):
        return False
    field = _DECLARATION.match(status)
    if field and _canonical_name(field["name"]) == _SUPERSEDED_BY:
        # "Superseded by: ADR-010 (partial, the daemon rule only)", or "Superseded by:
        # decision 7's rule for a read that fails, replaced by ADR-0252". `document_links`
        # reads the same line, and the two have to agree.
        return _about_a_part(field["value"])
    links = [
        one
        for one in _STATUS_LINK.finditer(status)
        if _canonical_name(one["name"]) == _SUPERSEDED_BY
    ]
    parts = [_of_a_part(status[: one.start()], status[one.end() :]) for one in links]
    return bool(_ONLY_THAT.match(status)) or (bool(parts) and all(parts))


def is_own_status(line: str) -> bool:
    """Is this line the status of the document it is in, "Status: Accepted"?

    It is kept, so that a question about the status finds it. Beside the answer to any other
    question it says nothing.
    """
    field = _STATUS_LINE.match(line)
    return bool(field) and _status_of(field["value"]) is not None


def stated_state(body: str) -> str | None:
    """The state a document's own Status gives it, or None when it gives none.

    Decision records put their status in the text, and it was read as one more
    line, so the decision a team had replaced was served as current, and so was one
    that says "Proposed". Only a deliberate place counts: a `Status:` line above the
    first section, or the lines of a `Status` section. "This was superseded in 2024"
    in a sentence is prose, and a file with several `Status` sections holds several
    decisions, so it has none.
    """
    found = {_status_of(line) for line in _own_status(body)}
    noticed = {_status_of(said) for said, _line in _notices(body)}
    # "This page is final" is a remark; a row of a table that says "Accepted" is a status.
    found |= noticed if not found - {None} else noticed & {"rejected", "superseded"}
    # The section can be a log: "Accepted", then "Superseded by 4"; "Proposed", then
    # "Accepted". What withdraws it wins, and a decision wins over the proposal.
    for state in ("rejected", "superseded", "approved", "draft"):
        if state in found:
            return state
    # A status in a header block is one of the document's particulars, as in frontmatter:
    # one that is not known does not say that it was approved. See `document_state`.
    return "draft" if _header_status(body or "") and unread_status(body) else None


def unread_status(body: str) -> str | None:
    """A status in the document's text, in a few words, that is none Verilore knows.

    Under a `Status` heading it can be the status of anything ("Online"), so the document
    is served, as one with no status is, and somebody has to be told.
    """
    said = [_plain_status(line) for line in _own_status(body)]
    if not said or any(_status_of(line) for line in said):
        return None
    first = said[0]
    template = first[:1] in ("[", "{", "<") or "|" in first or "/" in first
    return first if first and not template and len(first.split()) <= 4 else None


#: A document speaking of itself: "This decision has been superseded by ADR 9". It has to
#: name what it is: "This was superseded in 2024" is about something in the sentence before.
_SAYS_OF_ITSELF = re.compile(
    r"\bthis\s+(?:[\w-]+\s+){0,2}?(?:adr|rfc|decision|record|document|doc|page|proposal|policy|"
    r"plan|spec|specification|standard|guide|guideline|design|note|version|article|runbook|"
    r"procedure|process|memo|contract|agreement)\s+"
    r"(?:is|was|has\s+been|had\s+been)\s+(?:now\s+|since\s+|been\s+)?(?P<said>[^.;]*)",
    re.IGNORECASE,
)
#: "Superseded by [ADR 9](9.md)" as a line of its own.
_ONLY_REPLACED = re.compile(
    r"(?P<said>(?:Super[sc]eded|SUPER[SC]EDED|Replaced|Obsoleted)\s+(?:by|BY)\b.*)"
)
#: "This has been superseded by [ADR 9](9.md)": the link says it is about the document.
_THIS_REPLACED = re.compile(
    r"(?:note\W+)?this\s+(?:is|was|has\s+been)\s+(?P<said>(?:super[sc]eded|replaced)\s+by\s+\[.*)",
    re.IGNORECASE,
)
#: "Static delegates (superseded by ...)", "[superseded] Use fetch".
_REPLACED_TITLE = re.compile(
    r"(?<!`)[(\[](?P<said>(?:super[sc]eded|deprecated|obsolete|withdrawn|rejected|retired)\b"
    r"[^)\]]*)[)\]]",
    re.IGNORECASE,
)
_STATUS_ROW = re.compile(r"^\s*\|\W*status\W*\|(?P<said>[^|]+)\|", re.IGNORECASE)


_BY_A_REFERENCE = re.compile(
    r"(?:super[sc]eded|replaced|obsoleted)\s+by\s+[\w\s]{0,12}:?\s*(?:\[|`?(?:ADR|RFC)[-_ #]*\d)",
    re.IGNORECASE,
)
_REPLACED_CELL = re.compile(
    r"^\s*\|[^|]{1,24}\|[^|]{0,24}?"
    r"(?P<said>super[sc]eded\s+by\s+(?:\[|(?:ADR|RFC)[-_ #]*\d)[^|]*)\|\s*$",
    re.IGNORECASE,
)


def _picked(status: str) -> str:
    """The one in bold of a template's choices: "Proposed, **Accepted**, Implemented"."""
    if len(re.findall(r"[,|/]", status)) < 2:
        return status
    bold = re.findall(r"(?:\*\*|__)([^*_]+)(?:\*\*|__)", status)
    return bold[0] if len(bold) == 1 else ""


def _top(body: str):
    """What stands above a document's first section, and in its Status: how many headings
    there were, the line and its kind. Last come the heading that ends it and, as kind
    `opening`, the first line under that one, where "Note: superseded by 9" is written too."""
    headings, ended = 0, False
    for _number, block, kind in _scan(_plainly(body or "")):
        if ended:
            if kind == "prose" and not block.strip():
                continue
            if kind == "prose":
                yield headings, block, "opening"
            return
        if kind == "heading":
            headings += 1
        yield headings, block, kind
        if kind == "heading" and headings > 1:
            title = _HEADING.match(block).group(2).strip("*_ ").rstrip(":")
            if title.lower() != "status" and not (
                headings == 2 and _status_of(title) in ("superseded", "rejected")
            ):
                ended = True


def _notices(body: str) -> list[tuple[str, str]]:
    """What a document says about its own standing before its first section, with the line.

    A row `| Status | ... |`, a mark in the title, or a sentence that names the document:
    people put these at the top of a file they have replaced, often in a quote or a note, and
    leave the rest as it was. Below the first section such a sentence can be about anything.
    """
    body = _BY_ON_THE_NEXT_LINE.sub(r"\1 ", _plainly(body or ""))
    out: list[tuple[str, str]] = []
    for headings, block, kind in _top(body):
        if kind == "heading":
            title = _HEADING.match(block).group(2)
            found = _SAYS_OF_ITSELF.search(title)
            if headings == 1:
                found = _REPLACED_TITLE.search(title) or found
            if headings <= 2 and found:
                out.append((found["said"], title))
            elif headings == 2 and _status_of(title) in ("superseded", "rejected"):
                # "## DEPRECATED" as the first thing under the title.
                if len(title.split()) <= 3:
                    out.append((title, title))
        elif kind == "table":
            for line in block.splitlines():
                row = _STATUS_ROW.match(line)
                if row:
                    out.append((_picked(row["said"]), row["said"]))
                    continue
                # A status row in another language still says "superseded by [18](18.md)".
                link = _LINK_ROW.match(line)
                if link and _canonical_name(link["name"]) == _SUPERSEDED_BY:
                    if not _about_a_part(link["value"]):
                        out.append(("superseded", line))
                    continue
                cell = _REPLACED_CELL.match(line)
                if cell:
                    out.append((cell["said"], cell["said"]))
        elif kind in ("prose", "opening"):
            line = block.strip().lstrip(">").strip("*_ ")
            found = (
                _SAYS_OF_ITSELF.search(line)
                or _ONLY_REPLACED.match(line)
                or _THIS_REPLACED.match(line)
            )
            if found and (kind == "prose" or _BY_A_REFERENCE.match(found["said"])):
                out.append((found["said"], line))
    return [
        (_plain_status(said), line)
        for said, line in out
        if not _replaced_in_part(line) and not _names_none(line)
    ]


def _names_none(line: str) -> bool:
    """ "Superseded by: \u2014", which a template has in every decision still in force."""
    field = _DECLARATION.match(line)
    if field:
        return bool(_NONE_AND_A_NOTE.match(field["value"]))
    return bool(re.match(r"\W*super[sc]eded[\s_-]?by\W*$", line, re.IGNORECASE))


def _header_status(body: str) -> str | None:
    """The status in a header block at the top of a document, among its other particulars."""
    block = _HEADER_BLOCK.match(body)
    if not block:
        return None
    lines = (block["fenced"] or block["pre"] or block["indented"] or "").splitlines()
    fields = [match for match in map(_HEADER_FIELD.match, lines) if match]
    said = [match["value"] for match in fields if match["key"].lower() == "status"]
    return said[0] if len(fields) >= 3 and len(said) == 1 else None


def _own_status(body: str) -> list[str]:
    """What a document's own Status says, line by line. See `stated_state`."""
    said = _header_status(body or "")
    if said:
        return [said]
    sections: list[list[str]] = []
    opening: list[str] = []
    headings = 0
    inside = at_the_top = False
    for _number, line, kind in _scan(_plainly(body or "")):
        if kind == "heading":
            level, title = _HEADING.match(line).groups()
            headings += 1
            title = title.strip("*_ ")
            inside = len(level) <= 2 and title.lower().rstrip(":") == "status"
            if inside:
                sections.append([])
            elif len(level) <= 2 and _STATUS_LINE.match(title):
                # "## Status: Archived" as the first thing under the title is the
                # document's, whatever a later section kept from before says.
                at_the_top = at_the_top or (not sections and headings == 2)
                sections.append([title])
            if headings == 1 and len(level) == 1 and not inside:
                continue
            headings = max(headings, 2)
        elif kind == "prose" and line.strip():
            if inside:
                sections[-1].append(line)
            elif headings < 2:
                opening.append(line)
    if len(sections) > 1 and not at_the_top:
        return []
    for line in opening:
        for part in _fields(line):
            match = _STATUS_LINE.match(part)
            if match:
                return [match.group("value")]
    said = []
    for line in _joined(sections[0]) if sections else ():
        match = _STATUS_LINE.match(line)
        said.append(match.group("value") if match else line)
    return said


def _fields(line: str) -> list[str]:
    """`Date: 2026-09-08 · Status: accepted` is two particulars on one line.

    `Status: proposed | accepted` is one, with a template's choices.
    """
    return re.split(r"\s+[\u00b7\u2022|]\s+(?=[*_]*[A-Z][\w ]{0,30}[*_]*:)", line)


def _joined(lines: list[str]) -> list[str]:
    """Lines of a Status, with one that goes on in small letters put back on its line.

    "Parts of this were" / "superseded by ADR 20" is one sentence, about parts.
    """
    out: list[str] = []
    for line in lines:
        text = line.strip()
        if out and text[:1].islower() and not out[-1].rstrip().endswith((".", ":", ";", "!")):
            out[-1] = f"{out[-1]} {text}"
        else:
            out.append(text)
    return out


def with_stated_status(metadata: dict, body: str | None, stated: str | None = None) -> dict:
    """`metadata` with `stated_status` when the document's text withholds it.

    Frontmatter wins: a document with a `status:` of its own keeps it. One whose text
    says it was accepted is served as it always was, so nothing is recorded: a new key
    would give every accepted decision a new version (see `with_unmarked_state`). `stated`
    gives the state instead of reading `body`, for a version already archived.
    """
    metadata = {k: v for k, v in (metadata or {}).items() if k != STATED_STATUS_KEY}
    if any(str(metadata.get(key) or "").strip() for key in ("status", "state")):
        return metadata
    if declared_states(metadata):
        return metadata
    state = stated if body is None else stated_state(body)
    if state in UNSEARCHABLE_STATES:
        metadata[STATED_STATUS_KEY] = state
    return metadata


def declared_states(metadata: dict) -> list[str]:
    """The states a document's `status`, `state`, `draft`, tags and own text declare, in order."""
    metadata = metadata or {}
    declared: list[str] = ["draft"] if metadata.get("draft") is True else []
    for key in ("status", "state"):
        value = metadata.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        state = _state_for_status(str(value).strip().lower())
        if state is None and key == "status":
            state = "draft"
        if state is not None:
            declared.append(state)
    tags = metadata.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if isinstance(tags, list):
        for tag in tags:
            state = _state_for_value(str(tag).strip().lower())
            if state is not None:
                declared.append(state)
    if metadata.get(STATED_STATUS_KEY) in _STATE_RANK:
        declared.append(metadata[STATED_STATUS_KEY])
    return declared


def unmarked_state(metadatas: Iterable[dict]) -> str | None:
    """The state for documents that declare none, given every document of a folder.

    `draft` when one of them declares an approved status: what the team marked
    is what it approved, and the rest waits for someone to mark it. None
    otherwise -- a folder that marks nothing approved keeps `default_state()` --
    and None whenever `VERILORE_DEFAULT_STATE` is set, which is an explicit
    choice for every unmarked document (`approved` keeps the v0.12.0 behaviour).
    """
    if os.getenv(DEFAULT_STATE_ENV, "").strip():
        return None
    for metadata in metadatas:
        if "approved" in declared_states(metadata):
            return "draft"
    return None


def is_unmarked(metadata: dict, body: str) -> bool:
    """Whether neither the frontmatter nor the text of a document says what it is.

    "Status: Accepted" in a decision says it. It does not make the folder one that
    marks what it approved, though: beside accepted decisions, the other files of a
    `docs/` folder say nothing because they never do.
    """
    return not declared_states(metadata) and stated_state(body) != "approved"


def with_unmarked_state(metadata: dict, state: str | None, body: str = "") -> dict:
    """`metadata` with `default_status` set to `state` when nothing says what it is."""
    metadata = dict(metadata or {})
    if state and is_unmarked(metadata, body):
        metadata[DEFAULT_STATUS_KEY] = state
    else:
        metadata.pop(DEFAULT_STATUS_KEY, None)
    return metadata


def _state_for_value(low: str) -> str | None:
    """The state a single lowercased frontmatter or tag value declares."""
    for state, values in _FRONTMATTER_STATE_VALUES.items():
        if low in values:
            return state
    return None


def _state_for_status(low: str) -> str | None:
    """The state a lowercased `status` declares, in one word or as a decision record does:
    "superseded by [ADR-0008](0008-cache.md)"."""
    return _state_for_value(low) or _status_of(low)


#: Document states whose text is kept out of the search index (#138). The same set
#: current, pack and query withhold (`memory_public._WITHHELD_STATES`; a test pins
#: the two equal).
UNSEARCHABLE_STATES = frozenset({"draft", "rejected", "superseded"})


def is_searchable(metadata: dict) -> bool:
    """Whether a document's text belongs in the search index behind the chunk routes.

    `/api/search`, `/api/query`, the retrieval half of `/api/context` and the MCP
    `search` and `context` tools return raw text with no state label. So a document
    whose frontmatter makes it a draft, rejected or superseded -- including a
    statement saved with `remember(state="rejected")` -- is archived as usual but
    never indexed for them. Its claims stay reachable through current, pack and
    query with `include_states`. The state is the document's own (`status`,
    `state` or a state tag); a draft section inside an approved document is still
    indexed.
    """
    return document_state(metadata)[0] not in UNSEARCHABLE_STATES


def document_state(metadata: dict) -> tuple[str, list[str]]:
    """The authority state a document declares in its frontmatter, and warnings.

    Only `status`, `state`, `tags` and `draft: true` count; `title` and every
    other key are silent. A `status` Verilore does not know makes a draft and warns
    `unknown_status:<value>`: every team has words of its own ("Stagnant", "Parked"), and
    whoever wrote one did not write "approved". An unknown `state`, which can be a place,
    only warns. Body text never sets state, but for a `Status` line or
    section that withholds the document (see `stated_state`), and a document that says an
    agent wrote it and no person checked it is a draft (`okf`). A document with no status
    is the `default_status` a folder sync gave it (see `unmarked_state`), else
    `default_state()`: approved, or a draft when `VERILORE_DEFAULT_STATE=draft`.
    """
    metadata = metadata or {}
    warnings: list[str] = []
    candidates: list[str] = ["draft"] if metadata.get("draft") is True else []

    for key in ("status", "state"):
        value = metadata.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        low = str(value).strip().lower()
        state = _state_for_status(low)
        if state is not None:
            candidates.append(state)
        else:
            warnings.append(f"unknown_status:{low}")
            if key == "status":
                # Somebody gave it a status, and it is not one that says "in force".
                candidates.append("draft")

    tags = metadata.get("tags")
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if isinstance(tags, list):
        for tag in tags:
            low = str(tag).strip().lower()
            if not low:
                continue
            state = _state_for_value(low)
            if state is not None:
                candidates.append(state)

    if metadata.get(STATED_STATUS_KEY) in _STATE_RANK:
        candidates.append(metadata[STATED_STATUS_KEY])

    if _replaced_since(_replaced(metadata).get("document") or []) == "":
        # The document that replaced it outranks its own `status: approved`.
        candidates.append("superseded")

    if okf.unchecked_author(metadata):
        # An agent wrote it and no person has checked it since.
        candidates.append("draft")

    if not candidates:
        given = str(metadata.get(DEFAULT_STATUS_KEY) or "").strip().lower()
        if given in _STATE_RANK:
            # A folder sync found the document unmarked beside approved ones.
            return given, warnings
        return default_state(), warnings
    return _most_restrictive(*candidates), warnings


def _replaced(metadata: dict) -> dict:
    mark = (metadata or {}).get(REPLACED_KEY)
    return mark if isinstance(mark, dict) else {}


def _replaced_since(notes: list[dict]) -> str | None:
    """When the first of these replacements took effect; "" for always, None for never."""
    return min((str(note.get("since") or "") for note in notes), default=None)


def with_replaced(metadata: dict, mark: dict | None) -> dict:
    """`metadata` with what the folder's other documents replaced in this one, or without."""
    metadata = {k: v for k, v in (metadata or {}).items() if k != REPLACED_KEY}
    return {**metadata, REPLACED_KEY: mark} if mark else metadata


def apply_replaced(claims: list, metadata: dict) -> list:
    """The claims, with the ones another document replaced no longer in force.

    A replacement with no date makes its line `superseded`. One that takes effect on a
    date ends the line's own window there, so the old line answers for the time before
    it and the new one from then on, whenever the question is asked.
    """
    mark = _replaced(metadata)
    if not mark:
        return claims
    whole = mark.get("document") or []
    by_line = mark.get("lines") or {}
    result = []
    for claim in claims:
        text = claim.get("claim") if isinstance(claim, dict) else None
        note = by_line.get(text) if isinstance(text, str) else None
        since = _replaced_since(whole + ([note] if note else []))
        own = (claim.get("info_state") or "approved") if isinstance(claim, dict) else None
        if since is None or own not in _STATE_RANK:
            result.append(claim)
        elif since == "":
            result.append({**claim, "info_state": _most_restrictive("superseded", own)})
        elif claim.get("valid_from") and _moment(claim["valid_from"]) >= _moment(since):
            # It would have begun after it was replaced.
            result.append({**claim, "info_state": _most_restrictive("superseded", own)})
        else:
            until = claim.get("valid_until")
            if until is None or _moment(since) < _moment(until):
                claim = {**claim, "valid_until": since}
            result.append(claim)
    return result


def _moment(value: Any):
    from datetime import datetime, timezone

    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


#: Sections of a decision that list what it was chosen from. "Hide dot-files by default" under
#: "Options considered" was served to a coding agent as an approved line.
_CONSIDERED = re.compile(
    r"(?:the\s+)?(?:alternatives?|options?|approach(?:es)?|candidates?|solutions?|choices)\s+"
    r"(?:(?:we|i|that|were|was|also|already|previously)\s+){0,3}"
    r"(?:considered|rejected|evaluated|explored|weighed|reviewed|discarded|dismissed|"
    r"investigated|not\s+(?:chosen|taken|selected))\b"
    r"|(?:considered|rejected|evaluated|discarded|dismissed|other)\s+(?:and\s+rejected\s+)?"
    r"(?:alternatives?|options?|approach(?:es)?|designs?|solutions?)\b"
    r"|considered\s*(?:,|and|but)\s*(?:rejected|not)\b"
    r"|pros\s+and\s+cons\s+of\s+(?:the\s+)?(?:options|alternatives)\b"
    r"|why\s+not\b|(?:paths?|roads?)\s+not\s+taken\b|(?:not\s+chosen|ruled\s+out)\b"
    r"|what\s+(?:we|was)\s+(?:rejected|ruled\s+out|considered)\b"
    r"|alternativas?\s+consideradas?|opciones\s+consideradas|op\u00e7\u00f5es\s+consideradas"
    r"|betrachtete\s+(?:optionen|alternativen)|alternatives\s+envisag\u00e9es"
    r"|(?:\u8003\u8651\u8fc7\u7684|\u5907\u9009|\u66ff\u4ee3)(?:\u65b9\u6848|\u9009\u9879)"
    r"|\u691c\u8a0e\u3057\u305f(?:\u9078\u629e\u80a2|\u4ee3\u66ff\u6848)|\u4ee3\u66ff\u6848"
    r"|(?:\uac80\ud1a0\ud55c\s+)?\ub300\uc548",
    re.IGNORECASE,
)
#: One word can head a command's options too, so it counts only in a document that has a
#: section for what was decided.
_CONSIDERED_BARE = re.compile(
    r"(?:alternatives?|options?|pros\s*(?:and|&|/)\s*cons|considered|alternativas?|opciones|"
    r"alternativen|optionen)\W*$",
    re.IGNORECASE,
)
_DECIDED = re.compile(
    r"(?:the\s+)?(?:decision|decided|outcome|resolution|chosen|we\s+(?:chose|decided)|"
    r"what\s+we\s+(?:chose|decided)|decisi\u00f3n|decis\u00e3o|entscheidung|d\u00e9cision|"
    r"\u51b3\u7b56|\u51b3\u5b9a|\u6c7a\u5b9a|\uacb0\uc815)"
    r"(?!\s+(?:drivers?|criteria|log|makers?|framework|matrix|records?|process|factors?|"
    r"context|history|needed|points?|tree)\b)",
    re.IGNORECASE,
)
_WAS_CHOSEN = re.compile(
    r"(?<!not )(?<!nor )\b(?:chosen|selected|accepted|picked|adopted)\b|\u2705", re.IGNORECASE
)
_ITEM_WAS_CHOSEN = re.compile(
    r"^\W*(?:chosen|selected|accepted|picked|adopted)\b"
    r"|[(\[]\W*(?:chosen|selected|accepted|picked|adopted|recommended)\b"
    r"|(?:[\u2013\u2014:.-]|\*\*)\s*(?:\*\*)?(?:chosen|selected|accepted|picked|adopted)\b"
    r"|\bchosen\s+option\b|\bas\s+(?:chosen|selected)\b|\u2705",
    re.IGNORECASE,
)
_BEFORE_A_TITLE = re.compile(r"^[\W\d]+")


class _Section(NamedTuple):
    decided: bool  # under a heading for what was decided
    option: str  # "" or how sure it is that this is a list of options: "yes", "maybe"


@lru_cache(maxsize=65536)
def _section(heading: str | None) -> _Section:
    """What the headings above a line say of it, without the first, the document's title."""
    parts = [_BEFORE_A_TITLE.sub("", part) for part in (heading or "").split(" > ")[1:]]
    decided = option = ""
    for part in parts:
        if _CONSIDERED.match(part):
            decided, option = "", "yes"
        elif _CONSIDERED_BARE.match(part):
            decided, option = "", option or "maybe"
        elif _DECIDED.match(part) or (option and _WAS_CHOSEN.search(part)):
            decided, option = "yes", ""
    return _Section(bool(decided), option)


def is_decided_heading(heading: str | None) -> bool:
    """Does a line stand in the section of its document that says what was decided?"""
    return _section(heading).decided


#: What stands around a decision and is not it.
_BACKGROUND = re.compile(
    r"(?:context|background|problem|motivation|history|status|consequences?|drawbacks?|risks?|"
    r"references?|links?|related|see\s+also|further\s+reading|sources?|notes?|changelog|"
    r"open\s+questions?|more\s+information|decision\s+drivers?|drivers?|validation|"
    r"confirmation)\b",
    re.IGNORECASE,
)


def is_background_heading(heading: str | None) -> bool:
    """Is a line about why, or what followed, or where to read more?"""
    parts = (heading or "").split(" > ")[1:]
    return any(_BACKGROUND.match(_BEFORE_A_TITLE.sub("", part)) for part in parts)


#: How things stood before a decision.
_BEFORE_IT = re.compile(
    r"(?:context|background|problem|situation|motivation|contexto|kontext|contexte|\u80cc\u666f|"
    r"\ubc30\uacbd)\b",
    re.IGNORECASE,
)


def is_before_a_decision(heading: str | None) -> bool:
    """Is a line about how things stood when the decision was made?"""
    parts = [_BEFORE_A_TITLE.sub("", part) for part in (heading or "").split(" > ")[1:]]
    return any(map(_BEFORE_IT.match, parts)) and not is_decided_heading(heading)


def not_chosen(lines: Iterable[tuple[str, str, str | None, str]]) -> set[str]:
    """The ids of the lines that say what a decision was chosen from, and not what it is.

    `lines` are `(id, path, heading, text)`. A record lists what it turned down so that
    nobody proposes it again, and each option is written as a statement: "Use MongoDB". One
    marked as the chosen one stays. So does a document in which nothing else is said.
    """
    by_path: dict[str, list[tuple[str, _Section, str]]] = {}
    for one, path, heading, text in lines:
        by_path.setdefault(path, []).append((one, _section(heading), text))
    out: set[str] = set()
    for said in by_path.values():
        if not any(section.option for _one, section, _text in said):
            continue
        decided = any(section.decided for _one, section, _text in said)
        options = {
            one
            for one, section, text in said
            if (section.option == "yes" or (section.option and decided))
            and not _ITEM_WAS_CHOSEN.search(text)
        }
        if any(one not in options and not is_own_status(text) for one, _s, text in said):
            out |= options
    return out


def heading_state(heading: str) -> str | None:
    """The state one heading declares, or None when it declares nothing.

    The heading is lowercased, trimmed and its inner spaces collapsed. It
    matches a heading word when it equals it, or starts with it followed by a
    space, a colon or a dash. "Draftsman tips" matches nothing.
    """
    normalized = " ".join((heading or "").strip().lower().split())
    if not normalized:
        return None
    best: str | None = None
    for state, words in _HEADING_STATE_WORDS.items():
        for word in words:
            if normalized == word:
                matched = state
            elif (
                normalized.startswith(word + " ")
                or normalized.startswith(word + ":")
                or normalized.startswith(word + "-")
            ):
                matched = state
            else:
                continue
            if best is None or _STATE_RANK[matched] > _STATE_RANK[best]:
                best = matched
    return best


def _heading_path_state(heading_path: str, subject: str | None = None) -> str | None:
    """The most restrictive state declared by any part of a ` > `-joined path.

    `subject` is the title of a document that says itself that it is in force. An accepted
    decision called "Deprecated TLS versions" is about them, and is not one.
    """
    best: str | None = None
    for part in (heading_path or "").split(" > "):
        if subject and part == subject:
            continue
        part_state = heading_state(part)
        if part_state is not None and (best is None or _STATE_RANK[part_state] > _STATE_RANK[best]):
            best = part_state
    return best


def apply_document_state(claims: list, metadata: dict) -> tuple[list, list[str]]:
    """An authored `claims:` block takes its document's status (#140).

    The same rule `assign_states` applies to extracted claims: each claim ends up
    in the most restrictive of the document's state and its own `info_state`.
    Returns new claim dicts and the document-state warnings.

    A claim is only changed when the document is stricter than the claim, so a
    document with no status (or an approved one) archives exactly as before and
    its fingerprint does not move -- an upgrade does not re-version every authored
    document. Anything that is not a well-formed claim is passed through for the
    archive's own validation to report.
    """
    doc_state, warnings = document_state(metadata)
    result = []
    for claim in claims:
        if not isinstance(claim, dict):
            result.append(claim)
            continue
        own = claim.get("info_state") or "approved"
        if own not in _STATE_RANK:
            result.append(claim)
            continue
        state = _most_restrictive(doc_state, own)
        result.append(claim if state == own else {**claim, "info_state": state})
    return result, warnings


def assign_states(claims: list[dict], metadata: dict) -> list[str]:
    """Set each claim's info_state to the most restrictive of the document
    state and the claim's own heading state (approved when absent).

    Returns the document-state warnings so the caller can report them.
    """
    doc_state, warnings = document_state(metadata)
    for claim in claims:
        own = claim.get("info_state")
        if own is None:
            own = "approved"
        claim["info_state"] = _most_restrictive(doc_state, own)
    return warnings


def detect_info_state(metadata: dict, body: str = "") -> str:
    """Classify the authority state of a document/section. Defaults to 'approved'.

    Frontmatter `status`/`state`/`tags` set it, or a `Status` in the body that
    withdraws the document.
    """
    return document_state(with_stated_status(metadata, body))[0]


#: The two validity fields, in a document's frontmatter or on one claim.
VALIDITY_FIELDS = ("valid_from", "valid_until")


def validity_value(value: Any, field: str) -> str | None:
    """One validity bound as an ISO string, or None. Raises ValueError with the fix.

    Accepts what YAML and a caller give: a date (`2026-11-06`), a datetime with a
    time zone, or the ISO text of either. A date is midnight UTC at the start of
    that day. `valid_until` is the first moment the line is no longer true, so a
    sale that ends on 5 November is `valid_until: 2026-11-06`.

    A time with no zone is refused rather than guessed: whether "midnight" means
    UTC or India decides five and a half hours of an offer being served.
    """
    from datetime import date, datetime

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    original = value
    if isinstance(value, str):
        text = value.strip()
        try:
            if len(text) == 10:
                value = date.fromisoformat(text)
            else:
                value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(
                f"{field} {original!r} is not a date or a time; write a date such as "
                f"2026-11-06, or a time with its zone such as 2026-11-06T00:00:00+05:30"
            ) from None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(
                f"{field} {original!s} has no time zone; add one, such as "
                f"{value.date().isoformat()}T{value.time().isoformat()}+05:30, or write "
                f"only the date"
            )
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise ValueError(f"{field} {original!r} is not a date or a time")


def document_validity(metadata: dict) -> dict[str, str]:
    """The `valid_from` / `valid_until` a document's frontmatter declares, checked.

    Applies to every claim in the document that does not set its own. Raises
    ValueError when a value cannot be read, or when the window ends before it
    begins: a document whose expiry cannot be read must not be served forever.
    """
    found = {
        field: validity_value(metadata.get(field), field)
        for field in VALIDITY_FIELDS
        if metadata.get(field) is not None
    }
    found = {field: value for field, value in found.items() if value is not None}
    if len(found) == 2 and _instant(found["valid_until"]) < _instant(found["valid_from"]):
        raise ValueError("valid_until must not be before valid_from")
    return found


def has_ended(valid_until: str | None, now=None) -> bool:
    """Whether a `valid_until` from `validity_value` is at or before now."""
    from datetime import datetime, timezone

    if not valid_until:
        return False
    return _instant(valid_until) <= (now or datetime.now(timezone.utc))


def _instant(value: str):
    from datetime import date, datetime, timezone

    if len(value) == 10:
        return datetime.combine(date.fromisoformat(value), datetime.min.time(), timezone.utc)
    return datetime.fromisoformat(value)


def apply_document_validity(claims: list[dict], metadata: dict) -> list[dict]:
    """Give every claim the document's validity window, unless it sets its own.

    A claim that names either bound keeps both of its own: an authored claim's
    window is a decision about that claim, and mixing its start with the
    document's end would build a window nobody wrote.
    """
    window = document_validity(metadata)
    if not window:
        return claims
    return [
        (
            claim
            if any(claim.get(field) is not None for field in VALIDITY_FIELDS)
            else {**claim, **window}
        )
        for claim in claims
    ]


def claims_for(metadata: dict, body: str, chunks: list[dict], *, path: str = ""):
    """The claims a document should archive: its own, or the ones its structure gives.

    Returns `None` when the author wrote a `claims:` block. `None` means "do not
    touch it", not "there are none": an authored key is a decision, and inventing
    a second one beside it would be the extractor overruling the author.
    """
    if "claims" in metadata:
        return None
    settled = "approved" in declared_states(metadata) or stated_state(body) == "approved"
    title = re.search(r"^#[ \t]+(.+?)[ \t#]*$", body or "", re.MULTILINE) if settled else None
    claims, warnings = extract(
        body,
        chunks,
        path=path,
        prose=metadata.get("prose"),
        subject=title.group(1).strip() if title else None,
    )
    return {"claims": claims}, warnings


def _split_key(key: str) -> tuple[str, int] | None:
    """`md:<path>:<n>` -> (`md:<path>`, n); anything else -> None."""
    if not isinstance(key, str) or not key.startswith("md:"):
        return None
    base, _, tail = key.rpartition(":")
    if not base or not tail.isdigit():
        return None
    return base, int(tail)


#: How alike an old and a new item must be to count as an edit of one another
#: when a changed region holds a different number of items before and after.
EDIT_SIMILARITY = 0.5


def _pair_edits(removed, added, new_texts):
    """Pair removed (key, text) items with added positions inside one changed region.

    Same count on both sides: the region was rewritten in place, so items pair in
    order. Different counts: an item pairs only with its most similar counterpart,
    and only when they are at least EDIT_SIMILARITY alike; the rest are new.
    """
    from difflib import SequenceMatcher

    if len(removed) == len(added):
        return [(key, position) for (key, _), position in zip(removed, added)]
    pairs = []
    free = list(added)
    for key, text in removed:
        scored = [
            (SequenceMatcher(None, text, new_texts[position], autojunk=False).ratio(), position)
            for position in free
        ]
        if not scored:
            break
        score, position = max(scored, key=lambda item: (item[0], -item[1]))
        if score >= EDIT_SIMILARITY:
            pairs.append((key, position))
            free.remove(position)
    return pairs


def align_keys(
    previous: list[tuple[str, str]],
    current: list[dict],
    used: dict[str, int],
) -> list[dict]:
    """Give each claim the key it had in the document's previous version.

    Extraction numbers claims by position, so inserting one list item renumbers
    every item after it, and on re-ingest each of them would supersede its
    neighbour (#160). This keeps a claim's key when its text is unchanged:

    * `previous` is the previous version's (key, claim) pairs, in document order.
    * `current` is what `extract` just produced. Its keys are positional, so the
      ordinal is the document order within each key base.
    * `used` maps a key base to the highest ordinal any version of this document
      has used. A new key starts above it, so a key is never reused.

    Per key base (the key without its ordinal), the two text sequences are
    diffed. Unchanged text keeps its key. A replaced run pairs up in order, so an
    edited item keeps its key and supersedes its old text. Inserted items get new
    keys, unless the same text was deleted elsewhere in the base (a move), in
    which case it takes that key back. Deleted items simply stop being current.

    Returns new claim dicts; the input is not modified. Claims whose key is not
    a positional Markdown key pass through unchanged.
    """
    from difflib import SequenceMatcher

    previous_by_base: dict[str, list[tuple[str, str]]] = {}
    for key, text in previous:
        split = _split_key(key)
        if split:
            previous_by_base.setdefault(split[0], []).append((key, text))

    current_by_base: dict[str, list[tuple[int, int]]] = {}
    for index, claim in enumerate(current):
        split = _split_key(claim.get("key"))
        if split:
            current_by_base.setdefault(split[0], []).append((split[1], index))

    aligned = [dict(claim) for claim in current]
    for base, positions in current_by_base.items():
        old = previous_by_base.get(base)
        if not old:
            continue
        order = [index for _, index in sorted(positions)]
        new_texts = [current[index]["claim"] for index in order]
        # 1. Unchanged text keeps its key, wherever it moved to.
        old_key_by_text = {text: key for key, text in old}
        kept_new: set[int] = set()
        kept_old: set[str] = set()
        for position, text in enumerate(new_texts):
            key = old_key_by_text.get(text)
            if key is not None and key not in kept_old:
                aligned[order[position]]["key"] = key
                kept_new.add(position)
                kept_old.add(key)
        # 2. Where the document was changed in place -- old items replaced by new
        #    ones between the same neighbours -- the new item is an edit of the old
        #    one and keeps its key, so it supersedes it. Anything else is new.
        matcher = SequenceMatcher(None, [text for _, text in old], new_texts, autojunk=False)
        pending: list[int] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag not in ("replace", "insert"):
                continue
            removed = [old[i] for i in range(i1, i2) if old[i][0] not in kept_old]
            added = [j for j in range(j1, j2) if j not in kept_new]
            for key, position in _pair_edits(removed, added, new_texts):
                aligned[order[position]]["key"] = key
                added.remove(position)
            pending.extend(added)
        # 3. A new item gets a key no version of this document has used.
        next_ordinal = max([used.get(base, -1)] + [_split_key(key)[1] for key, _ in old]) + 1
        for position in pending:
            aligned[order[position]]["key"] = f"{base}:{next_ordinal}"
            next_ordinal += 1
    return aligned


def has_claims(body: str, prose: Any = None) -> bool:
    """Whether this body has any claim-shaped structure, without building them.

    Used to decide whether a document takes the memory path at all. That decision
    is the reason plain Markdown used to produce nothing: a corpus with no
    archive yet had `memory.enabled()` false, no document carried a `claims:`
    block, so every Markdown file was indexed as text and recall abstained on all
    of it. An ADR is the case this exists for, and it never opted in.

    Cheap on purpose, and only reached while the corpus holds no memory: once one
    claim lands, `memory.enabled()` is true and this is not called again.
    """
    return bool(extract(body, _chunks(body), prose=prose)[0])


def _chunks(body: str) -> list[dict]:
    """The archived chunks a body will produce, for quote resolution."""
    from verilore.api.services.parser import chunk_with_heading_paths, extract_sections_with_paths

    return [
        {**chunk, "order_index": index}
        for index, chunk in enumerate(chunk_with_heading_paths(extract_sections_with_paths(body)))
    ]
