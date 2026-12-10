"""Each finding says where in the draft its words are, exactly.

`draft[start:end] == quote`, in the draft as given -- not a lower-cased, stripped
or re-spaced copy -- so a UI can underline the words. When a value is written
twice, the underline is on the occurrence the finding is about.
"""

from __future__ import annotations

from verilore.check import check_draft

LINES = [
    "The Team plan costs €30 a month.",
    "Free shipping on orders over €50.",
    "Never use the word “synergy” in any copy.",
    "Delivery takes at least 48 hours; do not promise delivery in under 48 hours.",
    "Monzo Perks costs £9 a month.",
    "Monzo Max costs £19 a month.",
]


def _check(draft: str):
    claims = [
        {
            "id": f"c{i}",
            "claim": line,
            "path": "kit.md",
            "section": "Kit",
            "version_id": "v",
            "key": f"k{i}",
            "value": line,
            "status": "CURRENT",
            "evidence_ids": [],
        }
        for i, line in enumerate(LINES)
    ]
    return check_draft(draft, {"corpus": "kit", "current_memories": claims})


def _spans(draft: str):
    found = _check(draft).findings
    for finding in found:
        if finding.start is not None:
            assert draft[finding.start : finding.end] == finding.quote, finding
    return found


def test_a_value_written_twice_is_underlined_where_it_is_wrong():
    draft = "The Team plan costs €30 a month.\r\nFree shipping on orders over €30 — today only."
    found = _spans(draft)
    wrong = [f for f in found if f.quote == "€30"]
    assert len(wrong) == 1, found
    assert wrong[0].start == draft.rindex("€30"), "the threshold, not the price"


def test_spans_hold_with_symbols_curly_quotes_and_crlf():
    draft = "“Synergy” is everything.\r\nPerks is £12 cheaper than Max — honest."
    found = _spans(draft)
    assert {f.kind for f in found} >= {"banned", "number"}, found
    assert all(f.start is not None for f in found), found


def test_a_quote_that_is_not_text_of_the_draft_has_no_span():
    from verilore.check import Finding, _with_span

    counted = Finding("limit", "c", "Captions are under 10 words.", "kit.md", "12 words", "x")
    placed = _with_span("One two three four five six seven eight nine ten eleven twelve.", counted)
    assert placed.start is None and placed.end is None


def test_a_bound_is_underlined_in_its_sentence():
    draft = "We ship fast.\nDelivery in 24 hours, promised."
    found = [f for f in _spans(draft) if f.kind == "bound"]
    assert found and draft[found[0].start : found[0].end] == "24 hours"


def test_the_span_is_in_the_dict_a_client_receives():
    finding = _spans("Free shipping on orders over €30.")[0]
    assert {"start", "end"} <= set(finding.as_dict())
