"""The stated-status benchmark: its labels, and that its README says what was measured."""

from __future__ import annotations

import json
import re

import pytest

from benchmarks.stated_status import measure

README = (measure.HERE / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "status, truth",
    [
        ("**Implemented (Swift 5.1)**", True),
        ("\u2705 Accepted", True),
        ("[ADOPTED](/README.md#adopted)", True),
        ("Final", True),
        ("Final Comment Period", False),
        ("**Active review (March 3...12, 2026)**", False),
        ("\u231b\ufe0f Superseded by [7](7.md)", False),
        ("[STALLED](/README.md#stalled)", False),
        ("[Revision 0] Draft", False),
        ("Draft <!-- Acceptable values: Draft, Approved -->", False),
        # A template, a word that depends on the project, and no status at all.
        ("<Draft | Last Call | Accepted | Final>", None),
        ("[proposed | accepted]", None),
        ("implementable", None),
        ("Codes", None),
        ("", None),
    ],
)
def test_the_label_comes_from_the_authors_words(status, truth):
    assert measure.in_force(status) is truth


def test_where_a_status_is_looked_for():
    assert measure.stated("---\nstatus: draft\n---\n# A\n") == ("draft", "")
    assert measure.stated("# A\n\n## Status\n\nAccepted\n") == (None, "Accepted")
    assert measure.stated("```\nABC: 1\nStatus: Final\n```\n") == (None, "Final")


def test_every_project_is_one_commit():
    projects = json.loads(measure.PROJECTS.read_text(encoding="utf-8"))
    assert len({project["repo"] for project in projects}) == len(projects)
    assert all(re.fullmatch(r"[0-9a-f]{40}", project["commit"]) for project in projects)
    assert f"names {len(projects)} public repositories" in README


def test_the_readme_has_the_committed_results():
    results = json.loads(measure.RESULTS.read_text(encoding="utf-8"))
    rounds = list(results.values())
    row = [f"{r.get('verilore: served wrongly', 0)}" for r in rounds]
    assert f"| Verilore | {' | '.join(row)} |" in README
    row = [f"{r['frontmatter filter: served wrongly']} of {r['not in force']}" for r in rounds]
    assert f"| a filter on the frontmatter | {' | '.join(row)} |" in README
    for way, name in (("word search", 8), ("longer word search", 17)):
        row = [f"{r[f'{way}: served wrongly']}" for r in rounds]
        assert re.search(
            rf"\| a search for {name} words[^|]*\| {re.escape(' | '.join(row))} \|", README
        )
    held = [
        sum(r.get(f"{way}: held back wrongly", 0) for r in rounds)
        for way in ("verilore", "word search", "longer word search")
    ]
    total = sum(r["in force"] for r in rounds)
    said = (
        f"Of {total:,} documents in force, Verilore holds back {held[0]} and the two word searches"
    )
    assert f"{said} {held[1]} and {held[2]}." in re.sub(r"\s+", " ", README)
