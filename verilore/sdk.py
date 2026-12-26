# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Verilore Python SDK: memory that remembers what changed, and why.

The intended experience is five operations:

    from verilore.sdk import Verilore

    client = Verilore()                      # no configuration required

    client.remember("Production uses PostgreSQL.")
    result = client.recall("What database does production use?")
    print(result.current_memories[0].claim)    # the answer

    result = client.explain("What database does production use?")
    print(result.receipt["memory_pack_digest"]) # why it was returned, provably

    print(client.history("datastore").changes) # what it said before

A statement becomes one claim with exact-substring evidence, through the same
archive that synced documents use. `recall` never invents an answer: a question
the archive does not cover abstains with a `constraint` rather than guessing. No
embedding model is needed to write, recall or verify.

The corpus defaults to ``default``. Pass one to scope memory explicitly.

Everything above runs against a local PostgreSQL. Supply `base_url` to go over
HTTP instead, which is how an agent reaches memory held by someone else:

    client = Verilore(base_url="http://127.0.0.1:8000")

The lower-level `client.memory.*` operations -- `current`, `changes`, `evidence`,
`as_of`, `snapshot`, `replay`, `pack`, `feed`, and `query` with its intent and
selector options -- remain available and unchanged.

The synchronous local SDK cannot be called from an active event loop; async
applications should await `verilore.api.services.memory_public.execute`. Remote failures
raise MemoryClientError with code, message and status_code; local service failures
propagate the central MemoryError unchanged.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal

from verilore.errors import VeriloreError

if TYPE_CHECKING:
    from verilore.api.models.memory import FeedResponse, MemoryResponse
    from verilore.api.services.context_packer import ContextPack
    import httpx

#: The corpus a first memory lands in, matching the CLI. Passing a name scopes
#: memory explicitly and is never required.
DEFAULT_CORPUS = "default"


def response_from_runtime(reply: dict) -> "MemoryResponse":
    """The response a runtime answered, with the diagnostics it sent beside it.

    `result` is the response's `model_dump`, which leaves out the diagnostics;
    `diagnostics` carries them. Without the merge, `match_status` came back as
    the model default, "abstained", whatever the ranking decided.
    """
    from verilore.api.models.memory import MemoryResponse

    return MemoryResponse.model_validate({**reply["result"], **(reply.get("diagnostics") or {})})


@dataclass
class SyncSummary:
    """Machine-readable result of a corpus synchronization."""

    success: bool
    added: int = 0
    changed: int = 0
    unchanged: int = 0
    deleted: int = 0
    failed: int = 0
    chunk_count: int = 0
    #: Claims the corpus holds after the sync. A document that produced no
    #: claims is a document that contributes nothing to memory, and a sync
    #: report that counts only chunks cannot say so.
    claim_count: int = 0
    duration_ms: int = 0
    #: Everything worth a look, one `path: code` line each: warnings, documents
    #: that declared no claims, and the reason for each failure.
    errors: list[str] = field(default_factory=list)
    #: Only the warnings, as `path: code`. A document with a warning was still
    #: ingested; `failed` counts the ones that were not.
    warnings: list[str] = field(default_factory=list)
    #: Documents that declare no status in a folder where others declare
    #: `status: approved`. They are held as drafts until someone marks them
    #: `status: approved` (or archived). Empty when the folder marks nothing
    #: approved, or when `VERILORE_DEFAULT_STATE` is set.
    unmarked: list[str] = field(default_factory=list)
    #: Documents the last sync held as drafts and this one serves as approved:
    #: no document in the folder declares `status: approved` any more.
    promoted: list[str] = field(default_factory=list)
    #: Documents withheld because their own text says `Status: Superseded`,
    #: rejected or proposed. `status: approved` in the frontmatter serves one anyway.
    withdrawn: list[str] = field(default_factory=list)
    #: Documents held as drafts because they say an agent wrote them (`generated.by`) and
    #: name no person who has checked them since (`verified`).
    unchecked: list[str] = field(default_factory=list)
    #: What documents of the folder replace in others: `by`, `of`, `kind` ("supersedes"
    #: for the whole document, "amends" for the `lines` it restates) and `since`.
    replaced: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Every document landed. Warnings do not change this; `success` is stricter."""
        return self.failed == 0


class CorpusNotFoundError(Exception):
    """Raised when an operation references a corpus that does not exist."""


@dataclass(frozen=True)
class MemoryResult:
    """What one ``remember`` wrote.

    ``unchanged=True`` is the idempotency result, not a failure: the same
    statement submitted twice resolves to the same identity and the same
    authoritative memory, so there is nothing to write and nothing duplicated.
    """

    corpus: str
    version_id: str | None
    event: str
    path: str
    statement: str | None = None
    key: str | None = None
    #: Live claims that read like this write. The archive cannot tell a
    #: supersession from a contradiction, so it names them and lets the caller
    #: decide. Empty on a write that matched nothing already recorded.
    related_active_claims: list[dict] = field(default_factory=list)
    #: Handle for `verilore feedback <query_id> --verdict right|wrong`. Present
    #: when the local query log is on, which it is unless the connection is
    #: tenant-scoped or VERILORE_QUERY_LOG says otherwise.
    query_id: str | None = None

    @property
    def unchanged(self) -> bool:
        """True when this write was already recorded, so nothing was added."""
        return self.event == "UNCHANGED"

    @property
    def created(self) -> bool:
        """True when this write recorded a new version."""
        return not self.unchanged

    @classmethod
    def from_write(cls, written: dict, corpus: str, statement) -> "MemoryResult":
        """Build the result from the ingestion service's write result.

        The identity comes from the write itself. Recomputing it here would let the
        SDK name a key or a path the archive does not hold -- which it did, for a
        whitespace-padded statement -- and a caller retrying with that key would
        write a second memory instead of recognising the first.
        """
        return cls(
            corpus=corpus,
            version_id=written.get("version_id"),
            event=written.get("event", "NEW"),
            path=written.get("path", ""),
            statement=statement,
            key=written.get("key"),
            related_active_claims=written.get("related_active_claims") or [],
            query_id=written.get("query_id"),
        )


class MemoryClientError(VeriloreError):
    """Remote memory failure; server error codes/messages are preserved.

    Adapter-generated codes are timeout (504), transport_error (503),
    invalid_response (502), and http_error (the HTTP response status).

    ``attempts`` is how many remote calls were made before the failure: one
    when nothing is retried, ``retries + 1`` when the bound is exhausted. A
    final 502/503/504 response is returned to the caller rather than turned
    into an error here, so the call site's own mapping still decides the code.

    It is a `VeriloreError`, so one `except VeriloreError` catches in-process
    and remote failures alike. `retryable` and `request_id` are preserved from
    the server's error envelope when the server sent one. When nothing said,
    the failures a retry can fix -- a timeout, an unreachable server, a 502,
    503 or 504 -- are retryable, and nothing else is.
    """

    #: The adapter's own codes for a request that never got an answer.
    _TRANSIENT_CODES = frozenset({"timeout", "transport_error"})
    _TRANSIENT_STATUSES = frozenset({502, 503, 504})

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int,
        *,
        attempts: int = 1,
        retryable: bool | None = None,
        request_id: str | None = None,
    ):
        if retryable is None:
            retryable = code in self._TRANSIENT_CODES or status_code in self._TRANSIENT_STATUSES
        super().__init__(
            message,
            code=code,
            retryable=retryable,
            request_id=request_id,
            status_code=status_code,
        )
        self.attempts = attempts


def _require_sync() -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError(
        "The synchronous local SDK cannot run inside an active event loop; "
        "await verilore.api.services.memory_public.execute instead."
    )


def _as_client_error(exc: Exception) -> Exception:
    """Present a service failure as the SDK's own exception type.

    A caller should not have to care whether a request was answered in this process,
    through a local runtime, or over HTTP -- all three are the same product, and one
    condition must not arrive as three exception classes. The code, message and
    status are carried across unchanged; only the class changes, so `except
    MemoryClientError` is the one thing a caller needs to write.

    Anything that is not a service error is returned untouched. A genuine defect must
    not be dressed up as an API failure, which would send a user looking at their
    request instead of at the bug.
    """
    from verilore.api.services.authz import AuthorizationError
    from verilore.api.services.memory_public import MemoryError as ServiceMemoryError
    from verilore.api.services.settlements import SettleError

    if isinstance(exc, MemoryClientError):
        return exc
    if isinstance(exc, SettleError):
        return MemoryClientError(exc.code, exc.message, exc.status_code)
    # An authorization refusal carries the same three fields as a service error
    # and, over HTTP, arrives in the same `{"code", "message"}` envelope. Left
    # untranslated, the same refusal would reach a caller as
    # `AuthorizationError` in-process and as `MemoryClientError` over the wire --
    # two exception classes for one condition, so `except MemoryClientError`
    # would not catch it locally.
    if isinstance(exc, (ServiceMemoryError, AuthorizationError)):
        return MemoryClientError(
            exc.code,
            exc.message,
            exc.status_code,
            retryable=getattr(exc, "retryable", None),
            request_id=getattr(exc, "request_id", None),
        )
    return _database_unavailable(exc) or exc


def _iso_bound(value) -> str | None:
    """A validity bound as the text the write path reads: a date or a zoned time.

    A `date` or `datetime` is sent as its ISO text. The service checks it, so a
    datetime without a zone is refused with the fix rather than guessed at.
    """
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _database_unavailable(exc: Exception) -> MemoryClientError | None:
    """A database that could not be reached, as the SDK's own error with the fix.

    A refused connection or a rejected password is not a defect in the caller's
    code, and it is the first thing a new user meets: `Verilore("name")` on a
    machine where the database is not where the client looked. Left as the
    driver raised it, that is a traceback through SQLAlchemy and asyncpg with
    no word about what to do. The message here is the CLI's own advice, so the
    two surfaces cannot drift, and the driver's exception stays as `__cause__`.

    Returns None for anything else. A genuine defect must stay what it is.
    """
    from verilore.cli.errors import (
        _is_authentication_error,
        _is_database_connection_error,
        explain,
    )

    if isinstance(exc, MemoryClientError):
        return None
    if not (_is_authentication_error(exc) or _is_database_connection_error(exc)):
        return None
    advice = explain(exc)
    fix = f" Fix: {advice.do}" if advice.do else ""
    return MemoryClientError(
        advice.code, f"{advice.what} {advice.why}{fix}", advice.status, retryable=True
    )


def _remote_error(response, default_message: str, attempts: int = 1) -> MemoryClientError:
    """Preserve the server's stable error code without exposing its body."""
    code = "http_error"
    message = default_message
    retryable = None
    request_id = None
    try:
        detail = response.json()
        if isinstance(detail, dict):
            detail = detail.get("detail", detail.get("error", detail))
            if isinstance(detail, dict):
                if isinstance(detail.get("code"), str):
                    code = detail["code"]
                if isinstance(detail.get("message"), str):
                    message = detail["message"]
                if isinstance(detail.get("retryable"), bool):
                    retryable = detail["retryable"]
                request_id = detail.get("request_id")
    except ValueError:
        pass
    if not isinstance(request_id, str) or not request_id:
        # Every response carries the id in a header, even one with no envelope:
        # it is the id the server logged, so it is the one to quote.
        headers = getattr(response, "headers", None) or {}
        request_id = headers.get("X-Request-Id") or None
    return MemoryClientError(
        code,
        message,
        response.status_code,
        attempts=attempts,
        retryable=retryable,
        request_id=request_id,
    )


#: HTTP statuses the SDK will retry on. 4xx is never retried.
_RETRYABLE_STATUSES = (502, 503, 504)


def _discard_stale_runtime() -> None:
    """Stop a runtime that no longer matches the code on disk. Best effort.

    Never raises: this runs on a path that is already handling a failure, and a
    runtime that cannot be stopped is a performance problem, not a correctness
    one. The next command starts a fresh one.
    """
    try:
        from verilore.api import runtime as runtime_module

        runtime_module.shutdown(timeout=2.0)
    except Exception:  # noqa: BLE001 - best effort by definition
        pass


class MemoryClient:
    """Thin adapter over MemoryRequest and the central memory operations.

    Timestamps accept aware datetimes or ISO-8601 strings; validation belongs to
    MemoryRequest. Corpus defaults to the parent client's name.
    """

    def __init__(self, client: Verilore):
        self._client = client

    def _corpus_name(self, corpus: str | None) -> str | None:
        # `corpus=None` stays invalid: a caller who passes no corpus explicitly
        # should be told so, not silently routed somewhere. The convenience default
        # lives on Verilore's short methods, which name it for you.
        return self._client.name if corpus is None else corpus

    def _send(
        self,
        method: str,
        url: str,
        *,
        timeout_message: str = "Memory request timed out",
        **kwargs,
    ) -> tuple[httpx.Response, int]:
        """One remote HTTP call, with the client's bounded retry and backoff.

        ``method`` is looked up on ``httpx`` at call time (``getattr(httpx,
        method)``) so a test that monkeypatches ``httpx.post`` or ``httpx.get``
        still applies; the SDK never uses ``httpx.Client`` or ``httpx.request``.

        At most ``retries + 1`` attempts are made. Only ``httpx.TimeoutException``,
        ``httpx.RequestError`` and a 502/503/504 response are retried; every other
        status is returned as-is. Before retry ``n`` the call sleeps
        ``backoff * 2 ** (n - 1)`` seconds (no jitter).

        After the last attempt a timeout becomes ``MemoryClientError("timeout", ...,
        504)`` and a transport error becomes ``MemoryClientError("transport_error",
        ..., 503)``, both carrying ``attempts``. A final 502/503/504 response is
        returned with its attempt count so the call site's own error mapping still
        decides the code.
        """
        import httpx
        import time

        retries = self._client.retries
        backoff = self._client.backoff
        response = None
        attempts = 0
        for attempt in range(1, retries + 2):
            attempts = attempt
            try:
                response = getattr(httpx, method)(
                    url,
                    timeout=self._client.timeout,
                    headers=self._client.headers,
                    **kwargs,
                )
            except httpx.TimeoutException as exc:
                if attempt <= retries:
                    if backoff:
                        time.sleep(backoff * (2 ** (attempt - 1)))
                    continue
                raise MemoryClientError("timeout", timeout_message, 504, attempts=attempt) from exc
            except httpx.RequestError as exc:
                if attempt <= retries:
                    if backoff:
                        time.sleep(backoff * (2 ** (attempt - 1)))
                    continue
                raise MemoryClientError(
                    "transport_error", "Memory service is unavailable", 503, attempts=attempt
                ) from exc

            if response.is_success:
                break
            if response.status_code in _RETRYABLE_STATUSES and attempt <= retries:
                if backoff:
                    time.sleep(backoff * (2 ** (attempt - 1)))
                continue
            break

        if response is None:
            raise MemoryClientError(
                "transport_error", "Memory service is unavailable", 503, attempts=attempts
            )
        return response, attempts

    def _through_runtime(self, operation: str, request) -> "MemoryResponse | None":
        """Ask a running local runtime, if the caller opted in and one is up.

        Returns None when there is no runtime, so the caller falls back to its own
        process. Deliberately never raises: the runtime is an optimisation, and an
        optimisation that can fail a query is not one.

        Only useful for a caller that would otherwise pay a fresh model import per
        call. A long-lived application has already paid it, which is why the SDK
        defaults this off -- see `Verilore(runtime=...)`.

        Lexical mode never uses the runtime. A runtime exists to hold the model, and
        a developer who asked for model-free reads does not want that process in the
        path. Bypassing it needs no protocol change and no second implementation: the
        same `execute` runs here, in this process, and answers identically.
        """
        payload = {"op": operation, "request": request.model_dump(mode="json")}
        reply = self._runtime_reply(payload)
        return None if reply is None else response_from_runtime(reply)

    def _runtime_reply(self, payload: dict) -> dict | None:
        """What a running local runtime answers to `payload`; see `_through_runtime`."""
        if not getattr(self._client, "use_runtime", False):
            return None
        from verilore.api.services.retrieval_mode import lexical_requested

        if lexical_requested():
            return None
        from verilore.api import runtime as runtime_module

        try:
            reply = runtime_module.call(payload, timeout=self._client.timeout)
        except Exception:  # noqa: BLE001 - unreachable runtime means "do it myself"
            # A runtime whose code no longer matches this process is in the same
            # category as an unreachable one -- it must not answer -- but it is
            # worth discarding, because otherwise every subsequent command pays
            # the same round trip to be told the same thing. The first command
            # after an edit does the work in-process; the second gets a fresh
            # runtime.
            return None
        if not reply.get("ok"):
            # A runtime that answered is authoritative about failure: re-raise its
            # error rather than silently producing a different answer in-process.
            error = reply.get("error") or {}
            if error.get("code") in ("build_mismatch", "database_mismatch"):
                # The runtime is running code this process is not (an upgrade
                # does that), or is attached to another database. It must not
                # answer. Discard it and answer here; the next runtime matches.
                _discard_stale_runtime()
                return None
            if error.get("code") == "invalid_value":
                raise ValueError(error.get("message", "invalid value"))
            raise MemoryClientError(
                error.get("code", "error"),
                error.get("message", "memory runtime failed"),
                int(error.get("status", 1) or 1),
            )
        return reply

    def _made_by_runtime(self, operation: str, corpus: str | None, options: dict, **fields):
        """A brief or check made by the running runtime, or None to make it here.

        Only the result crosses the socket; `verilore.api.rendered` says why.
        """
        if self._client.base_url is not None or not getattr(self._client, "use_runtime", False):
            return None
        from verilore.api.models.memory import MemoryRequest
        from verilore.api.rendered import restore

        request = MemoryRequest.model_validate({"corpus": self._corpus_name(corpus), **fields})
        _require_sync()
        with self._client._as_caller():
            reply = self._runtime_reply(
                {
                    "op": operation,
                    "request": request.model_dump(mode="json"),
                    "options": options,
                }
            )
        return None if reply is None else restore(operation, reply["result"])

    def _execute(self, operation: str, corpus: str | None, query: str, **fields) -> MemoryResponse:
        from verilore.api.models.memory import MemoryRequest, MemoryResponse

        corpus_name = self._corpus_name(corpus)
        request = MemoryRequest.model_validate({"corpus": corpus_name, "query": query, **fields})
        if self._client.base_url is None:
            _require_sync()
            # The scope is entered before the runtime is consulted. It has to be:
            # the socket is a process boundary, so a ContextVar cannot cross it,
            # and the runtime resolves its own principal from
            # `VERILORE_RUNTIME_CREDENTIAL`. Taking the shortcut *outside* the
            # scope would mean the in-process path was authorized and the socket
            # path was not, which is the one distinction that must not exist.
            with self._client._as_caller():
                remote = self._through_runtime(operation, request)
                if remote is not None:
                    return remote
                from verilore.api.services.memory_public import execute

                try:
                    answer = asyncio.run(execute(operation, request))
                    self._client.answered_here = True
                    return answer
                except MemoryClientError:
                    raise
                except Exception as exc:  # noqa: BLE001 - re-raised, or translated
                    error = _as_client_error(exc)
                    if getattr(error, "code", None) == "corpus_not_found":
                        error.corpus = corpus_name  # what the caller typed, for the message
                    raise error from exc

        response, attempts = self._send(
            "post",
            f"{self._client.base_url}/api/memory/{operation}",
            json=request.model_dump(mode="json"),
        )
        if not response.is_success:
            raise _remote_error(
                response, f"Memory request failed (HTTP {response.status_code})", attempts=attempts
            )
        try:
            return MemoryResponse.model_validate(response.json())
        except ValueError as exc:
            raise MemoryClientError(
                "invalid_response",
                "Memory service returned an invalid response",
                502,
                attempts=attempts,
            ) from exc

    def remember(
        self,
        statement: str | None = None,
        *,
        corpus: str | None = None,
        key: str | None = None,
        file: str | None = None,
        supersedes_claim_id: str | None = None,
        topic_key: str | None = None,
        state: str | None = None,
        scope: str | None = None,
        valid_from: "datetime | date | str | None" = None,
        valid_until: "datetime | date | str | None" = None,
    ) -> MemoryResult:
        """Record a fact as authoritative memory, and return what was written.

        A statement becomes one claim with exact-substring evidence, through the
        same archive a synced document uses::

            client.memory.remember("Production uses PostgreSQL.", key="datastore")

        Remembering the same statement twice returns ``unchanged=True`` and the
        same ``version_id``: submitting identical memory is not duplication.
        The remembered document carries today's date, so identical arguments sent
        on the same day resolve to the same memory -- a retried write never
        creates a second version.
        Remembering the same ``key`` with new text supersedes the previous value.

        ``state`` is the decision state of the claim: "approved", "draft" or
        "rejected". Without it: approved, except through a server deployment
        (`VERILORE_DEPLOYMENT=server`), which stores it as a draft until the
        same key is written with ``state="approved"``. ``scope`` is an
        optional relative folder, e.g.
        "campaigns/spring", prepended to the document path so the same key in two
        scopes is two documents. With scope, the stored claim key is
        f"{scope}/{key}"; the response's key is that full key, so sending it back
        as key with the same scope is the same memory, and topic_key is scoped
        the same way. ``file=`` reads a local path, so state and scope are not
        supported with it -- read the file and send its content as the statement.

        ``valid_from`` / ``valid_until`` bound when the fact is true: a date, a
        datetime with its zone, or the ISO text of either. ``valid_until`` is the
        first moment it is no longer true, so an offer ending on 5 November is
        ``valid_until="2026-11-06"``; past it the claim is not current and no
        brief, pack or recall serves it. Not accepted with ``file=``.

        ``supersedes_claim_id`` retires a named claim in this corpus and
        ``topic_key`` retires whatever is active under that key, both from any
        document -- so a newer ADR supersedes an older one without either file
        being edited. The id may be given in full, as any unique prefix of it
        (which is the form :meth:`recall` prints), or as a phrase from the claim's
        own text. A write that lands near claims which already exist reports them
        as ``related_active_claims``.

        Works locally against PostgreSQL, or over HTTP when the client has a
        ``base_url``. Requires no embedding model either way. The same operation is
        available as :meth:`Verilore.remember`.
        """
        if file is not None and (state is not None or scope is not None):
            raise ValueError(
                "state and scope are not supported with file=; file= reads a "
                "local path on this machine. Read the file and send its content "
                "as the statement."
            )
        if file is not None and (valid_from is not None or valid_until is not None):
            raise ValueError(
                "valid_from and valid_until are not supported with file=; put them "
                "in the file's frontmatter, where they apply to every line in it."
            )
        valid_from = _iso_bound(valid_from)
        valid_until = _iso_bound(valid_until)
        name = self._corpus_name(corpus)
        if self._client.base_url is None:
            _require_sync()
            from verilore.api.services.remember import remember as write

            async def run() -> MemoryResult:
                written = await write(
                    statement,
                    corpus=name,
                    key=key,
                    file=file,
                    supersedes_claim_id=supersedes_claim_id,
                    topic_key=topic_key,
                    state=state,
                    scope=scope,
                    valid_from=valid_from,
                    valid_until=valid_until,
                )
                return MemoryResult.from_write(written, name, statement)

            try:
                # Inside the scope for the same reason as `_execute`: the
                # runtime resolves its own principal, and a client that cannot
                # authenticate must fail here rather than at the socket.
                with self._client._as_caller():
                    if file is None:
                        # A file is a local read, so it stays in this process. A
                        # statement is not, and going through a runtime keeps the
                        # corpus's connection pool warm for the recall that
                        # usually follows.
                        remote = self._remember_via_runtime(
                            name,
                            statement,
                            key,
                            supersedes_claim_id,
                            topic_key,
                            state=state,
                            scope=scope,
                            valid_from=valid_from,
                            valid_until=valid_until,
                        )
                        if remote is not None:
                            return remote
                    return Verilore._run(run())
            except MemoryClientError:
                raise
            except Exception as exc:  # noqa: BLE001 - one exception type, whichever path ran
                raise _as_client_error(exc) from exc

        if file is not None:
            # The HTTP contract is statement-only, on purpose: an unauthenticated
            # endpoint must not read a path on the server. Say so here rather than
            # sending a request that can only 422.
            raise MemoryClientError(
                "invalid_request",
                "file= reads a path on this machine, which a remote service cannot do. "
                "Read the file and send its content as the statement.",
                422,
            )

        payload = {
            k: v
            for k, v in {
                "corpus": name,
                "statement": statement,
                "key": key,
                "supersedes_claim_id": supersedes_claim_id,
                "topic_key": topic_key,
                "state": state,
                "scope": scope,
                "valid_from": valid_from,
                "valid_until": valid_until,
            }.items()
            if v is not None
        }
        response, attempts = self._send(
            "post",
            f"{self._client.base_url}/api/memory/remember",
            json=payload,
            timeout_message="Memory write timed out",
        )
        if not response.is_success:
            raise _remote_error(
                response, f"Memory write failed (HTTP {response.status_code})", attempts=attempts
            )

        from verilore.api.models.remember import RememberResult as WireResult

        try:
            written = WireResult.model_validate(response.json())
        except ValueError as exc:
            raise MemoryClientError(
                "invalid_response", "Memory service returned an invalid response", 502
            ) from exc
        return MemoryResult(
            corpus=written.corpus,
            version_id=written.version_id,
            event=written.event,
            path=written.path,
            statement=statement,
            key=written.key,
        )

    def revalidate(
        self,
        artifact=None,
        *,
        receipt=None,
        pack=None,
        claim_ids=None,
        corpus: str | None = None,
        valid_at=None,
        include_drift: bool = True,
        path=None,
    ):
        """Revalidate a Receipt, Memory Pack, or claim ids against the live corpus.

        Accepts a receipt/pack dict, a file path (str/Path), or explicit
        ``claim_ids``. Returns the structured revalidation result (dict).
        """
        import json
        from pathlib import Path

        def _load(value):
            if value is None:
                return None
            if isinstance(value, (str, Path)):
                p = Path(value)
                if p.exists():
                    try:
                        return json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        raise MemoryClientError(
                            "invalid_request", f"cannot read artifact: {exc}", 422
                        ) from exc
                # try as JSON string
                try:
                    return json.loads(str(value))
                except json.JSONDecodeError:
                    raise MemoryClientError(
                        "invalid_request", f"not a valid artifact or path: {value}", 422
                    )
            return value

        receipt_data = receipt if receipt is not None else None
        pack_data = pack if pack is not None else None
        if receipt_data is None and pack_data is None and artifact is not None:
            loaded = _load(artifact)
            if isinstance(loaded, dict):
                if "receipt" in loaded and "response" in loaded:
                    receipt_data = loaded
                elif "schema_version" in loaded and "corpus" in loaded and "state" in loaded:
                    pack_data = loaded
                else:
                    # maybe contains claim ids?
                    if "claim_ids" in loaded:
                        claim_ids = loaded.get("claim_ids")
                        corpus = loaded.get("corpus", corpus)
                    else:
                        # default: treat as receipt if has response
                        if "response" in loaded:
                            receipt_data = loaded
                        else:
                            pack_data = loaded
        if path is not None:
            loaded = _load(path)
            if isinstance(loaded, dict):
                if "receipt" in loaded and "response" in loaded:
                    receipt_data = loaded
                elif "schema_version" in loaded and "corpus" in loaded and "state" in loaded:
                    pack_data = loaded
                else:
                    receipt_data = loaded

        # normalise valid_at
        if hasattr(valid_at, "isoformat"):
            valid_at = valid_at.isoformat()

        # resolve corpus for claim_ids
        if claim_ids is not None:
            corpus_name = self._corpus_name(corpus)
        else:
            corpus_name = corpus  # may be None, inferred server-side

        if self._client.base_url is None:
            _require_sync()
            from verilore.api.services.db import session_scope
            from verilore.api.services import revalidate as revalidate_service

            async def run():
                async with session_scope() as db:
                    if receipt_data is not None:
                        return await revalidate_service.revalidate_receipt(
                            db, receipt_data, include_drift=include_drift
                        )
                    if pack_data is not None:
                        return await revalidate_service.revalidate_pack(
                            db, pack_data, include_drift=include_drift
                        )
                    return await revalidate_service.revalidate_claims(
                        db,
                        corpus_name,
                        list(claim_ids or []),
                        include_drift=include_drift,
                        valid_at=valid_at,
                    )

            try:
                with self._client._as_caller():
                    return Verilore._run(run())
            except Exception as exc:  # noqa: BLE001
                raise _as_client_error(exc) from exc

        payload = {}
        if receipt_data is not None:
            payload["receipt"] = receipt_data
        elif pack_data is not None:
            payload["pack"] = pack_data
        else:
            payload["claim_ids"] = list(claim_ids or [])
            if corpus_name is not None:
                payload["corpus"] = corpus_name
            if valid_at is not None:
                payload["valid_at"] = valid_at
        payload["include_drift"] = include_drift
        response, attempts = self._send(
            "post",
            f"{self._client.base_url}/api/memory/revalidate",
            json=payload,
            timeout_message="Revalidation timed out",
        )
        if not response.is_success:
            raise _remote_error(
                response, f"Revalidation failed (HTTP {response.status_code})", attempts=attempts
            )
        try:
            return response.json()
        except ValueError as exc:
            raise MemoryClientError(
                "invalid_response", "Invalid response", 502, attempts=attempts
            ) from exc

    def _remember_via_runtime(
        self,
        name: str,
        statement: str | None,
        key: str | None,
        supersedes_claim_id: str | None = None,
        topic_key: str | None = None,
        state: str | None = None,
        scope: str | None = None,
        valid_from: str | None = None,
        valid_until: str | None = None,
    ) -> "MemoryResult | None":
        """One write through a running runtime, or None if there is not one."""
        if not getattr(self._client, "use_runtime", False):
            return None
        from verilore.api.services.retrieval_mode import lexical_requested

        if lexical_requested():
            return None
        from verilore.api import runtime as runtime_module

        try:
            reply = runtime_module.call(
                {
                    "op": "remember",
                    "corpus": name,
                    "statement": statement,
                    "key": key,
                    "supersedes_claim_id": supersedes_claim_id,
                    "topic_key": topic_key,
                    "state": state,
                    "scope": scope,
                    "valid_from": valid_from,
                    "valid_until": valid_until,
                },
                timeout=self._client.timeout,
            )
        except Exception:  # noqa: BLE001 - unreachable runtime means "do it myself"
            return None
        if not reply.get("ok"):
            error = reply.get("error") or {}
            if error.get("code") in ("build_mismatch", "database_mismatch"):
                # The runtime is running code this process is not, or is attached
                # to another database. It must not answer. Discard it and do the
                # work here, so the first command after an edit is correct rather
                # than merely fast, and the second gets a runtime that matches.
                _discard_stale_runtime()
                return None
            raise MemoryClientError(
                error.get("code", "error"),
                error.get("message", "memory write failed"),
                int(error.get("status", 1) or 1),
            )
        result = reply["result"]
        return MemoryResult(
            corpus=result.get("corpus", name),
            version_id=result.get("version_id"),
            event=result.get("event", "NEW"),
            path=result.get("path", ""),
            statement=statement,
            key=result.get("key"),
            related_active_claims=result.get("related_active_claims") or [],
            query_id=result.get("query_id"),
        )

    def recall(
        self,
        question: str,
        corpus: str | None = None,
        *,
        as_of: datetime | str | None = None,
        path_prefix: str | list[str] | None = None,
    ) -> MemoryResponse:
        """Answer a question from memory, with its source and the time it was true.

        The shortest path to a useful result. It never invents an answer, so a
        question whose vocabulary the archive does not contain abstains with a
        ``constraint`` rather than guessing::

            result = client.recall("What datastore does production use?")
            for memory in result.current_memories:
                print(memory.claim, memory.path, memory.status)

        The corpus defaults to ``default``. Pass one to scope memory explicitly.
        """
        return self._execute("query", corpus, question, as_of=as_of, path_prefix=path_prefix)

    def explain(
        self,
        question: str,
        corpus: str | None = None,
        *,
        as_of: datetime | str | None = None,
        path_prefix: str | list[str] | None = None,
    ) -> MemoryResponse:
        """Answer a question and attach why it was returned.

        The same answer as :meth:`recall`, with the Memory Receipt attached, so
        ``result.receipt`` names the claim identity, its source version and path,
        its evidence with offsets, its validity window and its supersession
        lineage.

        This explains recorded provenance and temporal state. It is not a reasoning
        trace, and it does not establish that the original source was factually
        correct.
        """
        return self._execute(
            "query", corpus, question, as_of=as_of, path_prefix=path_prefix, include_receipt=True
        )

    def query(
        self,
        query: str,
        corpus: str | None = None,
        *,
        intent: Literal[
            "auto", "current", "historical", "temporal", "change", "conflict", "provenance"
        ] = "auto",
        budget: int = 8000,
        as_of: datetime | str | None = None,
        valid_at: datetime | str | None = None,
        path: str | None = None,
        path_prefix: str | list[str] | None = None,
        claim_id: str | None = None,
        snapshot_id: str | None = None,
        include_receipt: bool = False,
        include_states: list[str] | None = None,
    ) -> MemoryResponse:
        """Query memory with intent-aware evidence bounded in Unicode characters.

        This is the full operation behind :meth:`recall` and :meth:`explain`: it
        adds intent selection, an explicit budget, and selectors such as
        ``claim_id`` and ``snapshot_id``. Reach for it when you need those;
        otherwise prefer the two shorter methods.

        ``include_receipt=True`` attaches the canonical Memory Receipt to
        ``result.receipt``: what was returned, from which version, with what
        evidence, and how to verify it later. The receipt is built by the same
        service REST and MCP use, so it cannot differ between surfaces.

        Draft, rejected and superseded claims are withheld, as in :meth:`current`
        and :meth:`pack`; name the states to keep in ``include_states``.
        """
        return self._execute(
            "query",
            corpus,
            query,
            intent=intent,
            budget=budget,
            as_of=as_of,
            valid_at=valid_at,
            path=path,
            path_prefix=path_prefix,
            claim_id=claim_id,
            snapshot_id=snapshot_id,
            include_receipt=include_receipt,
            include_states=include_states,
        )

    def current(
        self,
        corpus: str | None = None,
        query: str = "",
        *,
        valid_at: datetime | str | None = None,
        path: str | None = None,
        path_prefix: str | list[str] | None = None,
        include_states: list[str] | None = None,
        about: str = "",
    ) -> MemoryResponse:
        """Every approved line in force. With `about`, `likeness` on the response says how
        close each line is to it; the lines are the same."""
        asked = {"about": about} if about else {}
        return self._execute(
            "current",
            corpus,
            query,
            valid_at=valid_at,
            path=path,
            path_prefix=path_prefix,
            include_states=include_states,
            **asked,
        )

    def history(
        self,
        corpus: str | None = None,
        query: str = "",
        *,
        as_of: datetime | str | None = None,
        valid_at: datetime | str | None = None,
        path: str | None = None,
        path_prefix: str | list[str] | None = None,
    ) -> MemoryResponse:
        return self._execute(
            "history",
            corpus,
            query,
            as_of=as_of,
            valid_at=valid_at,
            path=path,
            path_prefix=path_prefix,
        )

    def changes(
        self,
        corpus: str | None = None,
        query: str = "",
        *,
        as_of: datetime | str | None = None,
        valid_at: datetime | str | None = None,
        path: str | None = None,
    ) -> MemoryResponse:
        return self._execute("changes", corpus, query, as_of=as_of, valid_at=valid_at, path=path)

    def feed(
        self,
        corpus: str | None = None,
        *,
        page_size: int = 50,
        cursor: str | None = None,
    ) -> FeedResponse:
        """Consume the durable corpus-scoped operational change feed."""
        corpus_name = self._corpus_name(corpus)
        if corpus_name is None:
            raise ValueError("a corpus name is required")
        if self._client.base_url is None:
            _require_sync()
            from verilore.api.services.db import session_scope
            from verilore.api.services.memory_feed import feed

            async def run() -> FeedResponse:
                async with session_scope() as db:
                    return await feed(db, corpus_name, cursor, page_size)

            with self._client._as_caller():
                return asyncio.run(run())
        params = {"corpus": corpus_name, "page_size": page_size}
        if cursor is not None:
            params["cursor"] = cursor
        response, attempts = self._send(
            "get",
            f"{self._client.base_url}/api/memory/feed",
            params=params,
            timeout_message="Memory feed request timed out",
        )
        if not response.is_success:
            raise _remote_error(
                response, f"Memory feed failed (HTTP {response.status_code})", attempts=attempts
            )
        from verilore.api.models.memory import FeedResponse

        try:
            return FeedResponse.model_validate(response.json())
        except (TypeError, ValueError) as exc:
            raise MemoryClientError(
                "invalid_response",
                "Memory feed returned an invalid response",
                502,
                attempts=attempts,
            ) from exc

    def evidence(
        self,
        claim_id: str,
        corpus: str | None = None,
        query: str = "",
        *,
        as_of: datetime | str | None = None,
        valid_at: datetime | str | None = None,
        path: str | None = None,
    ) -> MemoryResponse:
        return self._execute(
            "evidence", corpus, query, claim_id=claim_id, as_of=as_of, valid_at=valid_at, path=path
        )

    def as_of(
        self,
        timestamp: datetime | str,
        corpus: str | None = None,
        query: str = "",
        *,
        valid_at: datetime | str | None = None,
        path: str | None = None,
    ) -> MemoryResponse:
        return self._execute("as-of", corpus, query, as_of=timestamp, valid_at=valid_at, path=path)

    def snapshot(
        self,
        as_of: datetime | str | None = None,
        corpus: str | None = None,
        query: str = "",
        *,
        valid_at: datetime | str | None = None,
        path: str | None = None,
    ) -> MemoryResponse:
        return self._execute("snapshot", corpus, query, as_of=as_of, valid_at=valid_at, path=path)

    def replay_snapshot(
        self,
        snapshot_id: str,
        corpus: str | None = None,
        query: str = "",
        *,
        path: str | None = None,
    ) -> MemoryResponse:
        return self._execute("replay", corpus, query, snapshot_id=snapshot_id, path=path)

    def pack(
        self,
        budget: int = 8000,
        corpus: str | None = None,
        query: str = "",
        *,
        as_of: datetime | str | None = None,
        valid_at: datetime | str | None = None,
        path: str | None = None,
        path_prefix: str | list[str] | None = None,
        snapshot_id: str | None = None,
        include_states: list[str] | None = None,
    ) -> MemoryResponse:
        return self._execute(
            "pack",
            corpus,
            query,
            budget=budget,
            as_of=as_of,
            valid_at=valid_at,
            path=path,
            path_prefix=path_prefix,
            snapshot_id=snapshot_id,
            include_states=include_states,
        )

    def brief(
        self,
        corpus: str | None = None,
        *,
        path_prefix: str | list[str] | None = None,
        max_chars: int | None = None,
        valid_at: datetime | str | None = None,
        max_tokens: int | None = None,
        task: str | None = None,
        must: str | list[str] | None = None,
    ):
        """Approved memory in scope, as a few plain lines for a model's prompt.

        Asks no question: it is every current, approved claim under
        `path_prefix` (the whole corpus when omitted), so no wording can miss.
        Returns a `verilore.brief.Brief`; `str()` of it, or `.text`, is the
        block to put in the prompt, and `.claim_ids` names what it carries.

        The size limit is `max_chars` (6,000 by default) or `max_tokens`, an
        estimate that needs no tokenizer; give one. When the scope holds more
        than fits, every line under a path in `must` is kept first. Without
        `task`, rules come next (lines that say never, must, always or do not),
        then document order. With `task`, a short description of what is being
        written, the lines it is about come next, then rules that hold for any
        task, and the least related are left out.
        A line that does not fit is passed over, and a shorter one after it is
        still kept. `brief.omitted`, `brief.omitted_rules` and
        `brief.omitted_must` say what did not fit; `omitted_must` above zero
        means a line you required is not in the text, and its last line says so.

        A pack of the same claims is about twenty times longer, because a pack
        also carries the proof. Use `pack` to hand memory to another system, and
        `brief` to hand it to a model.
        """
        from verilore.brief import brief_of

        options = dict(max_chars=max_chars, max_tokens=max_tokens, task=task, must=must)
        scope = dict(valid_at=valid_at, path_prefix=path_prefix)
        made = self._made_by_runtime("brief", corpus, options, **scope)
        if made is not None:
            return made
        return brief_of(
            lambda about: self.current(corpus, "", about=about, **scope),
            path_prefix=path_prefix,
            **options,
        )

    def catch_up(
        self,
        corpus: str | None = None,
        *,
        known: "list[str] | tuple[str, ...]" = (),
        task: str | None = None,
        path_prefix: str | list[str] | None = None,
        max_tokens: int = 2000,
        changes_only: bool = False,
    ):
        """What changed for a model that was already told the lines in `known`.

        For a session that lasts: a brief at the start, then this before each request.
        Returns a `verilore.catch_up.CatchUp`: `text` to add to the context (empty when
        there is nothing to say), `lines` to add to `known`, and `gone`, the lines of
        `known` that no longer hold, which `text` names with what replaced them.
        `changes_only` leaves out the lines that are merely new.
        """
        from verilore.brief import ABOUT
        from verilore.catch_up import catch_up

        options = dict(
            known=list(known), task=task, max_tokens=max_tokens, changes_only=changes_only
        )
        made = self._made_by_runtime("catch_up", corpus, options, path_prefix=path_prefix)
        if made is not None:
            return made
        about = (task or "")[:ABOUT]
        response = self.current(corpus, "", path_prefix=path_prefix, about=about)
        return catch_up(response, path_prefix=path_prefix, **options)

    def check(
        self,
        draft: str,
        corpus=None,
        *,
        path_prefix: str | list[str] | None = None,
        channel: str | None = None,
        unsupported: bool = True,
        supported_by: "str | list[str] | tuple[str, ...]" = (),
        valid_at: datetime | str | None = None,
    ):
        """Check a draft against approved memory. Returns a `verilore.check.Check`.

        Each finding names the approved claim it breaks: text a rule bans,
        emojis, exclamation marks or hashtags a rule forbids, or a price, date,
        weight, percentage or duration that differs from an approved fact about
        the same thing, or a price, percentage or duration past a limit a rule
        sets ("Do not promise delivery in under 48 hours"). With `unsupported`
        (the default), a price, percentage or date that no approved line in
        scope states is a finding too: the draft made it up. `supported_by` is
        text whose values count as stated, such as the task a person wrote.
        `check.ok` is true when there are no findings. Only exact checks:
        `check.untested` lists the approved rules none of them can test ("Never
        claim health benefits"), and `render_check` prints them under "Needs a
        reviewer". Tone and voice stay with the reviewer.
        `channel` skips bans written for another channel. For a model to fix
        its own draft, `verilore.check.render_feedback(check)` says exactly what
        to change. `valid_at` checks against the lines approved at that moment
        rather than now: a draft for a launch next week, against the offer that
        starts then.
        """
        from verilore.check import check_draft

        extra = [supported_by] if isinstance(supported_by, str) else list(supported_by)
        options = dict(draft=draft, channel=channel, unsupported=unsupported, supported_by=extra)
        scope = dict(valid_at=valid_at, path_prefix=path_prefix)
        made = self._made_by_runtime("check", corpus, options, **scope)
        if made is not None:
            return made
        return check_draft(current=self.current(corpus, "", **scope), **options)

    def check_many(
        self,
        drafts: "list[str | dict]",
        corpus=None,
        *,
        path_prefix: str | list[str] | None = None,
        unsupported: bool = True,
        valid_at: datetime | str | None = None,
    ):
        """Check several drafts against the same approved memory, read once.

        Each draft is its text, or a dict with `draft` and optionally `channel`
        and `task` (whose values count as stated) -- one per channel of a
        campaign is the case it is for. Returns a list of `verilore.check.Check`,
        in the order given. Memory is read once for all of them, where calling
        `check` per draft reads it per draft.
        """
        from verilore.check import check_draft

        current = self.current(corpus, "", valid_at=valid_at, path_prefix=path_prefix)
        results = []
        for item in drafts:
            if isinstance(item, str):
                item = {"draft": item}
            task = item.get("task")
            results.append(
                check_draft(
                    item["draft"],
                    current,
                    channel=item.get("channel"),
                    unsupported=unsupported,
                    supported_by=[task] if task else [],
                )
            )
        return results

    def write(
        self,
        task: str,
        generate,
        corpus=None,
        *,
        path_prefix: str | list[str] | None = None,
        channel: str | None = None,
        max_tokens: int = 500,
        must: str | list[str] | None = None,
        retries: int = 1,
    ):
        """Write with your model, checked against approved memory, with a chance to fix.

        `generate` is your model: any function from a prompt to its text (an
        OpenRouter call, a local model, a test stub). Verilore builds the prompt
        from the brief for `task`, calls `generate`, checks the draft against the
        same approved lines, and on a finding calls `generate` once more
        (`retries`, at most 3) with the draft and exactly what to change.
        Returns a `verilore.write.Written`: the draft with the fewest findings,
        its `check` (show the findings to the person who approves it), and every
        attempt. `written.ok` is true when the draft passed. Values the task
        itself states ("announce 20% off") count as approved.

        It reads memory once: the brief and the check see the same lines.
        """
        from verilore.brief import render_brief
        from verilore.check import check_draft
        from verilore.write import write_with

        response = self.current(corpus, "", path_prefix=path_prefix)
        brief = render_brief(
            response, path_prefix=path_prefix, max_tokens=max_tokens, task=task, must=must
        )
        return write_with(
            task,
            generate,
            brief=brief,
            check=lambda draft: check_draft(draft, response, channel=channel, supported_by=[task]),
            retries=retries,
        )

    def approve(
        self,
        corpus=None,
        *,
        claim_ids: "list[str] | tuple[str, ...]" = (),
        lines: "list[dict] | tuple[dict, ...]" = (),
        paths: "list[str] | tuple[str, ...]" = (),
        note: str = "",
    ) -> dict:
        """Approve lines `review` showed, without editing their files.

        Name them by `claim_ids` (as `review` lists them), by `lines`
        (`{"path", "text_sha256"}` or `{"path", "claim"}`, which stay valid
        across syncs that leave the line alone), or approve every line of the
        documents in `paths`. An approval holds the exact wording: it survives
        edits elsewhere in the file and lapses if the line changes, which sends
        it back to review. A `status:` the file itself sets later wins. A line
        that changed since it was listed refuses the whole call (409); nothing is
        written. Needs write access to the corpus.
        """
        return self._settle("approved", corpus, claim_ids, lines, paths, note)

    def reject(
        self,
        corpus=None,
        *,
        claim_ids: "list[str] | tuple[str, ...]" = (),
        lines: "list[dict] | tuple[dict, ...]" = (),
        paths: "list[str] | tuple[str, ...]" = (),
        note: str = "",
    ) -> dict:
        """Reject lines `review` showed: they are withheld from every read.

        To keep one side of a disagreement, reject the other. Named exactly as
        `approve` names them, and bound to the line's wording the same way.
        """
        return self._settle("rejected", corpus, claim_ids, lines, paths, note)

    def _settle(self, decision, corpus, claim_ids, lines, paths, note) -> dict:
        name = self._corpus_name(corpus)
        body = {
            "corpus": name,
            "claim_ids": list(claim_ids),
            "lines": [dict(line) for line in lines],
            "paths": list(paths),
            "note": note,
        }
        if self._client.base_url is None:
            _require_sync()
            import getpass

            from verilore.api.services.settlements import settle

            try:
                with self._client._as_caller():
                    return Verilore._run(
                        settle(
                            name,
                            decision,
                            claim_ids=body["claim_ids"],
                            lines=body["lines"],
                            paths=body["paths"],
                            note=note,
                            by=getpass.getuser(),
                        )
                    )
            except MemoryClientError:
                raise
            except Exception as exc:  # noqa: BLE001 - one exception type, whichever path ran
                raise _as_client_error(exc) from exc
        verb = "approve" if decision == "approved" else "reject"
        response, attempts = self._send(
            "post",
            f"{self._client.base_url}/api/memory/{verb}",
            json=body,
            timeout_message=f"{verb.capitalize()} timed out",
        )
        if not response.is_success:
            raise _remote_error(
                response, f"{verb.capitalize()} failed (HTTP {response.status_code})", attempts
            )
        return response.json()

    def review(
        self,
        corpus=None,
        *,
        path_prefix: str | list[str] | None = None,
        settled: "list[str] | tuple[str, ...]" = (),
    ):
        """What a person should look at before this memory reaches a model.

        Returns a `verilore.review.Review`: keyed conflicts, drafts waiting for
        approval, and pairs of approved lines from different documents that may
        disagree (two numbers for one fact, one saying "not", the same
        instruction with different details, or nearly the same words). Nothing
        is resolved: a person rejects or replaces the wrong line. It also lists
        approved lines whose latest date has passed ("Orders close on 5 November
        2026"), still served until a person ends them (`Review.past`). `settled`
        names pair ids (`Pair.id`) already judged to agree, and claim ids of
        dated lines that are history, so they are not listed again.
        `verilore.review.render_review_html(review)` is the same as one page a
        brand owner can open.
        """
        from verilore.review import build_review

        current = self.current(corpus, "", path_prefix=path_prefix)
        with_drafts = self.current(corpus, "", path_prefix=path_prefix, include_states=["draft"])
        return build_review(current, with_drafts, path_prefix=path_prefix, settled=settled)


class Verilore:
    """Local corpus client or remote memory client (when base_url is supplied)."""

    def __init__(
        self,
        name: str | None = None,
        *,
        create_if_missing: bool = True,
        base_url: str | None = None,
        headers: Mapping[str, str] | None = None,
        api_key: str | None = None,
        timeout: float = 30,
        retries: int = 2,
        backoff: float = 0.2,
        runtime: bool = False,
    ):
        self.name = name
        self.base_url = base_url.rstrip("/") if base_url is not None else None
        if self.base_url is None:
            # A local client uses the database `verilore init` recorded, exactly
            # as the CLI and `verilore-mcp` do. It has to happen here, before
            # anything imports the database module, which reads DATABASE_URL
            # once. An exported variable still wins, and a server deployment
            # never reads the file.
            from verilore.cli.config import apply_to_environ

            apply_to_environ()
        self.headers = dict(headers or {})
        if api_key is not None:
            # A convenience over `headers`, so a credential is one argument
            # rather than a hand-built header, and so the in-process and remote
            # paths are configured the same way. In `required` mode a local
            # client also authenticates, as `api_key` plus the tenant scope it
            # resolves to.
            self.headers.setdefault("Authorization", f"Bearer {api_key}")
        if timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        self.timeout = timeout
        if retries < 0:
            raise ValueError("retries must not be negative")
        self.retries = retries
        if backoff < 0:
            raise ValueError("backoff must not be negative")
        self.backoff = backoff
        # Off by default, on purpose. A long-lived application pays the model import
        # once and then has it resident, so a runtime would only add a socket hop and
        # a second copy of the model. It exists for the caller who pays per call --
        # a script, or the CLI -- so it is opt-in here rather than assumed.
        self.use_runtime = bool(runtime)
        #: Whether this process has answered a read itself, so the next one would gain
        #: from a runtime (`verilore.cli`).
        self.answered_here = False
        self.memory = MemoryClient(self)
        self._create_if_missing = create_if_missing
        # Resolved for every local client, named or not. A local client runs in
        # this process, so there is no request for the HTTP middleware to
        # authenticate; this is where its identity comes from instead.
        self._principal = self._local_principal(api_key) if base_url is None else None
        if base_url is None and name is not None:
            from verilore.api.services.embedder import Embedder
            from verilore.api.services.ingestion import IngestionService

            self._embedder = Embedder()
            self._ingestion = IngestionService()
            if create_if_missing:
                with self._as_caller():
                    self._run(self._ensure_corpus())

    @contextlib.contextmanager
    def _as_caller(self):
        """Run one operation as this client's identity.

        Re-established per operation rather than held for the client's lifetime,
        because a `ContextVar` set once would be inherited by unrelated work in
        the same process -- including, in a web application, the next request.
        """
        if self._principal is None:
            yield
            return
        from verilore.api.services.db import principal_scope

        with principal_scope(self._principal):
            yield

    def _local_principal(self, api_key: str | None):
        """Resolve a local client's identity, or None in single-user mode.

        None in the default single-user mode, where the process default already
        is the local principal.

        Called for *every* local client, named or not. An earlier version only
        called it when a corpus name was supplied, which left `Verilore()`
        without a name -- the shape the CLI builds -- authenticated in no mode:
        its operations ran as the default local principal, unrestricted, with a
        `{*}` database scope, even under `VERILORE_AUTH_MODE=required`. A
        client that cannot authenticate must fail at construction regardless of
        how it was constructed.
        """
        from verilore.api.services.authz import auth_required, resolve_principal

        if not auth_required():
            return None
        if api_key is None:
            raise MemoryClientError(
                "unauthenticated",
                "VERILORE_AUTH_MODE=required; pass api_key= to the client",
                401,
            )

        from verilore.api.services.db import AsyncSessionLocal

        async def _resolve():
            async with AsyncSessionLocal() as db:
                return await resolve_principal(db, f"Bearer {api_key}")

        # Translated here because this runs from `__init__`, outside the
        # try/except that wraps an operation. Without it a revoked or mistyped
        # credential raised `AuthorizationError` out of the constructor, so
        # `except MemoryClientError` -- the one line the SDK asks a caller to
        # write -- did not catch it, while the identical refusal over HTTP did.
        try:
            return self._run(_resolve())
        except MemoryClientError:
            raise
        except Exception as exc:  # noqa: BLE001 - re-raised, or translated to ours
            raise _as_client_error(exc) from exc

    @staticmethod
    def _run(coro):
        """Run a coroutine on an event loop of its own.

        An asyncpg connection belongs to the loop that opened it. The engine keeps
        none between sessions (`NullPool`, see `services/db.py`), so a call leaves
        nothing behind for the next loop and there is nothing to close here.
        Disposing the engine would reach only connections somebody else opened, and
        close them from the wrong loop.
        """
        try:
            _require_sync()
        except RuntimeError:
            coro.close()
            raise

        try:
            return asyncio.run(coro)
        except Exception as exc:  # noqa: BLE001 - re-raised unless the database is down
            unavailable = _database_unavailable(exc)
            if unavailable is None:
                raise
            raise unavailable from exc

    async def _ensure_corpus(self):
        """The coroutine, and nothing else.

        Kept free of `_run` on purpose: `_run` calls `asyncio.run`, so a coroutine
        that drove it would try to nest a loop. `__init__` enters the caller's
        scope around the single `_run` instead.
        """
        from verilore.api.services.corpora import get_or_create_corpus
        from verilore.api.services.db import session_scope

        if self.name is None:
            raise ValueError("a corpus name is required")
        async with session_scope() as db:
            await get_or_create_corpus(db, self.name)

    def sync(
        self,
        path: str,
        *,
        delete_removed: bool = True,
        embed_chunks: bool = False,
        formats: "str | list[str] | None" = None,
    ) -> SyncSummary:
        """Synchronize the corpus with a source directory.

        ``formats`` chooses which files are read: by default Markdown, Word
        (``.docx``), PowerPoint (``.pptx``) and PDF; ``"md,txt"`` or
        ``["md", "pdf"]`` to choose. A converted file's claims quote its
        converted text. A sidecar ``guide.pdf.yaml`` gives a file frontmatter
        (``status``, ``valid_until``, ``prose``). A PDF with no text layer is
        reported, not stored empty.

        Added files are ingested; changed files are reprocessed; files removed
        from the source are dropped from the index (when ``delete_removed``).

        ``embed_chunks`` asks for a vector for every chunk as well as every
        claim. A document that produced claims is answered from the claim
        archive, so its chunk vectors are the legacy chunk-level index; not
        computing them costs about half the wall clock of a sync. A document
        that produced no claims keeps its vectors either way, because the chunk
        index is the only index it has. A chunk search gives the chunks it
        needs a vector when it runs.
        """
        corpus_id = self._corpus_id(write=True)
        # `formats` is passed only when chosen, so the call is the one it always
        # was for a caller that never names one.
        chosen = {} if formats is None else {"formats": formats}
        with self._as_caller():
            result = self._run(
                self._ingestion.sync_repo(
                    path,
                    corpus_id,
                    delete_removed=delete_removed,
                    embed_chunks=embed_chunks,
                    **chosen,
                )
            )
        return SyncSummary(
            success=result["success"],
            added=result["added"],
            changed=result["changed"],
            unchanged=result["unchanged"],
            deleted=result["deleted"],
            failed=result["failed"],
            chunk_count=result["chunk_count"],
            claim_count=result.get("claim_count", 0),
            duration_ms=result["duration_ms"],
            errors=result.get("errors", []),
            warnings=[
                f"{warning.get('path', '')}: {warning.get('code', '')}"
                for warning in result.get("warnings", [])
            ],
            unmarked=list(result.get("unmarked", [])),
            promoted=list(result.get("promoted", [])),
            withdrawn=list(result.get("withdrawn", [])),
            unchecked=list(result.get("unchecked", [])),
            replaced=list(result.get("replaced", [])),
        )

    def remember(
        self,
        statement: str | None = None,
        *,
        corpus: str | None = None,
        key: str | None = None,
        file: str | None = None,
        supersedes_claim_id: str | None = None,
        topic_key: str | None = None,
        state: str | None = None,
        scope: str | None = None,
        valid_from: "datetime | date | str | None" = None,
        valid_until: "datetime | date | str | None" = None,
    ) -> MemoryResult:
        """Record a fact as authoritative memory, and return what was written.

        A statement becomes one claim with exact-substring evidence, through the
        same ingestion and archive path a synced document uses::

            client.remember("Production uses PostgreSQL.", key="datastore")

        Remembering the same statement twice returns ``unchanged=True`` and the
        same ``version_id``: submitting identical memory is not duplication.
        The remembered document carries today's date, so identical arguments sent
        on the same day resolve to the same memory -- a retried write never
        creates a second version.
        Remembering the same ``key`` with new text supersedes the previous value,
        which is what :meth:`history` then shows.

        ``key`` is how you tell Verilore that two statements are about the same
        fact. Omit it and each distinct statement is its own memory.

        ``state`` is the decision state of the claim: "approved", "draft" or
        "rejected". Without it: approved, except through a server deployment
        (`VERILORE_DEPLOYMENT=server`), which stores it as a draft until the
        same key is written with ``state="approved"``. ``scope`` is an
        optional relative folder, e.g.
        "campaigns/spring", prepended to the document path so the same key in two
        scopes is two documents. With scope, the stored claim key is
        f"{scope}/{key}"; the response's key is that full key, so sending it back
        as key with the same scope is the same memory, and topic_key is scoped
        the same way.

        Requires no embedding model. Semantic ranking fills in later; the
        authoritative claim and its evidence are recorded either way.
        """
        return self.memory.remember(
            statement,
            corpus=corpus or self.name or DEFAULT_CORPUS,
            key=key,
            file=file,
            supersedes_claim_id=supersedes_claim_id,
            topic_key=topic_key,
            state=state,
            scope=scope,
            valid_from=valid_from,
            valid_until=valid_until,
        )

    def revalidate(
        self,
        artifact=None,
        *,
        receipt=None,
        pack=None,
        claim_ids=None,
        corpus: str | None = None,
        valid_at=None,
        include_drift: bool = True,
        path=None,
    ):
        return self.memory.revalidate(
            artifact=artifact,
            receipt=receipt,
            pack=pack,
            claim_ids=claim_ids,
            corpus=corpus or self.name,
            valid_at=valid_at,
            include_drift=include_drift,
            path=path,
        )

    def recall(
        self,
        question: str,
        *,
        corpus: str | None = None,
        as_of: datetime | str | None = None,
        path_prefix: str | list[str] | None = None,
    ) -> MemoryResponse:
        """Answer a question from memory, with its source and the time it was true.

        The shortest path to a useful result. It never invents an answer, so a
        question the archive does not cover abstains with a ``constraint`` rather
        than guessing.

        ``as_of`` reconstructs the answer from an earlier instant, so "what did we
        decide back then?" is answerable after the decision changes.
        """
        return self.memory.recall(
            question, corpus or self.name or DEFAULT_CORPUS, as_of=as_of, path_prefix=path_prefix
        )

    def explain(
        self,
        question: str,
        *,
        corpus: str | None = None,
        path_prefix: str | list[str] | None = None,
    ) -> MemoryResponse:
        """Answer a question and attach why it was returned.

        The same answer as :meth:`recall`, with the Memory Receipt attached: the
        claim identity, its source version and path, its evidence with offsets,
        its validity window and its supersession lineage.

        This explains recorded provenance and temporal state. It is not a reasoning
        trace, and it does not establish that the original source was factually
        correct.
        """
        return self.memory.explain(
            question, corpus or self.name or DEFAULT_CORPUS, path_prefix=path_prefix
        )

    def history(
        self,
        question: str = "",
        *,
        corpus: str | None = None,
        path_prefix: str | list[str] | None = None,
    ) -> MemoryResponse:
        """Read what a memory said before, and what replaced it.

        Reads the real supersession chain from the archive. Nothing here is
        reconstructed: these are the versions and claims the archive actually
        holds. Pass a key or a question to narrow it; pass nothing for the whole
        corpus.
        """
        return self.memory.history(
            corpus=corpus or self.name or DEFAULT_CORPUS,
            query=question or "",
            path_prefix=path_prefix,
        )

    def context(
        self,
        query: str,
        *,
        budget_tokens: int = 4096,
        k: int = 8,
        strategy: str = "hybrid_rrf",
        as_of: str | None = None,
        intent: str | None = None,
    ) -> ContextPack:
        """Assemble bounded, evidence-backed context for ``query``.

        The archive decides what is true, what changed, what conflicts and what
        is absent. Retrieval only adds raw source material, and is skipped when
        no embedding model is available, so this still answers without one.
        """
        self._require_legacy()
        from verilore.api.services.context_service import ContextError, build_context
        from verilore.api.services.db import session_scope

        corpus_name = self.name
        if corpus_name is None:
            raise ValueError("a corpus name is required")
        cutoff = datetime.fromisoformat(as_of) if as_of else None

        async def _build():
            async with session_scope() as db:
                return await build_context(
                    db,
                    corpus_name,
                    query,
                    budget_tokens=budget_tokens,
                    k=k,
                    strategy=strategy,
                    as_of=cutoff,
                    intent=intent,
                )

        try:
            with self._as_caller():
                pack, _ = self._run(_build())
        except ContextError as exc:
            raise MemoryClientError(exc.code, exc.message, exc.status_code) from exc
        return pack

    def search(self, query: str, *, k: int = 5, strategy: str = "hybrid_rrf"):
        """Raw retrieval results (what is relevant), without packing."""
        self._require_legacy()
        from verilore.api.services.db import session_scope
        from verilore.api.services.retrieval import RetrievalService

        corpus_id = self._corpus_id(must_exist=True)
        vector = self._embedder.embed_single(query)

        async def _search():
            async with session_scope() as db:
                svc = RetrievalService(db, embedder=self._embedder)
                return await svc.search(
                    vector,
                    k=k,
                    hybrid=(strategy != "vector"),
                    rrf=(strategy == "hybrid_rrf"),
                    query_text=query if strategy != "vector" else None,
                    corpus_id=corpus_id,
                )

        with self._as_caller():
            return self._run(_search())

    # -- internals ------------------------------------------------------

    def _require_legacy(self) -> None:
        if self.base_url is not None or self.name is None:
            raise ValueError("sync/search/context require a named local Verilore client")

    def _corpus_id(self, must_exist: bool = False, *, write: bool = False) -> str:
        """Resolve this client's corpus to its id, checking the role it needs.

        `write=True` for `sync`, which writes documents, chunks, the manifest and
        the memory archive. Without the flag a `read_only` credential could write
        through the SDK even though the REST route refused it -- two surfaces, two
        answers to the same question.
        """
        self._require_legacy()
        from verilore.api.services.corpora import get_corpus_by_name
        from verilore.api.services.db import session_scope

        if self.name is None:
            raise ValueError("a corpus name is required")
        name = self.name

        async def _get():
            async with session_scope() as db:
                return await get_corpus_by_name(db, name, write=write)

        with self._as_caller():
            corpus = self._run(_get())
        if not corpus:
            raise CorpusNotFoundError(f"corpus '{self.name}' not found")
        return corpus["id"]


# ---------------------------------------------------------------------------
# Receipt verification, re-exported
# ---------------------------------------------------------------------------
# A caller who received `result.receipt` should not have to import server or
# database code to check it. These are the same stdlib-only functions the CLI
# uses, re-exported so the SDK surface is one import.

from verilore.receipt import (  # noqa: E402
    ReceiptError,
    verify_response_receipt,
    verify_receipt,
    verify_trust,
)

# The taxonomy is re-exported here rather than left in its own module to be
# imported by path. An integrator should be able to write
# `from verilore.sdk import ProviderError` and have that be a supported import,
# not an accident of the file layout -- and `verilore.errors` stays importable
# on its own for a deployment that wants it without the client.
from verilore.errors import (  # noqa: E402
    AuthenticationError as VeriloreAuthenticationError,
    ConflictError as VeriloreConflictError,
    DatabaseUnavailableError,
    InternalError as VeriloreInternalError,
    VeriloreError,
    NotFoundError as VeriloreNotFoundError,
    ProviderAuthenticationError,
    ProviderError,
    ProviderIncompatibleModelError,
    ProviderMalformedResponseError,
    ProviderRateLimitError,
    ProviderRefusedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransportError as VeriloreTransportError,
    UnauthorizedError as VeriloreUnauthorizedError,
    ValidationError as VeriloreValidationError,
)

__all__ = [
    "DEFAULT_CORPUS",
    "CorpusNotFoundError",
    "DatabaseUnavailableError",
    "MemoryClient",
    "MemoryClientError",
    "MemoryResult",
    "Verilore",
    "VeriloreAuthenticationError",
    "VeriloreConflictError",
    "VeriloreError",
    "VeriloreInternalError",
    "VeriloreNotFoundError",
    "VeriloreTransportError",
    "VeriloreUnauthorizedError",
    "VeriloreValidationError",
    "ProviderAuthenticationError",
    "ProviderError",
    "ProviderIncompatibleModelError",
    "ProviderMalformedResponseError",
    "ProviderRateLimitError",
    "ProviderRefusedError",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "ReceiptError",
    "SyncSummary",
    "verify_receipt",
    "verify_response_receipt",
    "verify_trust",
]
