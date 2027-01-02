"""What a decision was chosen from is not what was decided.

A decision record lists the options it turned down, each written as a statement: "Use Go for
the command line". Every one was an approved line, so a brief told a coding agent to use Go,
and the document that replaced an old decision was quoted as saying to keep it.
"""

from __future__ import annotations

import pytest

from verilore.api.services.markdown_claims import is_decided_heading, not_chosen


def _options(*lines):
    """The texts set aside, of `(heading, text)` in one document titled "1. Rust"."""
    read = [(text, "0001.md", f"1. Rust > {heading}", text) for heading, text in lines]
    return not_chosen(read)


DECIDED = ("Decision", "We rewrite the command line in Rust.")


@pytest.mark.parametrize(
    "heading",
    [
        "Alternatives considered",
        "Considered Options",
        "Options considered",
        "3. Alternatives Considered",
        "Alternatives we rejected",
        "Pros and Cons of the Options",
        "Pros and Cons of the Options > Option 2: Go",
        "Alternatives",
        "Options",
        "Why not Go",
        "Decision > Alternatives considered",
        "Alternativas consideradas",
    ],
)
def test_an_option_is_set_aside(heading):
    assert _options(DECIDED, (heading, "Use Go.")) == {"Use Go."}


@pytest.mark.parametrize(
    "heading,text",
    [
        ("Consequences", "The binary is 4 MB."),
        ("Decision Outcome", 'Chosen option: "Use Rust", because it starts at once.'),
        ("Considered Options", "**Use Rust** (chosen)"),
        ("Considered Options", "Selected: Rust, because it starts at once."),
        ("Considered Options > Use Rust (chosen)", "It starts at once."),
        ("Considered Options > Decision", "We use Rust."),
        ("Optional dependencies", "Use Go."),
    ],
)
def test_what_was_chosen_stays(heading, text):
    assert _options(DECIDED, (heading, text)) == set()


def test_not_chosen_is_not_chosen():
    assert _options(DECIDED, ("Considered Options", "Use Go: not chosen, it needs a runtime."))


def test_the_options_of_a_command_are_not_a_decisions():
    assert (
        _options(("Usage", "Run the tool."), ("Options", "--verbose prints every step.")) == set()
    )


def test_a_document_that_says_nothing_else_keeps_its_lines():
    lines = [("Alternatives considered", "Use Go."), ("Status", "Status: Accepted")]
    assert _options(*lines) == set()


def test_a_decided_heading():
    assert is_decided_heading("1. Rust > Decision Outcome")
    assert is_decided_heading("1. Rust > 2. Decision > Storage")
    assert not is_decided_heading("1. Rust > Decision Drivers")
    assert not is_decided_heading("1. Rust > Decision framework")
    assert not is_decided_heading("Decision log > Context")


RUST = """# 1. Rewrite in Rust

Status: Accepted

## Context

- The tool ships as a 90 MB Node bundle.

## Decision

- We rewrite the command line in Rust.

## Alternatives considered

- Keep JavaScript with Bun binaries, at 100 MB each.
- Use Go for the command line tool.
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    from verilore import Verilore

    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    (tmp_path / "0001-rust.md").write_text(RUST, encoding="utf-8")
    made = Verilore(f"options-{tmp_path.name}", runtime=False)
    made.sync(str(tmp_path))
    return made


def test_a_brief_and_a_check_leave_the_options_out(client):
    brief = client.memory.brief(task="Add a command to the command line tool")
    assert "Rust" in brief.text and "Bun" not in brief.text and "Use Go" not in brief.text
    assert brief.withheld["not_chosen"] == 2
    assert "2 not chosen" in brief.text
    # How things stood before is not to be followed, and a status is nobody's rule.
    assert "Node bundle" not in brief.text and "Status" not in brief.text
    assert "1 on how things stood before a decision" in brief.text
    assert client.memory.check("The binaries are 100 MB each.").checked == 3


def test_a_question_nothing_answers_shows_the_option_and_says_so(client):
    from verilore.cli.render import render_recall

    said = render_recall(client.recall("Do we ship Bun binaries?"))
    assert "Keep JavaScript with Bun binaries" in said
    assert "an option that was considered, not what was decided" in said


def test_a_question_about_the_options_gets_them(client):
    answer = client.recall("Which alternatives to JavaScript Bun binaries were considered?")
    shown = [c.id for c in answer.current_memories] + [line.claim_id for line in answer.closest]
    assert set(answer.considered) & set(shown)


def test_a_caller_can_ask_for_them(client):
    answer = client.memory.current(include_states=["not_chosen"])
    assert any("Bun" in claim.claim for claim in answer.current_memories)
    assert not any("Bun" in claim.claim for claim in client.memory.current().current_memories)


def test_the_decision_stands_beside_an_answer_from_its_background(client):
    from verilore.cli.render import render_recall

    answer = client.recall("Does the tool ship as a Node bundle?")
    shown = [c.claim for c in answer.current_memories] + [line.claim for line in answer.closest]
    assert "The tool ships as a 90 MB Node bundle." in shown
    assert "We rewrite the command line in Rust." in shown
    assert len(answer.decided) == 1
    assert "0001-rust.md  (what it decided)" in render_recall(answer)


def test_a_row_of_an_index_leads_to_the_decision(client, tmp_path):
    index = "# Decisions\n\n- [1: Rewrite the tool](0001-rust.md): accepted in March\n"
    (tmp_path / "README.md").write_text(index, encoding="utf-8")
    client.sync(str(tmp_path))
    answer = client.recall("Rewrite the tool, accepted in March")
    shown = [c.claim for c in answer.current_memories] + [line.claim for line in answer.closest]
    assert "We rewrite the command line in Rust." in shown


ORDERS = """# 2. Store orders in one database

Status: Accepted

## Context

- Orders and payments were lost when the two databases disagreed.

## Decision

We will store orders in PostgreSQL, with:

- one schema for each shop
- backups of the orders database twice a day
"""


def test_the_sentence_that_opens_a_list_is_the_decision(client, tmp_path):
    (tmp_path / "0002-orders.md").write_text(ORDERS, encoding="utf-8")
    client.sync(str(tmp_path))
    answer = client.recall("Store orders in one database")
    shown = [c.claim for c in answer.current_memories] + [line.claim for line in answer.closest]
    # The first line of the section, before the items below it.
    assert "We will store orders in PostgreSQL, with:" in shown


@pytest.mark.parametrize(
    "sentence,opens",
    [
        ("We will store orders in PostgreSQL, with:", True),
        ("Adopt **trunk-based development** as follows:", True),
        ("We will use the following:", False),
        ("The decision is as follows:", False),
        ("[Describe the change we are making here]:", False),
        ("We store orders in PostgreSQL.", False),
    ],
)
def test_what_opens_a_decision(sentence, opens):
    from verilore.api.services.markdown_claims import _opens_a_decision

    assert _opens_a_decision(sentence) is opens
