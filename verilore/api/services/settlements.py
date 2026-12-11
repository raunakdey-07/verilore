# SPDX-License-Identifier: Apache-2.0
"""People settle what `review` shows: approve a line, or reject it.

`review` lists drafts waiting for approval and approved lines that disagree. Until
now the only way to settle either was to edit the source file and sync again,
which an app with a reviewer screen (a content pipeline with a person in the
loop) cannot do. A settlement is that person's decision, recorded in memory.

**How it is stored.** The archive is append-only, so a decision is a document of
its own, at a reserved path (`.verilore/decisions/<id>.md`), holding one claim
whose value names the line it settles: the line's document path and the SHA-256
of its exact text, the decision, and the state the line had when it was decided.
Deciding the same line again writes a new version of the same document; the
latest wins.

**What a decision applies to.** Not to a claim id: an unchanged line gets a new
claim id whenever another line of its file changes. A decision applies to the
line with that path and that text, so it survives edits elsewhere in the file,
and lapses when the line itself changes -- an approval never rubber-stamps a
price someone has since edited; the changed line goes back to review. And only
while the line's own state is still the one it was decided from: a file that
later says `status:` explicitly has the last word.

**Where it is applied.** On every read, to copies of the loaded rows, before
anything is withheld or ranked (`apply`). The decision documents themselves are
dropped from every read, so no recall, brief, check, pack or count shows them;
`history` still lists them, as the audit trail.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

#: Paths under this prefix belong to Verilore, not to the corpus's sources: a
#: folder sync never deletes them and an ingest from outside cannot write them.
RESERVED_PREFIX = ".verilore/"
DECISIONS = RESERVED_PREFIX + "decisions/"
KEY_PREFIX = "verilore.decision."
DECISIONS_ALLOWED = ("approved", "rejected")
#: The most lines one call settles.
MAX_ITEMS = 100
#: The shortest id prefix taken for a claim; `review` prints 12 characters.
SHORT_ID_MIN = 8


class SettleError(Exception):
    """A settlement that cannot be made; `status_code` is the HTTP status."""

    def __init__(self, message: str, status_code: int = 422, code: str = "invalid_request"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def is_reserved(path: str | None) -> bool:
    return bool(path) and path.startswith(RESERVED_PREFIX)


def text_hash(text: str) -> str:
    """The identity of a line's wording: SHA-256 of its exact text."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _decision_id(path: str, digest: str) -> str:
    return hashlib.sha256(f"{path}\n{digest}".encode("utf-8")).hexdigest()[:24]


def _decisions(versions: list[dict]) -> dict[tuple[str, str], dict]:
    """The latest decision for each (path, text hash), from the loaded rows."""
    latest: dict[str, dict] = {}
    for version in versions:  # oldest first, so a later version replaces
        if not is_reserved(version.get("path")):
            continue
        if version.get("event") == "DELETED":
            latest.pop(version["path"], None)
            continue
        for claim in version.get("claims") or []:
            value = claim.get("value")
            if str(claim.get("key", "")).startswith(KEY_PREFIX) and isinstance(value, dict):
                latest[version["path"]] = value
    return {
        (value["path"], value["text_sha256"]): value
        for value in latest.values()
        if value.get("decision") in DECISIONS_ALLOWED
        and isinstance(value.get("path"), str)
        and isinstance(value.get("text_sha256"), str)
    }


def apply(versions: list[dict]) -> list[dict]:
    """The rows as a read should see them: decisions applied, their documents gone.

    Never modifies `versions` (the read cache shares them between requests): a
    version whose claims change is copied, and so is each claim it changes. With
    no decision documents, the list is returned as it was.
    """
    if not any(is_reserved(version.get("path")) for version in versions):
        return versions
    decided = _decisions(versions)
    out = []
    for version in versions:
        if is_reserved(version.get("path")):
            continue
        claims = version.get("claims") or []
        changed = None
        for index, claim in enumerate(claims):
            decision = decided.get((version.get("path"), text_hash(claim.get("claim", ""))))
            if decision is None or decision["decision"] == claim.get("info_state"):
                continue
            if claim.get("info_state") != decision.get("from_state"):
                # The source has said something since: it wins.
                continue
            if changed is None:
                changed = list(claims)
            changed[index] = {**claim, "info_state": decision["decision"]}
        out.append(version if changed is None else {**version, "claims": changed})
    return out


def render(target_path: str, text: str, decision: str, from_state: str, note: str, by: str) -> str:
    """The decision document for one line, as the ingestion service reads it."""
    value = {
        "path": target_path,
        "text_sha256": text_hash(text),
        "decision": decision,
        "from_state": from_state,
        "note": note,
        "by": by,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    sentence = f"{decision.capitalize()} by {by or 'a reviewer'}: {target_path}"
    key = KEY_PREFIX + _decision_id(target_path, value["text_sha256"])
    quoted = json.dumps(sentence, ensure_ascii=False)
    return (
        "---\n"
        f"title: {quoted}\n"
        "document_type: note\n"
        "status: approved\n"
        "claims:\n"
        f"  - key: {json.dumps(key)}\n"
        f"    claim: {quoted}\n"
        f"    value: {json.dumps(value, ensure_ascii=False)}\n"
        f"    evidence: {quoted}\n"
        "---\n\n"
        f"{sentence}\n"
    )


def decision_path(target_path: str, text: str) -> str:
    return f"{DECISIONS}{_decision_id(target_path, text_hash(text))}.md"


async def settle(
    corpus: str,
    decision: str,
    *,
    claim_ids: list[str] | None = None,
    lines: list[dict] | None = None,
    paths: list[str] | None = None,
    note: str = "",
    by: str = "",
) -> dict:
    """Approve or reject lines, by claim id, by path and text, or a whole document.

    `claim_ids` names lines as `review` listed them. `lines` names them as
    `{"path", "text_sha256"}` (or `"claim"`, the text itself), which stays valid
    across syncs that do not change the line. `paths` settles every line of a
    document waiting in review. A line that cannot be found as named -- its text
    changed since it was listed -- refuses the whole call with 409, and nothing
    is written.
    """
    from verilore.api.models.memory import MemoryRequest
    from verilore.api.services.corpora import get_corpus_by_name
    from verilore.api.services.db import session_scope
    from verilore.api.services.ingestion import IngestionService
    from verilore.api.services.memory_public import execute

    if decision not in DECISIONS_ALLOWED:
        raise SettleError(f"decision must be one of {', '.join(DECISIONS_ALLOWED)}")
    claim_ids, lines, paths = list(claim_ids or []), list(lines or []), list(paths or [])
    if not (claim_ids or lines or paths):
        raise SettleError("name what to settle: claim_ids, lines or paths")
    if len(claim_ids) + len(lines) + len(paths) > MAX_ITEMS:
        raise SettleError(f"at most {MAX_ITEMS} items in one call")
    if any(is_reserved(path) for path in paths) or any(
        is_reserved(line.get("path")) for line in lines
    ):
        raise SettleError("a decision cannot itself be settled")

    every = await execute(
        "current",
        MemoryRequest(corpus=corpus, query="", include_states=["approved", "draft", "rejected"]),
    )
    claims = list(every.current_memories)
    by_id = {claim.id: claim for claim in claims}
    targets: dict[tuple[str, str], object] = {}
    missing: list[str] = []
    for claim_id in claim_ids:
        claim = by_id.get(claim_id)
        if claim is None and len(claim_id) >= SHORT_ID_MIN:
            # `review` prints the first 12 characters of an id; take a prefix that
            # names exactly one listed line, and refuse one that names several.
            named = [c for c in claims if c.id.startswith(claim_id)]
            if len(named) > 1:
                raise SettleError(
                    f"claim {claim_id} names {len(named)} lines; give more of its id",
                    code="ambiguous_claim_id",
                )
            claim = named[0] if named else None
        if claim is None:
            missing.append(f"claim {claim_id}")
        else:
            targets[(claim.path, text_hash(claim.claim))] = claim
    for line in lines:
        digest = line.get("text_sha256") or text_hash(line.get("claim", ""))
        found = [c for c in claims if c.path == line.get("path") and text_hash(c.claim) == digest]
        if not found:
            missing.append(f"{line.get('path')} ({digest[:12]})")
        for claim in found:
            targets[(claim.path, digest)] = claim
    for path in paths:
        found = [c for c in claims if c.path == path and c.info_state != decision]
        if not any(c.path == path for c in claims):
            missing.append(path)
        for claim in found:
            targets[(claim.path, text_hash(claim.claim))] = claim
    if missing:
        raise SettleError(
            "changed or gone since it was listed: "
            + "; ".join(missing)
            + ". Load review again and settle what it shows now.",
            status_code=409,
            code="changed_since_listed",
        )

    from verilore.api.services import memory

    async with session_scope() as db:
        corpus_row = await get_corpus_by_name(db, corpus)
        if corpus_row is None:
            raise SettleError(
                f"corpus '{corpus}' not found", status_code=404, code="corpus_not_found"
            )
        raw = await memory._load(
            db, corpus_row["id"], as_of=None, chunk_text=False, version_text=False
        )
    stored_states = _source_states(raw)
    decided = _decisions(raw)
    service = IngestionService(memory_enabled=True, require_embeddings=False)
    settled = []
    for (path, digest), claim in sorted(targets.items(), key=lambda item: item[0]):
        # The state the line's own source gives it, never one a decision gave it:
        # a later decision is applied against the source, as every decision is.
        stored = stored_states.get((path, digest), claim.info_state)
        current = decided.get((path, digest))
        if (
            current is None
            and stored == decision
            or (current is not None and current["decision"] == decision)
        ):
            settled.append(_settled(claim, path, digest, decision, written=False))
            continue
        await service.ingest_file(
            content=render(path, claim.claim, decision, stored, note, by),
            path=decision_path(path, claim.claim),
            corpus_id=corpus_row["id"],
            reserved=True,
        )
        settled.append(_settled(claim, path, digest, decision, written=True))
    return {"corpus": corpus, "decision": decision, "settled": settled}


def _settled(claim, path: str, digest: str, decision: str, *, written: bool) -> dict:
    """One settled line, named as `review` names it: its text and its claim id."""
    return {
        "path": path,
        "claim": claim.claim,
        "claim_id": claim.id,
        "text_sha256": digest,
        "decision": decision,
        "written": written,
    }


def _source_states(versions: list[dict]) -> dict[tuple[str, str], str]:
    """Each line's state as its source's latest version stores it, by (path, text hash)."""
    latest: dict[str, dict] = {}
    for version in versions:  # oldest first
        if not is_reserved(version.get("path")):
            latest[version["path"]] = version
    return {
        (path, text_hash(claim.get("claim", ""))): claim.get("info_state", "approved")
        for path, version in latest.items()
        if version.get("event") != "DELETED"
        for claim in version.get("claims") or []
    }
