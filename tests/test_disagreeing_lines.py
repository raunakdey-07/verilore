"""Two approved lines that disagree are both shown, wherever one of them is."""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.cli.render import render_recall
from verilore.review import likely_pairs, pairs_with


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    return Verilore(f"pair-{uuid.uuid4().hex[:8]}")


def _sync(client, folder, **files):
    for name, lines in files.items():
        body = "".join(f"- {line}\n" for line in lines)
        (folder / f"{name}.md").write_text(f"# {name.title()}\n\n{body}")
    assert client.sync(str(folder)).failed == 0


STUDY = {
    "protocol": ["Participants: 48 adults aged 21 to 45.", "Visits happen every 14 days."],
    "amendment": ["Participants: 60 adults aged 21 to 50."],
}


def test_recall_names_the_other_line(client, tmp_path):
    _sync(client, tmp_path, **STUDY)
    answer = client.recall("Which adults are participants?")
    shown = render_recall(answer)
    assert "48 adults" in shown and "60 adults" in shown
    assert "clear answer" not in shown
    assert answer.match_status == "ambiguous"
    assert answer.disagreements[0].reasons
    assert answer.public_dict()["disagreements"][0]["other_path"] in ("amendment.md", "protocol.md")
    # A diagnostic: the receipt covers the same bytes with and without it.
    assert "disagreements" not in answer.canonical_json()


def test_an_answer_nothing_disagrees_with_is_still_clear(client, tmp_path):
    _sync(client, tmp_path, **STUDY)
    answer = client.recall("How often do visits happen?")
    assert not answer.disagreements
    assert "clear answer" in render_recall(answer)


def test_the_same_line_in_two_files_agrees(client, tmp_path):
    line = ["Visits happen every 14 days."]
    _sync(client, tmp_path, protocol=line, summary=["Visits happen every 14 days"])
    assert not client.recall("How often do visits happen?").disagreements


def test_the_brief_prints_the_pair_apart(client, tmp_path):
    _sync(client, tmp_path, **STUDY)
    brief = client.memory.brief(task="Describe the participants")
    apart = brief.text[brief.text.index("may disagree") :]
    assert "48 adults" in apart and "60 adults" in apart
    assert len(brief.disagreements) == 1


def _lines(*texts):
    return [
        {"id": f"{at:02d}" * 32, "claim": text, "path": f"{at}.md"} for at, text in enumerate(texts)
    ]


def test_review_pairs_a_line_with_a_longer_one():
    pairs, _settled = likely_pairs(
        _lines(
            "Retries are capped at 5 with exponential back-off.",
            "Retries are capped at 8.",
        )
    )
    assert [pair.reasons for pair in pairs] == [("different numbers: 5 / 8",)]


def test_a_longer_line_that_repeats_the_number_is_no_pair():
    pairs, _settled = likely_pairs(
        _lines(
            "The Team plan costs $20 a month and includes 5 projects with priority support.",
            "The Team plan costs $20.",
        )
    )
    assert pairs == []


def test_one_line_against_all_finds_what_all_against_all_does():
    lines = _lines(
        "Retries are capped at 5 with exponential back-off.",
        "Retries are capped at 8.",
        "The Team plan costs $20 a month.",
        "The Team plan costs $25 a month.",
        "Never ship orders on a Sunday.",
        "Ship orders on a Sunday.",
        "Use Indian English spelling.",
        "Use American spelling in all copy.",
    )
    every, _settled = likely_pairs(lines)
    assert len(every) == 4
    one_by_one = {
        pair.id: pair.score for line in lines for pair in pairs_with(line, lines, limit=50)
    }
    assert one_by_one == {pair.id: pair.score for pair in every}
