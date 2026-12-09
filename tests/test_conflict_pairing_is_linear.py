"""Conflict pairing finds exactly what comparing every pair found, without comparing every pair.

Two active claims for one key conflict when they come from different documents,
state different values, and at least one matches the query. Every pair was
compared, with `_canonical` computed twice per pair, so a key many documents
agree on cost the square of their number and found nothing. The scale
benchmark's 291 shared keys spent 11 s of a 25,000-claim projection there.

The old comparison is kept here as the reference, and the new one must return the
same pairs in the same order on every input.
"""

from __future__ import annotations

import random
import time
from itertools import combinations

from verilore.api.services.memory import _SUBJECTLESS_KEY, _canonical, _conflicting_pairs


def _reference(key, key_claims, matches):
    return [
        (i, j)
        for (i, left), (j, right) in combinations(enumerate(key_claims), 2)
        if left["memory_document_id"] != right["memory_document_id"]
        and not _SUBJECTLESS_KEY.fullmatch(key)
        and _canonical(left["value"]) != _canonical(right["value"])
        and (matches(left) or matches(right))
    ]


def _claims(rng, n, values, documents):
    return [
        {
            "id": f"c{i:04d}",
            "value": rng.choice(values),
            "memory_document_id": f"d{rng.randrange(documents)}",
        }
        for i in range(n)
    ]


def test_the_same_pairs_in_the_same_order_on_random_keys():
    rng = random.Random(20261208)
    value_sets = [["29"], ["29", "39"], ["29", "39", {"amount": 29}], [1, "1", 1.0, None]]
    for _ in range(400):
        claims = _claims(rng, rng.randrange(0, 14), rng.choice(value_sets), rng.randrange(1, 5))
        matched = {c["id"] for c in claims if rng.random() < 0.5}
        mode = rng.randrange(3)

        def matches(claim):
            return True if mode == 0 else (False if mode == 1 else claim["id"] in matched)

        key = rng.choice(["plan.pro.price", "md:prose:3"])
        assert _conflicting_pairs(key, claims, matches) == _reference(key, claims, matches)


def test_a_key_many_documents_agree_on_costs_no_pairs():
    claims = [
        {"id": f"c{i:05d}", "value": "29", "memory_document_id": f"d{i}"} for i in range(5000)
    ]
    claims.append({"id": "c99999", "value": "39", "memory_document_id": "dissent"})
    started = time.perf_counter()
    pairs = _conflicting_pairs("plan.pro.price", claims, lambda claim: True)
    elapsed = time.perf_counter() - started
    assert len(pairs) == 5000, "every agreeing line conflicts with the one dissent"
    assert all(high == 5000 for _low, high in pairs)
    # The old comparison made 12.5 million comparisons here. A bound with room
    # for a slow runner, far below what a quadratic pass would take.
    assert elapsed < 2.0, elapsed
