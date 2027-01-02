"""A decision whose own Status says it was replaced is not served as current."""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.api.services.parser import parse_markdown
from verilore.api.services.markdown_claims import (
    detect_info_state,
    document_links,
    document_state,
    stated_state,
    unread_status,
    with_stated_status,
)

#: As `adr new -s 2` leaves the record it replaces, spelling included.
ADR_TOOLS = """# 2. Use RabbitMQ for the queue

Date: 2024-02-12

## Status

Superceded by [4. Use Kafka for the queue](0004-use-kafka-for-the-queue.md)

## Context

Orders must survive a restart.

## Decision

We use RabbitMQ for the queue.
"""
MADR_2 = """# Use RabbitMQ for the queue

* Status: superseded by [ADR-0004](0004-use-kafka.md)
* Deciders: the platform team
* Date: 2024-02-12

## Decision Outcome

Chosen option: "RabbitMQ", because it is simple to run.
"""


@pytest.mark.parametrize(
    "body, state",
    [
        (ADR_TOOLS, "superseded"),
        (MADR_2, "superseded"),
        ("Status: superseded by ADR 4\n\n- We use RabbitMQ.\n", "superseded"),
        ("# Queue\n\n**Status:** Deprecated\n\n- We use RabbitMQ.\n", "superseded"),
        ("# Queue\n\n**Status**: Obsolete.\n", "superseded"),
        ("# Queue\n\n## Status\n\nAccepted, superseded by ADR 4\n", "superseded"),
        ("# Queue\n\n## Status\n\n~~Accepted~~ Superseded on 2025-01-03\n", "superseded"),
        ("# Queue\n\n## Status\n\nAccepted\n\nSuperseded by [4](0004.md)\n", "superseded"),
        ("# Queue\n\n## Status: Superseded\n\n- We use RabbitMQ.\n", "superseded"),
        ("# Queue\n\n## Status\n\nReplaced by ADR 4\n", "superseded"),
        ("# Queue\n\n## Status\n\nRejected\n", "rejected"),
        # Still in force, or not said by a Status.
        ("# Queue\n\n## Status\n\nAccepted\n\nSupersedes [1](0001.md)\n", "approved"),
        ("# Queue\n\n## Status\n\nSuperseded in part by ADR 4\n", None),
        ("# Queue\n\n## Status\n\nDeprecated APIs are listed below.\n", None),
        ("# Queue\n\n- This was superseded in 2024.\n", None),
        ("# Queue\n\nThe status is superseded.\n", None),
        ("# Queue\n\n## Status\n\nProposed\n", "draft"),
        # A template's choices, code, a comment, and a field of one item in a list.
        ("# Title\n\n* Status: [proposed, rejected, deprecated]\n", None),
        ("# Title\n\n* Status: rejected | accepted | superseded by [5](5.md)\n", None),
        ("# Queue\n\n```\nStatus: Superseded\n```\n", None),
        ("# Queue\n\n<!-- Status: Superseded -->\n\n- We use Kafka.\n", None),
        ("# Work\n\n## Login page\n\nStatus: Rejected\n\n## Search\n\nStatus: Done\n", None),
        # Several decisions in one file: its Status sections are not the file's.
        ("# 1. A\n\n## Status\n\nSuperseded\n\n# 2. B\n\n## Status\n\nAccepted\n", None),
    ],
)
def test_only_a_deliberate_status_counts(body, state):
    assert stated_state(body) == state
    assert detect_info_state({}, body) == (state or "approved")


HEADER = "ABC: 7\nTitle: Fee cap\nAuthor: Asha\nStatus: {}\nCreated: 2026-01-02\n"


@pytest.mark.parametrize(
    "wrapped",
    [
        "```\n{}```\n\n## Summary\n\nThe fee is capped.\n",
        "```yaml\n{}```\n\n# Fee cap\n\nThe fee is capped.\n",
        "## Preamble\n\n```\n{}```\n\n## Summary\n\nThe fee is capped.\n",
        "<pre>\n{}</pre>\n\n# Fee cap\n\nThe fee is capped.\n",
    ],
)
def test_a_header_kept_in_a_block_at_the_top_has_the_documents_status(wrapped):
    """Stellar, Bitcoin, BNB and Aptos proposals keep it there and not in frontmatter."""
    read = lambda status: stated_state(wrapped.format(HEADER.format(status)))  # noqa: E731
    assert [read(s) for s in ("Draft", "Withdrawn", "Final")] == ["draft", "rejected", "approved"]
    # One of the document's own particulars, so an unknown one is not approval.
    assert read("Simmering") == "draft"


def test_an_indented_header_counts_and_an_example_further_down_does_not():
    indented = "".join(f"    {line}\n" for line in HEADER.format("Draft").splitlines())
    assert stated_state(f"{indented.strip()}\n\n# Terminology\n\nA note.\n") == "draft"
    example = f"# API\n\nA record looks like this:\n\n```\n{HEADER.format('Draft')}```\n"
    assert stated_state(example) is None
    # Two lines of a reply are no header.
    assert stated_state("```\nid: 7\nstatus: rejected\n```\n\nThe reply.\n") is None


@pytest.mark.parametrize(
    "said, state",
    [
        ("\U0001f914 Proposed", "draft"),
        ("\u231b\ufe0f Superseded [7](0007.md)", "superseded"),
        ("\u2705 Accepted", "approved"),
        ("**Returned for revision**", "draft"),
        ("**Active review (March 3...12, 2026)**", "draft"),
        ("[STALLED](/README.md#stalled)", "draft"),
        ("[RETIRED](/README.md#retired)", "superseded"),
        ("Defunct", "superseded"),
        ("Implemented; graduated from [RFC 7](7.md)", "approved"),
        ("Implemented. Parts of this were superseded by [ADR-020](020.md).", "approved"),
        ("Final Comment Period", "draft"),
        ("Proposed / Deferred", "draft"),
    ],
)
def test_the_words_public_projects_use(said, state):
    assert stated_state(f"# Queue\n\n## Status\n\n{said}\n\n## Context\n\nIt is slow.\n") == state


@pytest.mark.parametrize(
    "value, state",
    [
        ("Stagnant", "draft"),
        ("Last Call", "draft"),
        ("Withdrawn", "rejected"),
        ("Replaced", "superseded"),
        ("canceled", "rejected"),
        ("Activated", "approved"),
        ("implemented (v14.2)", "approved"),
        ("Living", "approved"),
    ],
)
def test_the_same_words_in_frontmatter(value, state):
    assert document_state({"status": value}) == (state, [])


def test_an_unknown_status_under_a_heading_is_named():
    # "Online" can be the status of a server, so the document is served and somebody is told.
    body = "# Queue\n\n## Status\n\nSimmering\n\n## Context\n\nIt is slow.\n"
    assert (stated_state(body), unread_status(body)) == (None, "Simmering")
    assert unread_status(body.replace("Simmering", "Accepted")) is None
    assert unread_status(body.replace("Simmering", "[proposed | accepted]")) is None


@pytest.mark.parametrize(
    "top, state",
    [
        ("This decision has been superseded by decision: [9 Queues](0009-queues.md)", "superseded"),
        ("> This ADR is superseded by [`ADR 9`](./0009-queues.md)", "superseded"),
        ("**Note: This has been superseded by [ADR 9](0009-queues.md).**", "superseded"),
        ("_This proposal is deprecated in favor of the new [one](./queues-new.md)_", "superseded"),
        ("Superseded by [ADR 9](0009-queues.md).", "superseded"),
        ("## This ADR has been superseded by [9](0009-queues.md)", "superseded"),
        ("| Field | Value |\n|---|---|\n| Status | Proposed |", "draft"),
        ("## Status\n\n| Stage | State |\n|---|---|\n| Status | Superseded by 9 |", "superseded"),
        ("| **Status** | Draft, **Accepted**, Done |\n|---|---|\n| By | Asha |", "approved"),
        ("| **Status** | Draft, Accepted, Done |\n|---|---|\n| By | Asha |", None),
        # About something else, or about a part, or a hope.
        ("This was superseded in 2024.", None),
        ("The queue will be replaced by a managed service.", None),
        ("we decided it will be\nreplaced by a managed service.", None),
        ("This ADR is partially superseded. See [ADR 9](0009-queues.md).", None),
    ],
)
def test_what_a_document_says_about_itself_above_its_first_section(top, state):
    body = f"# 4. Use RabbitMQ\n\n{top}\n\n## Context\n\nThe queue is slow.\n"
    assert stated_state(body) == state


def test_the_same_sentence_further_down_is_about_something_else():
    body = (
        "# 4. Use RabbitMQ\n\n## Context\n\nThe queue is slow.\n\n"
        "## History\n\nThis decision has been superseded by [ADR 9](0009-queues.md).\n"
    )
    assert stated_state(body) is None


@pytest.mark.parametrize(
    "mark", ["(superseded by [ADR 9](0009.md))", "[Superseded]", "(DEPRECATED)"]
)
def test_a_mark_in_the_title_counts(mark):
    assert stated_state(f"# Use RabbitMQ {mark}\n\nWe use RabbitMQ.\n") == "superseded"
    assert stated_state("# Handling deprecated APIs\n\nWarn for a release.\n") is None


def test_a_document_says_at_the_top_which_one_it_replaces():
    def replaced(line):
        return document_links({}, f"# 9. Queues\n\n{line}\n\n## Context\n\nx\n").supersedes

    assert replaced("This decision supersedes decision: [4 RabbitMQ](0004-rabbitmq.md)") == [
        "0004-rabbitmq.md"
    ]
    assert replaced("> This ADR supersedes [`ADR 4`](./0004-rabbitmq.md)") == ["./0004-rabbitmq.md"]
    assert replaced("This supersedes [ADR-004][].") == ["ADR-004"]
    # A part of it.
    assert replaced("This supersedes the retry rule of [ADR 4](0004-rabbitmq.md).") == []


def test_replaced_in_part_is_an_amendment():
    """The rest of the decision still holds, so the whole document was not replaced."""
    for said in (
        "Implemented. Parts of this were superseded by [ADR-020](020.md).",
        "Superseded in part. Parts superseded by [ADR-020](020.md)",
    ):
        links = document_links({}, f"# Queue\n\n## Status\n\n{said}\n")
        assert (links.superseded_by, links.amended_by) == ([], ["020.md"])
    links = document_links({}, "# Queue\n\n## Status\n\nSuperseded by [ADR-020](020.md)\n")
    assert (links.superseded_by, links.amended_by) == (["020.md"], [])


def test_frontmatter_wins():
    assert detect_info_state({"status": "accepted"}, ADR_TOOLS) == "approved"
    assert "stated_status" not in with_stated_status({"status": "on hold"}, ADR_TOOLS)
    # A file cannot claim to have been read as something else.
    assert with_stated_status({"stated_status": "superseded"}, "- We use Kafka.") == {}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"status-{uuid.uuid4().hex[:8]}")


def test_a_replaced_decision_is_withheld_and_named(client, tmp_path):
    (tmp_path / "0002-rabbitmq.md").write_text(ADR_TOOLS)
    (tmp_path / "0004-kafka.md").write_text(
        "# 4. Use Kafka for the queue\n\n## Status\n\nAccepted\n\n"
        "## Decision\n\nWe use Kafka for the queue.\n"
    )
    summary = client.sync(str(tmp_path))
    assert summary.withdrawn == ["0002-rabbitmq.md"]
    assert summary.ok
    brief = client.memory.brief(task="Write to the queue").text
    assert "Kafka" in brief and "RabbitMQ" not in brief
    assert [m.path for m in client.recall("Which queue do we use?").current_memories] == [
        "0004-kafka.md"
    ]
    # Unchanged, it is still withheld and still named.
    assert client.sync(str(tmp_path)).withdrawn == ["0002-rabbitmq.md"]
    # A person can overrule the text.
    (tmp_path / "0002-rabbitmq.md").write_text("---\nstatus: approved\n---\n" + ADR_TOOLS)
    assert client.sync(str(tmp_path)).withdrawn == []
    assert "RabbitMQ" in client.memory.brief(task="Write to the queue").text


def test_it_is_not_counted_among_the_files_without_a_status(client, tmp_path):
    (tmp_path / "a.md").write_text("---\nstatus: approved\n---\n- We use Kafka.\n")
    (tmp_path / "b.md").write_text(ADR_TOOLS)
    (tmp_path / "c.md").write_text("# Notes\n\n- We may try NATS.\n")
    summary = client.sync(str(tmp_path))
    assert (summary.withdrawn, summary.unmarked) == (["b.md"], ["c.md"])


@pytest.mark.parametrize(
    "said, replaced, amended",
    [
        ("ADR-0005 (expansion via CLI)", ["ADR-0005"], []),
        ("[ADR-014], whose decision excluded subtraction", ["ADR-014"], []),
        ("ADR-0206, ADR-0208 and ADR-0210", ["ADR-0206", "ADR-0208", "ADR-0210"], []),
        # The rest of the other document still holds.
        ("ADR-143 (its key list; the principle stands)", [], ["ADR-143"]),
        ("[ADR 9](9.md) (only the retry rule)", [], ["9.md"]),
        ("ADR-004 (conceptually updated, not replaced)", [], ["ADR-004"]),
    ],
)
def test_what_is_said_beside_the_number_of_a_replaced_decision(said, replaced, amended):
    links = document_links({}, f"# Queue\n\nSupersedes: {said}\n")
    assert (links.supersedes, links.amends) == (replaced, amended)


def test_a_number_with_a_zero_in_front_is_that_number():
    """YAML reads 021 as octal: decision 17 was withdrawn, and 21 went on being served."""
    metadata, body, *_ = parse_markdown("---\nsupersedes: [021, 0244]\n---\n# Queue\n\nx\n")
    assert document_links(metadata, body).supersedes == ["021", "0244"]
    metadata, _body, *_ = parse_markdown("---\nrevision: 12\nport: 0\n---\n# Queue\n\nx\n")
    assert (metadata["revision"], metadata["port"]) == (12, 0)
    # A line of dashes further down is not the end of frontmatter.
    _metadata, body, *_ = parse_markdown("# Queue\n\nStatus: Draft\n\n---\n\nText.\n\n---\n\nx\n")
    assert stated_state(body) == "draft"


def test_the_first_line_under_the_first_heading_can_be_the_notice():
    body = "# 4. Queue\n\n## Context\n\n{}\n\nThe queue is slow.\n"
    said = "This ADR has been superseded by `ADR-0023`"
    assert stated_state(body.format(f"{said}, which has one queue.")) == "superseded"
    # About its rules for access only, so the rest of it holds.
    assert stated_state(body.format(f"{said} concerning access.")) is None
    assert document_links({}, body.format(said)).superseded_by == ["ADR-0023"]
    # Without a reference it is prose.
    assert stated_state(body.format("This process has been replaced by hand work.")) is None


def test_a_status_row_in_another_language():
    head = "| \ud56d\ubaa9 | \uac12 |\n|---|---|\n"
    row = f"{head}| \uc0c1\ud0dc | Draft (superseded by [RFC-018](018.md)) |"
    assert stated_state(f"# RFC-015\n\n{row}\n\n## Context\n\nx\n") == "superseded"


def test_a_note_is_read_like_the_text_around_it():
    body = (
        '# Refunds\n\n!!! warning "Deprecated"\n\n'
        "    This policy has been superseded by [Returns](returns.md).\n\n## Rules\n\nx\n"
    )
    assert stated_state(body) == "superseded"
    assert document_links({}, body).superseded_by == ["returns.md"]


@pytest.mark.parametrize(
    "row, state, by",
    [
        ("| **Superseded by** | ADR-026 |", "superseded", ["ADR-026"]),
        ("| Superseded by | \u2014 (the queue is amended by ADR-027) |", None, []),
        ("| Superseded by | none, see 0009-queues.md |", None, []),
        (
            "| Status | Accepted (superseded by [9](0009-queues.md)) |",
            "superseded",
            ["0009-queues.md"],
        ),
    ],
)
def test_a_row_that_names_what_replaced_it(row, state, by):
    body = f"# 4. Queue\n\n| Field | Value |\n|---|---|\n{row}\n\n## Context\n\nx\n"
    assert (stated_state(body), document_links({}, body).superseded_by) == (state, by)


def test_a_padded_number_is_a_reference():
    links = document_links({}, "# 4. Queue\n\n- Status: superseded by 0012.\n")
    assert links.superseded_by == ["0012"]
