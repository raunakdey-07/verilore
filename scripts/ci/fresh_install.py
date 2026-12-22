"""Install Verilore the way a new user does, and act when that stops working.

Verilore's dependencies are ranges, so a release of one of them can break every
new install while nothing in this repository changes. tokenizers 1.0.0 did that
on 2026-12-15: CI had last run three days before and stayed green.

`.github/workflows/fresh-install.yml` runs this once a day. It installs the
published release and this checkout into empty environments, with the newest
version of everything, and runs the first commands of the quickstart. When the
checkout fails, it finds the dependency responsible:

1. install as of earlier days until the commands pass;
2. put each package that changed since then back to its old version, one at a
   time, and keep the one that makes the newest install pass;
3. if Verilore declares that package, cap it below the version that broke it,
   and run the commands again on the result.

It writes what it found to `--out`. `--publish REPORT` is a second run that
installs nothing: it reads that file and reports through `gh`, with an issue,
and for a fix that passed a pull request that closes it. They are apart because
the first runs packages released hours ago, which must not see a token that can
write to this repository. Nothing is ever merged.

Exit 0: both installs work. Exit 1: one does not. The check needs uv, and
PostgreSQL with pgvector at DATABASE_URL; publishing needs git and gh.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
PYTHON = "3.13"
LABEL = "fresh-install"
RELEASE_ISSUE = "The published release does not work on a fresh install"
UNKNOWN_ISSUE = "A fresh install of main does not work"
#: How far back to look for a day the install worked.
DAYS_BACK = (1, 2, 4, 8, 16, 32, 64)
#: Files that declare what Verilore needs. All of them get the same cap.
MANIFESTS = ("pyproject.toml", "requirements.txt", "requirements-runtime.txt")


@dataclass
class Result:
    ok: bool
    step: str = ""
    output: str = ""
    versions: dict[str, str] = field(default_factory=dict)


def _run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(
        command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs
    )


def try_install(
    source: str, *, before: datetime | None = None, pins: dict[str, str] | None = None
) -> Result:
    """Install `source` into an empty environment and run the first commands."""
    with tempfile.TemporaryDirectory(prefix="fresh-install-") as folder:
        work = Path(folder)
        venv = work / "venv"
        made = _run(["uv", "venv", "--quiet", "--python", PYTHON, str(venv)])
        if made.returncode:
            return Result(False, "uv venv", made.stdout)
        install = ["uv", "pip", "install", "--quiet", "--python", str(venv), source]
        install += [f"{name}=={version}" for name, version in (pins or {}).items()]
        if before is not None:
            install += ["--exclude-newer", before.strftime("%Y-%m-%dT%H:%M:%SZ")]
        done = _run(install)
        if done.returncode:
            return Result(False, "install", done.stdout)
        listed = _run(["uv", "pip", "list", "--quiet", "--format", "json", "--python", str(venv)])
        versions = {p["name"]: p["version"] for p in json.loads(listed.stdout)}

        kit = work / "kit"
        kit.mkdir()
        (kit / "datastore.md").write_text(
            "# Datastore\n\n- The primary datastore is PostgreSQL 16.\n", encoding="utf-8"
        )
        (work / "home").mkdir()
        env = {
            **os.environ,
            "HOME": str(work / "home"),
            "HF_HOME": os.environ.get("HF_HOME", str(Path.home() / ".cache" / "huggingface")),
            # In this process, so a failure is this install's and not a warm runtime's.
            "VERILORE_RUNTIME": "0",
        }
        env.pop("VERILORE_LEXICAL", None)
        corpus = f"fresh-install-{uuid4().hex[:8]}"
        verilore = str(venv / "bin" / "verilore")
        question = "What is the primary datastore?"
        steps: list[tuple[list[str], str]] = [
            ([verilore, "init", "--database-url", os.environ["DATABASE_URL"]], ""),
            ([verilore, "ingest-repo", str(kit), "--corpus", corpus], ""),
            ([verilore, "recall", question, "--corpus", corpus], "PostgreSQL 16"),
            ([str(venv / "bin" / "verilore-mcp"), "--help"], ""),
        ]
        for command, expected in steps:
            ran = _run(command, env=env, cwd=work, timeout=600)
            step = " ".join([Path(command[0]).name, *command[1:2]])
            # A model that cannot load falls back to matching words, and says so.
            if ran.returncode or expected not in ran.stdout or "could not be loaded" in ran.stdout:
                return Result(False, step, ran.stdout, versions)
        return Result(True, versions=versions)


def try_twice(source: str) -> Result:
    """One retry, so a network hiccup is not reported as a broken release."""
    first = try_install(source)
    if first.ok:
        return first
    time.sleep(30)
    return try_install(source)


def last_good(source: str, now: datetime) -> tuple[Result, datetime] | None:
    """The newest day, to the day, on which an install of `source` works."""
    failed = 0
    for days in DAYS_BACK:
        good = try_install(source, before=now - timedelta(days=days))
        if good.ok:
            break
        failed = days
    else:
        return None
    while days - failed > 1:
        middle = (days + failed) // 2
        result = try_install(source, before=now - timedelta(days=middle))
        if result.ok:
            days, good = middle, result
        else:
            failed = middle
    return good, now - timedelta(days=days)


def changed(good: dict[str, str], bad: dict[str, str]) -> list[tuple[str, str, str]]:
    """`(name, old, new)` for each package in both installs at another version."""
    return [
        (name, good[name], bad[name])
        for name in sorted(good.keys() & bad.keys())
        if name != "verilore" and good[name] != bad[name]
    ]


def upper_bound(old: str, new: str) -> str:
    """What to stay below: the new major, or the exact version within one major."""
    major = new.split(".")[0]
    return major if major != old.split(".")[0] else new


def _declares(name: str) -> re.Pattern[str]:
    spelled = re.sub(r"[-_.]+", "[-_.]+", name)
    return re.compile(rf'^(\s*"?{spelled}(?:\[[^\]]*\])?)([<>=!~][^"\n]*)("?,?)$', re.I | re.M)


def add_cap(root: Path, name: str, old: str, new: str, day: str) -> list[Path]:
    """Cap `name` wherever this repository declares it. Returns the files changed."""
    bound = upper_bound(old, new)
    pattern = _declares(name)
    touched = []
    for relative in MANIFESTS:
        path = root / relative
        text = path.read_text(encoding="utf-8")

        def cap(match: re.Match[str]) -> str:
            head, spec, tail = match.groups()
            indent = head[: len(head) - len(head.lstrip())]
            kept = ",".join(part for part in spec.split(",") if not part.strip().startswith("<"))
            why = f"# Below {bound}: {name} {new} broke a fresh install (found {day})."
            return f"{indent}{why}\n{head}{kept},<{bound}{tail}"

        updated = pattern.sub(cap, text)
        if updated != text:
            path.write_text(updated, encoding="utf-8")
            touched.append(path)
    return touched


def find_culprit(source: str, bad: Result, good: Result) -> tuple[str, str, str] | None:
    moved = changed(good.versions, bad.versions)
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    # What Verilore declares first: it is what Verilore calls.
    moved.sort(key=lambda change: _declares(change[0]).search(text) is None)
    for name, old, new in moved:
        print(f"  trying {name} {old} in place of {new}", flush=True)
        if try_install(source, pins={name: old}).ok:
            return name, old, new
    return None


def _tail(output: str, lines: int = 25) -> str:
    return "\n".join(output.strip().splitlines()[-lines:])


def _gh(*arguments: str) -> str:
    done = subprocess.run(["gh", *arguments], text=True, capture_output=True, cwd=ROOT)
    if done.returncode:
        raise SystemExit(f"gh {' '.join(arguments[:2])} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def _git(*arguments: str) -> None:
    subprocess.run(["git", *arguments], check=True, cwd=ROOT)


def _open_issues() -> dict[str, int]:
    fields = ("--state", "open", "--label", LABEL, "--limit", "100", "--json", "number,title")
    return {issue["title"]: issue["number"] for issue in json.loads(_gh("issue", "list", *fields))}


def _ensure_issue(title: str, body: str) -> int:
    """The open issue with this title, opened if there is none. One per problem."""
    existing = _open_issues().get(title)
    if existing:
        return existing
    url = _gh("issue", "create", "--title", title, "--label", LABEL, "--body", body)
    return int(url.rsplit("/", 1)[1])


def publish(report: dict) -> None:
    _gh("label", "create", LABEL, "--color", "B60205", "--force")
    published, main = report["published"], report["main"]
    culprit, fixed = report.get("culprit"), report.get("fixed")

    if main["ok"]:
        for title, number in _open_issues().items():
            if title == UNKNOWN_ISSUE or (title == RELEASE_ISSUE and published["ok"]):
                _gh("issue", "close", str(number), "--comment", "A fresh install works again.")
        if not published["ok"]:
            _ensure_issue(
                RELEASE_ISSUE,
                f"`uv tool install verilore` installs, then `{published['step']}` fails. "
                "`main` works, so publishing a release fixes it.\n\n"
                f"```text\n{published['output']}\n```\n",
            )
        return

    if not culprit:
        moved = "\n".join(f"- {n} {a} → {b}" for n, a, b in report.get("changed", []))
        _ensure_issue(
            UNKNOWN_ISSUE,
            f"`{main['step']}` fails on a fresh install of `main`, and putting back one "
            "dependency at a time did not fix it.\n\n"
            f"```text\n{main['output']}\n```\n\n"
            + (
                f"Changed since it last worked ({report['worked_on']}):\n\n{moved}\n"
                if moved
                else ""
            ),
        )
        return

    name, old, new = culprit
    broken = "" if published["ok"] else " The published release is broken the same way."
    number = _ensure_issue(
        f"{name} {new} breaks a fresh install",
        f"## Problem\n\n`{main['step']}` fails on a fresh install since {name} {new}. "
        f"It works with {name} {old}.{broken}\n\n```text\n{main['output']}\n```\n\n"
        f"## Acceptance criteria\n\n- [ ] A fresh install of `main` passes "
        f"`scripts/ci/fresh_install.py`.\n- [ ] Support for {name} {new} is a separate issue.\n",
    )
    if not fixed:
        return
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name + new):
        raise SystemExit(f"not a package and a version: {name!r} {new!r}")
    branch = f"fix/cap-{name}-{new}"
    if json.loads(_gh("pr", "list", "--head", branch, "--state", "open", "--json", "number")):
        return
    title = f"deps: keep {name} below {upper_bound(old, new)}"
    _git("switch", "--force-create", branch)
    _git("add", *(str(path) for path in add_cap(ROOT, name, old, new, report["found_on"])))
    _git("commit", "--message", title)
    _git("push", "--force", "origin", branch)
    release = (
        ""
        if published["ok"]
        else "\nThe published release stays broken until the next one is out.\n"
    )
    _gh(
        "pr", "create", "--head", branch, "--base", "main", "--title", title, "--label", LABEL,
        "--body",
        f"Closes #{number}\n\n{name} {new} breaks a fresh install; {old} does not. This caps "
        f"{name} below {upper_bound(old, new)}.\n\n## Evidence\n\n"
        "| install of `main` | result |\n|---|---|\n"
        f"| newest of everything | `{main['step']}` fails |\n"
        f"| the same, with {name} {old} | passes |\n"
        f"| with this change | passes |\n{release}\n"
        'Press "Approve workflows to run" to start CI, then review and merge.',
    )  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, help="write what was found here, as JSON")
    parser.add_argument("--publish", type=Path, metavar="REPORT", help="report what --out wrote")
    arguments = parser.parse_args()
    if arguments.publish:
        publish(json.loads(arguments.publish.read_text(encoding="utf-8")))
        return 0

    now = datetime.now(timezone.utc)
    results = {"published": try_twice("verilore"), "main": try_twice(str(ROOT))}
    report: dict = {
        where: {"ok": r.ok, "step": r.step, "output": _tail(r.output)}
        for where, r in results.items()
    }
    report["found_on"] = f"{now:%Y-%m-%d}"
    for where, r in results.items():
        print(f"{where}: {'works' if r.ok else f'FAILS at {r.step}'}", flush=True)

    bad = results["main"]
    if not bad.ok:
        print("looking for the last day it worked", flush=True)
        found = last_good(str(ROOT), now)
        if found:
            good, day = found
            report["worked_on"] = f"{day:%Y-%m-%d}"
            report["changed"] = changed(good.versions, bad.versions)
            print(f"  worked on {day:%Y-%m-%d}; {len(report['changed'])} packages changed since")
            culprit = find_culprit(str(ROOT), bad, good)
            if culprit:
                report["culprit"] = culprit
                print("culprit: {0} {2} ({1} works)".format(*culprit), flush=True)
                files = add_cap(ROOT, *culprit, report["found_on"])
                if files and try_install(str(ROOT)).ok:
                    report["fixed"] = [str(path.relative_to(ROOT)) for path in files]
                    print(f"fixed and checked: {', '.join(report['fixed'])}", flush=True)

    if arguments.out:
        arguments.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if all(r.ok for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
