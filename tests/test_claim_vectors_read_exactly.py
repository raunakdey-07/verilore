"""Cached claim vectors are read in pgvector's binary form, exactly as stored.

They were read as text (`embedding::text`) and parsed with `json.loads`: the
server printed every component as a decimal and the client parsed it back, which
cost 2.7 s of a recall at 25,000 claims and rounded each component by up to 5e-9.
`vector_send` sends the float32s themselves.

Two things are pinned here: the values are the stored float32s, and the read
gives the same answer on every execution of one connection -- the query shape is
the one whose array-parameter predecessor fell off asyncpg's prepare threshold
after five executions, so the twelfth read is checked against the first.
"""

from __future__ import annotations

import asyncio
import json
import os
import struct
from uuid import uuid4

import pytest

from verilore.api.services.claim_embeddings import _decode_vector

needs_db = pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="needs DATABASE_URL")


def test_the_binary_form_decodes_to_the_stored_float32s():
    values = [0.1, -2.5, 3.0e-7, 1.0]
    raw = struct.pack(">HH", len(values), 0) + struct.pack(f">{len(values)}f", *values)
    decoded = _decode_vector(raw, len(values))
    assert decoded == [struct.unpack(">f", struct.pack(">f", v))[0] for v in values]
    assert all(isinstance(v, float) for v in decoded), "the scorer needs Python floats"


def test_a_malformed_row_is_skipped_not_misread():
    assert _decode_vector(b"\x00\x02\x00\x00" + b"\x00" * 4, 2) is None
    assert _decode_vector(None, 2) is None


@needs_db
def test_twelve_reads_on_one_connection_return_the_stored_vectors(tmp_path, monkeypatch):
    from sqlalchemy import text

    from verilore import Verilore
    from verilore.api.services.claim_embeddings import load_cached
    from verilore.api.services.db import async_engine, session_scope

    monkeypatch.setenv("VERILORE_RUNTIME", "0")
    folder = tmp_path / "kit"
    folder.mkdir()
    (folder / "facts.md").write_text(
        "---\nstatus: approved\n---\n# Facts\n\n"
        + "".join(f"- Fact {i} is that plan {i} costs {i + 3} euros.\n" for i in range(30))
    )
    corpus = Verilore(f"vectors-{uuid4().hex[:12]}")
    corpus.sync(str(folder))
    corpus.memory.query("How much does plan 7 cost?")  # fills the claim vector cache

    async def read():
        async with session_scope() as db:
            corpus_id = (
                await db.execute(text("SELECT id FROM corpora WHERE name = :n"), {"n": corpus.name})
            ).scalar_one()
            rows = (
                await db.execute(
                    text(
                        "SELECT claim_id, representation_hash, embedding_model, "
                        "embedding_dimension, embedding::text FROM memory_claim_embeddings "
                        "WHERE corpus_id = :c"
                    ),
                    {"c": corpus_id},
                )
            ).all()
            assert rows, "the query must have cached claim vectors"
            wanted = {row[0]: row[1] for row in rows}
            model, dimension = rows[0][2], rows[0][3]
            as_text = {row[0]: json.loads(row[4]) for row in rows}
            reads = [await load_cached(db, corpus_id, wanted, model, dimension) for _ in range(12)]
        await async_engine.dispose()
        return as_text, reads

    as_text, reads = asyncio.run(read())
    first = reads[0]
    assert set(first) == set(as_text)
    for claim_id, vector in first.items():
        stored = [struct.unpack(">f", struct.pack(">f", v))[0] for v in as_text[claim_id]]
        assert vector == stored, "each component must be the stored float32"
    assert all(read == first for read in reads[1:]), "a later execution answered differently"
