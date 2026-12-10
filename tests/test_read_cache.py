"""The opt-in read cache never serves an answer the database would not.

`VERILORE_READ_CACHE=1` keeps a corpus's archive and claim vectors in a
long-lived process between reads. What makes that safe is the key: the archive is
reloaded whenever the corpus has a new version, or has been erased and created
again under the same name (which gives it the same id). Each case is a read
before and after the change, compared with a read that does not use the cache.
"""

from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from verilore.api.services import read_cache

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")

APPROVED = "---\nstatus: approved\n---\n# Plans\n\n"
#: Every read is pinned to one moment: a response records the moment it was
#: computed for, so two reads at two moments are two different responses.
AT = "2030-01-01T00:00:00+00:00"


@pytest.fixture
def cached(monkeypatch):
    monkeypatch.setenv("VERILORE_READ_CACHE", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    read_cache.clear()
    yield
    read_cache.clear()


def _answer(corpus, question: str) -> str:
    return corpus.memory.query(question, valid_at=AT).canonical_json()


def _lines(corpus) -> list[str]:
    return sorted(c.claim for c in corpus.memory.current(valid_at=AT).current_memories)


def _uncached(corpus, question: str, monkeypatch) -> str:
    monkeypatch.setenv("VERILORE_READ_CACHE", "0")
    try:
        return _answer(corpus, question)
    finally:
        monkeypatch.setenv("VERILORE_READ_CACHE", "1")


def test_a_second_read_is_served_from_the_cache_and_is_the_same(cached, tmp_path, monkeypatch):
    from verilore import Verilore

    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "plans.md").write_text(APPROVED + "- The Pro plan costs 29 euros a month.\n")
    corpus = Verilore(f"cache-{uuid4().hex[:12]}")
    corpus.sync(str(folder))

    first = _answer(corpus, "How much is the Pro plan?")
    second = _answer(corpus, "How much is the Pro plan?")

    assert read_cache.stats["archive_hits"] >= 1, read_cache.stats
    assert first == second == _uncached(corpus, "How much is the Pro plan?", monkeypatch)


def test_a_write_is_seen_by_the_next_read(cached, tmp_path, monkeypatch):
    from verilore import Verilore

    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "plans.md").write_text(APPROVED + "- The Pro plan costs 29 euros a month.\n")
    corpus = Verilore(f"cache-{uuid4().hex[:12]}")
    corpus.sync(str(folder))
    _answer(corpus, "How much is the Pro plan?")

    (folder / "plans.md").write_text(APPROVED + "- The Pro plan costs 39 euros a month.\n")
    corpus.sync(str(folder))
    assert _lines(corpus) == ["The Pro plan costs 39 euros a month."]
    assert _answer(corpus, "How much is the Pro plan?") == _uncached(
        corpus, "How much is the Pro plan?", monkeypatch
    )


def test_a_corpus_erased_and_made_again_is_not_served_from_before(cached, tmp_path):
    from verilore import Verilore
    from verilore.api.services.corpora import delete_corpus
    from verilore.api.services.db import async_engine, session_scope

    name = f"cache-{uuid4().hex[:12]}"
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "plans.md").write_text(APPROVED + "- The Pro plan costs 29 euros a month.\n")
    Verilore(name).sync(str(folder))
    assert _lines(Verilore(name)) == ["The Pro plan costs 29 euros a month."]

    async def erase():
        async with session_scope() as db:
            await delete_corpus(db, name)
        await async_engine.dispose()

    asyncio.run(erase())
    (folder / "plans.md").write_text(APPROVED + "- The Team plan costs 79 euros a month.\n")
    again = Verilore(name)  # the same name, so the same corpus id
    again.sync(str(folder))

    assert _lines(again) == ["The Team plan costs 79 euros a month."]


def test_off_by_default():
    assert not read_cache.enabled() or os.getenv("VERILORE_READ_CACHE") == "1"


def test_cached_vectors_are_served_as_stored_and_score_the_same(cached, tmp_path, monkeypatch):
    """The cache serves its float32 arrays without converting them, and answers the same.

    That an array scores exactly as its list is held in
    tests/test_claim_embedding_cache.py, with vectors that make the scores differ.
    """
    import json
    from array import array

    from verilore import Verilore

    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "plans.md").write_text(
        APPROVED
        + "- The Pro plan costs 29 euros a month.\n"
        + "- The Team plan costs 79 euros a month.\n"
        + "- Delivery to Berlin takes 3 days.\n"
        + "- The refund window is 30 days.\n"
    )
    corpus = Verilore(f"cache-{uuid4().hex[:12]}")
    corpus.sync(str(folder))
    question = "How much is the Team plan?"

    def scored() -> str:
        response = corpus.memory.query(question, valid_at=AT)
        return response.canonical_json() + json.dumps(response.diagnostics(), sort_keys=True)

    first = scored()
    second = scored()

    assert read_cache.stats["vector_hits"] >= 1, read_cache.stats
    held = next(iter(read_cache._vectors.values()))
    vector = next(iter(held.values()))[1]
    assert isinstance(vector, array) and vector.typecode == "f"
    monkeypatch.setenv("VERILORE_READ_CACHE", "0")
    assert first == second == scored()
