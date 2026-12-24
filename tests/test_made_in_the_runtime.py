"""A brief and a check are made in the runtime, and only the result is sent (#385).

It used to send every approved line over its socket for the command to render, which at
25,000 lines took longer than using no runtime.
"""

from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest

from verilore import Verilore
from verilore.api import runtime

LINES = [
    "The Pro plan costs 29 euros a month.",
    "The Team plan costs 79 euros a month.",
    "Never use the word 'cheap'.",
    "Never claim that a plan is unlimited.",
    "Delivery to Berlin takes 3 days.",
]
DRAFT = "Our cheap Pro plan costs 25 euros a month, and delivery takes 5 days."


@pytest.fixture
def kit(monkeypatch, tmp_path):
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    for name, extra in (("plans", ""), ("old", "- The Pro plan costs 31 euros a month.\n")):
        body = extra or "".join(f"- {line}\n" for line in LINES)
        (tmp_path / f"{name}.md").write_text(f"---\nstatus: approved\n---\n\n# Plans\n\n{body}")
    memory = Verilore(f"made-{uuid4().hex[:10]}")
    memory.sync(str(tmp_path))
    return memory


@pytest.fixture
def through(kit, monkeypatch):
    """The same corpus, read through a runtime whose socket is a JSON round trip."""
    asked = []

    def call(payload, *, timeout=30.0, connect_timeout=1.0):
        sent = json.loads(json.dumps(payload))
        try:
            answer = asyncio.run(runtime._dispatch(sent["op"], sent, runtime._Runtime()))
        except Exception as exc:  # noqa: BLE001 - as `_serve_one` does
            return {"ok": False, "error": runtime._error(exc)}
        reply = {"ok": True, "result": answer}
        if isinstance(answer, runtime._Answered):
            reply["diagnostics"] = answer.diagnostics
        wire = json.dumps(reply)
        asked.append((sent["op"], len(wire)))
        return json.loads(wire)

    monkeypatch.setattr(runtime, "call", call)
    monkeypatch.delenv("VERILORE_LEXICAL")
    client = Verilore(kit.name, runtime=True)
    client.asked = asked
    return client


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"task": "a post about the Pro plan", "max_chars": 500},
        {"max_tokens": 200, "must": ["old.md"]},
        {"path_prefix": "plans.md"},
        {"valid_at": "2030-01-01T00:00:00+00:00"},
    ],
)
def test_a_brief_is_the_same_brief(kit, through, options):
    assert through.memory.brief(**options) == kit.memory.brief(**options)
    assert [op for op, _size in through.asked] == ["brief"]


@pytest.mark.parametrize(
    "options",
    [{}, {"unsupported": False}, {"supported_by": "25 euros"}, {"path_prefix": ["plans.md"]}],
)
def test_a_check_is_the_same_check(kit, through, options):
    made, here = through.memory.check(DRAFT, **options), kit.memory.check(DRAFT, **options)
    assert made == here and made.as_dict() == here.as_dict()
    assert not made.ok
    assert [op for op, _size in through.asked] == ["check"]


def test_a_limit_that_is_too_small_is_the_same_error(kit, through):
    for memory in (kit, through):
        with pytest.raises(ValueError, match="max_chars must be at least 400"):
            memory.memory.brief(max_chars=10)


def test_a_corpus_that_is_not_there_is_the_same_error(through):
    from verilore.sdk import MemoryClientError

    with pytest.raises(MemoryClientError) as failure:
        through.memory.brief("nobody-made-this")
    assert failure.value.code == "corpus_not_found"
