"""A decision whose own Status says it was replaced is not served as current."""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.api.services.markdown_claims import (
    detect_info_state,
    stated_state,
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
