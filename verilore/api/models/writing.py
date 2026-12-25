"""Request and response bodies for `brief` and `check` over HTTP.

The same operations the SDK, the CLI and MCP run, with the same arguments. A team
whose app reaches Verilore only over HTTP could recall and pack, but could not
ask for the brief a model writes from or check the draft it wrote.
"""

from __future__ import annotations

from typing import Any

from pydantic import AwareDatetime, Field

from verilore.api.models.memory import Contract

#: The longest draft `check` accepts in one request, the same bound as
#: `verilore check`. A body past it is refused with 422 before any work is done.
MAX_DRAFT_CHARS = 1_000_000

#: The most drafts one batch request checks. Enough for one draft per channel of
#: a campaign; a caller with more sends several batches.
MAX_BATCH = 16

_CORPUS = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")


class BriefRequest(Contract):
    corpus: str = _CORPUS
    #: What is about to be written. When not everything fits, the lines it is
    #: about are kept first.
    task: str | None = Field(default=None, max_length=2000)
    path_prefix: str | list[str] | None = None
    must: str | list[str] | None = None
    max_chars: int | None = Field(default=None, ge=200, le=200_000)
    max_tokens: int | None = Field(default=None, ge=50, le=50_000)
    #: The moment the brief is for. Omitted means now; a launch date gives the
    #: lines that will be approved then.
    valid_at: AwareDatetime | None = None


class BriefResult(Contract):
    corpus: str
    #: The block to put in a model's prompt.
    text: str
    claim_ids: list[str]
    task: str | None = None
    omitted: int = 0
    omitted_rules: int = 0
    omitted_must: int = 0
    withheld: dict[str, int] = Field(default_factory=dict)
    conflicts: int = 0
    expired: int = 0
    approx_tokens: int = 0


class CheckRequest(Contract):
    corpus: str = _CORPUS
    draft: str = Field(min_length=1, max_length=MAX_DRAFT_CHARS)
    path_prefix: str | list[str] | None = None
    #: Skips bans written for another channel ("Instagram", "email").
    channel: str | None = Field(default=None, max_length=200)
    #: The request the draft answers: values it states count as approved.
    task: str | None = Field(default=None, max_length=2000)
    #: Report a price, percentage or date no approved line states.
    unsupported: bool = True
    #: The moment the draft will be read. Omitted means now.
    valid_at: AwareDatetime | None = None


class CheckBatchItem(Contract):
    draft: str = Field(min_length=1, max_length=MAX_DRAFT_CHARS)
    channel: str | None = Field(default=None, max_length=200)
    task: str | None = Field(default=None, max_length=2000)


class CheckBatchRequest(Contract):
    corpus: str = _CORPUS
    items: list[CheckBatchItem] = Field(min_length=1, max_length=MAX_BATCH)
    path_prefix: str | list[str] | None = None
    unsupported: bool = True
    valid_at: AwareDatetime | None = None


class CheckResult(Contract):
    corpus: str
    ok: bool
    checked: int
    banned_rules: int
    unsupported_checked: bool
    findings: list[dict[str, Any]]
    needs_review: list[dict[str, str]]
    rules_from: str = ""
    #: Numbers about something approved lines cover that no check could settle,
    #: each with the nearest approved line. A person should read them.
    not_compared: list[dict[str, Any]] = Field(default_factory=list)
    #: Numbers in the draft that one approved line states and another contradicts, with
    #: the lines on each side.
    disputed: list[dict[str, Any]] = Field(default_factory=list)
    #: Exactly what to change, for a model fixing its own draft. Empty when `ok`.
    feedback: str = ""


class CheckBatchResult(Contract):
    corpus: str
    #: One result per item, in the order given.
    results: list[CheckResult]


def parse_valid_at(value: str | None):
    """A `valid_at` as typed by a person: a date, or a time with its zone.

    A date means its first moment in UTC, as `valid_from` does in a document.
    Raises `ValueError` with what to type instead.
    """
    from datetime import date, datetime, timezone

    if value is None or not str(value).strip():
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), datetime.min.time(), timezone.utc)
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        raise ValueError(
            f"valid_at {text!r} is not a date (2026-12-20) or a time with its zone "
            "(2026-12-20T09:00:00+05:30)"
        )
    return moment


class SettleLine(Contract):
    path: str = Field(min_length=1, max_length=1024)
    #: The line's text, or its SHA-256 (`text_sha256`); one of the two.
    claim: str | None = Field(default=None, max_length=10_000)
    text_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SettleRequest(Contract):
    corpus: str = _CORPUS
    #: Lines as `review` listed them.
    claim_ids: list[str] = Field(default_factory=list, max_length=100)
    #: Lines by path and wording, which stay valid across unrelated syncs.
    lines: list[SettleLine] = Field(default_factory=list, max_length=100)
    #: Every line of these documents that is waiting in review.
    paths: list[str] = Field(default_factory=list, max_length=100)
    note: str = Field(default="", max_length=1000)


class SettledLine(Contract):
    path: str
    #: The line and its claim id, as `review` lists them.
    claim: str
    claim_id: str
    text_sha256: str
    decision: str
    #: False when the line already had this decision; nothing was written.
    written: bool


class SettleResult(Contract):
    corpus: str
    decision: str
    settled: list[SettledLine]
