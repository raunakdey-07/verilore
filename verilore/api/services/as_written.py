"""What a record decided, in the order and the shape its author gave it.

Lines picked out of a decision by likeness lose what ties them together: the formula under
"is a function of five inputs:", or the first and the last of three points. Here the section
is shown the way it stands, without anything in it that is not in force. Code and formulas
are not lines of their own, so they come with the approved line that introduces them.
"""

from __future__ import annotations

import re

from verilore.api.models.memory import MemoryResponse

#: About as much as a reader takes in at once, and as a search shows of one place.
ROOM = 1000
#: A formula or a command belongs to what it is about. A whole settings file does not.
CODE_LINES = 8

_FENCE = re.compile(r"^\s*(?:```|~~~)")
_INDENTED = re.compile(r"^(?: {4}|\t)\s*\S")
_MARKS = re.compile(r"^\s*(?:[-*+]|\d+[.)]|>)\s+(?:\[[xX]\]\s+)?")
_LEADS = re.compile(r":[*_`\s]*$")
#: Said to be open or withdrawn, in marks that the reading of lines passes over.
_OPEN = re.compile(r"~~|<!--|-->|\[ \]|\b(?:TBD|TODO|TBC|FIXME)\b", re.IGNORECASE)


def section(
    text: str, spans: list[tuple[int, int]], others: list[tuple[int, int]] = ()
) -> list[str]:
    """The lines of `text` that hold a span in force, and what they introduce.

    `others` are the spans of lines that are not in force. The end of a wrapped sentence that
    was read as no line at all is still part of its sentence, unless one of them is there.
    """
    kept: list[str] = []
    waiting: list[tuple[int, str]] = []  # "**Linting**:", over points that may not be in force
    at, code, in_fence, goes_on, block = 0, False, False, False, []
    for raw in text.splitlines(keepends=True):
        begin, at = at, at + len(raw)
        line = raw.rstrip()
        if _FENCE.match(line):
            in_fence, goes_on = not in_fence, False
            block.append(line)
            if not in_fence:
                kept += _short(block) if code and kept else []
                block = []
            continue
        if in_fence:
            block.append(line)
            continue
        if not line.strip():
            goes_on = False
            continue
        over = [(max(b, begin), min(e, at)) for b, e in spans if b < at and e > begin]
        if not over:
            open_ = _OPEN.search(line) or any(b < at and e > begin for b, e in others)
            if goes_on and not open_ and not _MARKS.match(line):
                kept.append(line)
                continue
            if code and _INDENTED.match(line) and not _MARKS.match(line) and not open_:
                kept.append(line)
                continue
            code = goes_on = False
            if _LEADS.search(line):
                deep = len(line) - len(line.lstrip())
                waiting = [one for one in waiting if one[0] < deep] + [(deep, line)]
            continue
        deep = len(line) - len(line.lstrip())
        kept += [lead for depth, lead in waiting if depth < deep]
        waiting = []
        mixed = _OPEN.search(line) or any(b < at and e > begin for b, e in others)
        kept.append(_only(text, begin, line, over) if mixed else line)
        code = goes_on = True
    return kept


def _short(block: list[str]) -> list[str]:
    if len(block) <= CODE_LINES + 2:
        return block
    left = len(block) - CODE_LINES - 2
    return [*block[: CODE_LINES + 1], f"... ({left} more lines)", block[-1]]


def _only(text: str, begin: int, line: str, over: list[tuple[int, int]]) -> str:
    """`line`, or the approved part of it when it also says something that is not."""
    rest, last = [], begin
    for start, end in sorted(over):
        rest.append(text[last:start])
        last = max(last, end)
    rest.append(text[last : begin + len(line)])
    left = " ".join(_MARKS.sub("", one) if n == 0 else one for n, one in enumerate(rest))
    if len(re.findall(r"\w+", left)) < 3:
        return line
    mark = _MARKS.match(line)
    said = " ".join(text[start:end].strip() for start, end in sorted(over))
    return (mark[0] if mark and not said.startswith(mark[0]) else "") + said


#: What a document says when it changes another one, or was changed by it.
_CHANGES = re.compile(
    r"\b(?:super[sc]ed|replac|amend|extend|updat|narrow|refin|revis|modif|overr|overtak|"
    r"obsolet|chang|adjust|relax|correct|restrict|revers|withdr|drop)\w*",
    re.IGNORECASE,
)
SAID = 300
#: "**Status:** accepted" and "Amends: ADR-3" are two particulars, one under the other.
_FIELD = re.compile(r"^[\s>*_]*[A-Z][\w -]{2,30}[*_]*:")


def said_of(body: str, other: str) -> str:
    """The first sentence of `body` that says it changed `other`, or was changed by it."""
    name = other.rsplit("/", 1)[-1]
    stem = re.escape(name.rsplit(".", 1)[0])
    number = re.match(r"(?:[a-z]{2,6}[-_ ]?)?0*(\d{1,5})(?=[-_. ])", name, re.IGNORECASE)
    named = rf"(?<![\w-]){stem}(?![\w-])"
    if number:
        named += (
            rf"|\b(?:ADR|RFC|decision|record)[-_ #]*0*{number[1]}\b|(?<![\w/.-])0+{number[1]}\b"
        )
    blocks, block = [], []
    for raw in body.splitlines():
        if not raw.strip() or raw.lstrip()[:1] in "#|" or _MARKS.match(raw) or _FIELD.match(raw):
            blocks.append(block)
            block = []
        block.append(re.sub(r"^\s*>\s?", "", raw).strip())
    for block in [*blocks, block]:
        text = " ".join(block).strip()
        if not re.search(named, text, re.IGNORECASE) or not _CHANGES.search(text):
            continue
        parts = re.split(r"(?<=[.;!?])\s+(?=[A-Z*_`\[])", text)
        for part in parts:
            if re.search(named, part, re.IGNORECASE) and _CHANGES.search(part):
                said = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", part)
                said = " ".join(re.sub(r"^[\s>|#*+-]+|\*\*|__|[|\s]+$", "", said).split())
                if len(said) <= SAID:
                    return said
                # One list of everything that changed it: from where this one is named.
                at = re.search(named, said, re.IGNORECASE)
                begin = max(0, at.start() - SAID // 3) if at else 0
                begin = said.find(" ", begin) + 1 if begin else 0
                cut = said[begin : begin + SAID]
                cut = cut.rsplit(" ", 1)[0] + " ..." if begin + SAID < len(said) else cut
                return ("... " if begin else "") + cut
    return ""


#: How much more is said of the points there was no room for, and the least for one.
OUTLINE, LEAST = 500, 200
_ENDS = re.compile(r"[.:;!?][*_`)\]\s]*$")


def _points(lines: list[str]) -> list[list[str]]:
    """`lines` by list item, row or sentence, each with the lines and the code that belong to it."""
    points: list[list[str]] = []
    in_fence = False
    for line in lines:
        fence = bool(_FENCE.match(line))
        row = line.lstrip().startswith("|")
        new = not points or row or _MARKS.match(line) or _ENDS.search(points[-1][-1])
        if new and not fence and not in_fence:
            points.append([line])
        elif points:
            points[-1].append(line)
        else:
            points.append([line])
        in_fence = in_fence != fence
    return points


def _opening(point: list[str], room: int) -> str:
    """The sentences of `point` that fit, or "" when not even the first does."""
    from verilore.api.services.markdown_claims import _sentences

    code = next((n for n, line in enumerate(point) if _FENCE.match(line)), len(point))
    text = " ".join([point[0], *(line.strip() for line in point[1:code])])
    mark = _MARKS.match(text)
    said = mark[0] if mark else ""
    # A row of a table is there whole, or not at all.
    sentences = [text] if text.lstrip().startswith("|") else _sentences(text[len(said) :])
    for count, one in enumerate(sentences):
        if len(said) + len(one) + 4 > room:
            return f"{said.rstrip()} ..." if count else ""
        said += f"{one} "
    return f"{said.rstrip()} ..." if code < len(point) else said.rstrip()


def fitted(lines: list[str], room: int = ROOM) -> tuple[list[str], int]:
    """The points there is room for, how the others begin, and how many are not there.

    A decision in nine points of which three are shown must not look like one in three.
    """
    points, shown, size = _points(lines), [], 0
    while points and (not shown or size + sum(len(one) + 1 for one in points[0]) <= room):
        point = points.pop(0)
        whole = sum(len(one) + 1 for one in point)
        said = _opening(point, room) if whole > room and len(point) > 1 else ""
        shown += [said] if said else point
        size += len(said) + 1 if said else whole
    left, missing = max(room - size, 0) + OUTLINE, 0
    for place, point in enumerate(points):
        # Room is kept for the points of a list still to come. Prose is read on from here.
        others = min(sum(bool(_MARKS.match(one[0])) for one in points[place + 1 :]), 2) * LEAST
        said = _opening(point, max(left - others, LEAST)) if left >= LEAST else ""
        shown += [said] if said else []
        left -= len(said) + 1 if said else 0
        missing += not said
    return shown, missing


async def decision(
    db,
    corpus_id: str,
    full: MemoryResponse,
    path: str,
    near: str | None = None,
    room: int = ROOM,
) -> str:
    """The Decision of a document in force, as it stands there.

    A document without one is quoted from the section that holds the line `near`, and
    without that the answer is "".
    """
    from sqlalchemy import text

    from verilore.api.services.markdown_claims import is_decided_heading, is_own_status

    in_force = {
        c.id
        for c in full.current_memories
        if c.path == path and c.status == "CURRENT" and not is_own_status(c.claim)
    }
    spans: dict[str, list[tuple[int, int]]] = {}
    for one in full.evidence:
        if one.claim_id in in_force and is_decided_heading(one.heading):
            spans.setdefault(one.chunk_id, []).append((one.start_offset, one.end_offset))
    if not spans and near is not None:
        under = next((e.heading for e in full.evidence if e.claim_id == near), None)
        for one in full.evidence:
            if one.claim_id in in_force and one.heading == under:
                spans.setdefault(one.chunk_id, []).append((one.start_offset, one.end_offset))
    if not spans or db is None:
        return ""
    rows = await db.execute(
        text(
            "SELECT id, text FROM memory_chunks WHERE corpus_id = :corpus "
            "AND id = ANY(:ids) ORDER BY order_index"
        ),
        {"corpus": corpus_id, "ids": list(spans)},
    )
    read = await db.execute(
        text(
            "SELECT chunk_id, start_offset, end_offset FROM memory_evidence "
            "WHERE corpus_id = :corpus AND chunk_id = ANY(:ids)"
        ),
        {"corpus": corpus_id, "ids": list(spans)},
    )
    others: dict[str, list[tuple[int, int]]] = {}
    for id, start, end in read:
        if (start, end) not in spans[id]:
            others.setdefault(id, []).append((start, end))
    lines = [one for id, body in rows for one in section(body, spans[id], others.get(id, ()))]
    shown, more = fitted(lines, room)
    if more:
        shown.append(f"({more} more point{'s' if more > 1 else ''} of it in {path})")
    return "\n".join(shown)
