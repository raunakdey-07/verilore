# SPDX-License-Identifier: Apache-2.0
"""An opt-in, per-process cache of what every read loads: the archive and claim vectors.

`VERILORE_READ_CACHE=1` turns it on. Off by default, and off it changes nothing.

Every recall, brief and check loads the corpus's whole archive (0.5 s at 25,000
claims) and the cached vector of every claim (0.7 s), and most of the time
neither has changed since the last read. In a process that serves many reads --
the local runtime the CLI talks to, the HTTP server, the MCP server, an app
holding a `Verilore` -- this keeps both, and reloads only what has changed.

**The archive** is keyed by the corpus's generation: the `xmin` of its row in
`corpora`, and the number and XOR of its version ids. Versions are append-only
(a trigger refuses UPDATE, DELETE and TRUNCATE), so a write adds a version and
changes the count and the XOR. The only deletion is erasing the whole corpus,
which deletes its `corpora` row; a corpus recreated under the same name, and so
the same id, has a new row and a new `xmin`. The generation is read before the
archive is, and the key stored is the one the loaded rows themselves give, so a
write that commits between the two is in the rows and in their key.

**Claim vectors** are keyed by claim and by the hash of the exact text that was
embedded, under one model. A vector for a given text and model never changes, so
a cached one is always right; a claim whose text changed has a new hash and
misses. Held as float32 arrays, a quarter of the size of Python floats, and
served as they are: the scorer only iterates them, takes their length or hands
them to NumPy, and each of those reads a float32 array as exactly the floats its
`tolist()` would give. Converting on every read cost 0.5 s at 25,000 claims.

Only the current view is cached: a read `as_of` an earlier moment, or from a
snapshot, loads as it always has. Nothing here is written to disk, and a cached
row is served only to a request that has already passed the corpus scope check.
"""

from __future__ import annotations

import os
import threading
from array import array
from collections import OrderedDict

#: How many corpora each cache holds per process, least recently used first out.
MAX_CORPORA = 4

_GENERATION_SQL = """
    SELECT c.xmin::text,
           count(v.id),
           coalesce(bit_xor(('x' || substr(v.id, 1, 16))::bit(64)::bigint), 0)
    FROM corpora c
    LEFT JOIN memory_versions v ON v.corpus_id = c.id
    WHERE c.id = :c
    GROUP BY c.xmin
"""

_lock = threading.Lock()
_archives: "OrderedDict[str, tuple[tuple, list[dict]]]" = OrderedDict()
_vectors: "OrderedDict[tuple[str, str, int], dict[str, tuple[str, array]]]" = OrderedDict()
#: Hits and misses, for tests and for `verilore runtime status`-style checks.
stats = {"archive_hits": 0, "archive_misses": 0, "vector_hits": 0, "vector_misses": 0}


def enabled() -> bool:
    return os.getenv("VERILORE_READ_CACHE", "").strip() == "1"


def clear() -> None:
    with _lock:
        _archives.clear()
        _vectors.clear()
        for name in stats:
            stats[name] = 0


def _signed64(hex16: str) -> int:
    value = int(hex16, 16)
    return value - (1 << 64) if value >= (1 << 63) else value


def _key_of(row_xmin: str, versions: list[dict]) -> tuple:
    folded = 0
    for version in versions:
        folded ^= _signed64(version["id"][:16])
    return (row_xmin, len(versions), folded)


async def _generation(db, corpus_id: str) -> tuple | None:
    from sqlalchemy import text

    row = (await db.execute(text(_GENERATION_SQL), {"c": corpus_id})).first()
    if row is None:
        return None
    return (row[0], int(row[1]), int(row[2]))


def _remember(store: OrderedDict, key, value) -> None:
    store[key] = value
    store.move_to_end(key)
    while len(store) > MAX_CORPORA:
        store.popitem(last=False)


async def load_archive(db, corpus_id: str, loader) -> list[dict]:
    """The current archive of `corpus_id`, from the cache when it has not changed.

    `loader` is the call that loads it from the database. The returned rows are
    shared between requests and must not be modified; nothing in the read path
    does (`_query_result` copies every claim and evidence row it changes).
    """
    generation = await _generation(db, corpus_id)
    with _lock:
        held = _archives.get(corpus_id)
        if held is not None and generation is not None and held[0] == generation:
            _archives.move_to_end(corpus_id)
            stats["archive_hits"] += 1
            return held[1]
        stats["archive_misses"] += 1
    versions = await loader()
    if generation is not None:
        with _lock:
            _remember(_archives, corpus_id, (_key_of(generation[0], versions), versions))
    return versions


def cached_vectors(
    corpus_id: str, wanted: dict[str, str], model: str, dimension: int
) -> dict[str, array] | None:
    """Every wanted vector from the cache, or None if any one is missing.

    The arrays are shared between requests and must not be modified.
    """
    with _lock:
        held = _vectors.get((corpus_id, model, dimension))
        if held is None:
            stats["vector_misses"] += 1
            return None
        out = {}
        for claim_id, wanted_hash in wanted.items():
            entry = held.get(claim_id)
            if entry is None or entry[0] != wanted_hash:
                stats["vector_misses"] += 1
                return None
            out[claim_id] = entry[1]
        _vectors.move_to_end((corpus_id, model, dimension))
        stats["vector_hits"] += 1
    return out


def keep_vectors(
    corpus_id: str,
    wanted: dict[str, str],
    vectors: dict[str, list[float]],
    model: str,
    dimension: int,
) -> None:
    """Hold the vectors just loaded, under the hash each was asked for."""
    held = {
        claim_id: (wanted[claim_id], array("f", vector))
        for claim_id, vector in vectors.items()
        if claim_id in wanted
    }
    with _lock:
        _remember(_vectors, (corpus_id, model, dimension), held)
