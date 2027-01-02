"""No text makes a document or a draft take seconds to read.

A pattern that looks for "blanks, and then a word" tries it from every blank, so a line
padded with 40,000 of them took 30 seconds, a draft with a long number never came back, and
800 percentages on one line took 85.
"""

from __future__ import annotations

import time

import pytest

LIMIT = 4.0
SIZE = 40_000

DOCUMENTS = {
    "blanks after a status": "Status:" + " " * SIZE + "accepted",
    "blanks after superseded by": "Superseded by " + " " * SIZE + "x",
    "no-break spaces": "Status: superseded" + "\u00a0" * SIZE + "x",
    "comments nobody closed": "<!--" * (SIZE * 2),
    "one endless status": "Status: Superseded by ADR-2 " + "the rest of it only " * (SIZE // 10),
    "stops that end no sentence": "It cites Fed. R. civ. p. twelve and so on " * (SIZE // 10) + ".",
}
DRAFTS = {
    "a long number": "9" * SIZE,
    "tabs": "a" + "\t" * SIZE + "b",
    "no-break spaces": "a" + "\u00a0" * SIZE + "b",
    "percentages on one line": " ".join(f"{n % 97}.{n % 10}%" for n in range(1500)),
}


def _read(text: str) -> None:
    from verilore.api.services import markdown_claims as claims
    from verilore.api.services.parser import parse_markdown

    metadata, body = parse_markdown(text, path="a.md")[:2]
    metadata = claims.with_stated_status(metadata, body)
    claims.document_links(metadata, body)
    claims.unread_status(body)
    claims.claims_for(metadata, body, claims._chunks(body), path="a.md")


@pytest.mark.parametrize("name", DOCUMENTS)
def test_a_document(name):
    began = time.perf_counter()
    _read(f"# Title\n\n{DOCUMENTS[name]}\n\n## Decision\n\n- Backups run daily.\n")
    assert time.perf_counter() - began < LIMIT


@pytest.mark.parametrize("name", DRAFTS)
def test_a_draft(name):
    from verilore.check import check_draft

    line = {"id": "one", "claim": "Discounts never exceed 30%.", "path": "a.md"}
    began = time.perf_counter()
    check_draft(DRAFTS[name], {"corpus": "a", "current_memories": [line]})
    assert time.perf_counter() - began < LIMIT


def test_a_finding_past_a_long_run_still_points_at_the_draft():
    from verilore.check import check_draft

    line = {"id": "one", "claim": "Discounts never exceed 30%.", "path": "a.md"}
    draft = "Hello." + " " * 500 + "Discounts are 45% today."
    (found,) = check_draft(draft, {"corpus": "a", "current_memories": [line]}).findings
    assert draft[found.start : found.end] == found.quote == "45%"


def test_a_status_after_a_wide_gap_is_read():
    from verilore.api.services.markdown_claims import stated_state

    assert stated_state("# A\n\nStatus:" + " " * 300 + "Superseded by ADR-2\n") == "superseded"
    assert stated_state("# A\n\n<!-- Status: Draft -->Status: Accepted\n") == "approved"
