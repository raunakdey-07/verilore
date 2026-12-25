"""Folders written for adr-tools, MADR and the Open Knowledge Format are read as meant.

Each was tried as its own tool writes it. Every pair of decision records "may disagree"
because each has its own `Date:`; `status: "superseded by [ADR-0008](…)"` was an unknown
status; and an Open Knowledge Format folder served its `index.md` link lists as facts.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest

from verilore import Verilore
from verilore.api.services import okf
from verilore.api.services.markdown_claims import document_state
from verilore.check import check_draft
from verilore.review import likely_pairs


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    client = Verilore(f"formats-{uuid.uuid4().hex[:12]}")

    def sync(files):
        for name, body in files.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(body)
        summary = client.sync(str(tmp_path), delete_removed=True)
        assert summary.failed == 0, summary.errors
        return summary

    client.put = sync
    client.lines = lambda: {c.claim for c in client.memory.current().current_memories}
    return client


def _record(number, title, day, line):
    return (
        f"# {number}. {title}\n\nDate: 2026-03-{day:02d}\n\n## Status\n\nAccepted\n\n"
        f"## Decision\n\n- {line}\n"
    )


def test_two_records_with_their_own_dates_do_not_disagree(corpus):
    corpus.put(
        {
            "0001-db.md": _record(1, "Database", 1, "Orders are stored in PostgreSQL 17."),
            "0002-api.md": _record(2, "API", 9, "The public API is versioned in the URL."),
            "0003-ci.md": _record(3, "CI", 20, "Every merge runs the test suite."),
        }
    )
    assert "disagree" not in corpus.memory.brief().text
    review = corpus.memory.review()
    # A decision's date is in the past from the day after it. Nothing has run out.
    assert review.pairs == () and review.past == ()
    new = _record(4, "Queue", 28, "Jobs are queued in Redis.")
    assert corpus.memory.check(new).ok


def _claims(*lines):
    return [
        {"id": f"{at:064d}", "claim": line, "path": path} for at, (path, line) in enumerate(lines)
    ]


def test_the_date_of_one_event_is_still_compared():
    current = {"current_memories": _claims(("fair.md", "Date: 7 November 2026"))}
    check = check_draft("Come to the fair! Date: 8 November 2026", current)
    assert [finding.quote for finding in check.findings] == ["8 November 2026"]


def test_a_real_difference_between_two_documents_is_still_a_pair():
    lines = _claims(
        ("a.md", "The refund window is 30 days."), ("b.md", "The refund window is 14 days.")
    )
    assert len(likely_pairs(lines)[0]) == 1


@pytest.mark.parametrize(
    "status, state",
    [
        ("superseded by [ADR-0008](0008-cache.md)", "superseded"),
        ("Superseded by ADR-0008", "superseded"),
        ("accepted, 2026-03-01", "approved"),
        ("proposed (waiting for Asha)", "draft"),
        ("stable", "approved"),
        ("deprecated", "superseded"),
    ],
)
def test_a_status_as_a_decision_record_writes_it(status, state):
    assert document_state({"status": status}) == (state, [])


def test_a_status_that_says_nothing_known_is_still_named():
    warned = ("approved", ["unknown_status:to be discussed"])
    assert document_state({"status": "to be discussed"}) == warned
    # A tag is a topic, and not a sentence about the document.
    assert document_state({"tags": ["rejected orders"]}) == ("approved", [])


AGENT = "generated: { by: writer/some-model, at: 2026-06-20T14:00:00Z }\n"


@pytest.mark.parametrize(
    "extra, author",
    [
        ({}, "writer/some-model"),
        ({"verified": {"by": "human:asha", "at": "2026-06-21T09:00:00Z"}}, None),
        ({"verified": [{"by": "human:asha", "at": "2026-06-21"}]}, None),
        # Checked before the last change, by another program, or by nobody named.
        ({"verified": {"by": "human:asha", "at": "2026-06-19T09:00:00Z"}}, "writer/some-model"),
        ({"verified": {"by": "linter/2", "at": "2026-06-21T09:00:00Z"}}, "writer/some-model"),
        ({"verified": [{"by": "human:asha"}, "yes"]}, "writer/some-model"),
    ],
)
def test_what_an_agent_wrote_waits_for_a_person(extra, author):
    written = {"by": "writer/some-model", "at": datetime(2026, 6, 20, 14, tzinfo=timezone.utc)}
    metadata = {"status": "stable", "generated": written, **extra}
    assert okf.unchecked_author(metadata) == author
    assert document_state(metadata)[0] == ("draft" if author else "approved")


def test_what_a_person_wrote_does_not_wait():
    assert okf.unchecked_author({"generated": {"by": "human:asha", "at": "2026-06-20"}}) is None
    assert okf.unchecked_author({"generated": "2026-06-20"}) is None


def test_a_date_to_check_again():
    now = datetime(2026, 7, 1, tzinfo=timezone.utc)
    assert okf.due({"stale_after": "2026-06-30T00:00:00Z"}, now) == "2026-06-30T00:00:00Z"
    assert okf.due({"stale_after": date(2026, 7, 1)}, now) == "2026-07-01"
    assert okf.due({"stale_after": "next summer"}, now) == "next summer"
    assert okf.due({"stale_after": "2026-07-02"}, now) is None
    assert okf.due({"stale_after": ""}, now) is None


def test_an_open_knowledge_format_folder(corpus):
    bundle = {
        "index.md": '---\nokf_version: "0.3"\n---\n# Shop\n\n- [Refunds](refunds.md) - 14 days\n',
        "log.md": "# Log\n\n## 2026-05-22\n\n- **Update**: The window was 7 days.\n",
        "sales/index.md": "# Sales\n\n- [Prices](prices.md) - what a plan costs\n",
        "refunds.md": "---\ntype: policy\n---\n- Refunds are accepted for 14 days.\n",
        "sales/prices.md": "---\ntype: price\nstatus: stable\n---\n- The team plan costs €30.\n",
        "sales/old.md": "---\ntype: price\nstatus: deprecated\n---\n- The team plan costs €20.\n",
        "guess.md": f"---\ntype: metric\nstatus: stable\n{AGENT}---\n- Churn is 4% a month.\n",
        "due.md": '---\ntype: note\nstale_after: "2026-01-01"\n---\n- The office opens at 9.\n',
    }
    summary = corpus.put(bundle)
    served = {
        "Refunds are accepted for 14 days.",
        "The team plan costs €30.",
        "The office opens at 9.",
    }
    assert corpus.lines() == served
    assert summary.unchecked == ["guess.md"] and summary.unmarked == []
    assert summary.warnings == ["due.md: check_again"]
    # The next sync reads no file again, and still says what is due.
    again = corpus.put({})
    assert again.unchanged == 5 and again.warnings == ["due.md: check_again"]

    checked = f"{AGENT}verified: {{ by: 'human:asha', at: 2026-06-21T09:00:00Z }}\n"
    corpus.put({"guess.md": bundle["guess.md"].replace(AGENT, checked)})
    assert corpus.lines() == served | {"Churn is 4% a month."}


def test_an_index_that_is_not_a_listing_is_read_as_before(corpus):
    corpus.put({"index.md": "# Home\n\n- Refunds are accepted for 14 days.\n"})
    assert corpus.lines() == {"Refunds are accepted for 14 days."}
