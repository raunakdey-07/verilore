"""Lakh and crore are read as the amounts they are.

"Rs 1.5 lakh" is ₹1,50,000, and `check` called it a wrong price beside an
approved "₹1,50,000". A scale word is read only after a currency, so "1.5 lakh
users" stays a count, not money.
"""

from __future__ import annotations

import pytest

from verilore.check import _values, check_draft


@pytest.mark.parametrize(
    "written",
    ["Rs 1.5 lakh", "Rs 1.5 lakhs", "₹1,50,000", "₹150,000", "Rs 150000", "1.5 lakh rupees"],
)
def test_one_and_a_half_lakh_is_one_amount(written):
    assert [(kind, value) for kind, value, _t in _values(written)] == [("money", "150000")]


def test_crore_is_not_lakh_and_counts_are_not_money():
    assert _values("₹2 crore")[0][1] == _values("₹2,00,00,000")[0][1] == "20000000"
    assert _values("₹1 crore")[0][1] != _values("₹1 lakh")[0][1]
    assert not _values("1.5 lakh users")


def _check(draft: str, line: str):
    claim = {
        "id": "c1",
        "claim": line,
        "path": "kit.md",
        "section": "Plans",
        "version_id": "v",
        "key": "k",
        "value": line,
        "status": "CURRENT",
        "evidence_ids": [],
    }
    return check_draft(draft, {"corpus": "kit", "current_memories": [claim]})


def test_a_lakh_price_matches_and_a_wrong_one_is_caught():
    line = "The Enterprise plan costs ₹1,50,000 a year."
    assert _check("The Enterprise plan costs Rs 1.5 lakh a year.", line).ok
    wrong = _check("The Enterprise plan costs Rs 2 lakh a year.", line)
    assert [(f.kind, f.quote, f.expected) for f in wrong.findings] == [
        ("number", "Rs 2 lakh", "₹1,50,000")
    ]
