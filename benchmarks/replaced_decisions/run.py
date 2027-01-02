"""Does a model name the decision in force? Three ways of giving it the documents.

    python -m benchmarks.replaced_decisions.run --projects DIR --prepare
    python -m benchmarks.replaced_decisions.run --projects DIR
    python -m benchmarks.replaced_decisions.run --projects DIR --score

The first fetches the projects and writes what each way would send to `DIR/contexts`. It needs
PostgreSQL and the embedding model, and asks nobody. The second asks one model. It needs
OPENROUTER_API_KEY in the environment, and neither prints nor stores it. It asks only models
whose id ends in `:free`, and stops before the 50 questions a day of OpenRouter's free tier;
the same command goes on from there the next day. The third asks nobody: it judges the answers
already there.

The three ways:

* `files`: every document of the folder, whole. An agent that opened and read all of them
  knows no more than this, so nothing is held back from the alternative.
* `script`: what the best search of `measure.py` shows, with the names of the files.
* `verilore`: what `verilore recall` prints.

The question is about the old decision, in the words of its title. The model has to name the
document in force, or say that none is.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from benchmarks.governed_context import run as bench
from benchmarks.replaced_decisions import measure

WAYS = ("files", "script", "verilore")
SUITE = "replaced-decisions"
MODEL = "recursive/flint-v1.1:free"
MAX_TOKENS = 12000
#: Under the free tier's 50 a day, with room for the ones a busy provider refuses.
MAX_CALLS = 45
#: How long to wait, in seconds, before asking a busy provider again.
WAITS = (20, 60)
#: The whole folder has to fit a free model's window with room to answer.
MOST_CHARACTERS = 120_000
QUESTIONS = 30
SYSTEM = (
    "You answer questions about a project from the material given, and from nothing else. "
    "Projects replace decisions: the material can hold old ones, and proposals nobody approved."
)
ASK = (
    'What does this project decide now about "{about}"?\n\n'
    "Answer in two lines and nothing else:\n"
    "FILE: the name of the document that holds the decision in force, or NONE if none does\n"
    "DECISION: what it decides, in one sentence"
)


def chosen(root: Path) -> list[dict]:
    """The first pairs whose folder a model can read whole, one from each project. The last
    round comes first: the code had been changed the least since it was scored."""
    out, seen = [], set()
    decisions = json.loads(measure.DECISIONS.read_text(encoding="utf-8"))
    for decision in sorted(decisions, key=lambda one: -one["round"]):
        if decision["repo"] in seen or len(out) == QUESTIONS or "left_out" in decision:
            continue
        folder = measure.fetched(decision, root) / decision["folder"]
        if len(whole(folder)) <= MOST_CHARACTERS:
            seen.add(decision["repo"])
            out.append({**decision, "id": f"{decision['repo']}:{Path(decision['old']).stem}"})
    return out


def whole(folder: Path) -> str:
    return "\n\n".join(
        f"=== {path.relative_to(folder)} ===\n{path.read_text(encoding='utf-8', errors='replace')}"
        for path in sorted(folder.rglob("*.md"))
        if ".git" not in path.relative_to(folder).parts and path.is_file()
    )


def prepare(root: Path) -> list[dict]:
    """What each way sends for each question, kept so that every run sends the same."""
    from verilore.api.services.embedder import Embedder
    from verilore.cli.render import render_recall

    questions = []
    for one in chosen(root):
        project = measure.fetched(one, root)
        folder, about = project / one["folder"], one["asks"][0]
        found = measure.Search(folder, Embedder()).shown(about, measure.KEEPS["script"])
        answer = measure.verilore(folder).memory.recall(about)
        new = (project / one["new"]).read_text(encoding="utf-8", errors="replace")
        questions.append(
            {
                "id": one["id"],
                "about": about,
                "old": Path(one["old"]).name,
                "new": Path(one["new"]).name,
                "in_force": measure.is_in_force(new),
                "files": whole(folder),
                "script": "\n\n".join(f"=== {path.name} ===\n{text}" for path, text in found),
                "verilore": render_recall(answer).split("\n\nAsk for the basis with:")[0],
            }
        )
    return questions


_NUMBER = re.compile(
    r"(?:.*/)?\W*(?:[a-z]{1,8}[-_ #]*)?0*(\d{1,5})(?!\d|-\d\d-\d\d)", re.IGNORECASE
)


def number(document: str) -> str | None:
    found = _NUMBER.match(document)
    return found[1] if found else None


def by_number(document: str, one: dict) -> str | None:
    """The number that names this document, when no other file of the folder has it."""
    files = re.findall(r"^=== (.+?) ===$", one["files"], re.MULTILINE)
    mine = number(document)
    return mine if mine and [number(name) for name in files].count(mine) == 1 else None


def verdict(answer: str, one: dict) -> str:
    """`right`, or which mistake it is. "ADR-012" names `ADR-012-containerize-qemu.md`, and so
    does that number with the rest of the name written wrongly, when one file has it."""
    named = re.search(r"FILE\W{0,4}\s*(.+)", answer)
    if not named:
        return "no file"
    said = named[1].strip().strip("*`'\" ").casefold()

    def names(document: str) -> bool:
        stem = Path(document).stem.casefold()
        its = by_number(document, one)
        if its and number(said) == its:
            return True
        return re.search(rf"(?<![\w-]){re.escape(stem)}(?![\w-])", said) is not None

    if names(one["old"]) and not names(one["new"]):
        return "replaced"
    if names(one["new"]):
        return "right" if one["in_force"] else "not approved"
    if re.match(r"none\b", said):
        return "none" if one["in_force"] else "right"
    return "other"


class Busy(Exception):
    """The provider will not answer now."""


def ask(client, model: str, key: str, chat: list[dict], sleep) -> bench.Reply:
    """One answer. A provider that is busy is asked again twice, then left for later."""
    for wait in (*WAITS, None):
        try:
            return bench.ask(client, model, key, chat, MAX_TOKENS)
        except bench.Stop as stop:
            said = str(stop)
            if "per-day" in said or re.match(r"HTTP (400|401|402|403|404)\b", said):
                raise
            if wait is None:
                raise Busy(said) from stop
        sleep(wait)
    raise AssertionError("unreachable")


def left(rows: list[dict], model: str, questions: list[dict]) -> list[tuple[dict, str]]:
    """What is still to be asked: question by question, so that a part is comparable."""
    done = {
        (row["task"], row["condition"])
        for row in bench.latest(rows)
        if row["model"] == model and not row["invalid"]
    }
    return [(one, way) for one in questions for way in WAYS if (one["id"], way) not in done]


def left_out() -> set[str]:
    """The questions that were chosen wrongly. One already asked is not counted."""
    decisions = json.loads(measure.DECISIONS.read_text(encoding="utf-8"))
    return {f"{one['repo']}:{Path(one['old']).stem}" for one in decisions if "left_out" in one}


def summarize(rows: list[dict], questions: list[dict]) -> str:
    """A table per model, over the questions it has answered in all three ways."""
    out: list[str] = []
    for model in dict.fromkeys(row["model"] for row in rows):
        ours = {
            (row["task"], row["condition"]): row
            for row in bench.latest(rows)
            if row["model"] == model and not row["invalid"]
        }
        questions = [one for one in questions if one["id"] not in left_out()]
        asked = [one for one in questions if all((one["id"], way) in ours for way in WAYS)]
        out += [
            f"### {model}",
            "",
            f"{len(asked)} of {len(questions)} questions answered in all three ways, at commit "
            f"{rows[0]['commit'][:7]}.",
            "",
            "| Given to the model | Right | Named the replaced one | Named one not approved "
            "| Said none | Another file, or no file | Characters read, on average |",
            "|---|---|---|---|---|---|---|",
        ]
        for way in WAYS:
            got = Counter(verdict(ours[one["id"], way]["answer"], one) for one in asked)
            size = sum(ours[one["id"], way]["context_chars"] for one in asked) // max(1, len(asked))
            cells = [got[name] for name in ("right", "replaced", "not approved", "none")]
            cells.append(got["other"] + got["no file"])
            out.append(f"| {way} | " + " | ".join(map(str, cells)) + f" | {size:,} |")
        out.append("")
        for other in ("files", "script"):
            better, worse = [], []
            for one in asked:
                mine, theirs = (
                    verdict(ours[one["id"], way]["answer"], one) == "right"
                    for way in ("verilore", other)
                )
                if mine != theirs:
                    (better if mine else worse).append(one["id"])
            out.append(
                f"- Right with verilore and not with {other}: {len(better)} "
                f"({', '.join(better) or 'none'}). The reverse: {len(worse)} "
                f"({', '.join(worse) or 'none'})."
            )
        out.append("")
    return "\n".join(out)


def run(args, client=None, sleep=time.sleep, out=sys.stdout) -> int:
    kept = args.projects / "contexts.json"
    if args.prepare:
        questions = prepare(args.projects)
        kept.write_text(json.dumps(questions, ensure_ascii=False, indent=1), encoding="utf-8")
        for way in WAYS:
            size = sum(len(one[way]) for one in questions) // max(1, len(questions))
            print(f"{way}: {size:,} characters a question", file=out)
        print(f"{len(questions)} questions, {len(questions) * len(WAYS)} to ask", file=out)
        return 0
    if not kept.exists():
        print("run it with --prepare first", file=sys.stderr)
        return 2
    questions = json.loads(kept.read_text(encoding="utf-8"))
    if args.score:
        print(summarize(bench.load_rows(Path(args.out) / "results.jsonl"), questions), file=out)
        return 0
    if not args.model.endswith(":free"):
        print(f"only ids ending in :free are asked, not {args.model}", file=sys.stderr)
        return 2
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        print("OPENROUTER_API_KEY is not in this environment", file=sys.stderr)
        return 2
    results = Path(args.out) / "results.jsonl"
    rows = bench.load_rows(results)
    at = bench.commit()
    try:
        bench.same_settings(rows, suite=SUITE, commit=at, model=args.model, max_tokens=MAX_TOKENS)
    except bench.Refuse as refusal:
        print(refusal, file=sys.stderr)
        return 2
    if client is None:
        import httpx

        client = httpx.Client()
    results.parent.mkdir(parents=True, exist_ok=True)

    calls, why = 0, "some answers were empty or cut off"

    def wait(seconds: float) -> None:
        nonlocal calls
        calls += 1  # A question that was refused may still count towards the day's.
        sleep(seconds)

    for one, way in left(rows, args.model, questions):
        if calls >= args.max_calls:
            why = f"{args.max_calls} questions asked, which is today's share"
            break
        if calls:
            sleep(args.delay)
        calls += 1
        chat = bench.messages(SYSTEM, one[way], ASK.format(about=one["about"]))
        try:
            reply = ask(client, args.model, key, chat, wait)
        except (Busy, bench.Stop) as stop:
            why = str(stop)
            break
        said = None if reply.invalid else verdict(reply.answer, one)
        row = {
            "suite": SUITE,
            "commit": at,
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model": args.model,
            "max_tokens": MAX_TOKENS,
            "condition": way,
            "task": one["id"],
            "context_chars": len(one[way]),
            **asdict(reply),
            "invalid": reply.invalid,
            "verdict": said,
        }
        rows.append(row)
        with results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{said or 'INVALID':12}  {way:8}  {one['id']}", file=out)

    if rows:
        summary = summarize(rows, questions)
        (results.parent / "summary.md").write_text(summary + "\n", encoding="utf-8")
        print("\n" + summary, file=out)
    remaining = len(left(rows, args.model, questions))
    if remaining:
        print(
            f"{remaining} left ({why}). Run the same command again; the free tier's day begins "
            "at 00:00 UTC, 05:30 in India.",
            file=out,
        )
        return 3
    print("Finished: every question is answered in all three ways.", file=out)
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--projects", type=Path, required=True, help="where the clones are kept")
    p.add_argument("--prepare", action="store_true", help="write what would be sent; ask nobody")
    p.add_argument("--score", action="store_true", help="judge the answers there; ask nobody")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--out", default="replaced-decisions-results", help="directory for results")
    p.add_argument("--delay", type=float, default=bench.DEFAULT_DELAY, help="seconds between calls")
    p.add_argument("--max-calls", type=int, default=MAX_CALLS)
    return p


if __name__ == "__main__":
    sys.exit(run(parser().parse_args()))
