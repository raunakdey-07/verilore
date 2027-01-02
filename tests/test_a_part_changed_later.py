"""A decision that holds except for a part says so, and shows what changed it.

"Accepted; the choice of model is superseded by 0002" keeps the record in force. Shown without
0002, its old model reads as the current one.
"""

from __future__ import annotations

import pytest

from verilore.api.services.as_written import SAID, said_of

ADVISOR = """# 1. An optional advisor

Status: accepted{status}

## Decision

An advisor explains one finding at a time, and it is off until somebody turns it on.
It calls the Claude API with the official client.
"""
ROUTER = """# 2. The advisor asks through a router

Status: accepted{status}

## Decision

The advisor calls OpenRouter, with the model named in the settings.
"""
OTHER = """# 3. Backups

Status: accepted

## Decision

Backups are copied to a second region every night.
"""


def recall(tmp_path, monkeypatch, question, old="", new="", more=()):
    from verilore import Verilore

    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    (tmp_path / "0001-advisor.md").write_text(ADVISOR.format(status=old), encoding="utf-8")
    (tmp_path / "0002-router.md").write_text(ROUTER.format(status=new), encoding="utf-8")
    (tmp_path / "0003-backups.md").write_text(OTHER, encoding="utf-8")
    for name, text in more:
        (tmp_path / name).write_text(text, encoding="utf-8")
    client = Verilore(f"part-{tmp_path.name}", runtime=False)
    client.sync(str(tmp_path))
    return client.memory.recall(question)


ASK = "An advisor explains one finding at a time"


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("; the choice of model is superseded by [2](0002-router.md)", "", "the choice of model"),
        ("", "\nSupersedes: the choice of model in [1](0001-advisor.md)", "the choice of model in"),
        ("", "\nAmends: 0001-advisor.md", "Amends"),
    ],
)
def test_whichever_of_the_two_says_it(tmp_path, monkeypatch, old, new, said):
    from verilore.cli.render import render_recall

    answer = recall(tmp_path, monkeypatch, ASK, old, new)
    (one,) = answer.changed_later
    assert (one.path, one.by) == ("0001-advisor.md", "0002-router.md")
    assert said in one.said and "OpenRouter" in one.written
    shown = render_recall(answer)
    assert "off until somebody turns it on" in shown
    assert "A part of 0001-advisor.md was changed later by 0002-router.md." in shown
    assert shown.index("finding at a time") < shown.index("calls OpenRouter")
    assert '"changed_later"' not in answer.canonical_json()
    assert answer.diagnostics()["changed_later"][0]["by"] == "0002-router.md"


def test_nothing_is_said_when_nothing_changed(tmp_path, monkeypatch):
    changed = "\nAmends: 0001-advisor.md"
    assert recall(tmp_path, monkeypatch, ASK).changed_later == []
    assert recall(tmp_path, monkeypatch, "Backups are copied", new=changed).changed_later == []


def test_a_proposal_has_changed_nothing_yet(tmp_path, monkeypatch):
    more = [("0004-local.md", "# 4. Local\n\nStatus: proposed\nAmends: 0001-advisor.md\n\nRun it.")]
    assert recall(tmp_path, monkeypatch, ASK, more=more).changed_later == []


def test_a_change_that_was_replaced_leads_to_its_replacement(tmp_path, monkeypatch):
    new = (
        "# 4. A local model\n\nStatus: accepted\nSupersedes: 0002-router.md\n\n"
        "## Decision\n\nThe advisor runs a model on the server itself.\n"
    )
    answer = recall(
        tmp_path, monkeypatch, ASK, new="\nAmends: 0001-advisor.md", more=[("0004-local.md", new)]
    )
    assert [one.by for one in answer.changed_later] == ["0004-local.md"]
    assert "on the server itself" in answer.changed_later[0].written


def test_the_sentence_that_says_it():
    body = "# 7. Ports\n\nIt opens 80. The 0009 port\nis kept. Rule 2 is replaced by\nADR-9 (TLS)."
    assert said_of(body, "docs/0009-tls.md") == "Rule 2 is replaced by ADR-9 (TLS)."
    assert said_of("See ADR-9.", "0009-tls.md") == "" == said_of("", "0009-tls.md")
    assert said_of("Replaced by ADR-90.", "0009-tls.md") == ""
    fields = "Status: accepted\nDate: 2026-11-15\nAmends: ADR-9 (its ports)\nOwner: Ana"
    assert said_of(fields, "0009-tls.md") == "Amends: ADR-9 (its ports)"
    long = "Amended by " + "ADR-7 (a rule that is not this one), " * 12 + "ADR-9 (its ports)"
    assert said_of(long, "0009-tls.md").endswith("ADR-9 (its ports)")
    assert len(said_of("Replaced by ADR-9 " + "and more " * 99, "0009-tls.md")) <= SAID + 8


def test_a_brief_says_it_over_the_lines_of_that_document(tmp_path, monkeypatch):
    from verilore import Verilore

    recall(tmp_path, monkeypatch, ASK, new="\nAmends: 0001-advisor.md")
    text = Verilore(f"part-{tmp_path.name}", runtime=False).memory.brief().text
    note = "(a part of it was changed later by 0002-router.md)"
    assert text.count(note) == 1
    assert text.index("0001-advisor.md") < text.index(note) < text.index("finding at a time")
