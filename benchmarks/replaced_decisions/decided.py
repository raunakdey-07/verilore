"""Is what was decided among the lines shown, or only something from the right document?

    python -m benchmarks.replaced_decisions.decided --projects DIR

`measure.py` asks whether the document in force is shown. A reader can be given the right
document and three lines of its background, or an option it turned down. Here the first
sentence under the document's own `Decision` heading has to be there, by its first words.

Two kinds of question: about a decision that was replaced, in the words of the old and the new
title, where the replacement is in force; and about one that is in force, in the words of its
title, for three documents of each folder in `in_force.json`. A document without such a heading
is left out. The heading and the sentence are found here, without Verilore.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from benchmarks.replaced_decisions import measure

IN_FORCE = measure.HERE / "in_force.json"
HEADING = re.compile(
    r"^#{2,4}[ \t]*(?:\d+[.)]?[ \t]*)?(?:the[ \t]+)?(?:decision(?:[ \t]+outcome)?|resolution)"
    r"[ \t]*:?[ \t]*\n+(?P<first>(?:[^\n]+\n?)+)",
    re.IGNORECASE | re.MULTILINE,
)
TITLE = re.compile(r"^#[ \t]+(?P<title>.+?)[ \t]*$", re.MULTILINE)
NUMBER = re.compile(r"^\W*(?:adr|rfc)?[-_ #]*\d*[\W_]*", re.IGNORECASE)
FIRST_WORDS = 8


def words(text: str) -> list[str]:
    text = re.sub(r"\]\([^)]*\)", "] ", text)
    return re.findall(r"\w+", text.casefold())


def decided(text: str) -> str | None:
    """The first words under `Decision`, or None when there is nothing to look for."""
    found = HEADING.search(text)
    if not found or found["first"].lstrip()[:1] in ("#", "|", "`", "<", ">", "!"):
        return None
    item = re.split(r"\n\s*(?:[-*+]|\d+[.)])\s", found["first"])[0]
    item = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", item)
    sentence = words(re.split(r"(?<=[.!?:])\s", item.strip())[0])
    return " ".join(sentence[:FIRST_WORDS]) if len(sentence) >= 4 else None


def holds_it(shown: list[str], wanted: str) -> bool:
    return any(f" {wanted} " in f" {' '.join(words(text))} " for text in shown)


def by_verilore(client, question: str) -> list[str]:
    answer = client.memory.recall(question)
    lines = [claim.claim for claim in answer.current_memories]
    lines += [line.claim for line in answer.closest]
    return lines + [line.claim for moved in answer.moved for line in moved.lines]


def about_a_replaced_one(pair: dict, project: Path) -> list[tuple[str, str]]:
    """`(question, the words to find)`"""
    new = (project / pair["new"]).read_text(encoding="utf-8", errors="replace")
    wanted = decided(new)
    if not wanted or not measure.is_in_force(new) or pair.get("left_out"):
        return []
    return [(question, wanted) for question in pair["asks"]]


def about_one_in_force(folder: Path) -> list[tuple[str, str]]:
    found = []
    for path in folder.rglob("*.md"):
        text = path.read_text(encoding="utf-8", errors="replace")
        title, wanted = TITLE.search(text), decided(text)
        if title and wanted and measure.is_in_force(text) and not measure._GONE.search(text):
            asked = NUMBER.sub("", title["title"])
            if len(asked) >= 12:
                found.append((hashlib.sha256(path.name.encode()).hexdigest(), asked, wanted))
    return [(question, wanted) for _order, question, wanted in sorted(found)[:3]]


def score(root: Path, projects: list[dict]) -> dict:
    """`projects` are pairs of `decisions.json` or folders of `in_force.json`."""
    from verilore.api.services.embedder import Embedder

    count: Counter = Counter()
    for one in projects:
        project = measure.fetched(one, root)
        folder = project / one["folder"]
        asked = about_a_replaced_one(one, project) if "new" in one else about_one_in_force(folder)
        if not asked:
            continue
        search, client = measure.Search(folder, Embedder()), measure.verilore(folder)
        for question, wanted in asked:
            count["asked"] += 1
            for name in ("search", "script"):
                pieces = [text for _path, text in search.shown(question, measure.KEEPS[name])]
                count[name] += holds_it(pieces, wanted)
            count["verilore"] += holds_it(by_verilore(client, question), wanted)
    return dict(count)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--projects", type=Path, required=True, help="where to keep the clones")
    args = parser.parse_args()
    result = {
        kind: score(args.projects, json.loads(path.read_text(encoding="utf-8")))
        for kind, path in (("in force", IN_FORCE), ("replaced", measure.DECISIONS))
    }
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
