"""A brand's shortest rules are rules."""

from __future__ import annotations

import pytest

from verilore.api.services.markdown_claims import _declarative


@pytest.mark.parametrize(
    "line",
    [
        "No emojis",
        "**No** jargon",
        "Use Rust.",
        "Never beg",
        "Don’t shout",
        "Price: $20",
        "Port: 80",
    ],
)
def test_a_short_rule_or_labelled_number_is_a_statement(line):
    assert _declarative(line)


@pytest.mark.parametrize(
    "line", ["Grafana", "No", "No.", "N/A", "Yes.", "Kafka", "Notion", "Usage", "CTA: Buy"]
)
def test_a_name_or_a_lone_word_is_not(line):
    assert not _declarative(line)


def test_a_brief_carries_the_short_rules(tmp_path, monkeypatch):
    import uuid

    from verilore import Verilore

    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    (tmp_path / "voice.md").write_text("# Voice\n\n- No emojis\n- Slack\n- Our voice is warm\n")
    client = Verilore(f"short-{uuid.uuid4().hex[:8]}")
    client.sync(str(tmp_path))
    lines = client.memory.brief().text.splitlines()
    assert "- No emojis" in lines and "- Slack" not in lines
