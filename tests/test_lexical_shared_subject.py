"""Lexical mode answers when every candidate shares the question's subject.

Lexical ranking drops words common to every candidate before it scores, because a
word every claim has cannot tell them apart. Two ways that went wrong:

* The words were counted over each claim's key and path as well as its text. A
  claim's key is built from its heading, so in a one-section file the heading's
  words were common to every claim: "What is the primary datastore?" lost
  "primary" and "datastore", scored 0.0, and abstained on the README's own ADR
  example.
* When every word of the question is in every claim's own text, nothing was left
  to score with, and it abstained on a question each of those claims answers.

Model-free by construction (`VERILORE_LEXICAL=1`), so these hold in any
environment.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")

APPROVED = "---\nstatus: approved\n---\n"


def _ask(tmp_path, monkeypatch, text: str, question: str):
    from verilore import Verilore

    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "notes.md").write_text(APPROVED + text)
    corpus = Verilore(f"lexical-subject-{uuid4().hex[:12]}")
    corpus.sync(str(folder))
    response = corpus.memory.query(question)
    shown = [c.claim for c in response.current_memories]
    return response.diagnostics()["match_status"], shown


def test_a_heading_that_names_the_subject_does_not_hide_the_answer(tmp_path, monkeypatch):
    status, shown = _ask(
        tmp_path,
        monkeypatch,
        "# Primary datastore\n\n- PostgreSQL 16 with three replicas.\n"
        "- Writes go to the primary in Mumbai.\n",
        "What is the primary datastore?",
    )
    assert status != "abstained", (status, shown)
    assert "PostgreSQL 16 with three replicas." in shown


def test_claims_that_all_name_the_subject_are_offered_not_withheld(tmp_path, monkeypatch):
    status, shown = _ask(
        tmp_path,
        monkeypatch,
        "# Storage\n\n- The primary datastore is PostgreSQL 16.\n"
        "- The primary datastore runs three replicas.\n",
        "What is the primary datastore?",
    )
    # Both claims answer it and nothing in the question ranks one above the
    # other, so the honest verdict is a tie the reader settles.
    assert status == "ambiguous", (status, shown)
    assert "The primary datastore is PostgreSQL 16." in shown


def test_a_distinguishing_word_still_picks_one_claim(tmp_path, monkeypatch):
    status, shown = _ask(
        tmp_path,
        monkeypatch,
        "# Pricing\n\n- The Pro plan costs 29 euros a month.\n"
        "- The Team plan costs 79 euros a month.\n- The Lite plan costs 9 euros a month.\n",
        "How much is the Pro plan?",
    )
    assert status == "confident", (status, shown)
    assert shown == ["The Pro plan costs 29 euros a month."]


def test_a_question_about_something_absent_still_abstains(tmp_path, monkeypatch):
    status, shown = _ask(
        tmp_path,
        monkeypatch,
        "# Acme\n\n- Acme ships orders from Pune.\n- Acme support answers within 4 hours.\n",
        "What does Acme's pricing look like?",
    )
    assert status == "abstained", (status, shown)
    assert shown == []
