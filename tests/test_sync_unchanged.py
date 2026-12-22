"""A sync that finds nothing new repeats the last report, and never misses a change.

The first unchanged sync takes the full path and records what it answered. Each
test here takes a folder to that point, changes one thing the answer depends on,
and looks at which files were read again.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import event, text

from verilore import Verilore
from verilore.api import runtime
from verilore.api.services import sync_record
from verilore.api.services.db import session_scope
from verilore.api.services.ingestion import IngestionService

FILES = {
    "adr/0001.md": "# Queue\n\n## Decision\n\nJobs run on RabbitMQ.\n",
    "pricing.md": "---\nstatus: approved\n---\n# Pricing\n\n- Team costs $20 a month.\n",
    "notes.md": "# Notes\n\nNothing decided here yet, we only talked about it for a while.\n",
    "broken.md": "---\ntitle: a: b\nclaims:\n  - key: x\n---\n# Broken\n\n- One line.\n",
}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    for name, body in FILES.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(body, encoding="utf-8")
    return tmp_path


CORPUS = f"unchanged-{uuid.uuid4().hex[:8]}"


def _run(statement: str) -> None:
    async def go():
        async with session_scope() as db, db.begin():
            await db.execute(text(statement), {"n": CORPUS})

    asyncio.run(go())


@pytest.fixture
def client(folder):
    yield Verilore(CORPUS)
    _run("SELECT mindpalace_erase_corpus(id) FROM corpora WHERE name = :n")


@pytest.fixture
def read(monkeypatch):
    """The files that took the full path."""
    paths: list[str] = []
    full = IngestionService._ingest_content

    async def spy(self, db, content, path, *args, **kwargs):
        paths.append(path)
        return await full(self, db, content, path, *args, **kwargs)

    monkeypatch.setattr(IngestionService, "_ingest_content", spy)
    return paths


def _report(summary) -> dict:
    return {k: v for k, v in vars(summary).items() if k != "duration_ms"}


def _settled(client, folder, read) -> dict:
    client.sync(str(folder))
    full = _report(client.sync(str(folder)))
    read.clear()
    return full


def test_the_second_unchanged_sync_reads_no_file_and_reports_the_same(client, folder, read):
    full = _settled(client, folder, read)
    again = _report(client.sync(str(folder)))
    assert read == []
    assert again == full
    assert again["unchanged"] == len(FILES)
    assert again["warnings"], "a broken file must still be reported"


def test_the_number_of_queries_does_not_grow_with_the_files(client, folder, read):
    from sqlalchemy.engine import Engine

    def count() -> int:
        seen = []
        listener = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(Engine, "before_cursor_execute", listener)
        try:
            client.sync(str(folder))
        finally:
            event.remove(Engine, "before_cursor_execute", listener)
        return len(seen)

    _settled(client, folder, read)
    few = count()
    for i in range(12):
        (folder / f"more-{i}.md").write_text(f"# More {i}\n\n- Item {i} is blue.\n")
    _settled(client, folder, read)
    assert count() == few


def test_an_edited_file_is_read_and_the_others_are_not(client, folder, read):
    _settled(client, folder, read)
    (folder / "pricing.md").write_text(FILES["pricing.md"].replace("$20", "$25"))
    summary = client.sync(str(folder))
    assert read == ["pricing.md"]
    assert (summary.changed, summary.unchanged) == (1, len(FILES) - 1)


def test_an_upgrade_reads_every_file(client, folder, read, monkeypatch):
    _settled(client, folder, read)
    monkeypatch.setattr(runtime, "build_hash", lambda: "another version")
    client.sync(str(folder))
    assert sorted(read) == sorted(FILES)


def test_the_default_state_changing_reads_every_file(client, folder, read, monkeypatch):
    _settled(client, folder, read)
    monkeypatch.setenv("VERILORE_DEFAULT_STATE", "draft")
    client.sync(str(folder))
    assert sorted(read) == sorted(FILES)


def test_the_last_approved_file_changing_reads_every_file(client, folder, read):
    """`status: approved` in one file decides what the unmarked files are."""
    _settled(client, folder, read)
    (folder / "pricing.md").write_text(FILES["pricing.md"].replace("status: approved\n", ""))
    summary = client.sync(str(folder))
    assert sorted(read) == sorted(FILES)
    assert "adr/0001.md" in summary.promoted


def test_a_newer_version_reads_the_file_though_its_record_matches(client, folder, read):
    _settled(client, folder, read)
    (folder / "pricing.md").write_text(FILES["pricing.md"].replace("$20", "$99"))
    client.sync(str(folder))
    read.clear()
    (folder / "pricing.md").write_text(FILES["pricing.md"])
    client.sync(str(folder))
    assert read == ["pricing.md"]
    assert "$20" in client.memory.brief().text and "$99" not in client.memory.brief().text


def test_a_missing_live_document_reads_the_file(client, folder, read):
    _settled(client, folder, read)
    _run(
        "DELETE FROM documents WHERE path = 'adr/0001.md' "
        "AND corpus_id = (SELECT id FROM corpora WHERE name = :n)"
    )
    client.sync(str(folder))
    assert read == ["adr/0001.md"]


def test_a_file_removed_and_put_back_is_read(client, folder, read):
    _settled(client, folder, read)
    (folder / "adr/0001.md").unlink()
    assert client.sync(str(folder)).deleted == 1
    (folder / "adr/0001.md").write_text(FILES["adr/0001.md"])
    client.sync(str(folder))
    assert read == ["adr/0001.md"]


def test_a_database_without_the_columns_still_syncs(client, folder, read, monkeypatch):
    _settled(client, folder, read)

    async def not_migrated(db, corpus_id):
        return None

    async def refuse(*args):
        raise AssertionError("nothing to write to")

    monkeypatch.setattr(sync_record, "load", not_migrated)
    monkeypatch.setattr(sync_record, "save", refuse)
    assert client.sync(str(folder)).unchanged == len(FILES)
    assert sorted(read) == sorted(FILES)
