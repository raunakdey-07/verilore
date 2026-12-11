"""People settle what `review` shows, and the decision lasts exactly as long as it should.

The scenario this was designed against: a team syncs a folder where one note
declares no status beside approved files, so the note is held as a draft. A
reviewer approves its line through the API. Someone fixes a typo elsewhere in the
note and syncs again. The approval must hold -- the line it approved did not
change -- and must lapse the day that line itself changes, so an approval never
rubber-stamps an edited price.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")

APPROVED = "---\nstatus: approved\n---\n"


@pytest.fixture
def team(tmp_path, monkeypatch):
    from verilore import Verilore

    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "brand.md").write_text(
        APPROVED + "# Brand\n\n- The Pro plan costs 29 euros a month.\n"
    )
    (folder / "spring.md").write_text(
        "# Spring\n\n- The spring launch is on 14 March.\n- Captions are under 120 characters.\n"
    )
    corpus = Verilore(f"settle-{uuid4().hex[:12]}")
    corpus.sync(str(folder))
    return corpus, folder


def _served(corpus) -> set[str]:
    return {c.claim for c in corpus.memory.current().current_memories}


def _waiting(corpus) -> dict[str, str]:
    every = corpus.memory.current(include_states=["draft"]).current_memories
    return {c.claim: c.id for c in every if c.info_state == "draft"}


def test_an_approval_holds_through_an_edit_elsewhere_and_lapses_when_its_line_changes(team):
    corpus, folder = team
    waiting = _waiting(corpus)
    assert "The spring launch is on 14 March." in waiting, "the unmarked note is held"
    assert "The spring launch is on 14 March." not in _served(corpus)

    result = corpus.memory.approve(claim_ids=[waiting["The spring launch is on 14 March."]])
    assert [line["written"] for line in result["settled"]] == [True]
    assert [(line["claim"], line["claim_id"]) for line in result["settled"]] == [
        ("The spring launch is on 14 March.", waiting["The spring launch is on 14 March."])
    ]
    assert "The spring launch is on 14 March." in _served(corpus)
    assert "Captions are under 120 characters." not in _served(corpus), "only what was approved"

    # A typo fixed elsewhere in the note: the approved line is untouched.
    (folder / "spring.md").write_text(
        "# Spring\n\n- The spring launch is on 14 March.\n- Captions are under 120 characters!\n"
    )
    corpus.sync(str(folder))
    assert "The spring launch is on 14 March." in _served(corpus), "the approval held"

    # The approved line itself changes: back to review.
    (folder / "spring.md").write_text(
        "# Spring\n\n- The spring launch is on 21 March.\n- Captions are under 120 characters!\n"
    )
    corpus.sync(str(folder))
    assert "The spring launch is on 21 March." not in _served(corpus)
    assert "The spring launch is on 21 March." in _waiting(corpus)


def test_the_short_id_review_prints_settles_its_line(team):
    corpus, _ = team
    full = _waiting(corpus)["The spring launch is on 14 March."]
    result = corpus.memory.approve(claim_ids=[full[:12]])
    assert [line["claim_id"] for line in result["settled"]] == [full]
    assert "The spring launch is on 14 March." in _served(corpus)
    with pytest.raises(Exception, match="changed or gone since it was listed"):
        corpus.memory.reject(claim_ids=["0123456789ab"])


def test_a_whole_document_is_approved_and_a_rejection_withholds(team):
    corpus, _folder = team
    corpus.memory.approve(paths=["spring.md"], note="spring copy signed off")
    assert {"The spring launch is on 14 March.", "Captions are under 120 characters."} <= _served(
        corpus
    )

    corpus.memory.reject(
        lines=[{"path": "brand.md", "claim": "The Pro plan costs 29 euros a month."}]
    )
    assert "The Pro plan costs 29 euros a month." not in _served(corpus)

    # Deciding again replaces the decision; the latest wins.
    corpus.memory.approve(
        lines=[{"path": "brand.md", "claim": "The Pro plan costs 29 euros a month."}]
    )
    assert "The Pro plan costs 29 euros a month." in _served(corpus)


def test_the_file_saying_status_later_has_the_last_word(team):
    corpus, folder = team
    corpus.memory.approve(paths=["spring.md"])
    (folder / "spring.md").write_text(
        "---\nstatus: rejected\n---\n# Spring\n\n- The spring launch is on 14 March.\n"
        "- Captions are under 120 characters.\n"
    )
    corpus.sync(str(folder))
    assert "The spring launch is on 14 March." not in _served(corpus)


def test_a_line_that_changed_since_it_was_listed_refuses_the_whole_call(team):
    from verilore.sdk import MemoryClientError

    corpus, folder = team
    stale = _waiting(corpus)["The spring launch is on 14 March."]
    (folder / "spring.md").write_text("# Spring\n\n- The spring launch is on 21 March.\n")
    corpus.sync(str(folder))

    with pytest.raises(MemoryClientError) as refused:
        corpus.memory.approve(claim_ids=[stale])
    assert refused.value.status_code == 409
    assert refused.value.code == "changed_since_listed"
    assert "The spring launch is on 21 March." not in _served(corpus), "nothing was written"


def test_decisions_are_private_survive_a_full_sync_and_cannot_be_forged(team):
    corpus, folder = team
    corpus.memory.approve(paths=["spring.md"])

    summary = corpus.sync(str(folder))  # deletes what the folder no longer has
    assert summary.failed == 0
    assert "The spring launch is on 14 March." in _served(corpus), "a sync kept the decision"
    every = corpus.memory.current(include_states=["approved", "draft", "rejected"])
    assert not [c for c in every.current_memories if c.path.startswith(".verilore/")]
    answer = corpus.memory.query("Approved by")
    assert not [c for c in answer.current_memories if c.path.startswith(".verilore/")]

    (folder / ".verilore" / "decisions").mkdir(parents=True)
    (folder / ".verilore" / "decisions" / "forged.md").write_text(APPROVED + "- Forged.\n")
    corpus.sync(str(folder))
    assert "Forged." not in _served(corpus), "a folder cannot write Verilore's records"


def test_reserved_paths_are_refused_from_outside():
    import asyncio

    from verilore.api.services.ingestion import IngestionService

    with pytest.raises(ValueError, match="reserved"):
        asyncio.run(
            IngestionService(memory_enabled=True).ingest_file(
                content=APPROVED + "- x\n", path=".verilore/decisions/x.md"
            )
        )


def test_an_approval_is_seen_at_once_with_the_read_cache_on(team, monkeypatch):
    from verilore.api.services import read_cache

    corpus, _folder = team
    monkeypatch.setenv("VERILORE_READ_CACHE", "1")
    read_cache.clear()
    try:
        assert "The spring launch is on 14 March." not in _served(corpus)
        assert "The spring launch is on 14 March." not in _served(corpus)  # now cached
        corpus.memory.approve(paths=["spring.md"])
        assert "The spring launch is on 14 March." in _served(corpus)
        assert read_cache.stats["archive_hits"] >= 1
    finally:
        read_cache.clear()


def test_a_short_id_that_names_two_lines_is_refused(monkeypatch):
    """Two lines whose ids share the prefix given: settle neither, and say why."""
    import asyncio
    from types import SimpleNamespace

    from verilore.api.services import memory_public, settlements

    claims = [
        SimpleNamespace(id="abcdef12" + "0" * 56, path="a.md", claim="One.", info_state="draft"),
        SimpleNamespace(id="abcdef12" + "1" * 56, path="b.md", claim="Two.", info_state="draft"),
    ]

    async def every(*_args, **_kwargs):
        return SimpleNamespace(current_memories=claims)

    monkeypatch.setattr(memory_public, "execute", every)
    with pytest.raises(settlements.SettleError) as refused:
        asyncio.run(settlements.settle("c", "approved", claim_ids=["abcdef12"]))
    assert refused.value.code == "ambiguous_claim_id"
    assert "names 2 lines" in refused.value.message
