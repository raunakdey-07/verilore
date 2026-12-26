# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""`verilore hook`: approved memory reaches a coding agent without it asking.

An MCP server offers a model tools, and a model that does not think to call one works
from what it has. Claude Code and Codex run a command of yours at fixed moments, give it
the event as JSON and add what it answers to the model's context. This is that command:

    a session starts     what is in force: all of it, or the rules when that is too much
    a prompt is sent     the lines about it, and any line given earlier that has changed
    a file is written    where the text differs from approved memory

Nothing here may stop someone's work, so whatever goes wrong the command exits 0 and
leaves the model as it was. When a session starts it says so to the person.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

#: Claude Code keeps 10,000 characters of what a hook adds, and Codex about 2,500 tokens.
START_TOKENS = 2000
PROMPT_TOKENS = 600
#: The most values it could not compare that are named after one edit.
DOUBTS = 5

#: Files that are read as prose. A number in source code is seldom a statement.
PROSE = frozenset({".md", ".mdx", ".markdown", ".txt", ".rst", ".adoc", ".html", ".htm", ".tex"})

#: A session nobody returned to for this long is forgotten.
_KEPT_SECONDS = 14 * 24 * 3600


def settings(corpus: str, path_prefix: list[str], sync: str | None) -> str:
    """What to put in the client's own file. The two clients read the same shape."""
    words = ["verilore", "hook", "--corpus", corpus]
    for prefix in path_prefix:
        words += ["--path-prefix", prefix]
    if sync:
        words += ["--sync", sync]
    run = [{"type": "command", "command": shlex.join(words), "timeout": 30}]
    return json.dumps(
        {
            "hooks": {
                "SessionStart": [{"hooks": run}],
                "UserPromptSubmit": [{"hooks": run}],
                "PostToolUse": [{"matcher": "Write|Edit", "hooks": run}],
            }
        },
        indent=2,
    )


class Session:
    """The lines one session has been given, kept between two runs of the command."""

    def __init__(self, event: dict[str, Any], scope: str) -> None:
        from verilore.api.runtime import state_dir

        named = str(event.get("session_id") or "")
        self.folder = state_dir() / "sessions"
        digest = hashlib.sha256(f"{named}\n{scope}".encode()).hexdigest()[:32]
        self.path = self.folder / f"{digest}.json" if named else None

    def known(self) -> list[str] | None:
        """None when nothing is recorded, which is not the same as nothing given."""
        try:
            return list(json.loads(self.path.read_text(encoding="utf-8"))["lines"])
        except (AttributeError, OSError, ValueError, KeyError, TypeError):
            return None

    def keep(self, lines: list[str]) -> None:
        if self.path is None:
            return
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        beside = self.path.with_suffix(f".{os.getpid()}")
        fd = os.open(beside, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"lines": lines}, handle, ensure_ascii=False)
        os.replace(beside, self.path)

    def tidy(self) -> None:
        """Forget the sessions nobody returned to."""
        limit = time.time() - _KEPT_SECONDS
        for old in self.folder.glob("*"):
            try:
                if old.stat().st_mtime < limit:
                    old.unlink()
            except OSError:
                pass


def answer(
    client: Any,
    event: dict[str, Any],
    *,
    corpus: str,
    path_prefix: list[str] | None = None,
    sync: str | None = None,
) -> str:
    """What to add to the model's context for this event. Empty for nothing."""
    name = event.get("hook_event_name")
    if name == "PostToolUse":
        return _written(client, event, corpus, path_prefix)
    if name not in {"SessionStart", "UserPromptSubmit"}:
        return ""
    session = Session(event, json.dumps([corpus, path_prefix or []]))
    known = session.known()
    if name == "SessionStart":
        session.tidy()
        if sync:
            _sync(client, corpus, sync)
        # A compacted or cleared session has lost what it was given. A resumed one has it.
        if event.get("source") not in {"resume", "fork"}:
            known = None
        task, limit = None, START_TOKENS
    else:
        # `known` is None when the session began before the hook was there.
        task, limit = str(event.get("prompt") or ""), PROMPT_TOKENS
        if not task.strip():
            return ""
    found = client.memory.catch_up(
        corpus,
        known=known or [],
        task=task,
        path_prefix=path_prefix,
        max_tokens=limit,
        # A session that is picked up again needs what changed while it was away.
        changes_only=name == "SessionStart" and known is not None,
    )
    gone = set(found.gone)
    session.keep([line for line in known or [] if line not in gone] + list(found.lines))
    return found.text


def _sync(client: Any, corpus: str, folder: str) -> None:
    from verilore.sdk import Verilore

    here = Path(folder).expanduser()
    # A folder that is missing or empty is a checkout in the middle of something, and not
    # a decision to withdraw every document.
    if any(path.is_file() for path in here.rglob("*")):
        Verilore(corpus, runtime=False).sync(str(here), delete_removed=True)


def _edits(given: dict[str, Any]) -> list[tuple[str, str]]:
    """The files a tool wrote, each with the text that is new in it.

    Claude Code names one file, with its content or the new part of it. Codex sends its
    patch, which can have several files, and the new lines are the ones after a "+".
    """
    text = given.get("content") or given.get("new_string")
    if text:
        return [(str(given.get("file_path") or ""), str(text))]
    written: dict[str, list[str]] = {}
    where = None
    for line in str(given.get("command") or "").splitlines():
        named = re.match(r"\*\*\* (?:Add File|Update File|Move to): (.+)", line)
        if named:
            where = named.group(1).strip()
        elif line.startswith("*** "):
            where = None
        elif where and line.startswith("+"):
            written.setdefault(where, []).append(line[1:])
    return [(path, "\n".join(lines)) for path, lines in written.items()]


def _written(client: Any, event: dict[str, Any], corpus: str, path_prefix) -> str:
    said = [
        _differs(client, Path(where), text, corpus, path_prefix)
        for where, text in _edits(event.get("tool_input") or {})
    ]
    return "\n\n".join(part for part in said if part)


def _differs(client: Any, where: Path, text: str, corpus: str, path_prefix) -> str:
    from verilore.check import render_feedback

    if where.suffix.lower() not in PROSE or not text.strip():
        return ""
    checked = client.memory.check(text, corpus, path_prefix=path_prefix, unsupported=False)
    # The document that states a line is where the line gets changed.
    place = where.as_posix()
    findings = tuple(
        finding
        for finding in checked.findings
        if not any(f"/{place}".endswith(f"/{path}") for path in (finding.path, *finding.also))
    )
    said = []
    if findings:
        said.append(
            f"{where.name} differs from approved memory.\n"
            + render_feedback(replace(checked, findings=findings))
        )
    doubts = [item for item in checked.not_compared if not f"/{place}".endswith(f"/{item['path']}")]
    if doubts:
        # Too few words in common to call it wrong. The model that wrote it knows what it
        # meant, and needs only the line.
        said.append(
            f"{where.name}: read each of these against the approved line. Correct it if both "
            "are about the same thing, and leave it if they are not.\n"
            + "\n".join(
                f'- {item["quote"]}, in "{item["statement"]}" Approved: {item["claim"]}'
                for item in doubts[:DOUBTS]
            )
        )
    return "\n".join(said)


def output(event: dict[str, Any], text: str) -> str:
    """The answer in the form both clients read."""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": event.get("hook_event_name"),
                "additionalContext": text,
            }
        },
        ensure_ascii=False,
    )
