"""What was read from a line is remembered for as many lines as a corpus has (#387).

The caches held 65,536 texts, and a brief reads two per line in the same order every
time. Past about 32,000 lines each text had always just been dropped when it was asked
for again, so nothing was ever remembered and the memory was spent all the same.
"""

from __future__ import annotations

import hashlib

import pytest

from verilore import brief, check, memo, review

LINES = 34_000


@pytest.fixture(scope="module")
def memory():
    said = [f"Feature {n} is included in the Team plan." for n in range(LINES)]
    ids = [hashlib.sha256(text.encode()).hexdigest() for text in said]
    return {
        "corpus": "big",
        "conflicts": [],
        "current_memories": [
            {"id": i, "claim": text, "path": f"kit/{n}.md"}
            for n, (i, text) in enumerate(zip(ids, said))
        ],
        "evidence": [{"claim_id": i, "heading": f"Part {n}"} for n, i in enumerate(ids)],
    }


def test_a_second_brief_reads_no_line_again(memory):
    brief._terms.cache_clear()
    first = brief.render_brief(memory, task="the Team plan", max_chars=2000)
    read = brief._terms.cache_info().misses
    assert read > 65_536, "the corpus is too small to test this"
    assert brief.render_brief(memory, task="the Team plan", max_chars=2000) == first
    assert brief._terms.cache_info().misses == read


def test_every_cache_of_lines_is_bounded_and_large_enough():
    caches = [
        getattr(module, name)
        for module in (brief, check, review)
        for name in vars(module)
        if hasattr(getattr(module, name), "cache_info") and name != "_text_pattern"
    ]
    assert len(caches) >= 10
    assert {cache.cache_info().maxsize for cache in caches} == {memo.LINES}


def test_a_check_reads_each_rule_once():
    rules = [f"Never use the word 'term{n}'." for n in range(50)]
    memory = {
        "corpus": "kit",
        "current_memories": [
            {"id": f"{n:064x}", "claim": text, "path": "rules.md"} for n, text in enumerate(rules)
        ],
    }
    check._reviewed.cache_clear()
    first = check.check_draft("Our term7 is new.", memory)
    assert not first.ok
    assert check.check_draft("Our term7 is new.", memory) == first
    seen = check._reviewed.cache_info()
    assert (seen.misses, seen.hits) == (50, 50)
