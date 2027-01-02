# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Ingestion service for Markdown processing."""

from __future__ import annotations

import heapq
import logging
import os
import time
from pathlib import Path
from typing import Optional

from sqlalchemy import text

from verilore.api.services.corpora import DEFAULT_CORPUS_ID
from verilore.api.services.db import session_scope, sync_session_scope
from verilore.api.services.embedder import Embedder
from verilore.api.services.ingest_paths import require_permitted
from verilore.api.services.retrieval_mode import lexical_requested
from verilore.api.services import markdown_claims, okf, replacements, sync_record
from verilore.api.services.parser import (
    chunk_with_heading_paths,
    extract_sections_with_paths,
    extract_title,
    FrontmatterWarning,
    parse_markdown,
)
from verilore.api.services.repository import (
    check_manifest,
    content_hash,
    delete_chunks_for_doc,
    insert_chunks,
    update_manifest,
    upsert_document,
)

logger = logging.getLogger(__name__)

# Fallback document type when frontmatter is missing or invalid.
DEFAULT_DOC_TYPE = "note"
MAX_SYNC_ERRORS = 50
#: Below this many written rows a sync cannot have moved the planner off a
#: heuristic estimate, so statistics are not worth the ANALYZE.
STATISTICS_REFRESH_MINIMUM = 200


def _with_document_validity(claims: list[dict], metadata: dict, path: str) -> list[dict]:
    """`apply_document_validity`, with a value it cannot read named in the sync report.

    A document whose expiry cannot be read is refused rather than ingested
    without one: served past its end date is the failure the field prevents.
    `ClaimValidationError` carries a `reason`, which is what `sync` prints, so
    the author reads "valid_until 'next friday' is not a date" instead of
    "ValueError".
    """
    from verilore.api.services import memory

    try:
        return markdown_claims.apply_document_validity(claims, metadata)
    except ValueError as exc:
        raise memory.ClaimValidationError(path, "-", f"invalid_validity: {exc}") from None


def _sync_error(path: str, exc: Exception) -> str:
    """Return a bounded, non-sensitive sync failure description."""
    reason = getattr(exc, "reason", None) or type(exc).__name__
    return f"{path}: {reason}"


#: What `sync` reads by default: Markdown, and the formats a brand kit arrives
#: in. Plain text is opt-in, because a code repository is full of `.txt` files
#: (licences, requirements) that are not memory.
SYNC_FORMATS = (".md", ".markdown", ".docx", ".pptx", ".pdf")
SYNC_FORMATS_OPTIONAL = (".txt",)
_MARKDOWN = (".md", ".markdown")


def sync_formats(formats=None) -> tuple[str, ...]:
    """Normalise a `formats` choice ("md,docx", [".pdf"], None) to a tuple of suffixes."""
    if formats is None:
        return SYNC_FORMATS
    if isinstance(formats, str):
        formats = formats.split(",")
    chosen = []
    for item in formats:
        suffix = "." + str(item).strip().lower().lstrip(".")
        if suffix == ".":
            continue
        if suffix not in SYNC_FORMATS + SYNC_FORMATS_OPTIONAL:
            supported = ", ".join(s.lstrip(".") for s in SYNC_FORMATS + SYNC_FORMATS_OPTIONAL)
            raise ValueError(f"unsupported format {suffix.lstrip('.')!r}; use {supported}")
        if suffix == ".md":
            chosen.append(".markdown")
        chosen.append(suffix)
    return tuple(dict.fromkeys(chosen))


def _is_source(path: Path, suffixes: tuple[str, ...]) -> bool:
    """Whether `sync` reads this file.

    Word writes `~$guide.docx` beside a document while it is open, and macOS
    writes `._guide.docx` on drives that cannot hold its metadata. Neither is a
    document, and each would fail to convert, so neither is read.
    """
    return (
        path.is_file()
        and path.suffix.lower() in suffixes
        and not path.name.startswith(("~$", "._"))
    )


def _inside(root: Path, path: Path) -> bool:
    """Whether `path`, links followed, is `root` or under it.

    `root` must already be resolved. The folder a sync is given is resolved and
    checked against `VERILORE_INGEST_ROOTS`, but the files found inside it are
    not the folder: a file that is a link to `/etc/passwd` sits in the folder and
    reads from outside it. Every file is resolved before it is read, so what is
    read is inside the folder that was checked.
    """
    real = path.resolve()
    return real == root or root in real.parents


def _readable(root: Path, path: Path) -> bool:
    """Whether a file found in the folder `root` may be read.

    Inside the folder, links followed; or inside a directory the operator listed in
    `VERILORE_INGEST_ROOTS`, which is how a kit links a shared file in on purpose.
    Unset, only the folder itself counts: a cloned repository's link to `~/.ssh` is
    not read because nobody said it may be.
    """
    from verilore.api.services.ingest_paths import allowed_roots

    return _inside(root, path) or any(_inside(allowed, path) for allowed in allowed_roots())


#: What a skipped link is told, after "<path>: not read: ".
LINK_LEAVES = (
    "it is a link to a file outside the folder; copy the file in, or add the folder "
    "it points into to VERILORE_INGEST_ROOTS"
)


def _sidecar_metadata(path: Path, root: Path | None = None) -> dict:
    """The frontmatter a sidecar (`guide.pdf.yaml`) gives a non-Markdown file.

    Raises `ValueError` with the reason when the sidecar cannot be used,
    including when `root` is given and the sidecar is a link that leaves it.
    """
    import yaml

    sidecar = path.with_name(path.name + ".yaml")
    if not sidecar.is_file():
        return {}
    if root is not None and not _readable(root, sidecar):
        raise ValueError(f"{sidecar.name} was not read: {LINK_LEAVES}")
    try:
        extra = yaml.safe_load(sidecar.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as exc:
        raise ValueError(f"{sidecar.name} is not valid YAML ({exc})") from None
    if not isinstance(extra, dict):
        raise ValueError(f"{sidecar.name} must be a mapping of fields")
    return extra


def _source_text(path: Path, rel_path: str, root: Path | None = None) -> str:
    """A source file as the Markdown the archive stores.

    Markdown is read as it is. Word, PowerPoint, PDF and text files are
    converted by `source_formats.parse_file`, and the claims' evidence quotes
    the converted text. A file cannot carry frontmatter, so an optional sidecar
    beside it (`guide.pdf.yaml`) supplies it: `status`, `valid_until`, `prose`,
    `title`. A file that converts to no text at all (a scanned PDF) is refused
    with the reason, rather than stored as an empty document.
    """
    import yaml

    from verilore.api.services import memory
    from verilore.api.services.source_formats import MAX_SOURCE_BYTES, parse_file

    size = path.stat().st_size
    if size > MAX_SOURCE_BYTES:
        raise memory.ClaimValidationError(
            rel_path,
            "-",
            f"too_large: the file is {size / 1_000_000:.0f} MB and the limit for one file is "
            f"{MAX_SOURCE_BYTES // 1_000_000} MB; split it",
        )
    if path.suffix.lower() in _MARKDOWN:
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise memory.ClaimValidationError(
                rel_path, "-", "not_utf8: the file is not UTF-8 text; save it as UTF-8"
            ) from None

    try:
        metadata, body = parse_file(path)
    except (ValueError, KeyError, OSError) as exc:
        raise memory.ClaimValidationError(
            rel_path, "-", f"unreadable_source: {path.suffix.lstrip('.')} could not be read ({exc})"
        ) from None
    text = "\n".join(line for line in body.splitlines()[1:] if line.strip())
    if not text.strip() or all(line.startswith("## Page") for line in text.splitlines()):
        raise memory.ClaimValidationError(
            rel_path,
            "-",
            "no_text: no text could be read from this file. A scanned PDF has none; "
            "export it with its text, or save the content as Markdown",
        )
    try:
        extra = _sidecar_metadata(path, root)
    except ValueError as exc:
        raise memory.ClaimValidationError(rel_path, "-", f"invalid_sidecar: {exc}") from None
    metadata = {**metadata, **extra}
    metadata = {key: value for key, value in metadata.items() if value is not None}
    front = yaml.safe_dump(metadata, sort_keys=True, allow_unicode=True, default_flow_style=False)
    return f"---\n{front}---\n\n{body}\n"


def _reference_order(rels: list[str], references: dict[str, tuple[list[str], list[str]]]):
    """`rels` with every document after the ones it says it replaces, each exactly once.

    Sorting alone gets this wrong often enough to matter. A superseder sorts ahead
    of its target whenever the shorter name sorts first, because `-` is below `r`,
    so `ad-002.md` precedes `adr/0001.md`. Ingesting the superseder first leaves
    its reference pointing at a document the archive has not seen, and history cannot
    say what replaced what.

    That is an accident of `strcmp`, not a mistake by the author, so the archive
    fixes the order rather than asking anyone to rename a file to suit it.

    A cycle -- A supersedes B while B supersedes A -- leaves both in their sorted
    positions rather than dropping either. The sync then names both files, which is
    the honest description of what happened.
    """
    # referenced -> referencing, so a Kahn pass emits the referenced document first.
    successors: dict[str, set[str]] = {rel: set() for rel in rels}
    indegree: dict[str, int] = {rel: 0 for rel in rels}
    for rel in rels:
        for target in [name for kind in references.get(rel, ()) for name in kind]:
            if target not in successors or target == rel or rel in successors[target]:
                continue
            successors[target].add(rel)
            indegree[rel] += 1

    ready = [rel for rel in rels if indegree[rel] == 0]
    heapq.heapify(ready)
    ordered: list[str] = []
    while ready:
        rel = heapq.heappop(ready)
        ordered.append(rel)
        for follower in successors[rel]:
            indegree[follower] -= 1
            if indegree[follower] == 0:
                heapq.heappush(ready, follower)
    # Whatever a cycle left behind, in the order it came in.
    ordered.extend(sorted(set(rels) - set(ordered)))
    return ordered


def _lines_in_force(metadata: dict, body: str, path: str) -> list[str]:
    """The lines a document would archive, without the ones it holds back itself."""
    claims = metadata.get("claims")
    if not isinstance(claims, list):
        chunks = chunk_with_heading_paths(extract_sections_with_paths(body))
        records = [{**chunk, "order_index": i} for i, chunk in enumerate(chunks)]
        derived = markdown_claims.claims_for(
            {k: v for k, v in metadata.items() if k != "claims"}, body, records, path=path
        )
        claims = derived[0]["claims"] if derived else []
    return [
        str(claim["claim"])
        for claim in claims
        if isinstance(claim, dict)
        and claim.get("claim")
        and claim.get("info_state") not in markdown_claims.UNSEARCHABLE_STATES
    ]


#: The ingest stored a document without a vector because the model could not load.
EMBEDDING_UNAVAILABLE = "embedding_unavailable"


async def _stored_metadata(db, corpus_id: str) -> dict[str, dict]:
    """Each stored document's metadata, from its latest version, by path.

    A deleted document is left out. The metadata holds the document's own
    frontmatter and, for one that declared no status, the `default_status` a
    folder sync gave it (`markdown_claims.unmarked_state`).
    """
    rows = await db.execute(
        text("""
            SELECT d.path, v.metadata
            FROM memory_documents AS d
            JOIN LATERAL (
                SELECT mv.metadata, mv.event
                FROM memory_versions AS mv
                WHERE mv.corpus_id = d.corpus_id AND mv.memory_document_id = d.id
                ORDER BY mv.version_number DESC
                LIMIT 1
            ) AS v ON TRUE
            WHERE d.corpus_id = :corpus AND v.event <> 'DELETED'
            """),
        {"corpus": corpus_id},
    )
    # Verilore's own records (`.verilore/`) declare `status: approved`; counted
    # here they would make every unmarked file look like a draft beside them.
    return {
        row.path: dict(row.metadata or {}) for row in rows if not row.path.startswith(".verilore/")
    }


def _unmarked_warnings(path: str, own: dict, others: dict[str, dict], *, held: bool) -> list[dict]:
    """Where one file ingested alone is not held the way a folder sync holds it."""
    if markdown_claims.STATED_STATUS_KEY in own:
        return [
            {
                "code": "withheld_by_its_text",
                "path": path,
                "line": None,
                "field": own[markdown_claims.STATED_STATUS_KEY],
            }
        ]
    if os.getenv(markdown_claims.DEFAULT_STATE_ENV, "").strip():
        return []
    approved = [p for p, m in others.items() if "approved" in markdown_claims.declared_states(m)]
    warnings: list[dict] = []
    if not markdown_claims.declared_states(own) and approved and not held:
        # Served as approved; a sync of the folder would hold it as a draft.
        warnings.append(
            {"code": "unmarked_beside_approved", "path": path, "line": None, "field": approved[0]}
        )
    if "approved" in markdown_claims.declared_states(own) and not approved:
        left = sorted(
            p
            for p, m in others.items()
            if not markdown_claims.declared_states(m)
            and m.get(markdown_claims.DEFAULT_STATUS_KEY) != "draft"
        )
        if left:
            # The corpus's first approved document: the ones already stored
            # without a status were stored as approved, and stay so.
            warnings.append(
                {
                    "code": "unmarked_still_approved",
                    "path": path,
                    "line": None,
                    "field": ", ".join(left),
                }
            )
    return warnings


#: Warnings that explain a document rather than say something went wrong with it.
_INFORMATIONAL_WARNINGS = frozenset(
    {
        markdown_claims.ExtractionWarning.PROSE_NOT_EXTRACTED,
        markdown_claims.ExtractionWarning.UNKNOWN_PROSE_MODE,
        EMBEDDING_UNAVAILABLE,
    }
)


class IngestionService:
    """Service for ingesting Markdown documents."""

    def __init__(
        self,
        *,
        memory_enabled: bool = False,
        require_embeddings: bool = True,
        embed_chunks: bool = False,
    ):
        self.embedder = Embedder()
        self.memory_enabled = memory_enabled
        # `remember` records authoritative memory and sets this False, so a first
        # memory does not depend on a model download. Bulk ingestion leaves it True:
        # silently accepting a directory of documents and producing a corpus that
        # cannot be searched would be worse than failing.
        self.require_embeddings = require_embeddings
        # Whether every chunk gets a vector of its own, whatever the document
        # produced. Off by default, and the reason is in `_embed_records`.
        self.embed_chunks = embed_chunks

    def _embed_records(self, records: list[dict]) -> tuple[str | None, int | None]:
        """Embed chunk records, or skip the model entirely when the caller allows it.

        Embeddings are L2: `rehydrate` rebuilds them from the archive, and the read
        path already treats them as an optimization. So when the caller has said it
        does not need them, the model is never loaded -- not attempted-and-caught,
        which would still block on a first-run download -- and a missing model
        costs retrieval quality and nothing else. The authoritative claim and its
        evidence are still recorded.

        Identical texts are embedded once. A repository's own documents repeat
        lines -- a boilerplate table row, a sentence a writer copied -- and
        encoding the same text twice produces the same vector twice.

        Returns the (model_name, dimension) to persist. Both are None when no
        vector was produced, which the schema already permits.
        """
        self.embedding_unavailable = False
        if not self.require_embeddings or lexical_requested():
            # `VERILORE_LEXICAL=1` is a choice not to load the model, and it now
            # covers ingest as well as reads (#173).
            logger.info("embedding_skipped", extra={"chunks": len(records)})
            return None, None
        if not records:
            return self.embedder.model_name, self.embedder.dimension
        texts = [record["text"] for record in records]
        distinct: dict[str, list[int]] = {}
        for index, value in enumerate(texts):
            distinct.setdefault(value, []).append(index)
        keys = list(distinct)
        try:
            embeddings = self.embedder.embed(keys)
        except ImportError:
            # The model's packages are not installed (ModuleNotFoundError is an
            # ImportError). The document is stored and keyword search still finds
            # it; it only lacks the vector, which `verilore reindex` adds once the
            # model is installed. Failing the whole document cost far more (#173).
            #
            # Only that. A backend that is installed and then fails mid-sync
            # (RuntimeError, OSError) still fails the document, so a sync never
            # records a half-ingested file as a success.
            logger.warning("chunk_vectors_skipped", extra={"chunks": len(records)})
            self.embedding_unavailable = True
            return None, None
        if len(embeddings) != len(keys):
            raise ValueError("embedding count does not match chunk count")
        for value, embedding in zip(keys, embeddings):
            for index in distinct[value]:
                records[index]["embedding"] = embedding
        return self.embedder.model_name, self.embedder.dimension

    @staticmethod
    def _prose_warnings(metadata: dict, body: str, path: str) -> list:
        """The `prose_not_extracted` verdict the structural reader gives this body."""
        sections = extract_sections_with_paths(body)
        records = [
            {**chunk, "order_index": index}
            for index, chunk in enumerate(chunk_with_heading_paths(sections))
        ]
        result = markdown_claims.claims_for(metadata, body, records, path=path)
        if result is None:
            return []
        _derived, warnings = result
        prose = markdown_claims.ExtractionWarning.PROSE_NOT_EXTRACTED
        return [w for w in warnings if w.code == prose]

    def _embedding_warnings(self, path: str) -> list:
        """An `embedding_unavailable` warning when the last embed had no model."""
        if not getattr(self, "embedding_unavailable", False):
            return []
        return [
            markdown_claims.ExtractionWarning(
                EMBEDDING_UNAVAILABLE,
                path=path,
                hint="install the model, then run `verilore reindex <corpus>`",
            )
        ]

    def _chunk_vectors(
        self, records: list[dict], claims: list[dict], embed_chunks: bool | None = None
    ) -> tuple[str | None, int | None]:
        """The vectors for a document's chunks, when they are worth computing.

        A document that produced claims is answered from the claim archive.
        `recall`, `history`, `explain` and `receipt` all read
        `memory_claim_embeddings`, and none of them reads `chunks.embedding`.
        The chunk vectors are the legacy chunk-level index, and computing one for
        every chunk of every document was the largest single cost in a sync: on
        a 78-document repository it was 59.3 s of a 112.3 s ingest, for an index
        nothing on the claim path reads.

        A document that produced no claims is the other case, and it keeps its
        vectors. The chunk index is the only index such a document has: it
        contributes no claim, so a vector is the only way anything can find it.

        `embed_chunks` asks for the vectors anyway, for a caller who wants the
        legacy chunk-level search over the whole corpus. A chunk search gives
        the chunks it needs a vector when it runs, and `verilore reindex`
        rebuilds them from the archive for a corpus that was synced without
        them.
        """
        wanted = self.embed_chunks if embed_chunks is None else embed_chunks
        # A document read only from its paragraphs keeps its chunk vectors.
        # Before v0.12 it produced no claims and the chunk index was how it was
        # found; its sentences are claims now, and a chunk search over it must
        # go on answering.
        structured = [claim for claim in claims if claim.get("extraction_mode") != "prose"]
        if not (wanted or not structured):
            return None, None
        return self._embed_records(records)

    async def _ingest_content(
        self,
        db,
        content: str,
        path: str,
        corpus_id: str,
        owner_principal_id: str | None = None,
        *,
        supersedes_claim_id: str | None = None,
        topic_key: str | None = None,
        embed_chunks: bool | None = None,
        unmarked: str | None = None,
        replaced: dict | None = None,
        references: tuple[list[str], list[str]] | None = None,
    ) -> dict:
        """Shared ingestion pipeline for one parsed document.

        The caller owns the session lifetime. Returns a result dict with
        ``success``, ``message``, and (on success) ``document_id``/``chunk_count``.
        ``unmarked`` is the state of a document that declares none, from a
        folder sync (`markdown_claims.unmarked_state`); ``replaced`` and
        ``references`` are what the sync found this document replaces, and is
        replaced by (see `replacements`).
        """
        from verilore.api.services import memory

        async with db.begin():
            await memory.lock_corpus(db, corpus_id)
            metadata, body = parse_markdown(content)
            # Plain Markdown with no authored `claims:` block used to be indexed as
            # text and nothing else, so recall abstained on every file in the
            # corpus. Three conditions could turn the memory path on and none of
            # them did: an ADR has no `claims:` block, and on a fresh corpus there
            # is no archive for `memory.enabled()` to find. The fourth is here --
            # the document has structure worth reading.
            use_memory = (
                self.memory_enabled
                or "claims" in metadata
                or await memory.enabled(db, corpus_id)
                or markdown_claims.has_claims(body, metadata.get("prose"))
            )
            if use_memory:
                result = await self._ingest_memory_content(
                    db,
                    content,
                    path,
                    corpus_id,
                    owner_principal_id,
                    supersedes_claim_id=supersedes_claim_id,
                    topic_key=topic_key,
                    embed_chunks=embed_chunks,
                    unmarked=unmarked,
                    replaced=replaced,
                    references=references,
                )
            else:
                result = await self._ingest_live_content(
                    db,
                    content,
                    path,
                    corpus_id,
                    owner_principal_id,
                    unmarked=unmarked,
                    replaced=replaced,
                )
        logging.getLogger(__name__).info(
            "document_ingested",
            extra={
                "corpus_id": corpus_id,
                "document_id": result.get("document_id"),
                "event": result.get("event"),
                "memory_enabled": use_memory,
            },
        )
        return result

    async def _ingest_live_content(
        self,
        db,
        content: str,
        path: str,
        corpus_id: str,
        owner_principal_id: str | None = None,
        *,
        unmarked: str | None = None,
        replaced: dict | None = None,
    ) -> dict:
        # Warnings are collected here, not only on the memory path. This is the
        # path `ingest-repo` takes, and it was the one that reported an
        # unparseable `claims:` block as `no_claims_declared` -- which reads as
        # "you wrote no claims" when the truth is "your claims were discarded".
        # The parser already produced the warning, with a line and a reason code;
        # it was simply never asked for them.
        metadata, body, frontmatter_warnings = parse_markdown(
            content, path=path, collect_warnings=True
        )
        metadata = markdown_claims.with_stated_status(metadata, body)
        metadata = markdown_claims.with_unmarked_state(metadata, unmarked, body)
        metadata = markdown_claims.with_replaced(metadata, replaced)
        searchable = markdown_claims.is_searchable(metadata)
        # The body hash alone would not move when only the frontmatter status
        # changes, so an unsearchable document hashes differently: publishing a
        # draft (or withdrawing a published document) re-indexes it.
        doc_hash = content_hash(body if searchable else f"unsearchable\n{body}")

        # Every return below carries the warnings, including the two that do no
        # work. A re-sync of an unchanged broken document must say it is still
        # broken, or the author sees silence on every run after the first.
        if not body.strip():
            return {
                "success": True,
                "warnings": [w.as_dict() for w in frontmatter_warnings],
                "message": f"Skipped empty document: {path}",
                "chunk_count": 0,
            }

        # This path is a document with nothing the structural reader can use, on a
        # corpus with no memory yet -- a team's very first ingest. It produced no
        # claims and said nothing; the same document on a corpus with memory
        # warned `prose_not_extracted`. Ask the reader for the same verdict (#158).
        frontmatter_warnings.extend(self._prose_warnings(metadata, body, path))

        if await check_manifest(db, path, doc_hash, corpus_id):
            return {
                "success": True,
                "warnings": [w.as_dict() for w in frontmatter_warnings],
                "message": "Document unchanged (manifest), skipped",
                "event": "UNCHANGED",
                "chunk_count": 0,
            }

        # The manifest above is the unchanged check (it sees the status too);
        # `upsert_document`'s own check hashes the body only, so force it.
        doc_id = await upsert_document(
            db,
            extract_title(metadata),
            path,
            body,
            metadata,
            corpus_id=corpus_id,
            force=True,
        )
        if not doc_id:
            return {
                "success": True,
                "warnings": [w.as_dict() for w in frontmatter_warnings],
                "message": "Document unchanged, skipped",
                "chunk_count": 0,
            }

        # Replace stale chunks with the freshly computed ones.
        await delete_chunks_for_doc(db, corpus_id, doc_id, commit=False)
        if not searchable:
            await update_manifest(db, path, doc_hash, doc_id, 0, corpus_id, commit=False)
            return {
                "success": True,
                "warnings": [w.as_dict() for w in frontmatter_warnings],
                "document_id": doc_id,
                "chunk_count": 0,
                "message": "Ingested 0 chunks (not searchable: draft, rejected or superseded)",
            }

        sections = extract_sections_with_paths(body)
        chunks = chunk_with_heading_paths(sections)
        chunk_records = [
            {
                "text": c["text"],
                "order_index": i,
                "heading_path": c["heading_path"],
                "token_count": c["token_count"],
            }
            for i, c in enumerate(chunks)
        ]
        embedding_model, embedding_dimension = self._embed_records(chunk_records)
        frontmatter_warnings.extend(self._embedding_warnings(path))

        doc_type = metadata.get("type") or metadata.get("document_type") or DEFAULT_DOC_TYPE
        tags = metadata.get("tags", [])

        count = await insert_chunks(
            db,
            corpus_id,
            doc_id,
            doc_type,
            tags,
            chunk_records,
            embedding_model,
            embedding_dimension,
            "1.0",
            commit=False,
        )

        await update_manifest(db, path, doc_hash, doc_id, count, corpus_id, commit=False)

        return {
            "success": True,
            "warnings": [w.as_dict() for w in frontmatter_warnings],
            "document_id": doc_id,
            "chunk_count": count,
            "message": f"Ingested {count} chunks",
        }

    @staticmethod
    async def _align_with_previous(db, corpus_id: str, path: str, claims: list[dict]) -> list[dict]:
        """Keep each extracted claim's key from the document's previous version (#160).

        Only for claims the extractor derived. An authored `claims:` block keeps its
        own keys, and a first version (or one after a deletion) keeps positional keys.
        """
        from verilore.api.services import memory

        identity = memory.memory_document_id(corpus_id, path)
        previous = await memory._latest(db, corpus_id, identity)
        if not previous or previous["event"] == "DELETED":
            return claims
        # Document order of the previous version's claims, from where their
        # evidence sits. Their keys are no longer positional once aligned.
        rows = (
            await db.execute(
                text("""
                SELECT c.key, c.claim
                FROM memory_claims c
                LEFT JOIN memory_evidence e
                       ON e.corpus_id = c.corpus_id AND e.claim_id = c.id
                LEFT JOIN memory_chunks ch
                       ON ch.corpus_id = e.corpus_id AND ch.id = e.chunk_id
                WHERE c.corpus_id = :c AND c.version_id = :v AND c.key LIKE 'md:%'
                GROUP BY c.key, c.claim
                ORDER BY min(ch.order_index), min(e.start_offset), c.key
                """),
                {"c": corpus_id, "v": previous["id"]},
            )
        ).all()
        used: dict[str, int] = {}
        for (key,) in (
            await db.execute(
                text("""
                SELECT DISTINCT key FROM memory_claims
                WHERE corpus_id = :c AND memory_document_id = :d AND key LIKE 'md:%'
                """),
                {"c": corpus_id, "d": identity},
            )
        ).all():
            split = markdown_claims._split_key(key)
            if split:
                used[split[0]] = max(used.get(split[0], -1), split[1])
        return markdown_claims.align_keys([(row.key, row.claim) for row in rows], claims, used)

    async def _ingest_memory_content(
        self,
        db,
        content: str,
        path: str,
        corpus_id: str,
        owner_principal_id: str | None = None,
        *,
        supersedes_claim_id: str | None = None,
        topic_key: str | None = None,
        embed_chunks: bool | None = None,
        unmarked: str | None = None,
        replaced: dict | None = None,
        references: tuple[list[str], list[str]] | None = None,
    ) -> dict:
        """One caller-owned transaction for the archive and live-index projection.

        `replaced` and `references` come from a folder sync, which has read every
        file: what the others replace in this one (`{}` for nothing), and the documents
        this one supersedes and amends. One file on its own keeps what the last sync
        found, and says for itself what it replaces.
        """
        from verilore.api.services import memory

        await memory.lock_corpus(db, corpus_id)
        metadata, body, frontmatter_warnings = parse_markdown(
            content, path=path, collect_warnings=True
        )
        # Stored with the version, so the fingerprint moves when it does.
        metadata = markdown_claims.with_stated_status(metadata, body)
        metadata = markdown_claims.with_unmarked_state(metadata, unmarked, body)
        alone = replaced is None
        if alone:
            replaced = await replacements.recorded(db, corpus_id, path)
        metadata = markdown_claims.with_replaced(metadata, replaced)
        for warning in frontmatter_warnings:
            # A document whose frontmatter was not usable is a *different*
            # document from the one the author wrote, and the difference decides
            # whether it produced memory. Logging it here, at the only place that
            # knows the path, is what makes it visible without the caller having
            # to re-read the file to find out why.
            logging.getLogger(__name__).warning(
                "frontmatter_problem",
                extra={"corpus_id": corpus_id, **warning.as_dict()},
            )
        chunks = chunk_with_heading_paths(extract_sections_with_paths(body))
        records = [{**chunk, "order_index": i} for i, chunk in enumerate(chunks)]
        # What the document says about its own history, in frontmatter or in a body
        # line. Read even when the document carries an authored `claims:` block,
        # because declaring a supersession is a statement about the document, not a
        # claim for the archive to extract.
        if references is None:
            links = markdown_claims.document_links(metadata, body)
            references = (links.supersedes, links.amends)
        if not replacements.takes_effect_at_once(metadata):
            references = ([], [])
        # Validate before embedding or any live mutation. No inferred claims.
        # The third element is the authored claims, and until now it was
        # discarded -- so nothing downstream could say how much memory a document
        # actually produced. `sync` reported success on a document whose claims
        # block had never parsed. Carrying it through is what lets the caller
        # report documents *and* claims instead of a file count.
        _meta, _archived, claims = memory.validate_source(path, content, metadata, records)
        if isinstance(metadata.get("claims"), list):
            # An authored block takes its document's status, as extracted claims
            # do (#140): a draft brand document's claims are drafts.
            authored, state_warnings = markdown_claims.apply_document_state(
                metadata["claims"], metadata
            )
            # And its validity window, for claims that do not set their own.
            authored = _with_document_validity(authored, metadata, path)
            authored = markdown_claims.apply_replaced(authored, metadata)
            for state_warning in state_warnings:
                code, _, value = state_warning.partition(":")
                frontmatter_warnings.append(FrontmatterWarning(code, path=path, field=value))
            if authored != metadata["claims"]:
                metadata = {**metadata, "claims": authored}
                _meta, _archived, claims = memory.validate_source(path, content, metadata, records)
        hidden = any(getattr(w, "hides_the_status", False) for w in frontmatter_warnings)
        if not claims and "claims" not in metadata and not hidden:
            # Plain Markdown. An ADR, a runbook, a DECISIONS.md: no `claims:`
            # block, and therefore nothing for recall to answer from. The
            # structural reader fills that gap deterministically, with no model
            # and no inference, and each claim it produces is a line of the file
            # quoted back.
            #
            # It is a fallback and not a default, because an authored `claims:`
            # block is the author naming their own keys and this has no business
            # producing a second opinion beside it.
            #
            # And never on a document whose frontmatter did not parse, or whose
            # status could not be read: it may be a draft. When the block fails,
            # `parse_markdown` hands back the whole raw file as the body,
            # frontmatter included, because there is no way to tell where the
            # block was supposed to end. Reading structure out of that produces
            # claims from the discarded `claims:` block itself -- the author gets
            # memory fabricated from what was thrown away, with the
            # `frontmatter_unparseable` warning still sitting underneath it. The
            # warning is the honest answer and it is already reported.
            derived, extraction_warnings = markdown_claims.claims_for(
                metadata, body, records, path=path
            )
            for warning in extraction_warnings:
                logging.getLogger(__name__).warning(
                    "claim_extraction_problem",
                    extra={"corpus_id": corpus_id, **warning.as_dict()},
                )
                # Same dict shape as a frontmatter warning, so every consumer of
                # the ingestion report reads one list instead of two.
                frontmatter_warnings.append(warning)
            if derived and derived["claims"]:
                from verilore.api.services import markdown_claims as _mc

                derived["claims"] = await self._align_with_previous(
                    db, corpus_id, path, derived["claims"]
                )
                _warnings = _mc.assign_states(derived["claims"], metadata)
                # A document's `valid_from` / `valid_until` frontmatter is the
                # window of every line in it: a campaign brief that ends on
                # 5 November stops being served on the 6th.
                derived["claims"] = _with_document_validity(derived["claims"], metadata, path)
                derived["claims"] = markdown_claims.apply_replaced(derived["claims"], metadata)
                if not str(metadata.get("status") or "").strip():
                    unread = _mc.unread_status(body)
                    if unread:
                        _warnings = [*_warnings, f"unknown_status:{unread}"]
                for _warning in _warnings:
                    # `unknown_status:<value>`: report it like any other
                    # frontmatter warning, code first, the value in `field`.
                    _code, _, _value = _warning.partition(":")
                    frontmatter_warnings.append(FrontmatterWarning(_code, path=path, field=_value))
                # Re-validate against the augmented metadata. The extractor only
                # emits evidence it has already located in an archived chunk, so
                # this cannot fail on the quote rule -- but the archive is the
                # only thing allowed to decide that, not this function.
                metadata = {**metadata, **derived}
                _meta, _archived, claims = memory.validate_source(path, content, metadata, records)
            elif not extraction_warnings:
                logging.getLogger(__name__).info(
                    "no_structural_claims",
                    extra={"corpus_id": corpus_id, "path": path},
                )
        previous = await memory._latest(db, corpus_id, memory.memory_document_id(corpus_id, path))
        fingerprint = memory._hash(content, metadata)
        live = (
            await db.execute(
                text("SELECT id FROM documents WHERE corpus_id = :c AND path = :p"),
                {"c": corpus_id, "p": path},
            )
        ).scalar_one_or_none()
        if (
            previous
            and previous["event"] != "DELETED"
            and previous["fingerprint"] == fingerprint
            and live
        ):
            return {
                "success": True,
                "warnings": [w.as_dict() for w in frontmatter_warnings],
                "document_id": live,
                "chunk_count": 0,
                "claim_count": len(claims),
                "direct_claims": sum(
                    1 for c in claims if c.get("extraction_mode") == "deterministic"
                ),
                "prose_claims": sum(1 for c in claims if c.get("extraction_mode") == "prose"),
                "version_id": previous["id"],
                "event": "UNCHANGED",
                "message": "Document unchanged, skipped",
            }

        self.embedding_unavailable = False
        embedding_model, embedding_dimension = self._chunk_vectors(records, claims, embed_chunks)
        frontmatter_warnings.extend(self._embedding_warnings(path))
        doc_id = await upsert_document(
            db,
            extract_title(metadata),
            path,
            body,
            metadata,
            corpus_id=corpus_id,
            force=True,
        )
        await delete_chunks_for_doc(db, corpus_id, doc_id, commit=False)
        doc_type = metadata.get("document_type") or metadata.get("type") or DEFAULT_DOC_TYPE
        if doc_type not in ("project", "kaggle", "note", "paper"):
            doc_type = DEFAULT_DOC_TYPE
        tags = metadata.get("tags", [])
        if isinstance(tags, str):
            tags = [tag.strip() for tag in tags.split(",")]
        count = 0
        if markdown_claims.is_searchable(metadata):
            count = await insert_chunks(
                db,
                corpus_id,
                doc_id,
                doc_type,
                tags,
                records,
                embedding_model,
                embedding_dimension,
                "1.0",
                commit=False,
            )
        version = await memory.record_version(
            db,
            corpus_id,
            path,
            doc_id,
            content,
            metadata,
            records,
            owner_principal_id,
            supersedes_claim_id=supersedes_claim_id,
            topic_key=topic_key,
            supersedes_refs=references[0],
            amends_refs=references[1],
        )
        await update_manifest(
            db, path, content_hash(content), doc_id, count, corpus_id, commit=False
        )
        # L2 follows L1. Populate the claim representation cache here rather
        # than during a read, so a query never writes and a read path that
        # cannot write still answers correctly, just more slowly.
        await self._cache_claim_vectors(db, corpus_id, [version["id"]])
        # A supersession reference that resolved to nothing is reported here
        # rather than raised, so the document lands with the claims it does state
        # and the edge that did not happen is on the record. Same dict shape as
        # every other ingestion warning, so one reader handles them all. The
        # reference goes in `field` because it is an identifier -- a path or a
        # claim key -- and without it the warning cannot be acted on.
        report = [w.as_dict() for w in frontmatter_warnings]
        for unresolved in version.get("supersession_unresolved") or []:
            logging.getLogger(__name__).warning(
                "supersession_unresolved",
                extra={"corpus_id": corpus_id, "path": path, "reference": unresolved.reference},
            )
            report.append(
                {
                    "code": "supersession_unresolved",
                    "path": path,
                    "line": None,
                    "field": unresolved.reference,
                }
            )
        for reference in (version.get("supersession_partial") or []) if alone else []:
            # A sync withholds the whole of a superseded document. One file on its own
            # reaches the lines it restates, and the rest is still served.
            report.append(
                {"code": "supersession_partial", "path": path, "line": None, "field": reference}
            )
        return {
            "success": True,
            "warnings": report,
            "document_id": doc_id,
            "chunk_count": count,
            "claim_count": len(claims),
            "direct_claims": sum(1 for c in claims if c.get("extraction_mode") == "deterministic"),
            "prose_claims": sum(1 for c in claims if c.get("extraction_mode") == "prose"),
            "version_id": version["id"],
            "event": version["event"],
            "message": f"Ingested {count} chunks with version history",
        }

    async def _cache_claim_vectors(self, db, corpus_id: str, version_ids: list[str]) -> int:
        """Best-effort fill of the L2 claim representation cache.

        A failure here is not an ingestion failure: the claim is already
        authoritative, and the cache can always be rebuilt.

        Skipped when the caller did not require embeddings. A first memory must not
        import the model: `import sentence_transformers` measures 5.3 s on mains
        machine, and paying that on the first command a newcomer runs is worse than
        a slower ranking. `memory_query` warms this cache from the read side instead,
        from vectors it has already computed, so a corpus authored without
        embeddings is encoded once rather than on every query.
        """
        if not self.require_embeddings or lexical_requested():
            # `VERILORE_LEXICAL=1` is a choice not to load the model. Trying
            # anyway cost a download attempt and a warning per document.
            return 0
        try:
            from verilore.api.services.claim_embeddings import embed_representations, pending, store

            wanted, texts = await pending(db, corpus_id, list(version_ids))
            if not wanted:
                return 0
            vectors = await embed_representations(db, corpus_id, wanted, texts, self.embedder)
            return await store(
                db,
                corpus_id,
                wanted,
                vectors,
                self.embedder.model_name,
                self.embedder.dimension,
                getattr(self.embedder, "version", "ingest"),
                commit=False,
            )
        except Exception as exc:  # noqa: BLE001 - the cache is L2, never a contract
            from verilore.api.services.embedder import explain_unavailable, model_unavailable

            if model_unavailable(exc):
                explain_unavailable(logger, exc)
                return 0
            logger.warning(
                "claim_embedding_cache_fill_failed error=%s",
                type(exc).__name__,
                # No traceback: a failed embedding write carries the claim text
                # in the constraint-violation detail, which would put a
                # customer's memory in the log. See `unexpected_error` in
                # api/main.py for the same reasoning at full length.
            )
            return 0

    async def ingest_file(
        self,
        content: str,
        path: Optional[str] = None,
        corpus_id: str = DEFAULT_CORPUS_ID,
        owner_principal_id: str | None = None,
        supersedes_claim_id: str | None = None,
        topic_key: str | None = None,
        embed_chunks: bool | None = None,
        unmarked_rule: str | None = None,
        reserved: bool = False,
    ) -> dict:
        """Ingest a single Markdown file into the given corpus.

        `owner_principal_id` makes the document private to that principal inside
        a corpus its peers also hold. Omitted, the document is shared with
        everyone holding the corpus, which is the default and the documented
        shape. The owner must come from the authenticated principal, never from
        the request body -- a client that chose its own owner could mark a
        document as another principal's.

        `supersedes_claim_id` and `topic_key` are the cross-document supersession
        arguments; see `memory.record_version`. Both apply to this write only.

        `embed_chunks` asks for a vector for every chunk as well as every claim.
        See `sync_repo` for why that is not the default.

        `unmarked_rule` compares one file with the documents the corpus holds,
        the way a folder sync compares the files of a folder
        (`markdown_claims.unmarked_state`). None (the default, and what
        `remember` passes: an approved statement it writes declares no status)
        reads nothing. `"warn"` keeps the document's state as it always was and
        warns where a folder sync would differ: a document that declares no
        status beside approved ones, which a sync would hold as a draft, and the
        corpus's first approved document, beside stored ones that declare none.
        `"hold"` also holds the first as a draft, as a sync does.
        """
        path = path or "unknown"
        from verilore.api.services.settlements import RESERVED_PREFIX, is_reserved

        if is_reserved(path) and not reserved:
            # `.verilore/` holds people's decisions (`settlements`); a document
            # written there from outside could approve anything.
            raise ValueError(
                f"{path}: paths under {RESERVED_PREFIX} are reserved for Verilore's own records"
            )
        async with session_scope() as db:
            unmarked = None
            others: dict[str, dict] = {}
            own: dict = {}
            says_nothing = True
            if unmarked_rule:
                async with db.begin():
                    stored = await _stored_metadata(db, corpus_id)
                others = {p: m for p, m in stored.items() if p != path}
                own, body = parse_markdown(content)[:2]
                says_nothing = markdown_claims.is_unmarked(own, body)
                own = markdown_claims.with_stated_status(own, body)
                if unmarked_rule == "hold":
                    unmarked = markdown_claims.unmarked_state([*others.values(), own])
            result = await self._ingest_content(
                db,
                content,
                path,
                corpus_id,
                owner_principal_id,
                supersedes_claim_id=supersedes_claim_id,
                topic_key=topic_key,
                embed_chunks=embed_chunks,
                unmarked=unmarked,
            )
        if unmarked_rule and result.get("success"):
            for warning in _unmarked_warnings(
                path, own, others, held=unmarked is not None or not says_nothing
            ):
                result.setdefault("warnings", []).append(warning)
        return result

    async def ingest_repo(
        self,
        repo_path: str,
        corpus_id: str = DEFAULT_CORPUS_ID,
    ) -> dict:
        """Batch ingest all Markdown files from a repository into a corpus."""
        return await self.sync_repo(repo_path, corpus_id, delete_removed=False)

    async def sync_repo(
        self,
        repo_path: str,
        corpus_id: str = DEFAULT_CORPUS_ID,
        delete_removed: bool = True,
        embed_chunks: bool = False,
        formats=None,
    ) -> dict:
        """Synchronize a corpus with a source directory.

        `formats` chooses what is read (see `sync_formats`): by default Markdown,
        Word, PowerPoint and PDF. Only documents of those formats are removed
        when their file is gone, so syncing once with fewer formats does not
        delete what an earlier sync read.

        Reconciles indexed state against the source snapshot:

        - added:     new files are ingested
        - changed:   modified files are reprocessed, stale chunks replaced
        - unchanged: skipped via manifest content-hash match
        - deleted:   files removed from the source are removed from the index
                     (when ``delete_removed`` is true)

        Returns a machine-readable sync summary. A failed document never
        leaves a false 'successfully indexed' state.

        `repo_path` is checked against `VERILORE_INGEST_ROOTS` here rather
        than by each caller. The CLI and the two routes each checked it
        themselves, which left the SDK's `sync()` and the MCP `sync` tool -- both
        of which arrive here directly -- reading outside the configured roots.
        One guard at the chokepoint covers all four surfaces.

        `embed_chunks` asks for a vector for every chunk as well as every claim.
        A document that produced claims is answered from the claim archive, so
        its chunk vectors are the legacy chunk-level index and computing them
        was about half the wall clock of a sync. A document that produced no
        claims keeps its vectors either way, because the chunk index is the
        only index it has. A chunk search gives the chunks it needs a vector
        when it runs.

        The whole run holds one connection. Each document still opens and
        commits its own transaction, so one failing document is rolled back on
        its own and the run carries on.
        """
        start = time.perf_counter()
        # The roots check the callers were doing individually. Returns the
        # resolved path, so a symlink or a `..` is collapsed before the walk.
        repo_path = Path(require_permitted(repo_path))
        if not repo_path.is_dir():
            return {"success": False, "message": f"Path not found: {repo_path}"}

        added = changed = unchanged = deleted = failed = 0
        total_chunks = 0
        total_claims = 0
        total_direct = 0
        total_prose = 0
        warnings: list[dict] = []
        # One entry per document, always. A summary that only counts successes
        # cannot answer "did my document land?", which is the question somebody
        # asks after a sync that reported success.
        documents: list[dict] = []
        errors: list[str] = []
        suffixes = sync_formats(formats)
        walked = sorted(path for path in repo_path.rglob("*") if _is_source(path, suffixes))
        # A file that is a link out of the folder is not read: see `_inside`.
        # Nor is anything under `.verilore/`, which holds Verilore's own records.
        walked = [
            path
            for path in walked
            if not path.relative_to(repo_path).as_posix().startswith(".verilore/")
        ]
        md_files = [path for path in walked if _readable(repo_path, path)]
        kept = set(md_files)
        outside = [path.relative_to(repo_path).as_posix() for path in walked if path not in kept]
        for rel in outside:
            warnings.append({"code": "link_leaves_folder", "path": rel, "line": None})
            if len(errors) < MAX_SYNC_ERRORS:
                errors.append(f"{rel}: not read: {LINK_LEAVES}")
        source_paths: set[str] = set()

        # One connection for the whole run.
        #
        # `session_scope` opens a connection per session, because the engine is
        # `NullPool`. A sync opened two sessions per document, so a
        # 78-document repository paid for 156 PostgreSQL connections: 4.4 s of
        # a 34.3 s ingest measured against a container-local database, and 11.8 s
        # against a remote one. The cost is per connection, so it scales with
        # the distance to the database.
        #
        # The transaction boundary does not move. Each document still opens and
        # commits its own transaction, so a document that fails is rolled back
        # on its own, the connection stays usable for the next document, and
        # the run carries on. The tenant scope is written per transaction and
        # is transaction-local, so a reused connection cannot carry one
        # document's scope into the next.
        # Every file is read once, before any is ingested: whether a document
        # that declares no status is approved depends on the others (see
        # `markdown_claims.unmarked_state`).
        rels = [str(md_file.relative_to(repo_path)) for md_file in md_files]
        texts: dict[str, str | Exception] = {}
        for rel_path in rels:
            try:
                texts[rel_path] = _source_text(repo_path / rel_path, rel_path, repo_path)
            except Exception as exc:  # reported by the loop below, per document
                texts[rel_path] = exc
        parsed = {
            rel: parse_markdown(value)[:2] for rel, value in texts.items() if isinstance(value, str)
        }
        declared = {
            rel: markdown_claims.with_stated_status(*parts) for rel, parts in parsed.items()
        }
        # An Open Knowledge Format folder says for itself what is a document in it.
        roots = okf.bundle_roots(declared)
        for rel in okf.listings(rels, roots):
            for held in (texts, parsed, declared):
                held.pop(rel, None)
        rels = [rel for rel in rels if rel in texts]
        concepts = okf.concepts(declared, roots)
        withdrawn = sorted(
            rel for rel, m in declared.items() if markdown_claims.STATED_STATUS_KEY in m
        )
        unmarked = markdown_claims.unmarked_state(declared.values())
        unmarked_paths = sorted(
            rel
            for rel, metadata in declared.items()
            if unmarked
            and rel not in concepts
            and markdown_claims.is_unmarked(metadata, parsed[rel][1])
        )

        def state_without_status(rel: str) -> str | None:
            return None if rel in concepts else unmarked

        # So does what one document replaces in another (see `replacements`).
        plan = replacements.plan(
            {
                rel: markdown_claims.with_unmarked_state(
                    metadata, state_without_status(rel), parsed[rel][1]
                )
                for rel, metadata in declared.items()
            },
            {rel: markdown_claims.document_links(*parts) for rel, parts in parsed.items()},
            lambda rel: _lines_in_force(*parsed[rel], rel),
        )
        order = _reference_order(rels, plan.references)
        async with sync_session_scope() as db:
            # The rule is worked out again on every sync, so it can let a held
            # draft go: archive or move the last file that says `status:
            # approved`, and the unmarked notes beside it are served as approved
            # on the next sync. That is a change a reader acts on; it is named.
            promoted: list[str] = []
            if not unmarked:
                async with db.begin():
                    stored = await _stored_metadata(db, corpus_id)
                promoted = sorted(
                    rel
                    for rel, metadata in declared.items()
                    if not markdown_claims.declared_states(metadata)
                    and (stored.get(rel) or {}).get(markdown_claims.DEFAULT_STATUS_KEY) == "draft"
                )
            # A file that is as the last sync left it repeats that sync's report.
            by_state = {state: sync_record.settings(state) for state in {None, unmarked}}
            async with db.begin():
                recorded = await sync_record.load(db, corpus_id)
            to_record: list[dict] = []
            for rel_path in order:
                source_paths.add(rel_path)
                try:
                    content = texts[rel_path]
                    if isinstance(content, Exception):
                        raise content
                    replaced = plan.marks.get(rel_path, {})
                    references = plan.references.get(rel_path)
                    setting = by_state[state_without_status(rel_path)]
                    content_digest = sync_record.digest(
                        content, sync_record.beside(setting, replaced, references)
                    )
                    last_digest, last_report = (recorded or {}).get(rel_path, (None, None))
                    state = "changed"
                    if last_digest == content_digest:
                        result = {"success": True, "event": "UNCHANGED", **last_report}
                    else:
                        async with db.begin():
                            known = await self._path_known(db, corpus_id, rel_path)
                        state = "changed" if known else "added"
                        result = await self._ingest_content(
                            db,
                            content,
                            rel_path,
                            corpus_id,
                            embed_chunks=embed_chunks,
                            unmarked=state_without_status(rel_path),
                            replaced=replaced,
                            references=references,
                        )
                        if result.get("event") == "UNCHANGED" and result.get("version_id"):
                            to_record.append(sync_record.entry(rel_path, content_digest, result))

                    for warning in result.get("warnings", []):
                        warnings.append({**warning, "path": rel_path})
                        if len(errors) < MAX_SYNC_ERRORS:
                            named = ""
                            if warning["code"] == "supersession_unresolved":
                                named = f" ({warning['field']} is not one document here)"
                            elif warning["code"] == "unknown_status":
                                named = f" ({warning['field']!r} is not a status it knows)"
                            elif warning.get("count") and warning.get("hint"):
                                named = f" ({warning['count']} left out: {warning['hint']})"
                            errors.append(f"{rel_path}: {warning['code']}{named}")

                    if not result["success"]:
                        failed += 1
                        reason = str(result.get("message") or "ingestion failed")
                        if len(errors) < MAX_SYNC_ERRORS:
                            errors.append(f"{rel_path}: {reason}")
                        documents.append(
                            {
                                "path": rel_path,
                                "outcome": "failed",
                                "reason": "ingestion_failed",
                                "claims": 0,
                                "chunks": 0,
                            }
                        )
                        logging.getLogger(__name__).warning(
                            "document_ingestion_failed",
                            extra={
                                "corpus_id": corpus_id,
                                "path": rel_path,
                                "reason": reason,
                            },
                        )
                        continue

                    if result.get("event") == "UNCHANGED":
                        unchanged += 1
                        outcome = "unchanged"
                    elif state == "added":
                        added += 1
                        outcome = "ingested"
                    else:
                        changed += 1
                        outcome = "ingested"
                    claims_for_doc = int(result.get("claim_count") or 0)
                    total_claims += claims_for_doc
                    total_chunks += result.get("chunk_count", 0)
                    total_direct += int(result.get("direct_claims") or 0)
                    total_prose += int(result.get("prose_claims") or 0)
                    entry = {
                        "path": rel_path,
                        "outcome": outcome,
                        "reason": None,
                        "claims": claims_for_doc,
                        "chunks": result.get("chunk_count", 0),
                    }
                    # A document that parsed cleanly but declared no claims is
                    # the exact shape of the dogfood failure: indexed as text,
                    # invisible to recall. Saying so is the whole point of this
                    # field.
                    #
                    # A `prose_not_extracted` warning does not disqualify the
                    # document: it declares no claims, and the warning only
                    # explains why. Nor does `embedding_unavailable`, which is
                    # about the vector, not the claims. Every other warning does.
                    blocking = [
                        w
                        for w in (result.get("warnings") or [])
                        if (w or {}).get("code") not in _INFORMATIONAL_WARNINGS
                    ]
                    if not claims_for_doc and not blocking:
                        entry["reason"] = "no_claims_declared"
                        if len(errors) < MAX_SYNC_ERRORS:
                            errors.append(f"{rel_path}: no_claims_declared")
                    documents.append(entry)
                except Exception as e:
                    failed += 1
                    reason = _sync_error(rel_path, e)
                    if len(errors) < MAX_SYNC_ERRORS:
                        errors.append(reason)
                    documents.append(
                        {
                            "path": rel_path,
                            "outcome": "failed",
                            "reason": type(e).__name__,
                            "claims": 0,
                            "chunks": 0,
                        }
                    )
                    logging.getLogger(__name__).warning(
                        "document_ingestion_failed",
                        extra={
                            "corpus_id": corpus_id,
                            "path": rel_path,
                            "error_type": type(e).__name__,
                            "reason": reason,
                        },
                    )

            if recorded is not None and to_record:
                async with db.begin():
                    await sync_record.save(db, corpus_id, to_record)

            if delete_removed:
                async with db.begin():
                    from verilore.api.services import memory

                    await memory.lock_corpus(db, corpus_id)
                    use_memory = self.memory_enabled or await memory.enabled(db, corpus_id)
                    removed = await self._delete_stale_paths(
                        db,
                        corpus_id,
                        source_paths,
                        memory_enabled=use_memory,
                        suffixes=suffixes,
                    )
                deleted = removed

        for rel in promoted:
            warnings.append({"code": "unmarked_now_approved", "path": rel, "line": None})
            if len(errors) < MAX_SYNC_ERRORS:
                errors.append(
                    f"{rel}: served as approved again: no file in the folder says "
                    "`status: approved` now"
                )

        for rel, metadata in sorted(declared.items()):
            until = okf.due(metadata)
            if until is None:
                continue
            warnings.append({"code": "check_again", "path": rel, "line": None, "field": until})
            if len(errors) < MAX_SYNC_ERRORS:
                errors.append(f"{rel}: due to be checked again (stale_after {until}); still served")

        for one in plan.found:
            if one.problem:
                warnings.append({"code": one.problem, "path": one.by, "line": None})
                if len(errors) < MAX_SYNC_ERRORS:
                    errors.append(f"{one.by}: {replacements.explain(one)}")

        await self._refresh_planner_statistics(corpus_id, added + changed + deleted)

        duration_ms = int((time.perf_counter() - start) * 1000)
        # `success` now means what a reader assumes it means: every document
        # either landed or said why it did not. A clean document that declared no
        # claims is not a failure -- plain prose is legitimate -- but it is not
        # silently equal to one that produced memory either, so it is counted and
        # named.
        return {
            "success": failed == 0 and not warnings,
            "corpus_id": corpus_id,
            "added": added,
            "changed": changed,
            "unchanged": unchanged,
            "deleted": deleted,
            "failed": failed,
            "documents": len(documents),
            "claim_count": total_claims,
            "direct_claims": total_direct,
            "prose_claims": total_prose,
            "pending_review_count": 0,
            "without_claims": sum(1 for d in documents if d["reason"] == "no_claims_declared"),
            # Documents that declare no status beside ones that declare
            # `status: approved`: held as drafts until someone marks them.
            "unmarked": unmarked_paths,
            # Held as drafts by the last sync, served as approved by this one.
            "promoted": promoted,
            # Withheld because their own text says `Status: Superseded`, or rejected.
            "withdrawn": withdrawn,
            # Held as drafts because an agent wrote them and no person has checked them.
            "unchecked": sorted(rel for rel, m in declared.items() if okf.unchecked_author(m)),
            # What documents of the folder say they replace in others.
            "replaced": [one.as_dict() for one in plan.found if not one.problem],
            "document_results": documents,
            "warnings": warnings,
            "chunk_count": total_chunks,
            "duration_ms": duration_ms,
            "message": (
                f"sync: +{added} ~{changed} ={unchanged} -{deleted} "
                f"!{failed}, {total_chunks} chunks"
            ),
            "errors": errors,
        }

    @staticmethod
    async def _path_known(db, corpus_id: str, path: str) -> bool:
        result = await db.execute(
            text("SELECT 1 FROM documents WHERE corpus_id = :c AND path = :p"),
            {"c": corpus_id, "p": path},
        )
        return result.first() is not None

    async def _refresh_planner_statistics(self, corpus_id: str, touched: int) -> None:
        """Collect statistics once a bulk sync has written enough to change a plan.

        PostgreSQL only ever guesses how many rows a table holds, and it guesses
        badly when it has no statistics at all. ``reltuples = -1`` means "never
        analysed", and on that basis the planner estimated about 4 rows where a
        1,000-version corpus holds 1,000. It then chose an index on ``corpus_id``
        alone and applied ``version_id`` as a filter, discarding 999 of every 1,000
        rows: 1,079,038 shared buffers where 9,190 were needed, a 117x difference.
        The returned rows were byte-identical either way, so this is a cost
        problem, not a correctness one.

        Autovacuum fixes this on its own in about a minute on a committed corpus
        (measured: it fired unaided at t+55s with stock settings), so this is not
        urgent. It matters where autovacuum cannot keep up or does not run: a bulk
        load, a restore, or a database with autovacuum disabled. Right after a sync
        the rows are committed and the estimates are certainly wrong, which is
        exactly when a developer is most likely to run the query that exposes it.

        The corpus lock is taken deliberately. ANALYZE does not deadlock against the
        advisory lock used for writes, but a concurrent ANALYZE from another session
        was observed writing ``reltuples = 0`` while 200 rows were still
        uncommitted, so the two must be serialised or the statistics collected here
        will be wrong in the other direction.

        Bounded: once per sync, not once per document. Non-fatal: a failure to
        refresh statistics must never fail an otherwise successful ingest, because
        statistics affect cost only and never what a query returns. Observable: the
        outcome is logged either way.
        """
        if touched <= STATISTICS_REFRESH_MINIMUM:
            return
        tables = (
            "memory_versions",
            "memory_documents",
            "memory_chunks",
            "memory_claims",
            "memory_evidence",
        )
        try:
            async with session_scope() as db:
                async with db.begin():
                    from verilore.api.services import memory

                    await memory.lock_corpus(db, corpus_id)
                    for table in tables:
                        await db.execute(text(f"ANALYZE {table}"))
            logging.getLogger(__name__).info(
                "planner_statistics_refreshed",
                extra={
                    "corpus_id": corpus_id,
                    "event": "PLANNER_STATISTICS_REFRESHED",
                    "touched": touched,
                    "tables": len(tables),
                },
            )
        except Exception as exc:
            # Statistics are an optimisation. Losing them costs speed, not truth.
            logging.getLogger(__name__).warning(
                "planner_statistics_refresh_failed",
                extra={
                    "corpus_id": corpus_id,
                    "event": "PLANNER_STATISTICS_REFRESH_FAILED",
                    "touched": touched,
                    "error_type": type(exc).__name__,
                    "reason": _sync_error("ANALYZE", exc),
                },
            )

    @staticmethod
    async def _delete_stale_paths(
        db,
        corpus_id: str,
        keep_paths: set[str],
        *,
        memory_enabled: bool = False,
        suffixes: tuple[str, ...] | None = None,
    ) -> int:
        """Delete indexed documents, chunks, and manifest entries whose source
        paths no longer exist in the source directory.

        Also purges orphaned manifest rows (manifest entry survives but the
        document is gone) — a stale manifest must never cause a file to be
        reported as 'unchanged' when it is not actually indexed.
        """
        from verilore.api.services.remember import is_remembered

        result = await db.execute(
            text("SELECT id, path FROM documents WHERE corpus_id = :c"),
            {"c": corpus_id},
        )
        stale = [
            (row[0], row[1])
            for row in result.fetchall()
            if row[1] not in keep_paths
            # Verilore's own records are not files of the folder; a sync with
            # `--delete-removed` never retires a person's decision.
            and not row[1].startswith(".verilore/")
            # Nor is a remembered fact. It was never in the folder, so its absence
            # there says nothing, and one sync retired every one of them.
            and not is_remembered(row[1])
            and (suffixes is None or Path(row[1]).suffix.lower() in suffixes)
        ]
        for doc_id, path in stale:
            if memory_enabled:
                from verilore.api.services import memory

                await memory.record_deletion(db, corpus_id, path)
            await delete_chunks_for_doc(db, corpus_id, doc_id, commit=False)
            # `documents.id` is a global primary key, so both deletes name the
            # corpus as well. The ids came from a corpus-scoped select above;
            # repeating the predicate means a change to that select cannot turn
            # this into a cross-corpus delete.
            await db.execute(
                text("DELETE FROM documents WHERE id = :d AND corpus_id = :c"),
                {"d": doc_id, "c": corpus_id},
            )
            await db.execute(
                text("DELETE FROM ingestion_manifest WHERE doc_id = :d AND corpus_id = :c"),
                {"d": doc_id, "c": corpus_id},
            )

        # Orphaned manifests: no matching document (doc_id NULL or dangling).
        keep_list = sorted(keep_paths) or ["__none__"]
        await db.execute(
            text("""
                DELETE FROM ingestion_manifest m
                WHERE m.corpus_id = :c
                  AND (m.path <> ALL(:keep))
                  AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = m.doc_id)
            """),
            {"c": corpus_id, "keep": keep_list},
        )

        return len(stale)
