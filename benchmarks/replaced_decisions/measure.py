"""Asked about a decision that was replaced, does the reader get the one in force?

    python -m benchmarks.replaced_decisions.measure --projects DIR            # fetch and score
    python -m benchmarks.replaced_decisions.measure --projects DIR --write    # and results.json

`decisions.json` names pairs of public documents, each at one commit: the old one, and the one
that replaced it by its author's own words. Each pair is asked about twice, in the words of the
old title and of the new one. What is right follows from the documents: when the new one is in
force it is shown and the old one is not; when its author still calls it a draft or a proposal,
neither is shown as approved.

A pair with `left_out` was chosen wrongly, by its documents' own words, and has no right
answer of that kind. `still holds`: the author says that only a part of the old one was
replaced, or nothing was. Hiding it is then the mistake, and that is counted on its own.
`replaced again`: the new one was itself replaced since.

Beside Verilore stand the searches a competent person builds in an afternoon. All of them use
Verilore's own embedding model, over pieces of about 600 characters, and show the best five:

* `search`: nothing is left out;
* `frontmatter`: documents whose `status:` says they are replaced, rejected or a draft are;
* `script`: documents are left out when their first 45 lines say "superseded by", "replaced
  by", "obsoleted by" or "deprecated";
* `long script`: that, and when the status holds one of twenty more words, such as "draft".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

from benchmarks.stated_status import measure as status

HERE = Path(__file__).parent
DECISIONS = HERE / "decisions.json"
RESULTS = HERE / "results.json"
SHOWN = 5
PIECE = 600

_GONE = re.compile(
    r"super[sc]eded\s+(?:by|in favou?r)|replaced\s+by|obsoleted\s+by|deprecated", re.IGNORECASE
)
_WORDS = re.compile(
    r"super[sc]ed|deprecat|reject|draft|propos|abandon|withdrawn|obsolete|review|pending|"
    r"retired|replaced|cancel|defer|declined|hold|wip",
    re.IGNORECASE,
)


def _says(text: str) -> str:
    front, said = status.stated(text)
    return (front or said)[:80]


def _top(text: str) -> str:
    return "\n".join(text.splitlines()[:45])


KEEPS = {
    "search": lambda text: True,
    "frontmatter": lambda text: not status._SCRIPT.search(status.stated(text)[0] or ""),
    "script": lambda text: not _GONE.search(_top(text)),
    "long script": lambda text: not (_GONE.search(_top(text)) or _WORDS.search(_says(text))),
}


def pieces(text: str, size: int = PIECE) -> list[str]:
    """The text in pieces of about `size` characters, cut between lines, under its heading."""
    out: list[str] = []
    held, heading = "", ""
    for line in status._FRONT.sub("", text).splitlines():
        title = re.match(r"#{1,6}\s+(.*)", line)
        if title or len(held) + len(line) > size:
            if held.strip():
                out.append(f"{heading}: {held.strip()}" if heading else held.strip())
            held = ""
        if title:
            heading = title[1].strip()
        else:
            held += line + "\n"
    if held.strip():
        out.append(f"{heading}: {held.strip()}" if heading else held.strip())
    return out


def _words(text: str) -> list[str]:
    return [re.sub(r"(ing|ed|es|s)$", "", word) for word in re.findall(r"[a-z0-9]+", text.lower())]


class Search:
    """By meaning and by words (BM25), joined by rank."""

    def __init__(self, folder: Path, embedder):
        import numpy as np

        self.embedder, self.texts, self.of = embedder, [], []
        self.documents = {}
        for path in sorted(folder.rglob("*.md")):
            if ".git" in path.relative_to(folder).parts or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            self.documents[path] = text
            for piece in pieces(text):
                self.texts.append(f"{path.stem} > {piece}")
                self.of.append(path)
        self.vectors = np.asarray(embedder.embed(self.texts), dtype=np.float64)
        self.bags = [Counter(_words(text)) for text in self.texts]
        self.lengths = [sum(bag.values()) for bag in self.bags]
        self.having = Counter(word for bag in self.bags for word in bag)

    def rank(self, question: str) -> list[int]:
        import numpy as np

        alike = self.vectors @ np.asarray(self.embedder.embed([question])[0], dtype=np.float64)
        total, mean = len(self.texts), sum(self.lengths) / len(self.lengths)
        worded = np.zeros(total)
        for word in set(_words(question)) & self.having.keys():
            rare = math.log(1 + (total - self.having[word] + 0.5) / (self.having[word] + 0.5))
            for at, bag in enumerate(self.bags):
                long = 0.25 + 0.75 * self.lengths[at] / mean
                worded[at] += rare * bag[word] * 2.2 / (bag[word] + 1.2 * long)
        places = [np.argsort(np.argsort(-one, kind="stable")) for one in (alike, worded)]
        return list(np.argsort(-sum(1 / (60 + place) for place in places), kind="stable"))

    def shown(self, question: str, keeps, limit: int = SHOWN) -> list[tuple[Path, str]]:
        kept = {path for path, text in self.documents.items() if keeps(text)}
        found = [(self.of[at], self.texts[at]) for at in self.rank(question) if self.of[at] in kept]
        return found[:limit]


def verilore(folder: Path):
    """The folder, synced. Its corpus is named after the folder and the code that read it."""
    from verilore import Verilore
    from verilore.api.services import markdown_claims

    code = Path(markdown_claims.__file__).read_bytes()
    name = hashlib.sha256(code + str(folder).encode()).hexdigest()[:16]
    client = Verilore(f"replaced-{name}", runtime=False)
    client.sync(str(folder))
    return client


def documents_shown(answer) -> set[str]:
    """Every document an answer quotes a line of. One it names as replaced is not quoted."""
    return (
        {claim.path for claim in answer.current_memories}
        | {one.path for one in answer.candidates}
        | {line.path for line in answer.closest}
        | {line.path for moved in answer.moved for line in moved.lines}
    )


def is_in_force(text: str) -> bool:
    """By the author's status alone, read without Verilore. None stated counts as in force."""
    front, said = status.stated(text)
    return status.in_force(front or said) is not False


def fetched(decision: dict, root: Path) -> Path:
    folders = [decision["folder"]] if decision["folder"] else []
    return status.fetch({**decision, "folders": folders}, root)


def score(root: Path, decisions: list[dict], missed: list[str] | None = None) -> dict:
    from verilore.api.services.embedder import Embedder

    out: dict = {}
    for decision in decisions:
        project = fetched(decision, root)
        folder = project / decision["folder"]
        old, new = project / decision["old"], project / decision["new"]
        holds = is_in_force(new.read_text(encoding="utf-8", errors="replace"))
        if decision.get("left_out") == "replaced again":
            continue
        still_holds = decision.get("left_out") == "still holds"
        search, client = Search(folder, Embedder()), verilore(folder)
        count = out.setdefault(f"round {decision['round']}", Counter())
        for question in decision["asks"]:
            if not still_holds:
                count["asked"] += 1
                count["asked, replacement in force"] += holds
            shown = {
                name: {path for path, _text in search.shown(question, keeps)}
                for name, keeps in KEEPS.items()
            }
            answer = client.memory.recall(question)
            shown["verilore"] = {folder / path for path in documents_shown(answer)}
            if still_holds:
                # Asked with its own title, a decision that still holds has to be there.
                if question == decision["asks"][0]:
                    apart = out.setdefault("still holds", Counter())
                    apart["asked"] += 1
                    apart.update(f"{name}: shows it" for name in shown if old in shown[name])
                continue
            for name, paths in shown.items():
                right = (new in paths and old not in paths) if holds else not paths & {old, new}
                count[f"{name}: right"] += right
                count[f"{name}: shows the replaced one"] += old in paths
                if name == "verilore" and not right and missed is not None:
                    missed.append(f"{decision['repo']}/{decision['old']}: {question}")
    return {name: dict(sorted(count.items())) for name, count in sorted(out.items()) if count}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--projects", type=Path, required=True, help="where to keep the clones")
    parser.add_argument("--missed", action="store_true", help="name what Verilore got wrong")
    parser.add_argument("--write", action="store_true", help="write results.json")
    parser.add_argument("--first", type=int, help="score only the first N pairs")
    args = parser.parse_args()
    missed: list[str] = []
    decisions = json.loads(DECISIONS.read_text(encoding="utf-8"))[: args.first]
    result = score(args.projects, decisions, missed)
    print(json.dumps(result, indent=1))
    if args.missed:
        print("\n".join(missed))
    if args.write:
        RESULTS.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
