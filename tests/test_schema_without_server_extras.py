"""The two functions the schema defines where a server lacks its own extras.

pgcrypto's `hmac` signs tenant scopes and pg_trgm's `similarity` ranks a document search.
On a server that has them, the replacements have to give the same answers.
"""

from __future__ import annotations

import os

import pytest
import sqlalchemy as sa

from tenant_harness import requires_tenant_db, sync_url
from verilore.migrations.without_extras import HMAC, SIMILARITY

pytestmark = requires_tenant_db

TEXTS = [
    ("the refund window", "refund window"),
    ("Orders are stored in PostgreSQL 17.", "orders postgres"),
    ("a", "a"),
    ("ab", "abc"),
    ("word word word", "word"),
    ("Größe der Bücher", "größe"),
    ("रिफ़ंड 30 दिन", "30 दिन"),
    ("snake_case and kebab-case", "snake case kebab case"),
    ("nothing in common", "xyz"),
    ("", "empty"),
    ("...", "!!!"),
]


@pytest.fixture
def connection():
    engine = sa.create_engine(sync_url())
    with engine.connect() as conn:
        found = set(conn.execute(sa.text("SELECT extname FROM pg_extension")).scalars())
        if not {"pgcrypto", "pg_trgm"} <= found:
            pytest.skip("this server has no pgcrypto and pg_trgm to compare with")
        yield conn
    engine.dispose()


@pytest.mark.parametrize("one, other", TEXTS)
def test_similarity_is_the_extension_s(connection, one, other):
    connection.execute(sa.text(SIMILARITY.replace("FUNCTION similarity", "FUNCTION pg_temp.ours")))
    ours, theirs = connection.execute(
        sa.text("SELECT pg_temp.ours(:a, :b), similarity(:a, :b)"), {"a": one, "b": other}
    ).one()
    assert ours == pytest.approx(theirs, abs=1e-6)


@pytest.mark.parametrize("key", [b"k", b"x" * 64, b"y" * 65, os.urandom(200)])
def test_hmac_is_the_extension_s(connection, key):
    connection.execute(sa.text(HMAC.replace("FUNCTION hmac", "FUNCTION pg_temp.ours")))
    ours, theirs = connection.execute(
        sa.text("SELECT pg_temp.ours(:d, :k, 'sha256'), hmac(:d, :k, 'sha256')"),
        {"d": b"scope" * 40, "k": key},
    ).one()
    assert bytes(ours) == bytes(theirs)
