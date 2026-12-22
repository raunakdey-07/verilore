"""A draft is a draft however its frontmatter was typed or saved."""

from __future__ import annotations

import pytest

from verilore.api.services.markdown_claims import declared_states, document_state
from verilore.api.services.parser import FrontmatterWarning, parse_markdown

BODY = "# Offer\n\n- Everything is free this week.\n"


@pytest.mark.parametrize(
    "raw",
    [
        "\ufeff---\nstatus: draft\n---\n" + BODY,
        "\ufeff---\r\nstatus: draft\r\n---\r\n" + BODY,
        "---\nStatus: draft\n---\n" + BODY,
        "---\nSTATE: Draft\n---\n" + BODY,
        "---\ndraft: true\n---\n" + BODY,
        "---\nDraft: true\nstatus: approved\n---\n" + BODY,
    ],
)
def test_a_draft_is_read_as_a_draft(raw):
    metadata, body = parse_markdown(raw)
    assert document_state(metadata)[0] == "draft"
    assert "draft" in declared_states(metadata)
    assert body.startswith("# Offer")


@pytest.mark.parametrize("field", ["Valid_until", "valid-until", "Valid until"])
def test_an_end_date_is_read_however_the_field_is_typed(field):
    metadata, _ = parse_markdown(f"---\n{field}: 2026-11-06\n---\n{BODY}")
    assert str(metadata["valid_until"]) == "2026-11-06"


def test_the_exact_field_wins_over_another_spelling():
    metadata, _ = parse_markdown(f"---\nStatus: draft\nstatus: approved\n---\n{BODY}")
    assert metadata["status"] == "approved"
    assert metadata["Status"] == "draft"


def test_other_fields_keep_their_names():
    metadata, _ = parse_markdown(f"---\ntitle: A\nReview Owner: Priya\ndraft: false\n---\n{BODY}")
    assert metadata["Review Owner"] == "Priya"
    assert declared_states(metadata) == []


def test_toml_frontmatter_is_reported_and_nothing_is_served_from_it():
    raw = '+++\nstatus = "draft"\n+++\n' + BODY
    metadata, _, warnings = parse_markdown(raw, collect_warnings=True)
    assert metadata == {}
    assert [w.code for w in warnings] == [FrontmatterWarning.UNPARSEABLE]
