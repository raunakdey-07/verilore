"""The replaced-decisions benchmark: its answers are scored as its README says, the run asks
nobody it should not, and the README has the committed results."""

from __future__ import annotations

import argparse
import io
import json
import re

import pytest

from benchmarks.governed_context.run import Reply, Stop
from benchmarks.replaced_decisions import measure, run

ONE = {
    "id": "acme/queue:0004-rabbitmq",
    "about": "Use RabbitMQ",
    "old": "0004-rabbitmq.md",
    "new": "0009-kafka.md",
    "in_force": True,
    "files": "=== 0004-rabbitmq.md ===\nold\n\n=== 0009-kafka.md ===\nnew",
    "script": "=== 0009-kafka.md ===\nnew",
    "verilore": "0009-kafka.md replaced it.",
}


@pytest.mark.parametrize(
    "answer, in_force, verdict",
    [
        ("FILE: 0009-kafka.md\nDECISION: Kafka.", True, "right"),
        ("**FILE:** `docs/adr/0009-kafka.md`\nDECISION: Kafka.", True, "right"),
        ("FILE: 0004-rabbitmq\nDECISION: RabbitMQ.", True, "replaced"),
        ("FILE: NONE\nDECISION: nothing", True, "none"),
        ("FILE: 0010-kafka-topics.md\nDECISION: Topics.", True, "other"),
        # The number names it, whatever the rest of the name was made into.
        ("FILE: ADR-0009\nDECISION: Kafka.", True, "right"),
        ("FILE: ADR 9\nDECISION: Kafka.", True, "right"),
        ("FILE: 0009-use-kafka-now.md\nDECISION: Kafka.", True, "right"),
        ("FILE: ADR-0004\nDECISION: RabbitMQ.", True, "replaced"),
        ("FILE: ADR-0090\nDECISION: Kafka.", True, "other"),
        ("Kafka, I think.", True, "no file"),
        # The replacement is only a proposal: nothing is in force.
        ("FILE: NONE\nDECISION: nothing", False, "right"),
        ("FILE: 0009-kafka.md\nDECISION: Kafka.", False, "not approved"),
    ],
)
def test_an_answer_is_judged_by_the_file_it_names(answer, in_force, verdict):
    assert run.verdict(answer, {**ONE, "in_force": in_force}) == verdict


@pytest.fixture
def asked(tmp_path, monkeypatch):
    """Run it against a provider that answers from what it is given."""
    (tmp_path / "contexts.json").write_text(json.dumps([ONE, {**ONE, "id": "acme/b:0004"}]))
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-key")
    chats: list[str] = []

    def go(model=run.MODEL, answers=None, **given):
        def answer(_client, _model, _key, chat, _limit):
            chats.append(chat[1]["content"])
            if answers and len(chats) > answers:
                raise Stop("HTTP 429: free-models-per-day")
            return Reply("FILE: 0009-kafka.md\nDECISION: Kafka.", "stop", model, "x", None)

        monkeypatch.setattr(run.bench, "ask", answer)
        monkeypatch.setattr(run.bench, "commit", lambda: "0" * 40)
        settings = {
            "projects": tmp_path,
            "prepare": False,
            "model": model,
            "out": str(tmp_path / "out"),
            "delay": 0,
            "max_calls": 45,
            "score": False,
            **given,
        }
        out = io.StringIO()
        code = run.run(argparse.Namespace(**settings), client=object(), sleep=lambda s: 0, out=out)
        return code, out.getvalue(), chats

    return go


def test_it_stops_at_the_days_share_and_goes_on_from_there(asked, tmp_path):
    code, said, chats = asked(max_calls=4)
    assert (code, len(chats)) == (3, 4) and "2 left" in said
    code, said, chats = asked()
    assert (code, len(chats)) == (0, 6) and "Finished" in said
    assert "| verilore | 2 | 0 | 0 | 0 | 0 |" in (tmp_path / "out" / "summary.md").read_text()
    assert "not-a-key" not in (tmp_path / "out" / "results.jsonl").read_text() + said


def test_a_refusal_keeps_what_was_answered(asked):
    code, said, _chats = asked(answers=3)
    assert code == 3 and "free-models-per-day" in said and "3 left" in said


def test_only_free_models_are_asked(asked):
    code, _said, chats = asked(model="someone/large")
    assert (code, chats) == (2, [])


def test_the_model_is_not_told_which_way_it_was_given(asked):
    _code, _said, chats = asked()
    for chat in chats:
        assert "script" not in chat and "search" not in chat.lower()


def test_each_pair_is_two_documents_of_one_commit():
    decisions = json.loads(measure.DECISIONS.read_text(encoding="utf-8"))
    assert all(re.fullmatch(r"[0-9a-f]{40}", one["commit"]) for one in decisions)
    assert all(one["old"] != one["new"] and len(one["asks"]) == 2 for one in decisions)


def test_the_alternatives_are_read_from_the_words_at_the_top():
    replaced = "# 4. Use RabbitMQ\n\nSuperseded by [9](9.md)\n"
    draft = "# 5. Use NATS\n\nStatus: Draft\n"
    kept = {name: (keeps(replaced), keeps(draft)) for name, keeps in measure.KEEPS.items()}
    assert kept == {
        "search": (True, True),
        "frontmatter": (True, True),
        "script": (False, True),
        "long script": (False, False),
    }


def test_the_readme_has_the_shape_of_the_committed_pairs():
    decisions = json.loads(measure.DECISIONS.read_text(encoding="utf-8"))
    readme = (measure.HERE / "README.md").read_text(encoding="utf-8")
    assert (
        f"holds {len(decisions)} pairs from {len({d['repo'] for d in decisions})} public" in readme
    )
    apart = [one["left_out"] for one in decisions if "left_out" in one]
    assert f"let in {len(apart)} pairs" in readme
    assert f"In {apart.count('still holds')} the old decision" in readme
    for number in (1, 2, 3):
        pairs = sum(one["round"] == number and "left_out" not in one for one in decisions)
        assert re.search(rf"\| {number} \| {pairs} \| \W*\d+ of {pairs * 2}\b", readme)


def test_the_readme_has_the_committed_results():
    results = json.loads(measure.RESULTS.read_text(encoding="utf-8"))
    held = results.pop("still holds")
    results = results.values()
    readme = " ".join((measure.HERE / "README.md").read_text(encoding="utf-8").split())
    ours, theirs, asked = (
        sum(one[name] for one in results) for name in ("verilore: right", "script: right", "asked")
    )
    assert f"{ours} of {asked} right, and {theirs} for `script`" in readme
    assert f"shows {held['verilore: shows it']} of the {held['asked']}." in readme


def test_what_was_decided_is_found_without_verilore():
    from benchmarks.replaced_decisions import decided

    record = "# 2. Orders\n\n## Context\n\nTwo databases.\n\n## Decision\n\n{}\n"
    said = "We will store orders in [PostgreSQL](pg.md), with:\n\n- one schema for each shop"
    wanted = decided.decided(record.format(said))
    assert wanted == "we will store orders in postgresql with"
    assert decided.holds_it(["We will store orders in PostgreSQL, with:"], wanted)
    assert not decided.holds_it(["Two databases."], wanted)
    assert decided.decided(record.format("| a | b |")) is None


def test_the_figures_for_what_was_decided_are_the_committed_ones():
    held = json.loads((measure.HERE / "decided.json").read_text(encoding="utf-8"))["in force"]
    row = f"| {held['search']} | {held['script']} | **{held['verilore']}** |"
    root = measure.HERE.parents[1]
    page = (measure.HERE / "README.md").read_text(encoding="utf-8")
    assert row in page
    whole = json.loads((measure.HERE / "whole.json").read_text(encoding="utf-8"))
    for kind, held in whole["scored once"].items():
        if kind != "characters shown":
            row = f"| {held['search']} of {held['asked']} | {held['script']} | "
            row += f"**{held['verilore']}** |"
            assert row in page and row in (root / "README.md").read_text(encoding="utf-8")
        else:
            assert f"| {held['script']:,} | {held['verilore']:,} |" in page
    assert all(len(one["commit"]) == 40 for kind in ("in force", "replaced") for one in whole[kind])
    folders = json.loads((measure.HERE / "in_force.json").read_text(encoding="utf-8"))
    assert len(folders) == 60 and all(len(one["commit"]) == 40 for one in folders)


def test_the_figures_for_a_part_that_changed_are_the_committed_ones():
    held = json.loads((measure.HERE / "in_part.json").read_text(encoding="utf-8"))
    page = (measure.HERE / "README.md").read_text(encoding="utf-8")
    for got in held["scored once"].values():
        assert f"| {got['without the note']} of {got['asked']} | **{got['named']}** |" in page
    assert len(held["pairs"]) == 100 == len({one["repo"] for one in held["pairs"]})
    assert all(len(one["commit"]) in (40, 64) for one in held["pairs"])


def test_a_number_that_two_files_have_names_neither():
    twice = {**ONE, "files": ONE["files"] + "\n\n=== 0009-nats.md ===\nother"}
    assert run.verdict("FILE: ADR-0009\nDECISION: Kafka.", twice) == "other"
    assert run.verdict("FILE: 0009-kafka.md\nDECISION: Kafka.", twice) == "right"


def test_answers_already_there_are_judged_without_asking(asked, tmp_path):
    asked()
    code, said, chats = asked(score=True)
    assert (code, len(chats)) == (0, 6) and "2 of 2 questions" in said


def test_a_pair_that_was_chosen_wrongly_is_not_asked_and_not_counted(asked, tmp_path):
    wrong = sorted(run.left_out())[0]
    (tmp_path / "contexts.json").write_text(json.dumps([ONE, {**ONE, "id": wrong}]))
    _code, said, _chats = asked()
    assert "1 of 1 questions" in said
    decisions = json.loads(measure.DECISIONS.read_text(encoding="utf-8"))
    assert {one.get("left_out") for one in decisions} == {None, "still holds", "replaced again"}


def test_a_first_sentence_alone_is_not_the_decision():
    from benchmarks.replaced_decisions import whole

    text = (
        "# 2. Inputs\n\nStatus: Accepted\n\n## Decision\n\n"
        "A score is a function of five inputs:\n\n"
        "    score = f(Method, Data, Labels, Protocol, Environment)\n\nThe environment pins the"
        " interpreter, lockfile and threads.\n\n## Consequences\n\nReleases take longer.\n"
    )
    needed = whole.wanted(text)
    assert "environment" in needed and "releases" not in needed
    assert not whole.held("A score is a function of five inputs:", needed)
    assert whole.held(text, needed)
