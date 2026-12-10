"""A sync reads only files inside the folder it was given, and a first sync never races.

The folder is resolved and checked against `VERILORE_INGEST_ROOTS` before the
walk, but the files the walk finds were not: a file in the folder that is a link
to `/etc/passwd` was read, stored and searchable, with the roots set. These
prove every file and every sidecar is resolved before it is read.

Two first syncs into a new corpus could also fail one of them with "already
exists": the name was checked, then inserted, with a gap between. The race is
made deterministic here by letting the corpus appear inside that gap.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from verilore.api.services import corpora
from verilore.api.services.ingestion import _sidecar_metadata

needs_db = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")

APPROVED = "---\nstatus: approved\n---\n# Facts\n\n"


@pytest.fixture
def kit(tmp_path, monkeypatch):
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "real.md").write_text(APPROVED + "- The Pro plan costs 29 euros a month.\n")
    monkeypatch.setenv("VERILORE_INGEST_ROOTS", str(folder))
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return folder


def _corpus():
    from verilore import Verilore

    return Verilore(f"links-{uuid4().hex[:12]}")


@needs_db
def test_a_file_link_out_of_the_folder_is_not_read(kit, tmp_path):
    secret = tmp_path / "secret.md"
    secret.write_text(APPROVED + "- The vault code is 4921.\n")
    (kit / "leak.md").symlink_to(secret)

    summary = _corpus().sync(str(kit))

    assert "leak.md: link_leaves_folder" in summary.warnings, summary.warnings
    assert any(
        "leak.md: not read: it is a link to a file outside the folder" in line
        for line in summary.errors
    ), summary.errors
    assert summary.claim_count == 1, "only real.md may contribute memory"
    assert summary.failed == 0


@needs_db
def test_a_link_into_an_allowed_root_is_read_and_one_outside_every_root_is_not(
    kit, tmp_path, monkeypatch
):
    """A kit may link a shared file in on purpose, if the operator allowed where it lives."""
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "legal.md").write_text(APPROVED + "- Prices include GST.\n")
    secret = tmp_path / "secret.md"
    secret.write_text(APPROVED + "- The vault code is 4921.\n")
    (kit / "legal.md").symlink_to(shared / "legal.md")
    (kit / "leak.md").symlink_to(secret)
    monkeypatch.setenv("VERILORE_INGEST_ROOTS", os.pathsep.join([str(kit), str(shared)]))

    summary = _corpus().sync(str(kit))

    assert "legal.md: link_leaves_folder" not in summary.warnings, summary.warnings
    assert "leak.md: link_leaves_folder" in summary.warnings, summary.warnings
    assert any(
        "leak.md: not read:" in line and "VERILORE_INGEST_ROOTS" in line for line in summary.errors
    ), summary.errors
    assert summary.claim_count == 2, "real.md and the shared legal.md, never the secret"


@needs_db
def test_a_link_that_stays_in_the_folder_is_read(kit):
    (kit / "sub").mkdir()
    (kit / "sub" / "plans.md").write_text(APPROVED + "- The Team plan costs 79 euros a month.\n")
    (kit / "alias.md").symlink_to(kit / "sub" / "plans.md")

    summary = _corpus().sync(str(kit))

    assert not [w for w in summary.warnings if "link_leaves_folder" in w], summary.warnings
    assert summary.failed == 0


def test_a_sidecar_link_out_of_the_folder_is_refused(tmp_path):
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "guide.pdf").write_bytes(b"%PDF-1.4\n")
    outside = tmp_path / "elsewhere.yaml"
    outside.write_text("status: approved\n")
    (folder / "guide.pdf.yaml").symlink_to(outside)

    with pytest.raises(ValueError, match="link to a file outside the folder; copy the file in"):
        _sidecar_metadata(folder / "guide.pdf", folder.resolve())
    # Without a folder to stay inside (a single file named directly), nothing changes.
    assert _sidecar_metadata(folder / "guide.pdf") == {"status": "approved"}


def test_a_sidecar_inside_the_folder_is_read(tmp_path):
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "guide.pdf").write_bytes(b"%PDF-1.4\n")
    (folder / "guide.pdf.yaml").write_text("status: approved\n")

    assert _sidecar_metadata(folder / "guide.pdf", folder.resolve()) == {"status": "approved"}


@needs_db
def test_a_corpus_created_by_another_session_mid_check_is_not_an_error(monkeypatch):
    from verilore import Verilore

    name = f"race-{uuid4().hex[:12]}"
    Verilore(name)  # the other session: the corpus now exists

    real = corpora.get_corpus_by_name
    looks = {"count": 0}

    async def not_yet_visible_once(db, corpus_name, **kwargs):
        # The first look happens before the other session's insert is visible,
        # exactly as in the race; every later look sees the database as it is.
        looks["count"] += 1
        if looks["count"] == 1:
            return None
        return await real(db, corpus_name, **kwargs)

    monkeypatch.setattr(corpora, "get_corpus_by_name", not_yet_visible_once)
    monkeypatch.setenv("VERILORE_RUNTIME", "0")

    Verilore(name)  # raised "corpus '...' already exists" before the fix

    assert looks["count"] >= 2
