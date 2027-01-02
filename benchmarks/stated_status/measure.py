"""Which documents are in force, by the status their own authors gave them.

    python -m benchmarks.stated_status.measure --projects DIR            # fetch and score
    python -m benchmarks.stated_status.measure --projects DIR --write    # and results.json

`projects.json` names public repositories and the commit of each. `stated` finds the status a
document's author wrote, `in_force` says by its words alone whether that means "in force", and
four ways of deciding what to serve are scored against it:

* a filter on the `status:` in the frontmatter, as a vector store's metadata filter is;
* a word search over whatever status the document has, which is a few lines of script: with
  the 8 words of round 1, and with 17 that were chosen after reading more projects;
* Verilore: `parse_markdown`, `with_stated_status` and `document_state`, as a sync runs them.

`stated` and `in_force` share no code with Verilore. A status that means neither, or whose
meaning depends on the project ("Implementable", "Moved"), is left out and counted.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
PROJECTS = HERE / "projects.json"
RESULTS = HERE / "results.json"

_FRONT = re.compile(r"\A---\n(.*?)\n---", re.S)
_FRONT_STATUS = re.compile(r"^(?:status|state)\s*:\s*(.+)$", re.I | re.M)
_HEADING = re.compile(r"^#{1,3}\s*status\s*:?\s*(.*)$", re.I | re.M)
_LINE = re.compile(r"^\s*[*\-]?\s*\**status\**\s*:\**\s*(\S.*)$", re.I | re.M)

#: Neither: a template's list of choices, a word whose meaning depends on the project, or a
#: line that only looks like a status ("Status: 404", a field of an API).
_NEITHER = re.compile(
    r"complete$|demonstrated|informational|planning|discovery|todo|not implemented|"
    r"partially implemented$|implementing|implementable|memorandum|moved|open\b|reserved|"
    r"provisional\*?\*?\s*\||draft, review|proposed, accepted|proposed \||managed\||"
    r"enabled ?[|,]|removed|all tests|test validation|healthy|request|this design|codes|"
    r"sub-resource|for prototyping|a decision may|an architecture decision|the |this is the|"
    r"messages /|represents|status$|build|an optional|enrollment|superseded by$|eventdel|"
    r"nodedis|reporting|see-also|phases|idea\*|number|quo\b|of this|consequences|on\W|es\b|"
    r"res\.|[<{#.\[|]",
    re.I,
)
_IN_FORCE = re.compile(
    r"accepted|approved|adopted|agreed|final(?! comment)|implemented|implmented|living|"
    r"released|partially implemented|active(?!\s+review)|activated|standard$|decided|enabled|"
    r"deployed|continuous|documented existing|completed$|this bep is already|done\b",
    re.I,
)
_NOT_IN_FORCE = re.compile(
    r"draft|review|in review|peer review|last call|final comment|stagnant|stalled|idle|"
    r"withdrawn|proposed|proposal|provisional|experimental|idea|new$|candidate|pending|"
    r"inactive|defunct|speculative|deprecated|obsolete|retired|revoked|cancell?ed|"
    r"in[ -](?:development|progress)|incomplete|on hold|replaced|deferred|rejected|declined|"
    r"abandoned|reverted|super[cs]eded|returned|expired|active review|previewing|"
    r"decision proposed|this bep is (?:under|a draft)|\[?revision|the team decided not",
    re.I,
)
_SCRIPT = re.compile(
    r"supersed|deprecat|reject|draft|propos|abandon|withdrawn|obsolete", re.IGNORECASE
)
_LONGER_SCRIPT = re.compile(
    r"super[sc]ed|deprecat|reject|draft|propos|abandon|withdrawn|obsolete|review|pending|"
    r"retired|replaced|cancel|defer|declined|hold|wip",
    re.IGNORECASE,
)


def stated(text: str) -> tuple[str | None, str]:
    """The status in the frontmatter, and the one in the first part of the text."""
    front = _FRONT.match(text)
    found = _FRONT_STATUS.search(front[1]) if front else None
    body = (text[front.end() :] if front else text)[:5000]
    said, heading = "", _HEADING.search(body)
    if heading:
        after = (line.strip() for line in body[heading.end() :].splitlines())
        said = heading[1].strip() or next((line for line in after if line), "")
    else:
        line = _LINE.search(body)
        said = line[1].strip() if line else ""
    return (found[1].strip() if found else None), said[:200]


def in_force(status: str) -> bool | None:
    """Whether a status says "in force", by its first words. None when it says neither."""
    status = re.sub(r"<!--.*", "", status)
    status = re.sub(r"^\[([^\]|]*)\]\([^)]*\)", r"\1", status.strip())
    status = re.sub(r"^[^\w<\[{]+", "", status).strip()
    status = re.sub(r"^status:\W*", "", status, flags=re.I)
    if re.match(r"\[revision", status, re.I):
        return False
    if not status or _NEITHER.match(status):
        return None
    if _IN_FORCE.match(status):
        return True
    return False if _NOT_IN_FORCE.match(status) else None


def served(text: str) -> bool:
    from verilore.api.services import markdown_claims
    from verilore.api.services.parser import parse_markdown

    metadata, body, *_ = parse_markdown(text)
    return markdown_claims.document_state(markdown_claims.with_stated_status(metadata, body))[
        0
    ] == ("approved")


def fetch(project: dict, root: Path) -> Path:
    """The project at its commit, with only the folders that are read."""
    folder = root / project["repo"].replace("/", "_")

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)

    if not folder.exists():
        folder.mkdir(parents=True)
        git("init", "-q")
        git("remote", "add", "origin", f"https://github.com/{project['repo']}")
        if project["folders"]:
            git("sparse-checkout", "set", *project["folders"])
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", project["commit"])
        git("checkout", "-q", "FETCH_HEAD")
    return folder


def score(root: Path, projects: list[dict], missed: list[str] | None = None) -> dict:
    out: dict = {}
    for project in projects:
        folder = fetch(project, root)
        count = out.setdefault(f"round {project['round']}", Counter())
        for path in sorted(folder.rglob("*.md")):
            if ".git" in path.relative_to(folder).parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            front, said = stated(text)
            if not (front or said):
                continue
            truth = in_force(front or said)
            if truth is None:
                count["left out"] += 1
                continue
            count["in force" if truth else "not in force"] += 1
            ways = {
                "frontmatter filter": not _SCRIPT.search(front or ""),
                "word search": not _SCRIPT.search((front or said)[:80]),
                "longer word search": not _LONGER_SCRIPT.search((front or said)[:80]),
                "verilore": served(text),
            }
            for way, serves in ways.items():
                if serves != truth:
                    count[f"{way}: {'held back' if truth else 'served'} wrongly"] += 1
            if missed is not None and ways["verilore"] != truth:
                missed.append(f"{project['repo']}/{path.relative_to(folder)}: {front or said}")
    return {name: dict(sorted(count.items())) for name, count in out.items()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--projects", type=Path, required=True, help="where to keep the clones")
    parser.add_argument("--missed", action="store_true", help="name what Verilore got wrong")
    parser.add_argument("--write", action="store_true", help="write results.json")
    args = parser.parse_args()
    missed: list[str] = []
    result = score(args.projects, json.loads(PROJECTS.read_text(encoding="utf-8")), missed)
    print(json.dumps(result, indent=1))
    if args.missed:
        print("\n".join(missed))
    if args.write:
        RESULTS.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
