"""The CLI's ambiguity warning says what is true of the shortlist it prints.

`ambiguous` has two causes: two claims score almost the same, or the best match
is weak in absolute terms. The CLI said "Two or more claims score almost the
same" for both, and then listed one claim beneath it.
"""

from __future__ import annotations

from verilore.api.models.memory import Candidate, MemoryResponse
from verilore.cli.render import _confidence_line


def _candidate(key: str, score: float) -> Candidate:
    return Candidate(
        key=key,
        score=score,
        value=key,
        status="CURRENT",
        path=f"{key}.md",
        quotes=[f"The {key} line."],
        claim_ids=[f"{key:0<12}"],
        version_ids=[f"{key:1<12}"],
    )


def _response(candidates) -> MemoryResponse:
    response = MemoryResponse(query="q", corpus="c")
    response.match_status = "ambiguous"
    response.match_margin = 0.086
    response.candidates = candidates
    return response


def test_a_near_tie_names_two_or_more_claims():
    text = "\n".join(_confidence_line(_response([_candidate("a", 0.61), _candidate("b", 0.6)])))
    assert "Two or more claims score almost the same" in text


def test_a_weak_lone_match_is_not_called_a_near_tie():
    text = "\n".join(_confidence_line(_response([_candidate("a", 0.31)])))
    assert "Two or more" not in text
    assert "not a certain one" in text
    assert "The a line." not in text, "the answer above already says it"
