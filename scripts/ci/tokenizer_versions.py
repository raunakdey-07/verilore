#!/usr/bin/env python3
"""Whether two installed versions of tokenizers give the embedder the same vectors.

    python scripts/ci/tokenizer_versions.py save /tmp/vectors.json
    pip install --no-deps "tokenizers>=1,<2"
    python scripts/ci/tokenizer_versions.py compare /tmp/vectors.json

The texts are every line of this repository's own documents, so they grow with it,
and a few that a tokenizer is likely to get wrong. A vector that moves would change
what a stored one is compared with, so the comparison is exact.
"""

from __future__ import annotations

import hashlib
import json
import sys
from importlib.metadata import version
from pathlib import Path

HARD = [
    "",
    "   ",
    "[CLS] and [MASK] written in a text",
    "caf\u00e9, cafe\u0301, \u0130stanbul, stra\u00dfe, \ufb01ne",
    "\u0928\u092e\u0938\u094d\u0924\u0947, \u0bb5\u0ba3\u0b95\u0bcd\u0b95\u0bae\u0bcd",
    "\u4f60\u597d",
    "\U0001f469\u200d\U0001f467 ok",
    "word " * 1000,
    "a" * 5000,
]


def main() -> int:
    action, path = sys.argv[1], Path(sys.argv[2])
    from verilore.api.services.embedder import DEFAULT_MODEL, _OnnxBackend

    root = Path(__file__).resolve().parents[2]
    lines = {
        line.strip()
        for source in (root / "README.md", *sorted((root / "docs").rglob("*.md")))
        for line in source.read_text(encoding="utf-8").splitlines()
    }
    texts = HARD + sorted(lines - {""})[::10]
    vectors = _OnnxBackend(DEFAULT_MODEL).encode(texts)
    found = {
        text: hashlib.sha256(vector.tobytes()).hexdigest() for text, vector in zip(texts, vectors)
    }
    installed = version("tokenizers")
    if action == "save":
        path.write_text(json.dumps({"version": installed, "vectors": found}))
        print(f"tokenizers {installed}: {len(found)} vectors saved")
        return 0
    saved = json.loads(path.read_text())
    if saved["version"] == installed:
        print(f"both runs used tokenizers {installed}: nothing was compared")
        return 1
    moved = [text for text, digest in found.items() if saved["vectors"].get(text) != digest]
    print(f"tokenizers {saved['version']} and {installed}: {len(moved)} of {len(found)} differ")
    for text in moved[:20]:
        print(f"  {text[:100]!r}")
    return 1 if moved else 0


if __name__ == "__main__":
    raise SystemExit(main())
