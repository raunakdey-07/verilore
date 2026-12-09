"""`check` and `brief` can be asked about a later moment.

A draft for a launch next week is checked against the lines approved then: a
rule that starts on launch day is not in force today, so checking against now
passes a draft that breaks it on the day it is published.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from verilore.api.models.writing import parse_valid_at

needs_db = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")


def test_a_date_or_a_zoned_time_and_nothing_vaguer():
    assert parse_valid_at("2030-01-02").isoformat() == "2030-01-02T00:00:00+00:00"
    assert parse_valid_at("2030-01-02T09:00:00+05:30").utcoffset().total_seconds() == 19800
    assert parse_valid_at("2030-01-02T09:00:00Z").utcoffset().total_seconds() == 0
    assert parse_valid_at(None) is None
    for vague in ("2030-01-02T09:00:00", "next week", "02/01/2030"):
        with pytest.raises(ValueError, match="a date .* or a time with its zone"):
            parse_valid_at(vague)


@needs_db
def test_a_rule_that_starts_later_is_checked_at_that_moment(tmp_path, monkeypatch):
    from verilore import Verilore

    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "launch.md").write_text(
        "---\nstatus: approved\nvalid_from: 2030-01-01\n---\n# Launch rules\n\n"
        "- Never use the word 'premium' in launch copy.\n"
    )
    corpus = Verilore(f"valid-at-{uuid4().hex[:12]}")
    corpus.sync(str(folder))
    draft = "Our premium plan launches today."

    today = corpus.memory.check(draft)
    on_launch = corpus.memory.check(draft, valid_at="2030-01-02T00:00:00+00:00")
    batch = corpus.memory.check_many([draft], valid_at="2030-01-02T00:00:00+00:00")

    assert today.ok, "the rule is not in force yet"
    assert not on_launch.ok, "on launch day the rule is in force"
    assert [f.quote for f in on_launch.findings] == ["premium"]
    assert [c.as_dict() for c in batch] == [on_launch.as_dict()]
    assert "premium" in corpus.memory.brief(valid_at="2030-01-02T00:00:00+00:00").text
