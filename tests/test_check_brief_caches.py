"""`check` and `brief` cache what they derive from a line's text, never whose line it is.

Both read every approved line of a corpus on every call, and most of that work is
a pure function of the text: the stemmed words, the values and their subject, the
pattern for a banned phrase. That work is cached. What a line *is* -- its claim id,
path and version -- is not, so two lines that say the same words in two documents
are still cited separately, each as itself.
"""

from __future__ import annotations

from verilore import brief, check


def _claim(claim_id: str, path: str) -> dict[str, str]:
    return {
        "id": claim_id,
        "claim": "The Pro plan costs 29 euros a month.",
        "path": path,
        "version_id": f"v-{claim_id}",
        "section": "Pricing",
    }


def test_a_cached_fact_cites_the_claim_it_was_asked_about():
    first = check._facts(_claim("c1", "a.md"))
    hits_before = check._fact_parts.cache_info().hits
    second = check._facts(_claim("c2", "b.md"))

    assert check._fact_parts.cache_info().hits > hits_before, "the second line was not cached"
    assert [f.claim["id"] for f in first] == ["c1"]
    assert [f.claim["id"] for f in second] == ["c2"]
    assert [f.claim["path"] for f in second] == ["b.md"]
    assert [(f.values, f.subject) for f in first] == [(f.values, f.subject) for f in second]


def test_a_banned_phrase_is_compiled_once_and_still_matches_its_plural():
    check._text_pattern.cache_clear()
    assert check._find_text("Our synergies are real.", "synergy") == "synergies"
    assert check._find_text("More synergy.", "synergy") == "synergy"
    assert check._text_pattern.cache_info().currsize == 1
    assert check._find_text("Mailchimp works.", "MailChimp", exact=True) is None


def test_brief_terms_cannot_be_changed_by_a_caller():
    terms = brief._terms("Launching the winter captions")
    assert isinstance(terms, frozenset)
    assert brief._terms("Launching the winter captions") is terms
    assert {"launch", "winter", "caption"} <= terms
