"""A process that stays up resolves a corpus once per change, and answers the same (#373).

Every read used to load every version and build every claim before it looked at the
question: 2.2 s at 25,000 lines, for work that depends on nothing in the question. With
the read cache on, that state is kept until the corpus changes or a line starts or ends.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from verilore import Verilore
from verilore.api.services import memory_public, read_cache

NOW = datetime(2030, 1, 10, tzinfo=timezone.utc)
KIT = {
    "plans.md": "- The Pro plan costs 29 euros a month.\n- The Team plan costs 79 euros a month.\n",
    "eu/plans.md": "- The Pro plan costs 31 euros a month.\n- Delivery to Berlin takes 3 days.\n",
    "eu/draft.md": "- The Pro plan costs 5 euros a month.\n",
    "offers.md": "- The winter offer is 20% off every plan.\n",
}
QUESTIONS = (
    "How much is the Pro plan?",
    "How long does delivery to Berlin take?",
    "What is the winter offer?",
    "What did the Pro plan cost before?",
    "Who is the head of sales?",
)


@pytest.fixture
def corpus(monkeypatch, tmp_path):
    monkeypatch.setenv("VERILORE_READ_CACHE", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    read_cache.clear()
    for name, body in KIT.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        status = "draft" if "draft" in name else "approved"
        window = "valid_until: 2030-01-15\n" if name == "offers.md" else ""
        path.write_text(f"---\nstatus: {status}\n{window}---\n\n# {path.stem}\n\n{body}")
    memory = Verilore(f"view-{uuid4().hex[:10]}")
    memory.folder = tmp_path
    memory.sync(str(tmp_path))
    yield memory
    read_cache.clear()


def _everything(memory, moment) -> list[str]:
    """What every kind of read that can start from a view returns, in full."""
    api, out = memory.memory, []
    for scope in (None, "eu", ["eu", "offers.md"]):
        for states in (None, ["draft"]):
            asked = dict(path_prefix=scope, include_states=states, valid_at=moment)
            out.append(api.current(**asked))
            out += [api.query(question, **asked) for question in QUESTIONS]
    return [
        found.canonical_json() + json.dumps(found.diagnostics(), sort_keys=True, default=str)
        for found in out
    ]


def _fresh(memory, moment, monkeypatch) -> list[str]:
    with monkeypatch.context() as without:
        without.setenv("VERILORE_READ_CACHE", "0")
        return _everything(memory, moment)


def test_every_read_is_the_same_first_time_and_again(corpus, monkeypatch):
    fresh = _fresh(corpus, NOW, monkeypatch)
    assert _everything(corpus, NOW) == fresh
    before = dict(read_cache.stats)
    assert _everything(corpus, NOW) == fresh
    assert read_cache.stats["view_hits"] > before["view_hits"]


def test_a_second_question_resolves_nothing_again(corpus, monkeypatch):
    built = []
    project = memory_public.project
    monkeypatch.setattr(
        memory_public, "project", lambda *a, **k: built.append(1) or project(*a, **k)
    )
    corpus.memory.query(QUESTIONS[0])
    corpus.memory.query(QUESTIONS[1])
    corpus.memory.query(QUESTIONS[2])
    assert len(built) == 1


def test_a_line_leaves_the_view_at_the_moment_it_ends(corpus, monkeypatch):
    def offers(moment):
        found = corpus.memory.current(valid_at=moment)
        return ["offer" in c.claim for c in found.current_memories].count(True), found.expired_count

    ends = datetime(2030, 1, 15, tzinfo=timezone.utc)
    assert offers(ends - timedelta(days=5)) == (1, 0)
    hits = read_cache.stats["view_hits"]
    assert offers(ends - timedelta(seconds=1)) == (1, 0)
    assert read_cache.stats["view_hits"] == hits + 1, "nothing ended between the two"
    assert offers(ends) == (0, 1)
    assert offers(ends - timedelta(seconds=1)) == (1, 0), "asked about a moment before it again"
    for moment in (ends, ends - timedelta(seconds=1)):
        assert _everything(corpus, moment) == _fresh(corpus, moment, monkeypatch)


def test_an_edit_and_an_approval_are_seen_by_the_next_read(corpus, monkeypatch):
    _everything(corpus, NOW)
    path = corpus.folder / "plans.md"
    path.write_text(path.read_text().replace("29 euros", "39 euros"))
    corpus.sync(str(corpus.folder))
    changed = _everything(corpus, NOW)
    assert changed == _fresh(corpus, NOW, monkeypatch)
    assert any("39 euros" in answer for answer in changed)
    corpus.memory.approve(paths=["eu/draft.md"])
    approved = _everything(corpus, NOW)
    assert approved == _fresh(corpus, NOW, monkeypatch) != changed


def test_what_a_caller_does_to_its_answer_stays_with_it(corpus):
    first = corpus.memory.current(valid_at=NOW)
    held = first.canonical_json()
    first.current_memories.clear()
    first.evidence.pop()
    first.sources.clear()
    assert corpus.memory.current(valid_at=NOW).canonical_json() == held


def test_what_is_kept_is_bounded_by_lines(corpus, monkeypatch):
    corpus.memory.current(valid_at=NOW)
    held = next(iter(read_cache._views.values()))[1].lines
    assert held >= 4
    monkeypatch.setattr(read_cache, "MAX_VIEW_LINES", held + 1)
    for scope in ("eu", "plans.md", "offers.md"):
        corpus.memory.current(path_prefix=scope, valid_at=NOW)
    assert sum(view.lines for _generation, view in read_cache._views.values()) <= held + 1
    # One larger than the bound is still kept: it is the one being read.
    monkeypatch.setattr(read_cache, "MAX_VIEW_LINES", 1)
    corpus.memory.query(QUESTIONS[0], valid_at=NOW)
    assert len(read_cache._views) == 1
