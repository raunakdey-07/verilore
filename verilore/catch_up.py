# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""What an agent that is already at work has to be told: the lines it has not seen, and
the ones it has seen that no longer hold.

A brief is for one request. An agent's session lasts hours, and it remembers what it was
told at the start. When the refund window changes at noon, the morning's "30 days" is
still in its context and nothing says so. `catch_up` takes the lines a session has been
shown and answers with the difference.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from verilore.brief import _expired, _get, _one_line, _scores, is_rule, ranked_by, render_brief

#: How many lines are withdrawn at a time. The rest are said with the next request, so
#: that a rewritten handbook does not fill an agent's context.
WITHDRAWN = 20


@dataclass(frozen=True)
class CatchUp:
    #: What to add to the agent's context. Empty when there is nothing to say.
    text: str = ""
    #: The lines `text` carries, to be passed as `known` next time.
    lines: tuple[str, ...] = ()
    #: The lines of `known` that `text` withdraws. Any it left for later stay in `known`.
    gone: tuple[str, ...] = ()


def catch_up(
    current: Any,
    *,
    known: Iterable[str] = (),
    task: str | None = None,
    path_prefix: str | list[str] | None = None,
    max_tokens: int = 2000,
    changes_only: bool = False,
) -> CatchUp:
    """The difference between `known` and approved memory, for one task or for a start.

    `current` is a `current` response. With no `task` it is everything in force, when that
    fits, and otherwise only the rules that hold for any task: the rest comes with the
    request it is about. With a `task` it is the lines about it that `known` lacks. With
    `changes_only` it is only what stopped holding, for a session that is picked up again.
    """
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    known = list(dict.fromkeys(_one_line(line) for line in known))
    seen = set(known)
    claims = [
        claim
        for claim in _get(current, "current_memories", []) or []
        if not _expired(claim, now) and _one_line(_get(claim, "claim", ""))
    ]
    groups = _get(current, "conflicts", []) or []
    in_force = {_one_line(_get(claim, "claim")) for claim in claims}
    # Both sides of a disagreement are still approved.
    in_force |= {
        _one_line(_get(claim, "claim")) for group in groups for claim in _get(group, "claims", [])
    }
    gone = [line for line in known if line not in in_force]
    waiting = max(0, len(gone) - WITHDRAWN)
    if waiting:
        if task:
            about = _scores(task, [{"sentence": x, "heading": None, "paths": [""]} for x in gone])
            gone = [x for _, x in sorted(zip(about, gone), key=lambda one: -one[0])]
        gone = gone[:WITHDRAWN]
    fresh = [claim for claim in claims if _one_line(_get(claim, "claim")) not in seen]

    headings: dict[str, str] = {}
    for evidence in _get(current, "evidence", []) or []:
        if _get(evidence, "heading"):
            headings.setdefault(str(_get(evidence, "claim_id")), str(_get(evidence, "heading")))

    # What the archive knows to have replaced a line, where the response says so.
    recorded = {
        _one_line(_get(one, "was", "")): str(_get(one, "now_id", ""))
        for one in _get(current, "replaced", []) or []
    }
    changed, replacing = _changed(gone, fresh, recorded)
    if waiting:
        changed += f"\n{waiting} more no longer hold. They are named with the next request."
    fresh = [claim for claim in fresh if id(claim) not in replacing]
    if changes_only:
        fresh, groups = [], []

    def rendered(chosen: list[Any], groups: list[Any]):
        response = {
            "corpus": _get(current, "corpus", ""),
            "current_memories": chosen,
            "evidence": _get(current, "evidence", []) or [],
            "conflicts": groups,
            "likeness": _get(current, "likeness", None),
        }
        return render_brief(response, path_prefix=path_prefix, max_tokens=max_tokens, task=task)

    note = ""
    if task:
        entries = [
            {
                "sentence": _one_line(_get(claim, "claim")),
                "heading": headings.get(str(_get(claim, "id"))),
                "paths": [str(_get(claim, "path", ""))],
                "ids": [str(_get(claim, "id"))],
            }
            for claim in fresh
        ]
        ranked = ranked_by(task, entries, _get(current, "likeness", None))
        fresh = [claim for claim, (about, _score) in zip(fresh, ranked) if about]
        groups = []
    brief = rendered(fresh, groups) if fresh or groups else None
    if brief is not None and not task and brief.omitted:
        rules = [
            claim
            for claim in fresh
            if is_rule(_one_line(_get(claim, "claim")), headings.get(str(_get(claim, "id"))))
        ]
        brief = rendered(rules, groups) if rules or groups else None
        note = (
            f"{len(fresh) - len(rules)} more approved lines are not shown. Those about a "
            "request come with it."
        )
    parts = [part for part in (changed, brief.text if brief is not None else "", note) if part]
    kept = set(brief.claim_ids) if brief is not None else set()
    shown = [_one_line(_get(claim, "claim")) for claim in fresh if str(_get(claim, "id")) in kept]
    return CatchUp(
        text="\n\n".join(parts),
        lines=tuple(dict.fromkeys([*replacing.values(), *shown])),
        gone=tuple(gone),
    )


def _changed(
    gone: list[str], fresh: list[Any], recorded: dict[str, str]
) -> tuple[str, dict[int, str]]:
    """The lines that stopped holding, each with the one that took its place."""
    from verilore.api.services.replacements import pair_lines
    from verilore.review import _terms

    if not gone:
        return "", {}
    words = [_terms(line) for line in gone]
    near = [
        claim
        for claim in fresh
        if any(
            len(_terms(_one_line(_get(claim, "claim"))) & bag) >= min(2, len(bag)) for bag in words
        )
    ]
    pairs = pair_lines([_one_line(_get(claim, "claim")) for claim in near], gone)
    now = {old: near[new] for new, old in pairs.items()}
    by_id = {str(_get(claim, "id")): claim for claim in fresh}
    now |= {at: by_id[recorded[x]] for at, x in enumerate(gone) if recorded.get(x) in by_id}
    lines = ["These lines were given earlier in this session and are no longer in force:"]
    replacing: dict[int, str] = {}
    for at, line in enumerate(gone):
        lines.append(f"- {line}")
        if at in now:
            text = _one_line(_get(now[at], "claim"))
            replacing[id(now[at])] = text
            lines.append(f"  Now: {text} [{_get(now[at], 'path', '')}]")
    return "\n".join(lines), replacing
