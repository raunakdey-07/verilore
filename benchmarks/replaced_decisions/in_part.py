"""Does an answer say that a part of a decision was changed later, and by what?

    python -m benchmarks.replaced_decisions.in_part --projects DIR

Each question is the title of a decision that is still in force except for a part. The answer
has to name the document that changed it. `without the note` is the same answer without the
lines that say so.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from benchmarks.replaced_decisions import measure


def score(root: Path, pairs: list[dict]) -> dict:
    from verilore.cli.render import render_recall

    count: dict[str, Counter] = {"old": Counter(), "new": Counter()}
    for one in pairs:
        inside = str(Path(one["old"]).parent)
        folder = measure.fetched({**one, "folder": inside}, root) / inside
        answer = measure.verilore(folder).memory.recall(one["ask"])
        bare = answer.model_copy(update={"changed_later": []})
        name, got = Path(one["new"]).name, count[one["said by"]]
        got["asked"] += 1
        got["named"] += name in render_recall(answer)
        got["without the note"] += name in render_recall(bare)
    return {kind: dict(got) for kind, got in count.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--projects", type=Path, required=True, help="where to keep the clones")
    args = parser.parse_args()
    held = json.loads((measure.HERE / "in_part.json").read_text(encoding="utf-8"))
    print(json.dumps(score(args.projects, held["pairs"]), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
