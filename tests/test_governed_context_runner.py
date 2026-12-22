"""A run records what the provider really sent, and never scores an answer that is not one.

The model is a fake transport: no network, no key, no database.
"""

from __future__ import annotations

import io
import json
import subprocess

import httpx
import pytest

from benchmarks.governed_context import run as bench
from verilore.write import INSTRUCTIONS

TASKS = bench.load_tasks(bench.SUITES["hard"][1])["tasks"]
BAD = "Assam Gold is a premium tea at Rs 9."


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setattr(bench, "commit", lambda: "a" * 40)


def _answer(text, finish="stop", **body):
    choice = {"finish_reason": finish, "message": {"content": text}}
    return httpx.Response(200, json={"model": "real/model-1", "choices": [choice], **body})


def _run(tmp_path, reply, *options, sleep=lambda seconds: None):
    """`reply(prompt, n)` answers call n. Returns (exit code, rows, prompts, output)."""
    prompts: list[dict] = []

    def handle(request):
        prompts.append(json.loads(request.content))
        return reply(prompts[-1]["messages"][1]["content"], len(prompts))

    args = bench.parser().parse_args(
        ["--suite", "hard", "--model", "m:free", "--out", str(tmp_path), "--delay", "1", *options]
    )
    out = io.StringIO()
    client = httpx.Client(transport=httpx.MockTransport(handle))
    code = bench.run(args, client=client, sleep=sleep, out=out)
    file = tmp_path / "results.jsonl"
    rows = [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
    return code, rows, prompts, out.getvalue()


def test_a_row_says_what_was_asked_and_what_came_back(tmp_path):
    usage = {"completion_tokens": 7}
    _, rows, prompts, out = _run(
        tmp_path,
        lambda prompt, n: _answer("Fine.", usage=usage, provider="Someone"),
        "--max-tokens",
        "900",
    )
    row = rows[0]
    assert (row["suite"], row["commit"], row["max_tokens"]) == ("hard", "a" * 40, 900)
    assert (row["model"], row["model_returned"]) == ("m:free", "real/model-1")
    assert (row["finish_reason"], row["provider"], row["usage"]) == ("stop", "Someone", usage)
    assert row["date"].endswith("+00:00")
    assert {body["max_tokens"] for body in prompts} == {900}, "one limit for every condition"
    assert "commit aaaaaaa" in out and "Model returned: real/model-1" in out


@pytest.mark.parametrize(
    "text, finish, why",
    [
        ("", "stop", "no text"),
        ("  \n", "length", "no text"),
        ("Assam Gold costs Rs 5", "length", "cut off at the token limit"),
        ("Assam", "content_filter", "ended with content_filter"),
    ],
)
def test_an_answer_that_is_not_one_is_invalid_and_not_scored(tmp_path, text, finish, why):
    code, rows, _, out = _run(tmp_path, lambda prompt, n: _answer(text, finish))
    assert code == 4
    assert {row["invalid"] for row in rows} == {why}
    assert {(row["passed"], row["forbidden"]) for row in rows} == {(None, None)}
    assert "| brief | 0 of 0 | 0 | 8 |" in out
    assert "INVALID" in out and "--max-tokens" in out


def test_the_first_draft_of_checked_is_a_row_and_costs_no_call(tmp_path):
    code, rows, prompts, _ = _run(tmp_path, lambda prompt, n: _answer("Fine."))
    assert code == 0
    assert len(prompts) == 32 and len(rows) == 40
    with_instructions = [p for p in prompts if INSTRUCTIONS in p["messages"][1]["content"]]
    assert len(with_instructions) == 8


def test_every_attempt_is_kept_and_the_first_is_scored_on_its_own(tmp_path):
    good = "Assam Gold is Rs 520 for a 250 g tin; steep it for 4 minutes."

    def reply(prompt, n):
        return _answer(good if "Your draft:" in prompt else BAD)

    code, rows, prompts, _ = _run(tmp_path, reply, "--conditions", "checked")
    assert code == 0 and len(prompts) == 16 and len(rows) == 16
    first, final = [row for row in rows if row["task"] == "assam-price"]
    assert (first["condition"], first["answer"]) == ("brief+instructions", BAD)
    assert (first["passed"], final["passed"]) == (False, True)
    assert (final["condition"], final["answer"]) == ("checked", good)
    assert [draft["answer"] for draft in final["drafts"]] == [BAD, good]
    assert final["attempts"] == 2


def test_an_empty_second_draft_does_not_replace_the_first(tmp_path):
    """`check` finds nothing in an empty text, so the empty draft used to win."""

    def reply(prompt, n):
        return _answer("", "length") if "Your draft:" in prompt else _answer(BAD)

    code, rows, _, _ = _run(tmp_path, reply, "--conditions", "checked")
    assert code == 4
    first, final = rows[:2]
    assert first["invalid"] is None and first["answer"] == BAD
    assert final["invalid"] == "no text" and final["findings_left"] is None
    assert [draft["answer"] for draft in final["drafts"]] == [BAD, ""]


def test_an_empty_first_draft_is_not_revised(tmp_path):
    _, rows, prompts, _ = _run(
        tmp_path, lambda prompt, n: _answer("", "length"), "--conditions", "checked"
    )
    assert len(prompts) == 8
    assert all(row["invalid"] == "no text" for row in rows)


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(502, text="bad gateway"),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"error": {"code": 502}, "message": {}}]}),
        httpx.ReadTimeout("slow"),
    ],
    ids=["502", "not json", "no choices", "error in the choice", "timeout"],
)
def test_a_provider_that_fails_stops_the_run_and_the_next_one_continues(tmp_path, failure):
    def reply(prompt, n):
        if n < 5:
            return _answer("Fine.")
        if isinstance(failure, Exception):
            raise failure
        return failure

    code, rows, _, out = _run(tmp_path, reply)
    assert code == 3 and "run again to resume" in out and "### m:free" in out
    code, more, prompts, _ = _run(tmp_path, lambda prompt, n: _answer("Fine."))
    assert code == 0 and len(prompts) == 28 and len(more) == 40


def test_a_stop_inside_checked_leaves_no_half_and_is_asked_again(tmp_path):
    def reply(prompt, n):
        return _answer(BAD) if n == 1 else httpx.Response(429, text="slow down")

    code, rows, _, _ = _run(tmp_path, reply, "--conditions", "checked")
    assert code == 3 and rows == []
    code, rows, _, _ = _run(tmp_path, lambda prompt, n: _answer("Fine."), "--conditions", "checked")
    assert code == 0 and len(rows) == 16


def test_an_invalid_answer_is_asked_again_and_its_last_row_counts(tmp_path):
    code, rows, _, _ = _run(tmp_path, lambda prompt, n: _answer("" if n == 1 else "Fine."))
    assert code == 4 and rows[0]["invalid"] == "no text"
    code, rows, prompts, out = _run(tmp_path, lambda prompt, n: _answer("Fine."))
    assert code == 0 and len(prompts) == 1
    assert len(rows) == 41, "the invalid row stays in the file"
    assert "| dump | 0 of 8 | 0 | 0 |" in out
    assert "asked again: 1." in out


def test_an_invalid_revision_asks_for_the_whole_of_checked_again(tmp_path):
    def reply(prompt, n):
        return _answer("", "length") if "Your draft:" in prompt else _answer(BAD)

    _run(tmp_path, reply, "--conditions", "checked")
    code, _, prompts, out = _run(
        tmp_path, lambda prompt, n: _answer("Fine."), "--conditions", "checked"
    )
    assert code == 0 and len(prompts) == 8
    assert "| brief+instructions | 0 of 8 | 0 | 0 |" in out


def test_every_call_waits_and_the_limit_on_calls_is_never_passed(tmp_path):
    waits: list[float] = []
    code, rows, prompts, _ = _run(
        tmp_path,
        lambda prompt, n: _answer(BAD),
        "--conditions",
        "checked",
        "--max-calls",
        "5",
        sleep=waits.append,
    )
    assert code == 3
    assert len(prompts) == 4 and waits == [1.0] * 3


@pytest.mark.parametrize(
    "change",
    [("--suite", "basic"), ("--max-tokens", "50"), ("commit",)],
    ids=["suite", "token limit", "commit"],
)
def test_results_made_another_way_are_not_mixed(tmp_path, monkeypatch, capsys, change):
    _run(tmp_path, lambda prompt, n: _answer("Fine."))
    before = (tmp_path / "results.jsonl").read_text()
    if change == ("commit",):
        monkeypatch.setattr(bench, "commit", lambda: "b" * 40)
        change = ()
    code, _, prompts, _ = _run(tmp_path, lambda prompt, n: _answer("Fine."), *change)
    assert code == 2 and prompts == []
    assert "--out" in capsys.readouterr().err
    assert (tmp_path / "results.jsonl").read_text() == before


def test_another_model_joins_the_same_results(tmp_path):
    _run(tmp_path, lambda prompt, n: _answer("Fine."))
    code, rows, prompts, out = _run(
        tmp_path, lambda prompt, n: _answer("Fine."), "--model", "n:free", "--max-tokens", "50"
    )
    assert code == 0 and len(prompts) == 32 and len(rows) == 80
    assert "### m:free" in out and "### n:free" in out


def test_a_real_run_refuses_uncommitted_changes(tmp_path, monkeypatch):
    monkeypatch.undo()
    folder = tmp_path / "benchmarks" / "governed_context"
    folder.mkdir(parents=True)
    monkeypatch.setattr(bench, "HERE", folder)

    def git(*args):
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", "-C", str(tmp_path), *who, *args], check=True, capture_output=True)

    with pytest.raises(bench.Refuse, match="git checkout"):
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
        bench.commit()
    git("init")
    (folder / "tasks.json").write_text("{}")
    git("add", ".")
    git("commit", "-m", "one")
    assert len(bench.commit()) == 40
    (tmp_path / "notes.txt").write_text("not part of the benchmark")
    assert len(bench.commit()) == 40
    (folder / "tasks.json").write_text("[]")
    with pytest.raises(bench.Refuse, match="uncommitted"):
        bench.commit()
