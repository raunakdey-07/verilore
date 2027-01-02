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
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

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
#: And inside a status: "Accepted, supersedes ADR-0003".
_STATUS_LINK = re.compile(
    rf"\b(?P<name>{_LINK_WORDS})\s+"
    r"(?P<value>\[[^\]]*\]\([^)]+\)|[\w./-]+\.md\b|(?:ADR|RFC)[-_ #]*\d{1,5}\b)",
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

    def add(name: str, value: str) -> None:
        target = _canonical_name(name)
        links = _ANY_LINK.findall(value)
        for one in links if links else [value]:
            cleaned = _clean(one)
            if target and cleaned and "://" not in cleaned and cleaned not in out[target]:
                out[target].append(cleaned)

    for name, raw in metadata.items():
        if _canonical_name(str(name)) is None:
            continue
        for value in raw if isinstance(raw, list) else [raw]:
            add(str(name), str(value))

    in_status = False
    for _number, raw, kind in _scan(_HTML_COMMENT.sub("", body)):
        if kind == "heading":
            level, title = _HEADING.match(raw).groups()
            in_status = len(level) <= 2 and title.strip("*_ ").lower().rstrip(":") == "status"
        if kind != "prose" and kind != "heading":
            continue
        declaration = _declaration(raw)
        if declaration:
            add(*declaration)
        elif in_status or _STATUS_LINE.match(raw):
            for link in _STATUS_LINK.finditer(raw):
                add(link.group("name"), link.group("value"))
    status = metadata.get("status")
    if isinstance(status, str):
        for link in _STATUS_LINK.finditer(status):
            add(link.group("name"), link.group("value"))
    return Links(**out)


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
    for link in (_SUPERSEDED_BY, _AMENDED_BY, _SUPERSEDES, _AMENDS):
        if folded.startswith(link):
            return link
    return None


def _clean(value: str) -> str:
    value = value.strip().strip("`").strip()
    link = _LINK_TARGET.match(value)
    if link:
        value = link.group(1).strip()
    value = value.strip("<>\"'`").strip()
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
    # A line that is mostly a link is navigation.
    if stripped.count("](") > _MAX_LINKS:
        return False
    return True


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
        claim_state = _heading_path_state(heading_path)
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
    """
    mode, unknown_mode = prose_mode(prose)
    haystacks = [c.get("text") or "" for c in chunks]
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
    scanned = list(_scan(_HTML_COMMENT.sub("", body)))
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
                if any(raw in hay and read in " ".join(hay.split()) for hay in haystacks):
                    text, value = read, own
                elif own != value:
                    return
        elif _struck(text):
            text = value = _unstruck(text)
            if text and readings is not None:
                readings.append((_limit_quote(raw), text))
            if not text or not any(
                raw in hay and text in " ".join(hay.split()) for hay in haystacks
            ):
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
        claim_state = _heading_path_state(pending_path)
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
            before = paragraph[start : match.start()].split()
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


def _prose_claims(
    paragraphs, haystacks, mode, claims, seen_claims, seen_quotes, ordinals, key_base="md:prose"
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
            if not _reads_as_statement(sentence):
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
            state = _heading_path_state(heading_path)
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
#: What withdraws a document, at the start of a status. adr-tools writes "Superceded".
#: "Superseded in part" and "Deprecated for new projects" still hold for something.
_WITHDRAWN = re.compile(
    r"^(?:(?:accepted|approved|decided)\b[\s,;:.\u2013\u2014-]*(?:but\s+|now\s+|then\s+)?)?"
    r"(?:\d{4}-\d\d-\d\d[\s:,-]*)?"
    r"(?P<word>super[sc]eded|deprecated|obsolete|archived|rejected|replaced(?=\s+by\b))"
    r"(?:$|[.,:;!()\u2013\u2014]|\s+(?:by|on|as\s+of|since|with|see|\d|\(|\[|-|\u2013|\u2014)|-)",
    re.IGNORECASE,
)


#: What says that nobody has decided yet: "Proposed", "Draft 3", "Pending approval".
_UNDECIDED_STATUS = re.compile(
    r"^(?:(?:draft|proposed|proposal|wip|work\s+in\s+progress|unapproved|"
    r"(?:in|under)\s+(?:review|discussion)|"
    r"not\s+(?:yet\s+)?(?:approved|accepted|decided)|"
    r"(?:pending|awaiting|waiting\s+for|needs)\s+(?:approval|review|a\s+decision|sign-?off))\b"
    r"|pending\s*(?:$|[.,;(]))",
    re.IGNORECASE,
)
#: What says that it was decided.
_DECIDED_STATUS = re.compile(
    r"^(?:accepted|approved|adopted|ratified|decided|final|in\s+(?:force|effect))\b"
    r"(?!\s*[/|])"
    r"(?!\s+(?:in\s+(?:part|principle)|if|when|once|until|pending|draft|against|not)\b)",
    re.IGNORECASE,
)


def _status_of(value: str) -> str | None:
    """The state a status written in a document's text gives it, if it is one."""
    value = re.sub(r"~~.*?~~", " ", value)
    value = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", value).strip()
    if value[:1] in ("[", "{", "<") or "|" in value or " / " in value:
        # A template's list of choices: "[proposed, rejected, deprecated]".
        return None
    value = value.lstrip("*_`>- \u274c\u26d4\U0001f6ab\u2705\U0001f7e2\U0001f7e1")
    match = _WITHDRAWN.match(value)
    if match:
        return "rejected" if match.group("word").lower() == "rejected" else "superseded"
    if _UNDECIDED_STATUS.match(value):
        return "draft"
    return "approved" if _DECIDED_STATUS.match(value) else None


def stated_state(body: str) -> str | None:
    """The state a document's own Status gives it, or None when it gives none.

    Decision records put their status in the text, and it was read as one more
    line, so the decision a team had replaced was served as current, and so was one
    that says "Proposed". Only a deliberate place counts: a `Status:` line above the
    first section, or the lines of a `Status` section. "This was superseded in 2024"
    in a sentence is prose, and a file with several `Status` sections holds several
    decisions, so it has none.
    """
    sections: list[list[str]] = []
    opening: list[str] = []
    headings = 0
    inside = False
    for _number, line, kind in _scan(_HTML_COMMENT.sub("", body or "")):
        if kind == "heading":
            level, title = _HEADING.match(line).groups()
            headings += 1
            title = title.strip("*_ ")
            inside = len(level) <= 2 and title.lower().rstrip(":") == "status"
            if inside:
                sections.append([])
            elif len(level) <= 2 and _STATUS_LINE.match(title):
                sections.append([title])
            if headings == 1 and len(level) == 1 and not inside:
                continue
            headings = max(headings, 2)
        elif kind == "prose" and line.strip():
            if inside:
                sections[-1].append(line)
            elif headings < 2:
                opening.append(line)
    if len(sections) > 1:
        return None
    for line in opening:
        match = _STATUS_LINE.match(line)
        if match:
            return _status_of(match.group("value"))
    found = set()
    for line in sections[0] if sections else ():
        match = _STATUS_LINE.match(line)
        found.add(_status_of(match.group("value") if match else line))
    # The section can be a log: "Accepted", then "Superseded by 4"; "Proposed", then
    # "Accepted". What withdraws it wins, and a decision wins over the proposal.
    for state in ("rejected", "superseded", "approved", "draft"):
        if state in found:
            return state
    return None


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
    return _state_for_value(low) or (_status_of(low) if " " in low else None)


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
    other key are silent. An unknown `status`/`state` value warns `unknown_status:<value>` and
    counts as no status. Body text never sets state, but for a `Status` line or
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


def _heading_path_state(heading_path: str) -> str | None:
    """The most restrictive state declared by any part of a ` > `-joined path."""
    best: str | None = None
    for part in (heading_path or "").split(" > "):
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
    claims, warnings = extract(body, chunks, path=path, prose=metadata.get("prose"))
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
