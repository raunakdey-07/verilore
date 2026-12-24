"""What a sync found in a file that had not changed, kept for the next sync.

A record is written only from the full path: when `_ingest_content` has read a
file, compared it with the archive and answered `UNCHANGED`, its answer is stored
beside a digest of everything the answer depended on. The next sync repeats the
stored answer when all of these hold:

* the digest is the same: the file's text, the state a file without one gets, the
  settings the reader looks at, and the code of Verilore itself;
* the newest archived version of the file is the one the answer was about, so a
  delete or another sync since then sends the file down the full path;
* the live document is still there.

Anything else takes the full path, which writes a new record. A record is never
the reason a change is missed: losing every one of them costs time and nothing
else.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from sqlalchemy import text

#: What the next sync repeats. `version_id` and `document_id` are not kept: a sync
#: does not report them.
_KEPT = ("warnings", "claim_count", "direct_claims", "prose_claims")


def settings(unmarked: str | None) -> str:
    """Everything but the text that one sync's answers depend on."""
    from verilore.api import runtime
    from verilore.api.services import markdown_claims

    return json.dumps(
        [
            # Verilore's own source: an upgrade, or an edit in a checkout, reads
            # every file again once.
            runtime.build_hash(),
            unmarked,
            os.getenv(markdown_claims.PROSE_ENV, ""),
            os.getenv(markdown_claims.DEFAULT_STATE_ENV, ""),
        ]
    )


def beside(setting: str, replaced: dict, references: Any) -> str:
    """`setting`, with what the folder's other files add to one file's answer."""
    if not replaced and not any(references or ()):
        return setting
    return setting + json.dumps([replaced, references], sort_keys=True)


def digest(content: str, setting: str) -> str:
    return hashlib.sha256(f"{setting}\n{content}".encode("utf-8", "surrogatepass")).hexdigest()


async def load(db, corpus_id: str) -> dict[str, tuple[str, dict[str, Any]]] | None:
    """path -> (digest, report), for each file whose record is still about its newest version.

    None on a database migration 018 has not reached. A sync there takes the time
    it always took: a shortcut is no reason to refuse one.
    """
    ready = await db.execute(
        text(
            "SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('ingestion_manifest') "
            "AND attname = 'sync_report' AND NOT attisdropped"
        )
    )
    if ready.first() is None:
        return None
    rows = await db.execute(
        text("""
            SELECT m.path, m.sync_digest, m.sync_report
            FROM ingestion_manifest m
            JOIN documents d ON d.corpus_id = m.corpus_id AND d.path = m.path
            JOIN memory_versions v ON v.corpus_id = m.corpus_id AND v.id = m.sync_version_id
            WHERE m.corpus_id = :c
              AND m.sync_digest IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM memory_versions later
                  WHERE later.corpus_id = v.corpus_id
                    AND later.memory_document_id = v.memory_document_id
                    AND later.version_number > v.version_number
              )
            """),
        {"c": corpus_id},
    )
    return {row.path: (row.sync_digest, row.sync_report) for row in rows}


def entry(path: str, content_digest: str, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "p": path,
        "d": content_digest,
        "v": result["version_id"],
        "r": json.dumps({name: result[name] for name in _KEPT}),
    }


async def save(db, corpus_id: str, entries: list[dict[str, Any]]) -> None:
    if entries:
        await db.execute(
            text("""
                UPDATE ingestion_manifest AS m
                SET sync_digest = e.d, sync_version_id = e.v, sync_report = CAST(e.r AS jsonb)
                FROM jsonb_to_recordset(CAST(:entries AS jsonb))
                     AS e(p text, d text, v text, r text)
                WHERE m.corpus_id = :c AND m.path = e.p
                """),
            {"c": corpus_id, "entries": json.dumps(entries)},
        )
