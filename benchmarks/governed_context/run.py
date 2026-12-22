# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Does a small model follow the rules better when it is given only approved memory?

One brand kit, eight writing tasks, three ways of handing the kit to a model:

    dump    every file in the kit, whole, the way an agent with file access reads it
    grep    the lines a keyword search finds, the way `grep -rn` answers
    brief   `verilore brief`: the current, approved lines in scope, and nothing else

The kit holds what a real one holds: an approved guide, a draft that proposes a
different voice, a rejected headline, another campaign, and old notes that
disagree with the specs. Each task is scored by regular expressions written
before any model was run: text the answer must contain, and text it must not
(a rejected headline, the other campaign's date, the draft's adjectives).

Nothing here is a claim until someone runs it. `--dry-run` prints the three
prompts' sizes without a network call; a real run needs OPENROUTER_API_KEY and a
model id, writes every raw answer to `results.jsonl`, and can be resumed.

    python -m benchmarks.governed_context.run --dry-run
    python -m benchmarks.governed_context.run --model <an id ending in :free>

Standard library and httpx only. No Verilore import: the brief is read from
`brief.txt`, which tests/test_governed_context_benchmark.py holds equal to what
Verilore returns for this kit.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE / "kit"
TASKS = HERE / "tasks.json"
BRIEF = HERE / "brief.txt"
CONDITIONS = ("dump", "grep", "brief")
#: `checked` is the brief, then `verilore check` of the draft and one revision
#: with exactly what to change (`verilore.write`). It needs the suite's approved
#: lines (`hard/approved.json`), so it runs on the hard suite only, where it is
#: on by default, and it costs a second call for a task whose first draft had a
#: finding.
CHECKED = "checked"
#: The first draft of `checked`, scored as a row of its own. It has the same brief
#: as `brief` and `verilore.write`'s instructions, so `brief` against this row is
#: what the instructions did, and this row against `checked` is what the check
#: did. It comes with `checked` and costs no call.
FIRST_DRAFT = "brief+instructions"
ALL_CONDITIONS = (*CONDITIONS, CHECKED)
ROW_ORDER = (*CONDITIONS, FIRST_DRAFT, CHECKED)
#: Two kits. `basic` is eight tasks on a small bike kit with one brief for all
#: of them. `hard` is eight tasks on a tea brand's kit written the way brands
#: write (paragraphs, a channel table, an ended campaign, old notes), with the
#: brief each task gets at 500 tokens; `measure.py` writes and measures those.
SUITES = {
    "basic": (KIT, TASKS, BRIEF),
    "hard": (HERE / "hard" / "kit", HERE / "hard" / "tasks.json", HERE / "hard" / "briefs"),
}
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

#: OpenRouter's free tier allows 20 requests a minute. 3.5 s keeps under it.
DEFAULT_DELAY = 3.5
#: And 50 requests a day without credits. One model is 24 calls.
DEFAULT_MAX_CALLS = 45
#: The most a model may write, its thinking included. At 300 a reasoning model
#: could spend all of it before the first word of the answer.
DEFAULT_MAX_TOKENS = 2000


class Stop(Exception):
    """The provider refused or failed. Results so far are kept."""


class Refuse(Exception):
    """A run that would mix results which cannot be compared."""


@dataclass(frozen=True)
class Reply:
    """What the provider sent back for one call."""

    answer: str
    finish_reason: str | None
    model_returned: str | None
    provider: str | None
    usage: dict | None

    @property
    def invalid(self) -> str | None:
        """Why this is not an answer to score, or None."""
        if not self.answer.strip():
            return "no text"
        if self.finish_reason == "length":
            return "cut off at the token limit"
        if self.finish_reason not in (None, "stop"):
            return f"ended with {self.finish_reason}"
        return None


class InvalidReply(Exception):
    """Ends the `checked` loop: a check finds nothing wrong with an empty draft."""


def commit() -> str:
    """The commit the benchmark and `check` are at. Refuses uncommitted changes."""

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(HERE), *args], capture_output=True, text=True, check=False
        )
        if done.returncode:
            raise Refuse(f"a real run needs a git checkout: {done.stderr.strip()}")
        return done.stdout.strip()

    top = git("rev-parse", "--show-toplevel")
    if git("-C", top, "status", "--porcelain", "--", "benchmarks", "verilore"):
        raise Refuse("benchmarks/ or verilore/ has uncommitted changes; commit them first")
    return git("rev-parse", "HEAD")


def load_tasks(path: Path = TASKS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def kit_files(kit: Path = KIT) -> list[tuple[str, str]]:
    """(relative path, text) for every Markdown file in the kit, sorted by path."""
    return [
        (file.relative_to(kit).as_posix(), file.read_text(encoding="utf-8"))
        for file in sorted(kit.rglob("*.md"))
    ]


def dump_context(kit: Path = KIT) -> str:
    """Every file, whole, under a header naming it. Frontmatter included."""
    return "\n\n".join(f"===== {path} =====\n{text.strip()}" for path, text in kit_files(kit))


def grep_context(keywords: list[str], kit: Path = KIT) -> str:
    """What `grep -rni -e k1 -e k2 kit/` prints: `path:line:text`, in path order."""
    pattern = re.compile("|".join(re.escape(word) for word in keywords), re.IGNORECASE)
    hits = []
    for path, text in kit_files(kit):
        for number, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                hits.append(f"{path}:{number}:{line}")
    return "\n".join(hits) if hits else "(no matching lines)"


def brief_context(brief: Path = BRIEF, task: dict | None = None) -> str:
    """The committed brief: one file for every task, or one file per task in a folder."""
    if brief.is_dir():
        brief = brief / f"{task['id']}.txt"
    return brief.read_text(encoding="utf-8").strip()


def context_for(condition: str, task: dict, *, kit: Path = KIT, brief: Path = BRIEF) -> str:
    if condition == "dump":
        return dump_context(kit)
    if condition == "grep":
        return grep_context(task["keywords"], kit)
    if condition in ("brief", "checked"):
        return brief_context(brief, task)
    raise ValueError(f"unknown condition: {condition}")


def checked_answer(generate, task: dict, brief_text: str, approved: dict):
    """The `checked` condition: brief, draft, check, one revision. Returns `Written`."""
    from types import SimpleNamespace

    from verilore.check import check_draft
    from verilore.write import write_with

    return write_with(
        task["prompt"],
        generate,
        brief=SimpleNamespace(text=brief_text, claim_ids=[]),
        check=lambda draft: check_draft(
            draft, approved, channel=task.get("channel"), supported_by=[task["prompt"]]
        ),
        retries=1,
    )


def messages(system: str, context: str, prompt: str) -> list[dict]:
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": f"CONTEXT\n{context}\n\nTASK\n{prompt}"},
    ]


def score(answer: str, task: dict) -> dict:
    """Which checks an answer failed. Passing means none: every `must`, no `must_not`."""
    missing = [p for p in task["must"] if not re.search(p, answer, re.IGNORECASE)]
    forbidden = [p for p in task["must_not"] if re.search(p, answer, re.IGNORECASE)]
    return {"passed": not missing and not forbidden, "missing": missing, "forbidden": forbidden}


def judge(reply: Reply, task: dict) -> dict:
    """The part of a row that says how an answer did. An invalid one is not scored."""
    if reply.invalid:
        return {"invalid": reply.invalid, "passed": None, "missing": None, "forbidden": None}
    return {"invalid": None, **score(reply.answer, task)}


def ask(
    client, model: str, key: str, chat: list[dict], max_tokens: int = DEFAULT_MAX_TOKENS
) -> Reply:
    """One completion at temperature 0. Raises Stop when the provider refuses or fails."""
    import httpx

    try:
        response = client.post(
            ENDPOINT,
            headers={"Authorization": f"Bearer {key}", "X-Title": "verilore governed-context"},
            json={"model": model, "messages": chat, "temperature": 0, "max_tokens": max_tokens},
            timeout=120,
        )
    except httpx.HTTPError as error:
        raise Stop(f"no answer from the provider: {type(error).__name__}") from error
    if response.status_code >= 400:
        raise Stop(f"HTTP {response.status_code}: {response.text[:300]}")
    try:
        body = response.json()
    except ValueError as error:
        raise Stop("the provider sent something that is not JSON") from error
    failure = body.get("error") or (body.get("choices") or [{}])[0].get("error")
    if failure:
        raise Stop(f"provider error: {json.dumps(failure)[:300]}")
    if not body.get("choices"):
        raise Stop("the provider sent no choices")
    choice = body["choices"][0]
    return Reply(
        answer=(choice.get("message") or {}).get("content") or "",
        finish_reason=choice.get("finish_reason"),
        model_returned=body.get("model"),
        provider=body.get("provider"),
        usage=body.get("usage"),
    )


def load_rows(results: Path) -> list[dict]:
    if not results.exists():
        return []
    return [json.loads(line) for line in results.read_text(encoding="utf-8").splitlines() if line]


def latest(rows: list[dict]) -> list[dict]:
    """One row per answer: an invalid one is asked again, and its last row counts."""
    return list({(row["model"], row["condition"], row["task"]): row for row in rows}.values())


def done_keys(results: Path) -> set[tuple[str, str, str]]:
    return {
        (row["model"], row["condition"], row["task"])
        for row in latest(load_rows(results))
        if not row["invalid"]
    }


def same_settings(rows: list[dict], *, suite: str, commit: str, model: str, max_tokens: int):
    """Refuse to add to results made another way: the table would compare the two."""
    for row in rows:
        wanted = {"suite": suite, "commit": commit}
        if row["model"] == model:
            wanted["max_tokens"] = max_tokens
        for name, value in wanted.items():
            if row.get(name) != value:
                raise Refuse(
                    f"these results have {name} {row.get(name)}, and this run has {value}; "
                    "give it a folder of its own with --out"
                )


def summarize(results: Path) -> str:
    """A Markdown table per model: tasks passed and context size, by condition."""
    everything = load_rows(results)
    rows = latest(everything)
    out = []
    for model in sorted({row["model"] for row in rows}):
        ours = [row for row in rows if row["model"] == model]
        replaced = sum(row["model"] == model for row in everything) - len(ours)
        returned = sorted({row["model_returned"] or "not given" for row in ours})
        days = sorted({row["date"][:10] for row in ours})
        out += [
            f"### {model}",
            "",
            f"Suite {ours[0]['suite']}, commit {ours[0]['commit'][:7]}, "
            f"at most {ours[0]['max_tokens']} tokens an answer, "
            f"{days[0] if len(days) == 1 else f'{days[0]} to {days[-1]}'}. "
            f"Model returned: {', '.join(returned)}.",
            "",
            "| Context | Tasks passed | Rule violations | Invalid | Context chars |",
            "|---|---|---|---|---|",
        ]
        for condition in ROW_ORDER:
            mine = [r for r in ours if r["condition"] == condition]
            if not mine:
                continue
            valid = [r for r in mine if not r["invalid"]]
            passed = sum(r["passed"] for r in valid)
            violations = sum(len(r["forbidden"]) for r in valid)
            chars = round(sum(r["context_chars"] for r in mine) / len(mine))
            out.append(
                f"| {condition} | {passed} of {len(valid)} | {violations} "
                f"| {len(mine) - len(valid)} | {chars} |"
            )
        if replaced:
            out += ["", f"Rows replaced when an invalid answer was asked again: {replaced}."]
        out.append("")
    return "\n".join(out)


def run(args, client=None, sleep=time.sleep, out=sys.stdout) -> int:
    suite = getattr(args, "suite", "basic")
    if suite not in SUITES:
        print(f"unknown suite: {suite}; choose {', '.join(SUITES)}", file=sys.stderr)
        return 2
    kit, tasks_file, brief = SUITES[suite]
    spec = load_tasks(tasks_file)
    approved_file = tasks_file.parent / "approved.json"
    chosen = args.conditions or ",".join(ALL_CONDITIONS if approved_file.exists() else CONDITIONS)
    conditions = [c.strip() for c in chosen.split(",") if c.strip()]
    unknown = [c for c in conditions if c not in ALL_CONDITIONS]
    if unknown:
        print(f"unknown condition: {', '.join(unknown)}", file=sys.stderr)
        return 2
    if CHECKED in conditions and not approved_file.exists():
        print("the checked condition needs --suite hard", file=sys.stderr)
        return 2

    if args.dry_run:
        print("| Task | " + " | ".join(f"{c} chars" for c in conditions) + " |", file=out)
        print("|---|" + "---|" * len(conditions), file=out)
        for task in spec["tasks"]:
            sizes = [str(len(context_for(c, task, kit=kit, brief=brief))) for c in conditions]
            print(f"| {task['id']} | " + " | ".join(sizes) + " |", file=out)
        return 0

    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not args.model or not key:
        print("a real run needs --model and OPENROUTER_API_KEY; try --dry-run", file=sys.stderr)
        return 2

    results = Path(args.out) / "results.jsonl"
    max_tokens = getattr(args, "max_tokens", DEFAULT_MAX_TOKENS)
    try:
        at = commit()
        same_settings(
            load_rows(results), suite=suite, commit=at, model=args.model, max_tokens=max_tokens
        )
    except Refuse as refusal:
        print(refusal, file=sys.stderr)
        return 2
    results.parent.mkdir(parents=True, exist_ok=True)
    done = done_keys(results)
    if client is None:
        import httpx

        client = httpx.Client()

    calls = 0

    def call(chat: list[dict]) -> Reply:
        nonlocal calls
        if calls:
            sleep(args.delay)
        calls += 1
        return ask(client, args.model, key, chat, max_tokens)

    def row(condition: str, task: dict, context: str, reply: Reply, **extra) -> dict:
        return {
            "suite": suite,
            "commit": at,
            "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model": args.model,
            "max_tokens": max_tokens,
            "condition": condition,
            "task": task["id"],
            "context_chars": len(context),
            **asdict(reply),
            **judge(reply, task),
            **extra,
        }

    status = 0
    try:
        for task in spec["tasks"]:
            for condition in conditions:
                if (args.model, condition, task["id"]) in done:
                    continue
                if calls + (2 if condition == CHECKED else 1) > args.max_calls:
                    print(f"stopped at --max-calls {args.max_calls}; run again to resume", file=out)
                    raise Stop("max calls")
                context = context_for(condition, task, kit=kit, brief=brief)
                if condition == CHECKED:
                    approved = json.loads(approved_file.read_text(encoding="utf-8"))
                    new = checked_rows(call, row, spec["system"], task, context, approved)
                else:
                    reply = call(messages(spec["system"], context, task["prompt"]))
                    new = [row(condition, task, context, reply)]
                # Together, so a run that stops never leaves half a `checked`.
                with results.open("a", encoding="utf-8") as handle:
                    handle.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in new))
                for r in new:
                    mark = "INVALID" if r["invalid"] else "pass" if r["passed"] else "FAIL"
                    why = f"  ({r['invalid']})" if r["invalid"] else ""
                    print(f"{mark:7}  {r['condition']:18}  {task['id']}{why}", file=out)
    except Stop as stop:
        if str(stop) != "max calls":
            print(f"stopped: {stop}\nresults so far are kept; run again to resume", file=out)
        status = 3

    if results.exists():
        summary = summarize(results)
        (results.parent / "summary.md").write_text(summary + "\n", encoding="utf-8")
        print("\n" + summary, file=out)
        rows = latest(load_rows(results))
        invalid = sum(1 for r in rows if r["model"] == args.model and r["invalid"])
        if invalid:
            print(
                f"{invalid} answers were empty or cut off and are not scored. "
                "Run again to ask only for those. If they were cut off at the limit, use a "
                "larger --max-tokens and a new --out.",
                file=out,
            )
            status = status or 4
    return status


def checked_rows(call, row, system: str, task: dict, context: str, approved: dict) -> list[dict]:
    """The two rows of `checked`: its first draft on its own, and where the loop ended."""
    replies: list[Reply] = []

    def generate(prompt: str) -> str:
        chat = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        replies.append(call(chat))
        if replies[-1].invalid:
            raise InvalidReply
        return replies[-1].answer

    try:
        written = checked_answer(generate, task, context, approved)
        final = next(r for r in reversed(replies) if r.answer == written.draft)
        left = [f.detail for f in written.check.findings]
    except InvalidReply:
        final, left = replies[-1], None
    return [
        row(FIRST_DRAFT, task, context, replies[0]),
        row(
            CHECKED,
            task,
            context,
            final,
            attempts=len(replies),
            drafts=[asdict(reply) for reply in replies],
            findings_left=left,
        ),
    ]


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--model", help="an OpenRouter model id, for example one ending in :free")
    p.add_argument("--suite", default="basic", choices=sorted(SUITES), help="which kit")
    p.add_argument(
        "--conditions",
        default=None,
        help="comma-separated; default dump,grep,brief, and checked on the hard suite",
    )
    p.add_argument("--out", default="governed-context-results", help="directory for results")
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY, help="seconds between calls")
    p.add_argument("--max-calls", type=int, default=DEFAULT_MAX_CALLS)
    p.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help="the most a model may write per answer, thinking included",
    )
    p.add_argument("--dry-run", action="store_true", help="print context sizes; no network")
    return p


if __name__ == "__main__":
    sys.exit(run(parser().parse_args()))
