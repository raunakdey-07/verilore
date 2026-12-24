"""A decision's Status says whether it was made: Proposed is a draft, Accepted is not one.

A proposal in the usual `## Status` section was served under "every line below is current
and approved". And an accepted decision beside one file with `status: approved` in its
frontmatter was held as a draft, because the text of a decision counted for nothing.
"""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.api.services.markdown_claims import stated_state

ADR = (
    "# {n}. Use {what} for the queue\n\n## Status\n\n{status}\n\n"
    "## Decision\n\n- The queue is {what}.\n"
)


@pytest.mark.parametrize(
    "status,state",
    [
        ("Proposed", "draft"),
        ("**Proposed** by Asha on 2026-11-02", "draft"),
        ("Draft 3", "draft"),
        ("In review", "draft"),
        ("Pending", "draft"),
        ("Pending approval from legal", "draft"),
        ("Not yet approved", "draft"),
        ("Accepted", "approved"),
        ("Accepted (2026-11-02)", "approved"),
        ("\u2705 Approved by the board", "approved"),
        ("Proposed\n\nAccepted 2026-11-04", "approved"),
        ("Accepted\n\nSuperseded by [4](0004.md)", "superseded"),
        # Says something else, or nothing that can be relied on.
        ("Accepted in principle", None),
        ("Approved if legal agrees", None),
        ("Final draft", None),
        ("Draftsman hired", None),
        ("Pending jobs are listed below.", None),
        ("Proposed | Accepted | Rejected", None),
        ("Proposed / Accepted", None),
        ("In progress", None),
    ],
)
def test_what_a_status_says(status, state):
    assert stated_state(ADR.format(n=1, what="Kafka", status=status)) == state


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"decided-{uuid.uuid4().hex[:8]}")


def _served(client):
    return {claim.path for claim in client.memory.current().current_memories}


def test_a_proposal_waits_and_a_decision_is_served_beside_marked_files(client, tmp_path):
    (tmp_path / "0004.md").write_text(ADR.format(n=4, what="Kafka", status="Accepted"))
    (tmp_path / "0007.md").write_text(ADR.format(n=7, what="NATS", status="Proposed"))
    (tmp_path / "runbook.md").write_text(
        "---\nstatus: approved\n---\n\n# Runbook\n\n- Page on-call first.\n"
    )
    (tmp_path / "notes.md").write_text("# Notes\n\n- We might drop the queue.\n")
    summary = client.sync(str(tmp_path))
    assert (summary.withdrawn, summary.unmarked) == (["0007.md"], ["notes.md"])
    assert _served(client) == {"0004.md", "runbook.md"}
    waiting = client.memory.review().drafts
    assert {line["path"] for line in waiting} == {"0007.md", "notes.md"}
    # Accepted in the file, it is served; nobody has to touch anything else.
    (tmp_path / "0007.md").write_text(ADR.format(n=7, what="NATS", status="Accepted"))
    client.sync(str(tmp_path))
    assert _served(client) == {"0004.md", "0007.md", "runbook.md"}


def test_accepted_decisions_do_not_hold_back_files_that_say_nothing(client, tmp_path):
    (tmp_path / "0004.md").write_text(ADR.format(n=4, what="Kafka", status="Accepted"))
    (tmp_path / "guide.md").write_text("# Guide\n\n- Run make test before a push.\n")
    summary = client.sync(str(tmp_path))
    assert summary.unmarked == []
    assert _served(client) == {"0004.md", "guide.md"}


def test_an_accepted_decision_gets_no_new_version(client, tmp_path):
    (tmp_path / "0004.md").write_text(ADR.format(n=4, what="Kafka", status="Accepted"))
    client.sync(str(tmp_path))
    from verilore.api.services import markdown_claims as claims
    from verilore.api.services.parser import parse_markdown

    metadata, body = parse_markdown((tmp_path / "0004.md").read_text())[:2]
    assert claims.with_stated_status(metadata, body) == metadata
