"""A word keeps its vowel signs, so a question finds its line in any spaced script (#377)."""

from __future__ import annotations

import unicodedata
import uuid

import pytest

from verilore import Verilore
from verilore import brief, review
from verilore.api.services import memory_query, memory_relevance, similarity
from verilore.check import check_draft
from verilore.words import mostly_another_script, words


@pytest.mark.parametrize(
    "text,expected",
    [
        ("कीमत ₹450 है", ["कीमत", "450", "है"]),
        ("চায়ের দাম", [unicodedata.normalize("NFC", "চায়ের"), "দাম"]),
        ("தேநீரின் விலை", ["தேநீரின்", "விலை"]),
        ("Cafe\u0301 au lait", ["café", "au", "lait"]),
        ("snake_case v1.2", ["snake_case", "v1", "2"]),
        ("done ✔\ufe0f today", ["done", "today"]),
    ],
)
def test_a_word_is_whole(text, expected):
    assert words(text) == expected


def test_every_part_of_the_product_splits_words_the_same_way():
    text = "असम चाय की कीमत"
    whole = {"असम", "चाय", "कीमत"}
    assert similarity.terms(text) == whole
    assert memory_relevance.terms(text) == whole
    assert brief._terms(text) == whole
    assert review._terms(text) == whole
    assert memory_query.tokens(text) == whole | {"की"}


def test_plain_english_terms_are_what_they_were():
    assert memory_relevance.terms("The 3dx v2 datastores_a changed") == {
        "dx",
        "v2",
        "datastore",
        "chang",
    }


HINDI = """---
status: approved
---

# वापसी नीति

- ग्राहक भुगतान के 30 दिनों के भीतर रिफंड मांग सकते हैं।
- असम गोल्ड चाय की कीमत ₹450 है।
- ऑफिस पुणे में है।
"""
BENGALI = """---
status: approved
---

# ফেরত নীতি

- আসাম গোল্ড চায়ের দাম ₹450।
- অফিস কলকাতায় অবস্থিত।
- দোকান সকাল 9টায় খোলে।
"""
TAMIL = """---
status: approved
---

# கொள்கை

- அசாம் கோல்ட் தேநீரின் விலை ₹450.
- அலுவலகம் சென்னையில் உள்ளது.
- கடை காலை 9 மணிக்கு திறக்கும்.
"""


@pytest.mark.parametrize(
    "document,question,answer",
    [
        (HINDI, "असम गोल्ड चाय की कीमत क्या है?", "₹450"),
        (HINDI, "रिफंड कितने दिनों में मिलता है?", "30"),
        (HINDI, "ऑफिस कहाँ है?", "पुणे"),
        (HINDI, "छुट्टियों का नियम क्या है?", None),
        (BENGALI, "চায়ের দাম কত?", "₹450"),
        (BENGALI, "অফিস কোথায়?", "কলকাতায়"),
        (BENGALI, "ছুটির নিয়ম কী?", None),
        (TAMIL, "தேநீரின் விலை என்ன?", "₹450"),
        (TAMIL, "அலுவலகம் எங்கே உள்ளது?", "சென்னையில்"),
        (TAMIL, "விடுமுறை எத்தனை நாட்கள்?", None),
    ],
)
def test_a_question_finds_its_line_and_no_other(monkeypatch, tmp_path, document, question, answer):
    # Not asked for by name: a question in another script takes this path itself.
    monkeypatch.delenv("VERILORE_LEXICAL", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    (tmp_path / "policy.md").write_text(document, encoding="utf-8")
    client = Verilore(f"script-{uuid.uuid4().hex[:8]}")
    client.sync(str(tmp_path))
    found = [claim.claim for claim in client.recall(question).current_memories]
    if answer is None:
        assert found == []
    else:
        assert len(found) == 1 and unicodedata.normalize("NFC", answer) in unicodedata.normalize(
            "NFC", found[0]
        )


def test_only_the_english_model_is_passed_over(monkeypatch):
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    assert memory_query.outside_the_model("चाय की कीमत क्या है?")
    assert not memory_query.outside_the_model("What does the Müller café cost?")
    assert not memory_query.outside_the_model("What does चाय cost at the Pune office?")
    assert not memory_query.outside_the_model("")
    monkeypatch.setenv("EMBEDDING_MODEL", "paraphrase-multilingual-MiniLM-L12-v2")
    assert not memory_query.outside_the_model("चाय की कीमत क्या है?")


def test_mostly_means_more_than_half_the_letters():
    assert mostly_another_script("Привет, OK")
    assert not mostly_another_script("₹450 → 30%")


def test_a_banned_word_is_not_found_inside_a_longer_one():
    memory = {"current_memories": [_line('Never say "कर".')]}
    assert check_draft("आज ही ऑर्डर करें।", memory).ok
    assert not check_draft("आज कर दो।", memory).ok


def _line(text):
    return {
        "id": "a" * 64,
        "key": "k",
        "claim": text,
        "value": text,
        "status": "CURRENT",
        "path": "rules.md",
        "version_id": "b" * 64,
        "evidence_ids": [],
    }
