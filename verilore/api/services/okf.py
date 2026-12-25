# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Reading an Open Knowledge Format folder by its own rules.

OKF is a folder of Markdown files whose frontmatter says who wrote a document, who
checked it and until when: https://github.com/open-knowledge-format (version 0.3).
Agents write such folders for each other. What Verilore needs from it is small:

- a document with a `type` and no `status` is in force
- `index.md` and `log.md` list other files and state nothing themselves
- `generated` names the agent that wrote a document, and `verified` the person who
  checked it since. Until a person has, it waits like any other draft
- after `stale_after` a document should be checked again. It is not false, so it is
  still served, and each sync names it
"""

from __future__ import annotations

import posixpath
from datetime import date, datetime, time, timezone
from typing import Any, Iterable

RESERVED = frozenset({"index.md", "log.md"})


def bundle_roots(declared: dict[str, dict]) -> tuple[str, ...]:
    """The folders whose `index.md` says it is an OKF bundle."""
    return tuple(
        posixpath.dirname(path)
        for path, metadata in declared.items()
        if posixpath.basename(path) == "index.md" and (metadata or {}).get("okf_version")
    )


def _inside(path: str, roots: Iterable[str]) -> bool:
    return any(not root or path.startswith(f"{root}/") for root in roots)


def listings(paths: Iterable[str], roots: tuple[str, ...]) -> set[str]:
    """The files of a bundle that only list or log the others."""
    return {path for path in paths if posixpath.basename(path) in RESERVED and _inside(path, roots)}


def concepts(declared: dict[str, dict], roots: tuple[str, ...]) -> set[str]:
    """The files of a bundle that are documents: the ones that have a `type`."""
    return {
        path
        for path, metadata in declared.items()
        if _inside(path, roots) and str((metadata or {}).get("type") or "").strip()
    }


def instant(value: Any) -> datetime | None:
    """An OKF timestamp: a date and time, or a date for the start of that day in UTC."""
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time())
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _human(actor: Any) -> bool:
    return str(actor or "").strip().lower().startswith("human:")


def unchecked_author(metadata: dict) -> str | None:
    """The agent that wrote this document, when no person has checked it since."""
    generated = (metadata or {}).get("generated")
    author = str(generated.get("by") or "").strip() if isinstance(generated, dict) else ""
    if not author or _human(author):
        return None
    written = instant(generated.get("at"))
    events = metadata.get("verified")
    for event in events if isinstance(events, list) else [events]:
        checked = instant(event.get("at")) if isinstance(event, dict) else None
        if checked and _human(event.get("by")) and (written is None or checked >= written):
            return None
    return author


def due(metadata: dict, now: datetime | None = None) -> str | None:
    """`stale_after`, once it has passed. One that cannot be read is never still good."""
    value = (metadata or {}).get("stale_after")
    if value is None or not str(value).strip():
        return None
    until = instant(value)
    if until is None or until <= (now or datetime.now(timezone.utc)):
        return str(value)
    return None
