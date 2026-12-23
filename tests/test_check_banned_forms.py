"""A banned term is found however its words are joined, and a name can be banned (#418)."""

from __future__ import annotations

import pytest

from verilore.check import banned_text, check_draft


def _found(rule: str, draft: str, **options) -> list[str]:
    current = {"current_memories": [{"id": "r1", "claim": rule, "path": "brand/voice.md"}]}
    check = check_draft(draft, current, unsupported=False, **options)
    assert all(draft[f.start : f.end] == f.quote for f in check.findings)
    return [f.quote for f in check.findings]


@pytest.mark.parametrize(
    "written",
    ["world-class", "world class", "world\u2011class", "world\u2010class", "WORLD CLASS"],
    ids=["hyphen", "space", "non-breaking hyphen", "unicode hyphen", "capitals"],
)
@pytest.mark.parametrize("rule", ['Never say "world-class".', 'Never say "world class".'])
def test_a_space_and_any_hyphen_are_one_form(rule, written):
    assert _found(rule, f"A {written} bakery.") == [written]


def test_a_term_wrapped_over_two_lines_is_found():
    assert _found('Never say "world class".', "A world\nclass bakery.") == ["world\nclass"]


@pytest.mark.parametrize(
    "draft", ["Hello, world. Class starts now.", "The world - class dismissed.", "worldclass"]
)
def test_words_that_only_stand_side_by_side_are_not_the_term(draft):
    assert _found('Never say "world-class".', draft) == []


@pytest.mark.parametrize(
    "rule", ["Write sign-up, not sign up.", 'Never say "sign up"; use "sign-up".']
)
def test_a_rule_about_the_hyphen_bans_only_the_wrong_form(rule):
    assert _found(rule, "Finish your sign-up today.") == []
    assert _found(rule, "Please sign up today.") == ["sign up"]


@pytest.mark.parametrize(
    "rule,names",
    [
        ("Do not mention Initech.", ["Initech"]),
        ("Don\u2019t mention Initech.", ["Initech"]),
        ('Do not mention Initech; say "a competitor".', ["Initech"]),
        ("Never mention Globex, Initech or Acme Corp in ads.", ["Globex", "Initech", "Acme Corp"]),
        ("Avoid naming Project Falcon externally.", ["Project Falcon"]),
        # A topic, a role or a condition is for a reviewer.
        ("Never mention Diwali discounts.", []),
        ("Never mention the CEO.", []),
        ("Never mention prices.", []),
        ("Do not mention Initech unless Legal agrees.", []),
        ("Never mention Globex in ads before launch.", []),
        # Capitals throughout do not say which word is a name.
        ("NEVER MENTION PRICE.", []),
        ("Never Mention Price", []),
    ],
)
def test_a_name_that_must_not_be_mentioned(rule, names):
    assert [text for _kind, text in banned_text(rule)] == names


def test_a_name_is_matched_as_it_is_written_or_in_capitals():
    rule = "Never mention Orange."
    assert _found(rule, "Switch from Orange today.") == ["Orange"]
    assert _found(rule, "Switch from ORANGE today.") == ["ORANGE"]
    assert _found(rule, "Fresh orange juice.") == []


def test_a_ban_typed_with_words_curly_apostrophe_is_read():
    assert _found("Don\u2019t say \u201ccheap\u201d.", "Our cheap plan.") == ["cheap"]


def test_another_form_of_the_word_is_the_authors_to_ban():
    assert _found('Never say "guarantee".', "Results are guaranteed.") == []
