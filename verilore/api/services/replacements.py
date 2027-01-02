"""What one document of a folder says it replaces in another, worked out for a sync.

Two statements a document can make about another one:

* ``supersedes: 0001-datastore.md`` -- the whole document is replaced. None of it is
  served any more, however many lines either of them has.
* ``amends: protocol.md`` -- only the lines this one restates are replaced. "Samples
  are stored for 60 hours" replaces "Samples are stored for 48 hours", and the dose on
  the next line stays in force.

Both are read from the text of the files and nothing else, and worked out again on
every sync, the way the state of a file that declares none is. So an edit to the old
document does not bring a replaced line back, and taking the amendment out of the
folder does. A draft, a proposal and a rejected document replace nothing.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import unquote

from verilore.api.services import markdown_claims

#: `0001-datastore.md`, `adr-1.md`: the number a decision's file starts with.
_FILE_NUMBER = re.compile(r"^(?:[a-z]{2,6}[-_ ]?)?0*(\d{1,5})(?=[-_. ])", re.IGNORECASE)

#: A document in one of these states has said that it is not, or not yet, in force.
#: One that was itself superseded was in force: what it replaced stays replaced.
_NOT_IN_FORCE = frozenset({"draft", "rejected"})


@dataclass
class Replacement:
    """One document's statement about another, and what came of it."""

    by: str
    of: str
    kind: str  # "supersedes" or "amends"
    #: The lines of `of` it replaces; None for the whole document.
    lines: list[str] | None = None
    #: When it takes effect: until then the old lines are in force.
    since: str | None = None
    #: Why it replaces nothing, if it does not.
    problem: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "by": self.by,
            "of": self.of,
            "kind": self.kind,
            "lines": self.lines,
            "since": self.since,
            "problem": self.problem,
        }


@dataclass
class Plan:
    found: list[Replacement] = field(default_factory=list)
    #: path -> what its version records (`markdown_claims.REPLACED_KEY`).
    marks: dict[str, dict] = field(default_factory=dict)
    #: path -> the documents it names, as paths of this folder where they are one.
    references: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)


def resolve(paths: Iterable[str], reference: str, base: str = "") -> str | None:
    """The one path of `paths` a reference names, or None.

    Tried in the order an author means it: the path as written, the path beside the
    document that names it, the end of one path only, and a decision's number when one
    file beside it has that number. Two files that match is no answer.
    """
    paths = list(paths)
    target = unquote(reference.split("#", 1)[0]).replace("\\", "/").strip().casefold()
    if not target or "://" in target:
        return None
    folded = {path.casefold(): path for path in paths}
    here = posixpath.dirname(base.casefold())
    if markdown_claims.looks_like_path(target):
        beside = posixpath.normpath(posixpath.join(here, target))
        plain = posixpath.normpath(target).lstrip("/")
        for candidate in (beside, plain) if target.startswith("..") else (plain, beside):
            if candidate in folded:
                return folded[candidate]
        ends = [path for low, path in folded.items() if low.endswith(f"/{plain}")]
        return ends[0] if len(ends) == 1 else None
    number = markdown_claims._NUMBER.match(target)
    if not number:
        return None
    same = [
        path
        for low, path in folded.items()
        if posixpath.dirname(low) == here
        and path != base
        and (match := _FILE_NUMBER.match(posixpath.basename(low)))
        and int(match.group(1)) == int(number.group("number"))
    ]
    return same[0] if len(same) == 1 else None


#: How much of two lines' words must be the same for one to replace the other in a
#: document that says it does: "Orders are stored in MySQL", "... in PostgreSQL".
#: `review`, which nobody has told anything, asks for more.
_RESTATES = 0.5


def pair_lines(new: list[str], old: list[str]) -> dict[int, int]:
    """Which old line each new line restates: `new` index -> `old` index.

    Two lines are one fact restated when they give one field another value, when
    `review` would list them as a pair (the same subject with another number, or nearly
    the same words), or when half of their words are the same. The same line word for
    word replaces nothing. A new line as close to two old ones is left for a person,
    and so is an old line two new ones restate equally well.
    """
    from verilore.review import _label, _numbers, _terms, about_the_document, likely_pairs

    def plain(text: str) -> str:
        return " ".join(re.findall(r"\w+", text.casefold()))

    same = {plain(text) for text in new} & {plain(text) for text in old}
    mine, theirs = (
        {
            at: text
            for at, text in enumerate(texts)
            if plain(text) not in same and not about_the_document(text)
        }
        for texts in (new, old)
    )
    claims = [
        {"id": f"{side}{at:06d}", "claim": text, "path": side}
        for side, texts in (("new", mine), ("old", theirs))
        for at, text in texts.items()
    ]
    alike = []
    for pair in likely_pairs(claims, limit=len(claims) * 20)[0]:
        ids = sorted((pair.left["id"], pair.right["id"]))
        alike.append((pair.score, int(ids[0][3:]), int(ids[1][3:])))
    found = _best(alike, _same_field(mine, theirs))

    words_old = {at: _terms(text) for at, text in theirs.items()}
    looser = []
    for at, text in mine.items():
        words = _terms(text)
        for other, bag in words_old.items():
            shared = len(words & bag)
            if bool(_numbers(text)) != bool(_numbers(theirs[other])):
                continue  # "paid by card" does not replace "paid within 14 days"
            if _label(text) != _label(theirs[other]):
                continue  # two rows of a table, about two different things
            if shared >= 2 and shared / len(words | bag) >= _RESTATES:
                looser.append((shared / len(words | bag), at, other))
    # What the first pass left open between two lines stays open.
    contested = {pair[1:] for pair in alike}
    return _best([pair for pair in looser if pair[1:] not in contested], found)


def _same_field(new: dict[int, str], old: dict[int, str]) -> dict[int, int]:
    """`Database: MySQL` and `Database: PostgreSQL`: one field, given another value."""

    def fields(texts: dict[int, str]) -> dict[str, int]:
        named: dict[str, list[int]] = {}
        for at, text in texts.items():
            name, colon, value = text.partition(": ")
            if colon and value.strip() and len(name.split()) <= 6:
                named.setdefault(name.strip("*_ ").casefold(), []).append(at)
        return {name: places[0] for name, places in named.items() if len(places) == 1}

    ours, theirs = fields(new), fields(old)
    return {ours[name]: theirs[name] for name in ours if name in theirs}


def _best(scored: list[tuple[float, int, int]], found: dict[int, int]) -> dict[int, int]:
    """The pairs, best first, that have no equal for either of their lines."""
    found = dict(found)
    for score, mine, theirs in sorted(scored, key=lambda pair: (-pair[0], pair[1], pair[2])):

        def free(one):
            return one[1] not in found and one[2] not in found.values()

        if not free((score, mine, theirs)):
            continue
        if not any(
            other[0] == score and (other[1] == mine) != (other[2] == theirs) and free(other)
            for other in scored
        ):
            found[mine] = theirs
    return found


def plan(
    declared: Mapping[str, dict],
    links: Mapping[str, markdown_claims.Links],
    lines_of: Callable[[str], list[str]],
) -> Plan:
    """What each document of a folder replaces, given every document's own metadata.

    `declared` has each document's state worked out. `lines_of(path)` gives the lines a
    document would archive that are not drafts; it is called for amendments only.
    """
    result = Plan()
    paths = list(declared)
    statements: dict[tuple[str, str, str], None] = {}
    for path in paths:
        link = links[path]
        named: dict[str, list[str]] = {"supersedes": [], "amends": []}
        for kind in named:
            for reference in getattr(link, kind):
                target = resolve(paths, reference, path)
                named[kind].append(target or reference)
                if target and target != path:
                    statements[(path, target, kind)] = None
        result.references[path] = (named["supersedes"], named["amends"])
    for path in paths:
        # "Amended by 7" in the old record says the same as "Amends 3" in the new one.
        for at, kind, references in (
            (0, "supersedes", links[path].superseded_by),
            (1, "amends", links[path].amended_by),
        ):
            for reference in references:
                by = resolve(paths, reference, path)
                if by and by != path:
                    statements.setdefault((by, path, kind), None)
                    if path not in result.references[by][at]:
                        result.references[by][at].append(path)

    for by, of, kind in statements:
        if markdown_claims.document_state(dict(declared[by]))[0] in _NOT_IN_FORCE:
            result.references[by] = ([], [])
            withdrawn = markdown_claims.document_state(dict(declared[of]))[0] == "superseded"
            if kind == "supersedes" and withdrawn:
                # The old document says it is gone and the new one is still a proposal.
                # Neither is served, and a question about it can say why.
                mark = result.marks.setdefault(of, {"document": [], "lines": {}})
                mark["waiting"] = by
            continue
        one = Replacement(by, of, kind)
        result.found.append(one)
        if (of, by, kind) in statements:
            one.problem = "each_replaces_the_other"
            named = result.references[by][0 if kind == "supersedes" else 1]
            named[:] = [path for path in named if path != of]
            continue
        try:
            window = markdown_claims.document_validity(dict(declared[by]))
        except ValueError:
            window = {}  # the document itself is refused, with the reason
        if window.get("valid_until"):
            one.problem = "only_for_a_time"
            continue
        one.since = window.get("valid_from")
        note = {"by": by, **({"since": one.since} if one.since else {})}
        if kind == "amends":
            # Whatever lines it reaches, a reader of the old document has to know.
            mark = result.marks.setdefault(of, {"document": [], "lines": {}})
            mark.setdefault("changed", []).append(note)
            mine, theirs = lines_of(by), lines_of(of)
            replaced = sorted(set(pair_lines(mine, theirs).values()))
            one.lines = [theirs[at] for at in replaced]
            if not one.lines:
                continue  # nothing in the old document is about to change
        mark = result.marks.setdefault(of, {"document": [], "lines": {}})
        if kind == "supersedes":
            mark["document"].append(note)
        else:
            for text in one.lines or ():
                mark["lines"].setdefault(text, note)
    return result


def takes_effect_at_once(metadata: dict) -> bool:
    """Whether what a document replaces stops being served the moment it is archived.

    Not for one that is not in force. Nor for one with dates: the sync ends the old
    lines' own window on its first day instead, so a question about the day before
    still gets the old answer.
    """
    if markdown_claims.document_state(metadata)[0] in _NOT_IN_FORCE:
        return False
    try:
        return not markdown_claims.document_validity(metadata)
    except ValueError:
        return False


async def recorded(db, corpus_id: str, path: str) -> dict:
    """What the last folder sync found replaced in a document, for one ingested alone."""
    from sqlalchemy import text

    from verilore.api.services import memory

    row = (
        await db.execute(
            text(
                "SELECT metadata FROM memory_versions WHERE corpus_id = :c "
                "AND memory_document_id = :d ORDER BY version_number DESC LIMIT 1"
            ),
            {"c": corpus_id, "d": memory.memory_document_id(corpus_id, path)},
        )
    ).first()
    return dict((row[0] or {}).get(markdown_claims.REPLACED_KEY) or {}) if row else {}


def explain(one: Replacement) -> str:
    """One line for the sync report, about a replacement that replaced nothing."""
    if one.problem == "each_replaces_the_other":
        return f"it and {one.of} each say they replace the other, so both are served"
    return (
        f"it {one.kind} {one.of} only until its `valid_until`, so both are served; "
        f"give the lines of {one.of} dates of their own"
    )
