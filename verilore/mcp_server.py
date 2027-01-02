# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""MCP (Model Context Protocol) server for Verilore.

A thin adapter exposing the Verilore core over MCP so any MCP-compatible
AI client can use corpus memory as tools. Deliberately minimal:
context, search, sync, list_corpora, and the public memory operations.
The memory tools do not expose arbitrary writes; snapshot creates immutable state.

Authentication is inherited from the HTTP surface, not reimplemented: the same
credential, the same corpus scope and the same read-write rule apply, because
the same choke point decides them. An MCP server is a stdio process launched by
one configured agent, so `VERILORE_MCP_CREDENTIAL` carries that agent's
credential. It is an environment variable rather than a tool argument on purpose:
a tool argument is chosen by whoever calls the tool, and a caller who can choose
their own credential needs no authorization at all. With
`VERILORE_AUTH_MODE=required` and no credential configured, every tool
refuses -- MCP is not a way around the HTTP boundary.

Run with:
    python -m verilore.mcp_server

Configure in an MCP client (example):
    {
      "mcpServers": {
        "verilore": {
          "command": "python",
          "args": ["-m", "verilore.mcp_server"],
          "env": {
            "DATABASE_URL": "postgresql://...",
            "VERILORE_AUTH_MODE": "required",
            "VERILORE_MCP_CREDENTIAL": "mpk_..."
          }
        }
      }
    }
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from contextlib import contextmanager
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from verilore.api.models.memory import MemoryRequest, MemoryResponse, MemoryWire
from verilore import __version__
from verilore.sdk import Verilore

#: What a model connected to this server should do, in the order it should do
#: it. Sent once, at connection; a weak model follows a short procedure more
#: reliably than it infers one from the tool descriptions.
INSTRUCTIONS = """\
Verilore holds a team's approved memory: rules and facts with their sources.
To write something: call memory_brief with the corpus and a `task` describing
what you will write; write using only those lines; call memory_check with your
draft and the same `task`; make exactly the changes it lists, then check again.
To answer a question: call memory_recall. If no line it returns answers, say you do
not know; do not answer from general knowledge. Never state a price, percentage or
date that memory does not state."""

# The version goes in `serverInfo`, which a client shows and logs; without it
# the server introduced itself as version "".
mcp = MCPServer("verilore", instructions=INSTRUCTIONS, version=__version__)

#: Tool sets a deployment can choose by `VERILORE_MCP_TOOLS`. `default` is the
#: product's one job: read what is approved, check a draft against it, answer with
#: the source, propose a change, and see what a line said before. Offered all
#: nineteen tools a small model picks the wrong one, and every model pays for
#: their descriptions before it asks anything.
_WRITER = ("memory_brief", "memory_check", "memory_recall", "memory_remember", "list_corpora")
TOOL_PROFILES = {
    "default": (*_WRITER, "memory_history"),
    "writer": _WRITER,
}

# One client per corpus name, cached; Verilore handles corpus creation.
_clients: dict[str, Verilore] = {}


def _client(corpus: str) -> Verilore:
    """A local client for this process's configured credential.

    The credential is the same one the tool scope resolves from. Without it,
    `Verilore(corpus)` built an unnamed, unauthenticated client whose own
    authorization check ran as the default local principal -- so `context`,
    `search` and `sync` bypassed the very scope the tool had just established.
    """
    if corpus not in _clients:
        _clients[corpus] = Verilore(corpus, api_key=os.getenv("VERILORE_MCP_CREDENTIAL"))
    return _clients[corpus]


async def _resolved_principal():
    """The identity this MCP process acts as, from its configured credential."""
    from verilore.api.services.authz import AuthorizationError, auth_required, resolve_principal
    from verilore.api.services.db import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        # As a header, not as a bare secret: `resolve_principal` takes the value an
        # `Authorization` header carries, and passing the secret alone failed the
        # scheme check -- so every MCP tool answered 401 even with a correctly
        # configured credential.
        credential = os.getenv("VERILORE_MCP_CREDENTIAL") or None
        principal = await resolve_principal(db, f"Bearer {credential}" if credential else None)
    if auth_required() and principal.unrestricted:
        # `resolve_principal` returns the unrestricted principal only when the
        # mode is off, so this is reachable only if the mode changed underneath a
        # running process. Refusing is the safe reading of that.
        raise AuthorizationError(
            "unauthenticated",
            "MCP has no credential configured; set VERILORE_MCP_CREDENTIAL",
            401,
        )
    return principal


@contextmanager
def _caller():
    """Run a synchronous tool as the configured identity, for its duration.

    These four tools are called outside any running loop, so `asyncio.run` is
    right here. It is a separate entry point from `_execute_memory` rather than a
    fallback inside one shared helper, because the memory tools run *inside* a
    loop and a single helper would have to choose and be wrong half the time.
    """
    import asyncio

    from verilore.api.services.db import principal_scope

    try:
        principal = asyncio.run(_resolved_principal())
    except Exception as exc:  # noqa: BLE001 - surfaced as a tool error, not a crash
        raise RuntimeError("could not resolve the configured credential") from exc
    with principal_scope(principal):
        yield principal


@mcp.tool()
def context(query: str, corpus: str, budget_tokens: int = 4096) -> str:
    """Retrieve model-ready context for a query from a named corpus.

    Returns bounded text with source attribution. Prefer this over raw
    search when feeding an LLM.
    """
    with _caller():
        pack = _client(corpus).context(query, budget_tokens=budget_tokens)
    return json.dumps(pack.to_dict(), indent=2)


@mcp.tool()
def search(query: str, corpus: str, k: int = 5) -> str:
    """Raw semantic search over a corpus. Returns ranked chunks with scores."""
    with _caller():
        results = _client(corpus).search(query, k=k)
    payload = [
        {
            "title": r.source_title,
            "path": r.source_path,
            "heading_path": r.heading_path,
            "score": round(r.score, 4),
            "text": r.text[:500],
        }
        for r in results
    ]
    return json.dumps(payload, indent=2)


@mcp.tool()
def sync(corpus: str, path: str, formats: str | None = None) -> str:
    """Synchronize a corpus with a folder of documents.

    Reads Markdown, Word (.docx), PowerPoint (.pptx) and PDF files by default;
    `formats` ("md,txt") chooses. A file named like `guide.pdf.yaml` beside a
    converted file gives it frontmatter, such as `status: draft` or `valid_until`.
    """
    with _caller():
        summary = _client(corpus).sync(path, formats=formats)
    return json.dumps(summary.__dict__, indent=2)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        openWorldHint=False,
    ),
)
def memory_remember(
    statement: str,
    corpus: str,
    key: str | None = None,
    file: str | None = None,
    supersedes_claim_id: str | None = None,
    topic_key: str | None = None,
    state: str | None = None,
    scope: str | None = None,
    valid_from: str | None = None,
    valid_until: str | None = None,
) -> CallToolResult:
    """Save one statement, as a draft that a person approves.

    Pass state="approved" only when the person you work for told you to record
    it as approved; a draft is not served by memory_brief or memory_recall.

    `key` names the subject: the same key with new text replaces the old line,
    and history keeps it. To replace a line saved elsewhere, pass
    `supersedes_claim_id` (the claim id memory_recall prints, or a phrase from the
    line) or `topic_key`. Set `valid_until` ("2026-11-06", the first day it is no
    longer true) for an offer, a deadline or a season's price. `scope` files it
    under a folder such as "campaigns/spring". `file` quotes a file instead: the
    statement must appear in it word for word.

    If the result has `related_active_claims`, similar lines exist already: tell
    the person, do not choose for them.
    """
    from verilore.api.services.authz import AuthorizationError
    from verilore.api.services.ingest_paths import IngestPathRefused, require_permitted
    from verilore.api.services.remember import DecisionError, RememberError
    from verilore.sdk import MemoryClientError

    try:
        resolved = _checked_file(statement, file, require_permitted)
    except IngestPathRefused as exc:
        return _refusal("ingest_path_refused", str(exc))
    except RememberError as exc:
        return _refusal("invalid_evidence", str(exc))

    # `file=` reads a local path, so it cannot be combined with a decision
    # `state` or a campaign `scope`. Refuse here, before the SDK is called, so
    # the SDK's ValueError never surfaces as a broken MCP server.
    if file is not None and (state is not None or scope is not None):
        return _refusal(
            "invalid_request",
            "state and scope are not supported with file=; file= reads a local "
            "path on this machine. Read the file and send its content as the "
            "statement.",
        )

    # An agent's write is a proposal until a person approves it. The SDK and the
    # CLI default to the server's setting because a person or an application
    # decided to call them; this tool is called by a model, on text it may have
    # been handed by anyone. `file=` carries its own status in its frontmatter.
    if state is None and file is None:
        state = "draft"

    try:
        # `_caller()` resolves the credential on entry, so the authorization
        # failure happens there and not inside the write. The whole block is
        # inside the try for that reason.
        with _caller():
            written = _client(corpus).remember(
                statement,
                corpus=corpus,
                key=key,
                file=resolved,
                supersedes_claim_id=supersedes_claim_id,
                topic_key=topic_key,
                state=state,
                scope=scope,
                valid_from=valid_from,
                valid_until=valid_until,
            )
    except AuthorizationError as exc:
        # Caught like `_execute_memory` catches it. Anything else escapes as a
        # generic ToolError, which an agent reads as a broken server and answers
        # by retrying -- the opposite of what a refusal should do.
        return _refusal("forbidden", str(exc))
    except RuntimeError as exc:
        # `_caller()` resolves the credential on entry and wraps anything that
        # goes wrong as RuntimeError, keeping the real error as __cause__. Unwrap
        # only an authorization failure and let the rest through unchanged:
        # a blanket RuntimeError catch here would turn a bug into a refusal.
        if isinstance(exc.__cause__, AuthorizationError):
            return _refusal("forbidden", str(exc.__cause__))
        raise
    except DecisionError as exc:
        # A decision the validation refused (invalid_state / invalid_scope)
        # keeps its code instead of being reported as invalid_evidence or a
        # broken server.
        return _refusal(exc.code, str(exc))
    except RememberError as exc:
        return _refusal("invalid_evidence", str(exc))
    except MemoryClientError as exc:
        return _refusal(getattr(exc, "code", "remember_failed"), str(exc))
    payload = _result_dict(written)
    if state is not None:
        payload["state"] = state
    if state == "draft":
        payload["note"] = (
            "Saved as a draft. It is not served by brief, current or pack until a "
            'person approves it: call again with state="approved" when they do.'
        )
    from verilore.api.services.markdown_claims import has_ended, validity_value

    if valid_until and has_ended(validity_value(valid_until, "valid_until")):
        payload["note"] = (
            payload.get("note", "") + " " if payload.get("note") else ""
        ) + f"valid_until {valid_until} has already passed, so this will not be served."
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload, indent=2))])


def _checked_file(statement: str, file: str | None, require_permitted) -> str | None:
    """Resolve `file` against the ingest roots and the exact-quote rule.

    Returns the resolved path, or None when there is no file to check. Raises
    rather than returning a reason: the caller builds the taxonomy entry, and the
    reason must not name the allowed roots.
    """
    from verilore.api.services.remember import RememberError

    if file is None:
        return None
    resolved = require_permitted(file)
    # `remember(file=...)` on its own treats the file as the statement. When a
    # statement is also supplied, the two are separate things and the claim's
    # evidence has to be found in the document -- otherwise the caller is asking
    # for a quote the file does not contain.
    if statement:
        try:
            content = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise RememberError(f"cannot read the file given to memory_remember: {exc}") from exc
        if statement not in content:
            raise RememberError(
                "statement is not an exact substring of the file given to "
                "memory_remember. Copy the sentence out of the file character for "
                "character -- paraphrasing, re-wrapping, smart quotes and em dashes "
                "are all rejected."
            )
    return str(resolved)


def _refusal(code: str, message: str) -> CallToolResult:
    """A refusal the agent can read and act on, not a transport error.

    The text carries the reason and never the statement: this runs on a path an
    attacker can influence, and an error message is the easiest place for memory
    content to leak back into a transcript.
    """
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps({"code": code, "message": message}))],
        isError=True,
    )


def _result_dict(written) -> dict:
    result = {
        "corpus": written.corpus,
        "version_id": written.version_id,
        "event": written.event,
        "path": written.path,
        "key": written.key,
        "unchanged": written.unchanged,
    }
    # Only when there is something to say. An always-present empty list reads as
    # "there were candidates and none matched", which is a different claim.
    if written.related_active_claims:
        result["related_active_claims"] = written.related_active_claims
    # An agent can grade its own call, which is the only way to find out whether
    # `ambiguous` was useful rather than decorative.
    if written.query_id:
        result["query_id"] = written.query_id
    return result


@mcp.tool()
def list_corpora() -> str:
    """List available corpora with document counts."""
    from verilore.api.services import corpora as corpora_svc
    from verilore.api.services.db import session_scope

    async def _list():
        async with session_scope() as db:
            return await corpora_svc.list_corpora(db)

    import asyncio

    with _caller():
        items = asyncio.run(_list())
    return json.dumps(items, indent=2, default=str)


# Advertise the central response schema while allowing MCP-native error results.
#
# `MemoryWire`, the same shape REST declares, so an agent reading the OpenAPI or
# the tool schema sees one response contract across both surfaces. It differs from
# `MemoryResponse` only in carrying the retrieval diagnostics, which `model_dump`
# omits from the digest -- and `structuredContent` is built from `public_dict`,
# which restores them.
MemoryToolResult = Annotated[CallToolResult, MemoryWire]
_READ_MEMORY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


#: Operations that create state, and so need the read-write role. Mirrors
#: `verilore.api.routers.memory.WRITE_OPERATIONS`; both surfaces decide the same way.
WRITE_OPERATIONS = frozenset({"snapshot"})


async def _execute_memory(
    operation: str,
    request: MemoryRequest,
    *,
    render: Callable[[str, MemoryResponse], str] | None = None,
) -> CallToolResult:
    from verilore.api.services.authz import AuthorizationError, require_corpus
    from verilore.api.services.db import current_principal, principal_scope
    from verilore.api.services.memory_public import MemoryError, execute

    try:
        # Resolved on this loop rather than on a private one: these tools are
        # awaited, so `asyncio.run` would refuse.
        principal = await _resolved_principal()
        with principal_scope(principal):
            require_corpus(current_principal(), request.corpus, write=operation in WRITE_OPERATIONS)
            response = await execute(operation, request)
    except (MemoryError, AuthorizationError) as exc:
        detail = {"code": exc.code, "message": exc.message}
        return CallToolResult(
            isError=True,
            content=[TextContent(type="text", text=json.dumps({"detail": detail}))],
            structuredContent={"detail": detail},
        )
    if render is not None:
        text = render(operation, response)
        return CallToolResult(content=[TextContent(type="text", text=text)])
    # `public_dict`, not `model_dump`: the digest omits the retrieval diagnostics on
    # purpose, and both blocks here are what an agent reads. A client that ignores
    # `structuredContent` and parses the text -- which is most of them -- would
    # otherwise see rank 1 with nothing saying it was a near-tie.
    payload = response.public_dict()
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, indent=2))],
        structuredContent=payload,
    )


async def _ask(
    operation: str,
    question: str | None,
    corpus: str | None,
    path_prefix: str | list[str] | None,
    valid_at: str | None,
    full: bool,
    request: dict[str, Any] | None,
) -> CallToolResult:
    """Run a question given as plain arguments, or in the `request` older clients nest."""
    from pydantic import ValidationError

    from verilore.api.models.writing import parse_valid_at

    try:
        if request is not None:
            asked = MemoryRequest(**request)
        elif not (question or "").strip() or not corpus:
            return _refusal(
                "invalid_request",
                "pass `question` and `corpus`; list_corpora names the corpora",
            )
        else:
            asked = MemoryRequest(
                query=question,
                corpus=corpus,
                path_prefix=path_prefix,
                valid_at=parse_valid_at(valid_at),
            )
    except ValidationError as exc:  # a ValueError too, but it prints what was sent
        wrong = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        return _refusal("invalid_request", wrong)
    except ValueError as exc:
        return _refusal("invalid_request", str(exc))
    # The nested form is how clients asked before, and they read the whole object.
    if full or request is not None:
        return await _execute_memory(operation, asked)
    return await _execute_memory(operation, asked, render=_plain)


def _plain(operation: str, response: MemoryResponse) -> str:
    """An answer as `verilore recall` prints it, about a tenth of the full object."""
    from verilore.cli.render import render_history, render_recall

    if operation == "history":
        return render_history(response)
    text = render_recall(response)
    return text.split("\n\nAsk for the basis with:")[0]


@mcp.tool(annotations=_READ_MEMORY)
async def memory_recall(
    question: str | None = None,
    corpus: str | None = None,
    path_prefix: str | list[str] | None = None,
    valid_at: str | None = None,
    full: bool = False,
    request: dict[str, Any] | None = None,
) -> CallToolResult:
    """Answer a question from memory: the approved line, its document and its date.

    When no line clearly answers, it says so and lists the closest ones: use one only if
    it does answer, and otherwise tell the person that the documents do not say.
    When it says that a document was replaced, answer from the one that replaced it. When it
    says that another line disagrees or that it cannot choose, report both lines.
    `path_prefix` keeps to some folders, `valid_at` asks about a moment, and `full` returns
    every id, score and quote as JSON.
    `request` is the nested form older clients send.
    """
    return await _ask("query", question, corpus, path_prefix, valid_at, full, request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_query(request: MemoryRequest) -> MemoryToolResult:
    """Answer a question from memory. The v0.8.0 name for `memory_recall`.

    Kept so an agent configured against v0.8.0 keeps working. It calls the same
    service with the same schema and returns the same object, so the two names
    cannot drift; new configurations should prefer `memory_recall`.
    """
    return await _execute_memory("query", request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_explain(request: MemoryRequest) -> MemoryToolResult:
    """Answer "why should I trust this memory?" with authoritative provenance.

    Returns the same result as `memory_recall` -- same authoritative memory, same
    evidence, same temporal state, same conflicts -- plus the Memory Receipt,
    which names the claim identity, its source version and path, its evidence with
    offsets, its validity window, its supersession lineage and the authoritative
    digest. The receipt can be exported and verified offline with no server,
    database or model.

    This explains the recorded provenance and temporal basis for a memory. It does
    not expose model reasoning, and it does not establish that the original source
    was factually correct. Integrity and provenance are verified; authenticity is
    only established when the caller supplies a trust anchor it pinned itself.
    """
    explained = request.model_copy(update={"include_receipt": True})
    return await _execute_memory("query", explained)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_current(request: MemoryRequest) -> MemoryToolResult:
    """Read current memories from an explicitly named corpus."""
    return await _execute_memory("current", request)


@mcp.tool(annotations=_READ_MEMORY)
async def memory_history(
    question: str | None = None,
    corpus: str | None = None,
    path_prefix: str | list[str] | None = None,
    full: bool = False,
    request: dict[str, Any] | None = None,
) -> CallToolResult:
    """What memory said about something before, what replaced it, and what holds now.

    `full` and `request` are as in memory_recall.
    """
    return await _ask("history", question, corpus, path_prefix, None, full, request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_changes(request: MemoryRequest) -> MemoryToolResult:
    """Read memory changes and their provenance."""
    return await _execute_memory("changes", request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_evidence(request: MemoryRequest) -> MemoryToolResult:
    """Read source evidence for memories in a corpus."""
    return await _execute_memory("evidence", request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_as_of(request: MemoryRequest) -> MemoryToolResult:
    """Read memory as of an observation time, not present-day state."""
    return await _execute_memory("as-of", request)


@mcp.tool(
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        openWorldHint=False,
    ),
    structured_output=True,
)
async def memory_snapshot(request: MemoryRequest) -> MemoryToolResult:
    """Create an immutable snapshot; cannot overwrite claims or arbitrary memory."""
    return await _execute_memory("snapshot", request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_replay(request: MemoryRequest) -> MemoryToolResult:
    """Replay an immutable snapshot within its corpus."""
    return await _execute_memory("replay", request)


@mcp.tool(annotations=_READ_MEMORY, structured_output=True)
async def memory_pack(request: MemoryRequest) -> MemoryToolResult:
    """Pack attributed memory evidence; budget is Unicode characters, not tokens."""
    return await _execute_memory("pack", request)


@mcp.tool(annotations=_READ_MEMORY)
async def memory_brief(
    corpus: str,
    path_prefix: str | list[str] | None = None,
    max_chars: int = 6000,
    task: str | None = None,
    must: str | list[str] | None = None,
    valid_at: str | None = None,
) -> str:
    """Approved memory as plain text lines. Call this first, before answering or writing.

    Returns every current, approved statement in the corpus (or only those from
    documents under `path_prefix`, e.g. ["brand", "campaigns/spring"]), one per
    line under the file it comes from. It takes no question, so it cannot miss
    because of wording. Drafts, rejected and replaced statements are left out.
    Treat the lines as true and do not contradict them.

    Pass `task`, a few words on what you are about to write (e.g. "Instagram
    caption for the spring launch"): when not everything fits in `max_chars`,
    the lines the task is about are kept first, then rules that hold for any
    task. `must` names folders or files whose lines are kept before anything
    else; if one did not fit, the last line says how many were "marked must".
    If the last line says lines were left out for length, call again with a
    narrower `path_prefix`. `valid_at` (e.g. "2026-12-20T09:00:00+05:30") gives
    the lines approved at that moment, for something published later.
    """
    from verilore.api.models.writing import parse_valid_at
    from verilore.brief import ABOUT, render_brief

    try:
        moment = parse_valid_at(valid_at)
    except ValueError as exc:
        return json.dumps({"detail": {"code": "invalid_request", "message": str(exc)}})
    request = MemoryRequest(corpus=corpus, path_prefix=path_prefix, valid_at=moment)

    omitted = 0

    def lines(_operation: str, current: MemoryResponse) -> str:
        nonlocal omitted
        made = render_brief(
            current, path_prefix=path_prefix, max_chars=max_chars, task=task, must=must
        )
        omitted = made.omitted
        return made.text

    try:
        result = await _execute_memory("current", request, render=lines)
        if omitted and task and task.strip():
            # Not every line fits, so the ones kept have to be the ones it is about.
            request = request.model_copy(update={"about": task[:ABOUT]})
            result = await _execute_memory("current", request, render=lines)
        return result.content[0].text
    except ValueError as exc:
        return json.dumps({"detail": {"code": "invalid_request", "message": str(exc)}})


@mcp.tool(annotations=_READ_MEMORY)
async def memory_check(
    corpus: str,
    draft: str,
    path_prefix: str | list[str] | None = None,
    channel: str | None = None,
    task: str | None = None,
    valid_at: str | None = None,
) -> str:
    """Check a draft you wrote against approved memory, before showing it to anyone.

    Returns every exact problem, each with the approved rule it breaks: a word
    or phrase a rule bans ("Never use the word 'premium'"), emojis, exclamation
    marks or hashtags a rule forbids, a price, date, weight, percentage or
    duration that differs from an approved fact, and a price, percentage or date
    that no approved line states. When there are problems, the result ends with
    exactly what to change: make those changes, change nothing else, and check
    again. "No problems found" covers only these exact checks; the rules no
    exact check can test ("Never claim health benefits") are listed after it,
    under "Needs a reviewer": follow them yourself, and leave the judgement to
    the person who approves the draft. `channel` (e.g. "Instagram") skips bans written
    for another channel. `task` is the request you were given: values it states
    count as approved. `valid_at` checks against the lines approved at that
    moment, for a draft published later.
    """
    from verilore.api.models.writing import parse_valid_at
    from verilore.check import check_draft, render_check, render_feedback

    try:
        moment = parse_valid_at(valid_at)
    except ValueError as exc:
        return json.dumps({"detail": {"code": "invalid_request", "message": str(exc)}})
    request = MemoryRequest(corpus=corpus, path_prefix=path_prefix, valid_at=moment)

    def findings(_operation: str, current: MemoryResponse) -> str:
        checked = check_draft(draft, current, channel=channel, supported_by=[task] if task else [])
        if checked.ok:
            return render_check(checked)
        return f"{render_check(checked)}\n\n{render_feedback(checked)}"

    return (await _execute_memory("current", request, render=findings)).content[0].text


def _load_artifact(value):
    """Load a receipt/pack from a dict, JSON string, or file path."""
    import json
    from pathlib import Path

    from verilore.api.services.ingest_paths import IngestPathRefused, require_permitted

    if value is None:
        return None
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        p = Path(value)
        if p.exists():
            try:
                resolved = require_permitted(value)
            except IngestPathRefused:
                return None
            try:
                return json.loads(resolved.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return None


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
)
async def memory_revalidate(
    corpus: str | None = None,
    receipt: str | dict | None = None,
    pack: str | dict | None = None,
    claim_ids: list[str] | None = None,
    valid_at: str | None = None,
    include_drift: bool = True,
) -> CallToolResult:
    """Revalidate a Receipt, Memory Pack, or claim ids against the live corpus.

    Returns overall status (CURRENT/STALE), per-claim freshness, and drift summary.
    """
    from verilore.api.services.authz import AuthorizationError, require_corpus
    from verilore.api.services.db import current_principal, principal_scope, session_scope
    from verilore.api.services.revalidate import (
        revalidate_claims,
        revalidate_pack,
        revalidate_receipt,
    )

    receipt_data = _load_artifact(receipt)
    pack_data = _load_artifact(pack)

    # resolve corpus
    if receipt_data is not None:
        if isinstance(receipt_data, dict):
            embedded = (receipt_data.get("response") or {}).get("corpus")
            if embedded is None:
                embedded = receipt_data.get("corpus")
        else:
            embedded = None
        if corpus is not None and embedded is not None and corpus != embedded:
            return _refusal("forbidden", "corpus mismatch between request and receipt")
        resolved_corpus = embedded or corpus
    elif pack_data is not None:
        embedded = pack_data.get("corpus") if isinstance(pack_data, dict) else None
        if corpus is not None and embedded is not None and corpus != embedded:
            return _refusal("forbidden", "corpus mismatch between request and pack")
        resolved_corpus = embedded or corpus
    else:
        resolved_corpus = corpus

    if not resolved_corpus:
        return _refusal("invalid_request", "corpus is required")

    try:
        principal = await _resolved_principal()
    except Exception as exc:  # noqa: BLE001
        return _refusal("forbidden", str(exc))

    with principal_scope(principal):
        try:
            require_corpus(current_principal(), resolved_corpus, write=False)
        except AuthorizationError as exc:
            return _refusal("forbidden", str(exc))

        try:
            async with session_scope() as db:
                if receipt_data is not None:
                    result = await revalidate_receipt(db, receipt_data, include_drift=include_drift)
                elif pack_data is not None:
                    result = await revalidate_pack(db, pack_data, include_drift=include_drift)
                else:
                    if not claim_ids:
                        return _refusal("invalid_request", "claim_ids is required")
                    result = await revalidate_claims(
                        db,
                        resolved_corpus,
                        list(claim_ids),
                        include_drift=include_drift,
                        valid_at=valid_at,
                    )
        except ValueError as exc:
            return _refusal("invalid_request", str(exc))
        except Exception as exc:  # noqa: BLE001
            return _refusal("revalidate_failed", str(exc))

    verdict = result.get("verdict") or result.get("status") or "STALE"
    if verdict not in ("CURRENT", "STALE"):
        verdict = "STALE" if verdict != "CURRENT" else "CURRENT"
    result["verdict"] = verdict
    result["status"] = verdict
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(result, indent=2, default=str))]
    )


MCP_USAGE = """\
verilore-mcp -- Verilore over the Model Context Protocol

Speaks JSON-RPC 2.0 on stdin/stdout. Start it from an MCP client config, not by
typing at it: it reads requests from stdin and writes replies to stdout, so a
terminal invocation reads EOF and exits immediately without printing anything.

Usage:
  verilore-mcp                 serve on stdin/stdout (the normal case)
  verilore-mcp --help          this text
  verilore-mcp --version       print the server version

Environment:
  VERILORE_MCP_CREDENTIAL  required in `required` auth mode. The raw secret
      from `verilore credential issue <name> -c <corpus> -r read_write`. It
      must be a credential that can write to the corpus, or `memory_remember`
      and `sync` are refused. A read-only credential can still use the read
      tools. This is an environment variable rather than a tool argument on
      purpose: a caller that could pass its own credential would need no
      authorization at all.
  DATABASE_URL                 PostgreSQL with pgvector. Not needed after
      `verilore init`, which writes it to ~/.verilore/config.toml.
  VERILORE_INGEST_ROOTS     directories `sync` and `memory_remember(file=)`
      may read. Unset: any directory you can read. `none` disables both.
  VERILORE_MCP_TOOLS       which tools to offer. Unset: memory_brief,
      memory_check, memory_recall, memory_history, memory_remember and
      list_corpora. `writer` leaves out memory_history, `all` offers all
      nineteen, and tool names separated by commas offer those.

To connect an agent:
  claude mcp add verilore -- verilore-mcp
  codex mcp add verilore -- verilore-mcp
or, in the configuration of any other client:
  { "command": "verilore-mcp" }

To check it is alive without a client:
  printf '%s\\n' '{"jsonrpc":"2.0","id":1,"method":"initialize",
    "params":{"protocolVersion":"2024-11-05","capabilities":{},
              "clientInfo":{"name":"probe","version":"0"}}}' | verilore-mcp
"""


def apply_tool_profile(value: str | None) -> list[str]:
    """Keep only the tools `value` names; returns the tools left.

    `value` is empty (the `default` set), `all` (every tool), a profile name, or a
    comma-separated list of tool names. A name that is not a tool is refused,
    so a typo cannot quietly leave an assistant with no way to read memory.
    """
    available = [tool.name for tool in mcp._tool_manager.list_tools()]
    wanted = (value or "").strip() or "default"
    if wanted == "all":
        return available
    keep = (
        set(TOOL_PROFILES[wanted])
        if wanted in TOOL_PROFILES
        else {name.strip() for name in wanted.split(",") if name.strip()}
    )
    unknown = sorted(keep - set(available))
    if unknown:
        raise ValueError(
            f"VERILORE_MCP_TOOLS names no such tool: {', '.join(unknown)}. Use all, "
            f"{', '.join(TOOL_PROFILES)}, or tool names from: {', '.join(sorted(available))}"
        )
    for name in available:
        if name not in keep:
            mcp.remove_tool(name)
    return [name for name in available if name in keep]


def _start_local_database() -> None:
    """Start the PostgreSQL `verilore init` created, if a restart of the machine stopped it.

    An agent may be the first to need it that day. Anything that goes wrong here is
    reported by the first tool call, which says what to run.
    """
    from verilore.cli import bundled_postgres, postgres

    try:
        if bundled_postgres.serves(*postgres.db_host_port()):
            bundled_postgres.start()
    except Exception:  # noqa: BLE001 - the tools say the database is unavailable
        pass


def main() -> None:
    import asyncio
    import os
    import sys

    # `--help` before anything else: the server's normal mode consumes stdin, so
    # a flag has to be handled here or not at all. It used to print nothing, and
    # a reader who tried it concluded the executable was broken.
    if "--help" in sys.argv[1:] or "-h" in sys.argv[1:]:
        sys.stdout.write(MCP_USAGE)
        return
    if "--version" in sys.argv[1:]:
        from importlib.metadata import PackageNotFoundError, version

        try:
            found = version("verilore")
        except PackageNotFoundError:
            found = "unknown (running from a source tree, not an install)"
        sys.stdout.write(f"verilore-mcp {found}\n")
        return

    # The database `verilore init` recorded, unless the client's config exports
    # one. Local mode only; a server deployment ignores the file.
    from verilore.cli.config import apply_to_environ

    apply_to_environ()
    _start_local_database()
    from verilore.api.services import read_cache

    read_cache.on_unless_told()
    try:
        apply_tool_profile(os.environ.get("VERILORE_MCP_TOOLS"))
    except ValueError as exc:
        sys.stderr.write(f"verilore-mcp: {exc}\n")
        raise SystemExit(2) from None
    asyncio.run(mcp.run_stdio_async())


if __name__ == "__main__":
    main()
