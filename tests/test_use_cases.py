"""Each use the README leads with, run on its example folder (#374).

The README says what Verilore prevents for decisions, policies and protocols. These are
those claims, on the folders in `examples/` that a reader is sent to.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pytest

from verilore import Verilore
from verilore.cli.render import render_recall

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def folder(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")

    def sync(name):
        client = Verilore(f"{Path(name).name}-{uuid.uuid4().hex[:8]}")
        assert client.sync(str(EXAMPLES / name)).failed == 0
        return client

    return sync


def _answers(client, question):
    return [claim.claim for claim in client.recall(question).current_memories]


def _broken(check):
    return {(finding.kind, finding.quote.casefold()) for finding in check.findings}


def test_a_coding_agent_follows_the_decision_in_force(folder):
    client = folder("decisions")
    assert _answers(client, "Where are orders stored?") == ["Orders are stored in PostgreSQL 16."]
    brief = client.memory.brief(task="Add a retry to the payment worker")
    assert "retried 3 times, 10 minutes apart" in brief.text
    assert "MySQL" not in brief.text and "5 times" not in brief.text
    assert brief.withheld == {"draft": 1}
    # The first record says the fourth supersedes it, so its history says what replaced it.
    change = client.memory.history(query="MySQL").changes[-1]
    assert "Orders are stored in PostgreSQL 16." in [line.claim for line in change.current]
    waiting = client.memory.review().drafts
    assert [line["path"] for line in waiting] == ["notes/agent.md"]

    plan = (
        "I will retry a failed payment 5 times and run SELECT * on orders, with a timeout "
        "of 5 seconds for a request to the orders database."
    )
    assert _broken(client.memory.check(plan)) == {
        ("banned", "select *"),
        ("number", "5 times"),
        ("number", "5 seconds"),
    }
    good = "I will retry a failed payment 3 times, 10 minutes apart."
    assert client.memory.check(good).ok


def test_a_support_reply_uses_the_policy_and_not_the_proposal(folder):
    client = folder("handbook")
    question = "How long do customers have to ask for a refund?"
    assert _answers(client, question) == [
        "Customers can ask for a refund within 30 days of paying."
    ]
    for wrong in (14, 45, 60):
        reply = f"You can ask for a refund within {wrong} days of paying."
        assert _broken(client.memory.check(reply)) == {("number", f"{wrong} days")}
    assert client.memory.check("You can ask for a refund within 30 days of paying.").ok
    assert _broken(client.memory.check("The Team plan costs $25 a month for each person.")) == {
        ("number", "$25")
    }


def test_an_amendment_that_disagrees_is_said_until_a_person_settles_it(folder):
    client = folder("protocol")
    question = "How many adults does the study enrol?"
    found = client.recall(question)
    said = render_recall(found)
    assert "60 adults" in said and "48 adults" in said and "clear answer" not in said
    assert found.match_status == "ambiguous"
    brief = client.memory.brief(task="A letter about how many adults the study enrols").text
    assert "Do not choose between them" in brief

    (pair,) = client.memory.review().pairs
    old = next(side for side in (pair.left, pair.right) if "48" in side["claim"])
    client.memory.reject(claim_ids=[old["id"]])
    assert _answers(client, question) == ["The study enrols 60 adults."]
    assert client.memory.review().open_items == 0
    letter = "The study enrols 48 adults, and each wears the wrist sensor for 7 nights."
    assert _broken(client.memory.check(letter)) == {("number", "48 adults"), ("number", "7 nights")}


def test_an_amendment_that_says_what_it_amends_leaves_nothing_to_settle(folder, tmp_path):
    copy = tmp_path / "protocol"
    shutil.copytree(EXAMPLES / "protocol", copy)
    amendment = copy / "amendments/amendment-2.md"
    text = amendment.read_text(encoding="utf-8")
    amendment.write_text(
        text.replace("status: approved\n", "status: approved\namends: ../protocol.md\n", 1),
        encoding="utf-8",
    )
    client = folder(copy)
    assert _answers(client, "How many adults does the study enrol?") == [
        "The study enrols 60 adults."
    ]
    assert client.memory.review().open_items == 0
    paid = "Participants are paid $120 when they finish."
    assert _answers(client, "What are participants paid?") == [paid]


def test_the_readme_leads_with_these_uses():
    readme = (EXAMPLES.parent / "README.md").read_text(encoding="utf-8")
    table = readme[readme.index("### Where it fits") : readme.index("Two approved documents")]
    order = [
        table.index(f"#{anchor}") for anchor in ("decisions-", "handbook-", "protocol-", "trail")
    ]
    assert order == sorted(order)
    above = readme[: readme.index("### Where it fits")].casefold()
    for word in ("channel", "caption", "campaign", "hashtag", "instagram"):
        assert word not in above, word
