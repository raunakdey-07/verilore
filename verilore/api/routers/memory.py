# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Public memory HTTP adapter.

`POST /remember` is the product write path; every other route is a read of the
same archive.

Authorization lives in two places and both are on the path of every route here.
The middleware in `verilore.api.main` authenticates the caller and installs the principal;
`verilore.api.services.corpora.get_corpus_by_name` decides whether the corpus in the
request is one that principal may use. `snapshot` is included among the writes
because it creates immutable state, so it needs the read-write role even though
it cannot overwrite a claim.
"""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy.exc import SQLAlchemyError

from verilore.api.models.memory import FeedResponse, MemoryRequest, MemoryResponse, MemoryWire
from verilore.api.models.remember import RevalidateRequest, RememberRequest, RememberResult
from verilore.api.models.writing import (
    BriefRequest,
    BriefResult,
    CheckBatchRequest,
    CheckBatchResult,
    CheckRequest,
    CheckResult,
    SettleRequest,
    SettleResult,
)

logger = logging.getLogger("verilore.ops")

router = APIRouter()

#: Operations that create state. Everything else reads. `snapshot` is here
#: because it writes immutable rows even though it cannot change a claim.
WRITE_OPERATIONS = frozenset({"snapshot"})


async def execute_memory(operation: str, request: MemoryRequest) -> MemoryResponse:
    """Shared route body: execute one memory operation against the caller's corpus.

    The routes declare `response_model=MemoryWire`, not `MemoryResponse`.
    FastAPI serializes a `response_model` through `model_dump`, and `model_dump`
    omits the retrieval diagnostics so the receipt digest stays a property of the
    answer rather than of the ranking that produced it. A REST caller that
    received only rank 1 could not tell a confident answer from a near-tie, which
    is the whole reason the field exists.
    """
    from verilore.api.services.authz import require_corpus
    from verilore.api.services.db import current_principal
    from verilore.api.services.memory_public import MemoryError, execute

    # Before the service, not inside it: a refusal here has not opened a
    # transaction, so a read-only credential cannot reach a query at all.
    require_corpus(current_principal(), request.corpus, write=operation in WRITE_OPERATIONS)
    try:
        return await execute(operation, request)
    except MemoryError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.post("/remember", response_model=RememberResult)
async def remember(request: RememberRequest) -> RememberResult:
    """Record a fact as authoritative memory.

    The product write path. A statement becomes one claim with exact-substring
    evidence, through the same ingestion and archive path a synced document uses,
    so a simple write cannot bypass any of the archive's guarantees.

    Submitting the same statement twice is not duplication: the second write
    returns ``changed=false`` with the same ``version_id``, because identity is
    derived from content. Remembering the same ``key`` with new text supersedes
    the previous value instead.

    ``supersedes_claim_id`` and ``topic_key`` extend that across documents, so a
    newer ADR retires what an older one said without either being edited. A write
    that lands near claims that already exist reports them under
    ``related_active_claims``; the archive cannot tell a supersession from a
    contradiction, so it names them and lets the caller decide.

    On a server deployment a write that names no ``state`` is a draft, withheld
    until the same key is written with ``"state": "approved"``.
    """
    from verilore.api.services.memory import ClaimValidationError
    from verilore.api.services.remember import RememberError, remember as write
    from verilore.api.services.remember import state_for_request

    if request.statement is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_request",
                "message": (
                    "nothing to remember; supply a statement, for example: "
                    '{"statement": "Production uses PostgreSQL."}'
                ),
            },
        )
    try:
        written = await write(
            request.statement,
            corpus=request.corpus,
            key=request.key,
            supersedes_claim_id=request.supersedes_claim_id,
            topic_key=request.topic_key,
            state=state_for_request(request.state),
            scope=request.scope,
            valid_from=request.valid_from,
            valid_until=request.valid_until,
        )
    except (RememberError, ClaimValidationError) as exc:
        # The two places a statement is rejected: the service's own validation, and
        # the archive's authored-evidence rule. Both are input problems, so both are
        # 422 with a message a developer can act on -- a 500 would mean the archive
        # rejected something the caller could have been told about. A DecisionError
        # carries its own code (invalid_state / invalid_scope); everything else is
        # a generic invalid_request. Named rather than caught as `ValueError`, so a
        # genuine defect still surfaces as a 500 instead of being reported to the
        # caller as bad input.
        raise HTTPException(
            status_code=422,
            detail={"code": getattr(exc, "code", "invalid_request"), "message": str(exc)},
        ) from exc
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        from verilore.api.services.memory_public import translate_database_error

        translated = translate_database_error(exc)
        raise HTTPException(
            status_code=translated.status_code,
            detail={"code": translated.code, "message": translated.message},
        ) from exc

    # The identity comes from the write itself. Recomputing it here would let the
    # response name a key the archive does not hold, and a client retrying with
    # that key would write a second memory instead of recognising the first.
    return RememberResult(
        corpus=request.corpus,
        version_id=written.get("version_id"),
        event=written.get("event", "NEW"),
        path=written.get("path", ""),
        key=written.get("key"),
        changed=written.get("event") != "UNCHANGED",
        related_active_claims=written.get("related_active_claims") or [],
        query_id=written.get("query_id"),
    )


@router.post("/query", response_model=MemoryWire)
async def query(request: MemoryRequest) -> MemoryResponse:
    """Query corpus memory with intent-aware, bounded evidence."""
    return await execute_memory("query", request)


@router.post("/current", response_model=MemoryWire)
async def current(request: MemoryRequest) -> MemoryResponse:
    """Read current memories within a corpus."""
    return await execute_memory("current", request)


@router.post("/history", response_model=MemoryWire)
async def history(request: MemoryRequest) -> MemoryResponse:
    """Read memory history with provenance."""
    return await execute_memory("history", request)


@router.get("/feed", response_model=FeedResponse)
async def feed(
    corpus: str = Query(
        ...,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._-]+$",
    ),
    page_size: int = Query(50, ge=1, le=500),
    cursor: str | None = Query(None, min_length=1, max_length=4096),
) -> FeedResponse:
    """Consume the durable corpus-scoped operational change feed."""
    from verilore.api.services.authz import require_corpus
    from verilore.api.services.db import current_principal, session_scope
    from verilore.api.services.memory_feed import feed as get_feed
    from verilore.api.services.memory_public import MemoryError, translate_database_error

    # The feed is a corpus-named query parameter, so it needs the same check the
    # body-carrying routes get. A signed cursor binds one corpus, but it does not
    # authorize one.
    require_corpus(current_principal(), corpus)

    started = time.perf_counter()
    continuation = cursor is not None

    def emit(result: FeedResponse | None = None, error: str | None = None) -> None:
        logger.info(
            "op=memory_feed corpus=%s page_size=%s returned=%s has_more=%s "
            "cursor_continuation=%s latency_ms=%.2f error=%s",
            corpus,
            page_size,
            len(result.items) if result is not None else 0,
            result.has_more if result is not None else False,
            continuation,
            (time.perf_counter() - started) * 1000,
            error or "-",
        )

    try:
        async with session_scope() as db:
            result = await get_feed(db, corpus, cursor, page_size)
    except MemoryError as exc:
        emit(error=exc.code)
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        translated = translate_database_error(exc)
        emit(error=translated.code)
        raise HTTPException(
            status_code=translated.status_code,
            detail={"code": translated.code, "message": translated.message},
        ) from exc
    emit(result=result)
    return result


@router.post("/changes", response_model=MemoryWire)
async def changes(request: MemoryRequest) -> MemoryResponse:
    """Read memory changes."""
    return await execute_memory("changes", request)


@router.post("/evidence", response_model=MemoryWire)
async def evidence(request: MemoryRequest) -> MemoryResponse:
    """Read evidence supporting memories."""
    return await execute_memory("evidence", request)


@router.post("/as-of", response_model=MemoryWire)
async def as_of(request: MemoryRequest) -> MemoryResponse:
    """Read memory at a historical observation time."""
    return await execute_memory("as-of", request)


@router.post("/snapshot", response_model=MemoryWire)
async def snapshot(request: MemoryRequest) -> MemoryResponse:
    """Create an immutable snapshot, not an arbitrary memory write."""
    return await execute_memory("snapshot", request)


@router.post("/replay", response_model=MemoryWire)
async def replay(request: MemoryRequest) -> MemoryResponse:
    """Replay an immutable snapshot."""
    return await execute_memory("replay", request)


@router.post("/pack", response_model=MemoryWire)
async def pack(request: MemoryRequest) -> MemoryResponse:
    """Build canonical evidence context bounded in Unicode characters."""
    return await execute_memory("pack", request)


@router.post("/revalidate")
async def revalidate(request: RevalidateRequest) -> dict:
    """Revalidate a Receipt, Memory Pack, or claim ids against the live corpus."""
    from verilore.api.services.authz import require_corpus
    from verilore.api.services.db import current_principal, session_scope
    from verilore.api.services.memory_public import translate_database_error
    from verilore.api.services.revalidate import (
        revalidate_claims,
        revalidate_pack,
        revalidate_receipt,
    )
    from sqlalchemy.exc import SQLAlchemyError

    if request.receipt is not None:
        if isinstance(request.receipt, dict):
            embedded = (request.receipt.get("response") or {}).get("corpus")
            if embedded is None:
                embedded = request.receipt.get("corpus")
        else:
            embedded = None
        corpus = embedded or request.corpus
        if request.corpus is not None and embedded is not None and request.corpus != embedded:
            from verilore.api.services.authz import AuthorizationError

            raise AuthorizationError(
                "forbidden", "corpus mismatch between request and receipt", 403
            )
        if not corpus:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_request", "message": "receipt: missing corpus"},
            )
    elif request.pack is not None:
        embedded = request.pack.get("corpus") if isinstance(request.pack, dict) else None
        if request.corpus is not None and embedded is not None and request.corpus != embedded:
            from verilore.api.services.authz import AuthorizationError

            raise AuthorizationError("forbidden", "corpus mismatch between request and pack", 403)
        corpus = embedded or request.corpus
        if not corpus:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_request", "message": "pack: missing corpus"},
            )
    else:
        corpus = request.corpus
        if not corpus:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_request", "message": "corpus is required with claim_ids"},
            )
        if not request.claim_ids:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_request", "message": "claim_ids is required"},
            )

    require_corpus(current_principal(), corpus, write=False)

    try:
        async with session_scope() as db:
            if request.receipt is not None:
                result = await revalidate_receipt(
                    db,
                    request.receipt,
                    include_drift=request.include_drift,
                )
            elif request.pack is not None:
                result = await revalidate_pack(
                    db,
                    request.pack,
                    include_drift=request.include_drift,
                )
            else:
                result = await revalidate_claims(
                    db,
                    corpus,
                    request.claim_ids or [],
                    include_drift=request.include_drift,
                    valid_at=request.valid_at,
                )
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_request", "message": str(exc)}
        ) from exc
    except (SQLAlchemyError, OSError, TimeoutError) as exc:
        translated = translate_database_error(exc)
        raise HTTPException(
            status_code=translated.status_code,
            detail={"code": translated.code, "message": translated.message},
        ) from exc
    # normalise verdict/status
    verdict = result.get("verdict") or result.get("status") or "STALE"
    if verdict not in ("CURRENT", "STALE"):
        verdict = "CURRENT" if verdict == "CURRENT" else "STALE"
    result["verdict"] = verdict
    result["status"] = verdict
    return result


# ------------------------------------------------------------ brief and check
#
# The two operations a writing app needs most, reachable over HTTP like every
# other one. Each reads current, approved memory through `execute_memory`, the
# same scope check every read route takes, then renders or checks in a worker
# thread: both are pure-Python work over every approved line, seconds on a large
# corpus, and on the event loop they would stall `/health/*` and every other
# request until they finished.


async def _approved(corpus: str, path_prefix, valid_at) -> MemoryResponse:
    """Current approved memory in scope, as `brief` and `check` read it in the SDK."""
    from pydantic import ValidationError

    try:
        request = MemoryRequest(corpus=corpus, query="", path_prefix=path_prefix, valid_at=valid_at)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_request", "message": exc.errors()[0]["msg"]},
        ) from exc
    return await execute_memory("current", request)


def _check_result(checked) -> CheckResult:
    from verilore.check import render_feedback

    return CheckResult(**checked.as_dict(), feedback="" if checked.ok else render_feedback(checked))


@router.post("/brief", response_model=BriefResult)
async def brief(request: BriefRequest) -> BriefResult:
    """Approved memory in scope, as plain lines for a model's prompt.

    Every current, approved claim under `path_prefix`, sized by `max_chars` or
    `max_tokens`. With `task`, the lines it is about are kept first when not
    everything fits. The same brief `verilore brief` prints and the SDK returns.
    """
    import asyncio

    from verilore.brief import render_brief

    response = await _approved(request.corpus, request.path_prefix, request.valid_at)
    try:
        rendered = await asyncio.to_thread(
            render_brief,
            response,
            path_prefix=request.path_prefix,
            max_chars=request.max_chars,
            max_tokens=request.max_tokens,
            task=request.task,
            must=request.must,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_request", "message": str(exc)}
        ) from exc
    return BriefResult(
        corpus=request.corpus,
        text=rendered.text,
        claim_ids=list(rendered.claim_ids),
        task=rendered.task,
        omitted=rendered.omitted,
        omitted_rules=rendered.omitted_rules,
        omitted_must=rendered.omitted_must,
        withheld=dict(rendered.withheld),
        conflicts=rendered.conflicts,
        expired=rendered.expired,
        approx_tokens=rendered.approx_tokens,
    )


@router.post("/check", response_model=CheckResult)
async def check(request: CheckRequest) -> CheckResult:
    """Check a draft against approved memory.

    Each finding names the approved line it breaks. `feedback` says exactly what
    to change, for a model fixing its own draft; `needs_review` lists the rules no
    exact check can test. The same check `verilore check` runs.
    """
    import asyncio

    from verilore.check import check_draft

    response = await _approved(request.corpus, request.path_prefix, request.valid_at)
    checked = await asyncio.to_thread(
        check_draft,
        request.draft,
        response,
        channel=request.channel,
        unsupported=request.unsupported,
        supported_by=[request.task] if request.task else [],
    )
    return _check_result(checked)


@router.post("/check/batch", response_model=CheckBatchResult)
async def check_batch(request: CheckBatchRequest) -> CheckBatchResult:
    """Check several drafts against the same approved memory, read once.

    One draft per channel of a campaign is the case it is for: the memory is
    read and its lines prepared once, not once per draft. Results come back in
    the order the drafts were given.
    """
    import asyncio

    from verilore.check import check_draft

    response = await _approved(request.corpus, request.path_prefix, request.valid_at)

    def run_all():
        return [
            check_draft(
                item.draft,
                response,
                channel=item.channel,
                unsupported=request.unsupported,
                supported_by=[item.task] if item.task else [],
            )
            for item in request.items
        ]

    checked = await asyncio.to_thread(run_all)
    return CheckBatchResult(corpus=request.corpus, results=[_check_result(one) for one in checked])


# ------------------------------------------------------------ approve and reject
#
# The person in the loop settles what `review` shows (`services/settlements`).
# A write: a read-only credential is refused before anything is loaded.


async def _settle(decision: str, request: SettleRequest) -> SettleResult:
    from verilore.api.services.authz import require_corpus
    from verilore.api.services.db import current_principal
    from verilore.api.services.settlements import SettleError, settle

    principal = current_principal()
    require_corpus(principal, request.corpus, write=True)
    try:
        result = await settle(
            request.corpus,
            decision,
            claim_ids=request.claim_ids,
            lines=[line.model_dump(exclude_none=True) for line in request.lines],
            paths=request.paths,
            note=request.note,
            by=principal.name,
        )
    except SettleError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
        ) from exc
    return SettleResult.model_validate(result)


@router.post("/approve", response_model=SettleResult)
async def approve(request: SettleRequest) -> SettleResult:
    """Approve lines `review` showed, without editing their files.

    By claim id, by path and wording, or every waiting line of a document. The
    approval holds the line's exact wording: it survives edits elsewhere in the
    file and lapses if the line changes. A line that changed since it was listed
    refuses the call with 409, and nothing is written.
    """
    return await _settle("approved", request)


@router.post("/reject", response_model=SettleResult)
async def reject(request: SettleRequest) -> SettleResult:
    """Reject lines `review` showed; they are withheld from every read.

    To keep one side of a disagreement, reject the other. Named and bound
    exactly as `approve` names and binds them.
    """
    return await _settle("rejected", request)
