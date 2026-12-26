# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Does the line that answers a question reach the person who asked it in their own words?

    python -m benchmarks.everyday_words.measure            # both halves
    python -m benchmarks.everyday_words.measure --missed   # and name each miss

Needs PostgreSQL (`DATABASE_URL`, or the one `verilore init` starts) and the embedding
model. See README.md for what is counted.
"""

from __future__ import annotations

import argparse
import json
import uuid
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCUMENTS = HERE / "documents"
ROOMS = (150, 300, 600)


def questions() -> dict:
    return json.loads((HERE / "questions.json").read_text(encoding="utf-8"))


def _corpus(folder: Path):
    from verilore import Verilore

    client = Verilore(f"everyday-{uuid.uuid4().hex[:10]}", runtime=False)
    report = client.sync(str(folder))
    if report.failed:
        raise SystemExit(f"could not read {folder}: {report.failed}")
    return client.memory


def ask(half: str | None = None, missed: list[str] | None = None) -> Counter:
    """Each set of documents on its own, asked its own questions."""
    counts: Counter = Counter()
    for name, given in questions().items():
        if half and given["half"] != half:
            continue
        memory = _corpus(DOCUMENTS / name)
        for one in given["questions"]:
            answer = memory.recall(one["ask"])
            said = [claim.claim for claim in answer.current_memories]
            near = [line.claim for line in getattr(answer, "closest", [])]
            wanted = one["line"]
            if wanted is None:
                counts["no answer exists"] += 1
                counts["answered anyway"] += bool(said)
                continue
            found = any(wanted in line for line in said)
            shown = found or any(wanted in line for line in near)
            counts["answer exists"] += 1
            counts["answered"] += found
            counts["line shown"] += shown
            if not shown and missed is not None:
                missed.append(f"{name}: {one['ask']}")
    return counts


def write(half: str | None = None, missed: list[str] | None = None) -> Counter:
    """Every document in one corpus of 93 lines, and a brief with room for a few of them."""
    memory = _corpus(DOCUMENTS)
    counts: Counter = Counter()
    for name, given in questions().items():
        if half and given["half"] != half:
            continue
        for one in given["tasks"]:
            counts["needed"] += len(one["lines"])
            for room in ROOMS:
                text = memory.brief(task=one["write"], max_tokens=room).text
                lacks = [line for line in one["lines"] if line not in text]
                counts[f"in {room} tokens"] += len(one["lines"]) - len(lacks)
                if lacks and room == 300 and missed is not None:
                    missed.append(f"{name}: {one['write']} -> {lacks}")
        prompts = [(q["ask"], [q["line"]]) for q in given["questions"] if q["line"]]
        prompts += [(task["write"], task["lines"]) for task in given["tasks"]]
        for prompt, lines in prompts:
            told = memory.catch_up(known=[], task=prompt, max_tokens=600).lines
            counts["prompts"] += 1
            counts["lines told"] += len(told)
            counts["wanted by a prompt"] += len(lines)
            counts["told"] += sum(any(line in one for one in told) for line in lines)
    return counts


def drafts(missed: list[str] | None = None) -> Counter:
    """65 correct drafts, and each again with one fact wrong. `check` runs no model."""
    counts: Counter = Counter()
    for name, pairs in json.loads((HERE / "drafts.json").read_text(encoding="utf-8")).items():
        folder = DOCUMENTS / name
        memory = _corpus(folder if folder.is_dir() else HERE / "more" / name)
        for pair in pairs:
            right, wrong = memory.check(pair["right"]), memory.check(pair["wrong"])
            counts["drafts"] += 1
            counts["right ones called wrong"] += not right.ok
            counts["right ones with a value listed"] += bool(right.ok and right.not_compared)
            said = "called wrong" if not wrong.ok else "listed" if wrong.not_compared else "silent"
            counts[said] += 1
            if said == "silent" and missed is not None:
                missed.append(f"{name}: {pair['wrong']}")
    return counts


def results() -> dict:
    """The figures the README and the landing page quote."""
    asked, checked = ask(), drafts()
    return {
        "questions": asked["answer exists"],
        "line shown": asked["line shown"],
        "as the answer": asked["answered"],
        "unanswerable": asked["no answer exists"],
        "answered anyway": asked["answered anyway"],
        "wrong drafts": checked["drafts"],
        "called wrong": checked["called wrong"],
        "listed": checked["listed"],
        "silent": checked["silent"],
        "right drafts called wrong": checked["right ones called wrong"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--missed", action="store_true", help="name what was missed")
    parser.add_argument("--write", action="store_true", help="write results.json")
    args = parser.parse_args()
    if args.write:
        (HERE / "results.json").write_text(json.dumps(results(), indent=1) + "\n")
    for half in ("open", "held"):
        missed: list[str] | None = [] if args.missed else None
        asked, written = ask(half, missed), write(half, missed)
        print(f"{half} half")
        print(
            f"  recall: the line is shown for {asked['line shown']}/{asked['answer exists']}, "
            f"as the answer for {asked['answered']}; "
            f"{asked['answered anyway']}/{asked['no answer exists']} unanswerable ones answered"
        )
        rooms = ", ".join(f"{written[f'in {room} tokens']} in {room} tokens" for room in ROOMS)
        print(f"  brief:  of {written['needed']} lines the writer needs, {rooms}")
        print(
            f"  hook:   {written['told']}/{written['wanted by a prompt']} lines told, "
            f"{written['lines told'] / written['prompts']:.1f} lines a prompt"
        )
        for one in missed or ():
            print(f"    missed: {one}")
    missed = [] if args.missed else None
    checked = drafts(missed)
    print(
        f"check\n  {checked['drafts']} wrong drafts: {checked['called wrong']} called wrong, "
        f"{checked['listed']} listed beside the approved line, {checked['silent']} passed in "
        f"silence\n  {checked['drafts']} right drafts: {checked['right ones called wrong']} called "
        f"wrong, {checked['right ones with a value listed']} with a value listed"
    )
    for one in missed or ():
        print(f"    silent: {one}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
