"""NumPy scores the claims; the answer is still the reference scorer's."""

from __future__ import annotations

import random
from array import array

import numpy as np
import pytest

from verilore.api.services import memory_relevance
from verilore.api.services.memory_relevance import RelevancePolicy, _dot_scalar, _scores


def _unit(rng: random.Random, towards=None, cosine: float = 0.0) -> array:
    vector = [rng.gauss(0, 1) for _ in range(384)]
    if towards is not None:
        along = sum(a * b for a, b in zip(vector, towards))
        vector = [a - along * b for a, b in zip(vector, towards)]
    norm = sum(a * a for a in vector) ** 0.5
    vector = [a / norm for a in vector]
    if towards is not None:
        across = (1 - cosine * cosine) ** 0.5
        vector = [cosine * b + across * a for a, b in zip(vector, towards)]
    return array("f", vector)


@pytest.mark.parametrize("policy", [RelevancePolicy(), RelevancePolicy(approach="A", minimum=0.5)])
def test_every_score_a_gate_reads_is_the_reference_score(policy):
    rng = random.Random(11)
    question = _unit(rng).tolist()
    # Many sit on the gates themselves, where the last digit decides.
    aims = [0.30, 0.50, 0.65, 0.30 / 0.9] * 100 + [rng.uniform(-0.2, 0.9) for _ in range(1600)]
    claims = [_unit(rng, question, aim) for aim in aims]
    claims += claims[:200]  # the same line twice must tie
    exact = [_dot_scalar(question, claim) for claim in claims]
    scores = _scores(question, claims, np.asarray(claims, dtype=np.float64), policy)
    ranked = set(
        sorted(range(len(claims)), key=lambda i: -exact[i])[: memory_relevance.EXACT_SCORES]
    )
    for i, (score, reference) in enumerate(zip(scores, exact)):
        if reference >= 0.30 or i in ranked:
            assert score == reference
        else:
            assert score == pytest.approx(reference, abs=1e-12) and score < 0.30


def test_the_closest_lines_are_exact_when_nothing_is_close():
    rng = random.Random(3)
    question = _unit(rng).tolist()
    claims = [_unit(rng, question, rng.uniform(-0.1, 0.2)) for _ in range(500)]
    exact = [_dot_scalar(question, claim) for claim in claims]
    best = sorted(range(500), key=lambda i: -exact[i])[: memory_relevance.EXACT_SCORES]
    scores = _scores(question, claims, np.asarray(claims, dtype=np.float64), RelevancePolicy())
    assert [scores[i] for i in best] == [exact[i] for i in best]


def test_one_claim():
    question = _unit(random.Random(1)).tolist()
    claim = _unit(random.Random(2))
    assert _scores(question, [claim], np.asarray([claim], dtype=np.float64), RelevancePolicy()) == [
        _dot_scalar(question, claim)
    ]
