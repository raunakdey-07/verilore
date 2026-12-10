"""`brief` and `check` over HTTP: the same operations, behind the same boundary.

An app that reaches Verilore only over HTTP could recall and pack but could not
ask for the brief a model writes from, or check the draft it wrote. These routes
read memory through the same scope check every read route takes, so a read-only
credential may use them, another organisation's corpus is not found, and the
answers are the SDK's own.
"""

from __future__ import annotations

import pytest

from tenant_harness import ALPHA_CORPORA
from test_tenant_isolation import world as _shared_world_fixture

world = _shared_world_fixture

BRAND = ALPHA_CORPORA["brand"]


@pytest.mark.asyncio
async def test_a_read_only_credential_gets_a_brief_of_its_corpus(world):
    response = await world.post(
        "/api/memory/brief", "alpha-reviewer", json={"corpus": BRAND, "task": "battery post"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "Kestrel battery lasts 41 hours" in body["text"]
    assert body["claim_ids"], body
    assert body["corpus"] == BRAND


@pytest.mark.asyncio
async def test_a_made_up_price_is_a_finding_with_what_to_change(world):
    response = await world.post(
        "/api/memory/check",
        "alpha-reviewer",
        json={"corpus": BRAND, "draft": "The Kestrel costs $99 this week."},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False, body
    assert any("$99" in f["quote"] for f in body["findings"]), body["findings"]
    assert body["feedback"], "a failed check says what to change"


@pytest.mark.asyncio
async def test_a_batch_answers_exactly_as_single_checks_do(world):
    drafts = [
        {"draft": "The Kestrel costs $99 this week.", "channel": "Instagram"},
        {"draft": "The Kestrel battery lasts 41 hours.", "channel": "email"},
    ]
    batch = await world.post(
        "/api/memory/check/batch", "alpha-reviewer", json={"corpus": BRAND, "items": drafts}
    )
    assert batch.status_code == 200, batch.text
    singles = []
    for item in drafts:
        one = await world.post(
            "/api/memory/check", "alpha-reviewer", json={"corpus": BRAND, **item}
        )
        assert one.status_code == 200, one.text
        singles.append(one.json())
    assert batch.json()["results"] == singles
    assert [r["ok"] for r in singles] == [False, True]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path,body",
    [
        ("/api/memory/brief", {"corpus": BRAND}),
        ("/api/memory/check", {"corpus": BRAND, "draft": "x"}),
        ("/api/memory/check/batch", {"corpus": BRAND, "items": [{"draft": "x"}]}),
    ],
)
async def test_another_organisations_corpus_is_not_found(world, path, body):
    response = await world.post(path, "beta-admin", json=body)
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "corpus_not_found"


@pytest.mark.asyncio
async def test_bad_input_is_refused_before_any_work(world):
    too_many = [{"draft": "x"}] * 17
    response = await world.post(
        "/api/memory/check/batch", "alpha-reviewer", json={"corpus": BRAND, "items": too_many}
    )
    assert response.status_code == 422
    response = await world.post(
        "/api/memory/check",
        "alpha-reviewer",
        json={"corpus": BRAND, "draft": "x", "valid_at": "2026-12-20T09:00:00"},
    )
    assert response.status_code == 422, "a time without a zone is ambiguous"


@pytest.mark.asyncio
async def test_settling_review_needs_write_access_and_a_line_as_it_is_now(world):
    body = {"corpus": BRAND, "claim_ids": ["0000000000000000"]}

    refused = await world.post("/api/memory/approve", "alpha-reviewer", json=body)
    assert refused.status_code == 403, "a read-only credential cannot approve"

    elsewhere = await world.post("/api/memory/reject", "beta-admin", json=body)
    assert elsewhere.status_code == 404, "another organisation's corpus is not found"

    stale = await world.post("/api/memory/approve", "alpha-admin", json=body)
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "changed_since_listed"
