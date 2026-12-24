"""Frontmatter the way other tools write it does not cost a document its lines.

A folder somebody already keeps has Hugo's `date: 2026-01-01T10:00:00Z`, Obsidian's
notes with no title, Jekyll's `tags: policy, hr` and an editor's empty `summary:`. Each
failed a schema, and a document that failed was archived with none of its lines in
memory: 13 of 14 ordinary forms, under a warning that named a code.
"""

from __future__ import annotations

import datetime
import uuid

import pytest

from verilore import Verilore
from verilore.api.services.parser import parse_markdown

ORDINARY = {
    "tags as one string": "tags: policy, hr",
    "tags with a number": "tags: [2026, hr]",
    "tags left empty": "tags:",
    "one tag": "tags: 2026",
    "a time in UTC": "date: 2026-01-01T10:00:00Z",
    "a time with an offset": "date: 2026-01-01T10:00:00+05:30",
    "a time without seconds": "date: 2026-01-01 10:00",
    "a date written out": "date: 12 Nov 2026",
    "a date left empty": "date:",
    "a title that is a number": "title: 2027",
    "an empty summary": "summary:",
    "a number where text goes": "competition: 5",
    "fields nobody here knows": "aliases: [Leave]\ncreated: 2026-01-02\ncssclass: wide",
    "nothing else": "",
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"front-{uuid.uuid4().hex[:8]}")


def test_every_ordinary_form_is_read(client, tmp_path):
    for number, (name, fields) in enumerate(ORDINARY.items()):
        text = f"---\nstatus: approved\n{fields}\n---\n\n- Office {number} is open on weekdays.\n"
        (tmp_path / f"{name}.md").write_text(text)
    summary = client.sync(str(tmp_path))
    assert summary.warnings == []
    served = {claim.path for claim in client.memory.current().current_memories}
    assert {f"{name}.md" for name in ORDINARY} - served == set()


def test_a_date_nobody_can_read_is_named_and_the_document_is_still_served(client, tmp_path):
    (tmp_path / "a.md").write_text(
        "---\nstatus: approved\ndate: some time in spring\n---\n\n- The office is in Pune.\n"
    )
    summary = client.sync(str(tmp_path))
    assert summary.warnings == ["a.md: frontmatter_invalid_field"]
    assert [c.claim for c in client.memory.current().current_memories] == ["The office is in Pune."]


@pytest.mark.parametrize(
    "fields,served",
    [
        ("status: [draft]\ntags: hr", False),
        ("state: [approved]", True),
        ("status: draft\ndate: 2026-01-01T10:00:00Z", False),
        ("tags: draft, hr", False),
        # No telling what these say, so nothing of the document is served.
        ("status: {en: draft}", False),
        ("status: [draft, approved]", False),
        ("state: [approved, draft]", False),
        ("status: approved\n  bad: [yaml", False),
    ],
)
def test_what_could_be_a_draft_is_never_served(client, tmp_path, fields, served):
    (tmp_path / "a.md").write_text(f"---\n{fields}\n---\n\n- The office is in Pune.\n")
    client.sync(str(tmp_path))
    assert bool(client.memory.current().current_memories) is served


@pytest.mark.parametrize(
    "written,day",
    [
        ("2026-01-02", datetime.date(2026, 1, 2)),
        ("2026-01-02T23:30:00-05:00", datetime.date(2026, 1, 2)),
        ('"2026/01/02"', datetime.date(2026, 1, 2)),
        ("January 2, 2026", datetime.date(2026, 1, 2)),
    ],
)
def test_a_date_is_the_day_it_names(written, day):
    metadata, _body = parse_markdown(f"---\ntitle: T\ndate: {written}\n---\n\nText.\n")
    assert metadata["date"] == day


def test_frontmatter_that_was_read_before_reads_the_same():
    """A changed key would give every such document a new version on the next sync."""
    text = "---\ntitle: T\ndate:\ntags: [a, b]\nstatus: approved\nowner: {team: hr}\n---\n\nText.\n"
    metadata, _body = parse_markdown(text, path="other.md")
    assert metadata == {
        "title": "T",
        "date": None,
        "tags": ["a", "b"],
        "status": "approved",
        "owner": {"team": "hr"},
    }
