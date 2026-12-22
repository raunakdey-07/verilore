"""The embedder's tokenizer does the same on tokenizers 0.x and 1.x.

Whichever version is installed runs these. CI runs them on both: the
`embedding-backends` job has the older one until its last step.
"""

from __future__ import annotations

import json

import pytest

from verilore.api.services import embedder

VOCAB = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "jobs", "run", "on", "kafka", "##s", "."]


@pytest.fixture
def tokenizer(tmp_path, monkeypatch):
    pytest.importorskip("tokenizers")
    special = [
        {
            "id": VOCAB.index(token),
            "content": token,
            "single_word": False,
            "lstrip": False,
            "rstrip": False,
            "normalized": False,
            "special": True,
        }
        for token in VOCAB[:4]
    ]
    path = tmp_path / "tokenizer.json"
    path.write_text(
        json.dumps(
            {
                "version": "1.0",
                # What the file says must lose to what the embedder asks for.
                "truncation": {
                    "direction": "Right",
                    "max_length": 5,
                    "strategy": "LongestFirst",
                    "stride": 0,
                },
                "padding": None,
                "added_tokens": special,
                "normalizer": {
                    "type": "BertNormalizer",
                    "clean_text": True,
                    "handle_chinese_chars": True,
                    "strip_accents": None,
                    "lowercase": True,
                },
                "pre_tokenizer": {"type": "BertPreTokenizer"},
                "post_processor": {
                    "type": "BertProcessing",
                    "sep": ["[SEP]", 3],
                    "cls": ["[CLS]", 2],
                },
                "decoder": None,
                "model": {
                    "type": "WordPiece",
                    "unk_token": "[UNK]",
                    "continuing_subword_prefix": "##",
                    "max_input_chars_per_word": 100,
                    "vocab": {token: i for i, token in enumerate(VOCAB)},
                },
            }
        )
    )
    monkeypatch.setattr(embedder, "_from_cache", lambda *args, **kwargs: str(path))
    return embedder._load_tokenizer("any", local_files_only=True)


def test_a_batch_is_padded_to_its_longest_text(tokenizer):
    short, long = tokenizer.encode_batch(["Kafka", "Jobs run on Kafkas."])
    assert long.ids == [2, 4, 5, 6, 7, 8, 9, 3]
    assert short.ids == [2, 7, 3, 0, 0, 0, 0, 0]
    assert short.attention_mask == [1, 1, 1, 0, 0, 0, 0, 0]


def test_a_long_text_is_cut_at_the_models_limit(tokenizer):
    (encoded,) = tokenizer.encode_batch(["kafka " * 1000])
    assert len(encoded.ids) == embedder.MAX_TOKENS
    assert (encoded.ids[0], encoded.ids[-1]) == (2, 3)
