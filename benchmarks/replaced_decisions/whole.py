"""Is the decision there, or only its first sentence?

    python -m benchmarks.replaced_decisions.whole --projects DIR

`decided.py` looks for the first sentence. A model test showed that this is too kind: "is a
function of five inputs:" was there, and the five inputs were not. Here the `Decision` section
is taken as it stands, up to the next heading and at most 1,000 characters. It is there when
70% of its words of four letters or more, and of its numbers, are in what is shown from that
document. The size of everything shown is counted too.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from benchmarks.replaced_decisions import measure
from benchmarks.replaced_decisions.decided import (
    HEADING,
    NUMBER,
    TITLE,
    about_one_in_force,
    decided,
)

SHARE, TAKEN = 0.7, 1000
NEXT = re.compile(r"^#{1,6}[ \t]", re.MULTILINE)


def words(text: str) -> set[str]:
    text = re.sub(r"\]\([^)]*\)", "] ", text)
    return set(re.findall(r"[^\W\d_]{4,}|\d+", text.casefold()))


def wanted(text: str) -> set[str] | None:
    found = HEADING.search(text)
    if not found or decided(text) is None:
        return None
    body = text[found.start("first") :]
    after = NEXT.search(body)
    said = words(body[: after.start() if after else None][:TAKEN])
    return said if len(said) >= 8 else None


def held(shown: str, needed: set[str]) -> bool:
    return len(needed & words(shown)) >= SHARE * len(needed)


def from_verilore(client, question: str, name: str) -> tuple[str, int]:
    """What the answer quotes from the document called `name`, and the size of all of it."""
    from verilore.cli.render import render_recall

    answer = client.memory.recall(question)
    lines = [c.claim for c in answer.current_memories if c.path.endswith(name)]
    lines += [line.claim for line in answer.closest if line.path.endswith(name)]
    path_of = {c.id: c.path for c in answer.current_memories}
    path_of |= {line.claim_id: line.path for line in answer.closest}
    written = getattr(answer, "written", {})
    lines += [text for one, text in written.items() if path_of.get(one, "").endswith(name)]
    for moved in getattr(answer, "moved", []):
        if moved.path.endswith(name):
            lines += [line.claim for line in moved.lines] if not _written(moved) else []
            lines.append(_written(moved))
    return "\n".join(lines), len(render_recall(answer))


def _written(moved) -> str:
    return getattr(moved, "written", "")


def questions(one: dict, project: Path) -> list[tuple[str, Path]]:
    if "new" in one:
        path = project / one["new"]
        text = path.read_text(encoding="utf-8", errors="replace")
        fit = measure.is_in_force(text) and not one.get("left_out")
        return [(question, path) for question in one["asks"]] if fit else []
    folder = project / one["folder"]
    asked = {question for question, _first in about_one_in_force(folder)}
    found = {}
    for path in sorted(folder.rglob("*.md")):
        title = TITLE.search(path.read_text(encoding="utf-8", errors="replace"))
        name = NUMBER.sub("", title["title"]) if title else None
        if name in asked:
            found.setdefault(name, path)
    return list(found.items())[: one.get("at_most", 3)]


def score(root: Path, projects: list[dict]) -> dict:
    from verilore.api.services.embedder import Embedder

    count: Counter = Counter()
    for one in projects:
        project = measure.fetched(one, root)
        asked = [
            (question, path, need)
            for question, path in questions(one, project)
            if (need := wanted(path.read_text(encoding="utf-8", errors="replace")))
        ]
        if not asked:
            continue
        folder = project / one["folder"]
        search, client = measure.Search(folder, Embedder()), measure.verilore(folder)
        for question, path, need in asked:
            count["asked"] += 1
            for name in ("search", "script"):
                pieces = search.shown(question, measure.KEEPS[name])
                count[name] += held("\n".join(t for p, t in pieces if p == path), need)
                count[f"{name} size"] += sum(len(text) for _path, text in pieces)
            text, size = from_verilore(client, question, path.name)
            count["verilore"] += held(text, need)
            count["verilore size"] += size
    return dict(count)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--projects", type=Path, required=True, help="where to keep the clones")
    args = parser.parse_args()
    drawn = json.loads((measure.HERE / "whole.json").read_text(encoding="utf-8"))
    kinds = ("in force", "replaced")
    print(json.dumps({kind: score(args.projects, drawn[kind]) for kind in kinds}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
