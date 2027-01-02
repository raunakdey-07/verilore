# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Rendering for the five product operations: remember, recall, explain, history, verify.

Every renderer reads the public response contract and nothing else, so what a
developer reads is exactly what the service returned -- no second projection, and
no ranking or retrieval internals in the default view.

Progressive disclosure is the rule here. `recall` prints an answer, a source and a
time, because that is what a question needs. Everything deeper -- evidence,
conflicts, supersession lineage, the receipt digest -- is one flag away, and is
printed only when asked for.
"""

from __future__ import annotations

import re

from verilore.api.models.memory import MemoryResponse

#: How much of a statement to show inline. Long enough to read, short enough that
#: a result list stays scannable.
PREVIEW = 200


def _short(value: str, limit: int = PREVIEW) -> str:
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _sentence(value: str) -> str:
    """The claim as one line, in full.

    A statement the writer wrapped over three lines is one sentence, and the
    archive keeps the writer's line breaks so the relevance gate can embed the
    line the topic is in. A terminal is not the writer's page, and the reader
    is looking at a sentence.
    """
    return " ".join(value.split())


def _time_line(response: MemoryResponse) -> str:
    """When the answer was true, and how that was decided."""
    state = response.state
    if state.snapshot:
        return f"snapshot {state.snapshot[:12]}"
    if state.valid_at:
        return f"true as of {state.valid_at:%Y-%m-%d %H:%M} UTC"
    return "true now"


def _source_line(response: MemoryResponse, claim) -> str:
    """Where the answer came from, and the id that names it.

    The claim id is on every answer, not only on ambiguous ones. It is what
    `verilore remember --supersedes` takes, and `--json` prints the canonical
    form, which deliberately excludes the retrieval diagnostics -- so without it
    here there is no way for a CLI user to get a claim id at all.
    """
    path = claim.path or "unknown"
    return f"{path} @ {claim.version_id[:12]} (claim {claim.id[:12]})"


def _near_tie(response: MemoryResponse) -> bool:
    """Whether the ranking itself could not choose, beside any line that disagrees."""
    from verilore.api.services.memory_relevance import margin_threshold

    margin = response.match_margin
    return (
        response.match_status == "ambiguous"
        and margin is not None
        and margin < margin_threshold()
        and len(response.candidates) > 1
    )


#: Said of a line that lists what a decision was chosen from.
OPTION = "(an option that was considered, not what was decided)"


def _beside(response: MemoryResponse) -> list[str]:
    """The closest lines, each with its document."""
    said_of = dict.fromkeys(getattr(response, "considered", None) or (), f"  {OPTION}")
    said_of |= dict.fromkeys(getattr(response, "decided", None) or (), "  (what it decided)")
    quoted = {line.claim_id for one in getattr(response, "moved", None) or [] for line in one.lines}
    # A document whose decision has been quoted has said what it has to say.
    led = {one.path for one in getattr(response, "moved", None) or [] if one.written}
    written = getattr(response, "written", None) or {}
    lines = []
    for line in getattr(response, "closest", None) or []:
        if line.claim_id in quoted or line.path in led or _is_in(response, line.claim):
            continue
        if line.claim_id in written:
            lines.append(f"  - {line.path} decided:")
            lines += _indented(written[line.claim_id], "      ")
            continue
        lines.append(f"  - {_sentence(line.claim)}")
        lines.append(f"      {line.path}{said_of.get(line.claim_id, '')}")
    return lines


def _indented(text: str, by: str) -> list[str]:
    return [f"{by}{line}" for line in text.splitlines()]


def _is_in(response: MemoryResponse, claim: str) -> bool:
    """Whether a line has been shown already, in a decision quoted as it stands."""
    told = " ".join(one.written for one in getattr(response, "moved", None) or [])
    return bool(told) and _plain(claim) in _plain(told)


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


#: Over the lines that stand under a decision that has just been quoted.
ELSE = "Only if that is not what was asked, the next closest approved lines:"
#: How many lines stand beside a replacement that has said what it decided.
NEARBY = 3


def _around(response: MemoryResponse) -> list[str]:
    """What else is near a question that a replacement has just answered.

    Its own background says how things were, often in the very words of the question, so
    it does not stand beside what was decided as if it were an answer too. Nor does any
    other line of that document: read by a model, a detail of it was taken for the decision.
    """
    led = {one.path for one in response.moved if one.written}
    names = {one.was.rsplit("/", 1)[-1] for one in response.moved}
    lines = []
    for claim in response.current_memories[:NEARBY]:
        old = claim.path in led or any(name in claim.claim for name in names)
        if not old and not _is_in(response, claim.claim):
            lines += [f"  - {_sentence(claim.claim)}", f"      {_source_line(response, claim)}"]
    return lines + _beside(response)


def _nothing_answers(response: MemoryResponse) -> list[str]:
    """An abstention, with the closest lines in force for the reader to judge.

    The refusal is about certainty: the line that settles it is often the nearest one,
    in words the question did not use. So the lines are shown and are not called an
    answer.
    """
    closest = getattr(response, "closest", None) or []
    if not closest:
        lines = ["No approved line is about that."]
        if response.constraints:
            lines.append(f"  {', '.join(response.constraints)}")
        lines.append(
            "\nIf your documents do say it, look at the lines Verilore read from them:\n"
            f"  verilore brief --corpus {response.corpus}"
        )
        return lines
    if any(one.lines for one in getattr(response, "moved", None) or []):
        # The document that replaced the one asked about has just been quoted.
        beside = _beside(response)
        if beside:
            beside = [ELSE, *beside, ""]
        return [*beside, "If none of these answers it, your documents do not say."]
    lines = ["No approved line clearly answers that."]
    if response.constraints:
        lines.append(f"  {', '.join(response.constraints)}")
    lines.append("\nClosest approved lines. Use one only if it does answer the question:")
    lines += _beside(response)
    lines.append("\nIf none does, your documents do not say.")
    return lines


def _led_to(response: MemoryResponse) -> list[str]:
    """Where the answer went, when the question is about a document that was replaced."""
    lines: list[str] = []
    for one in getattr(response, "moved", None) or []:
        lines.append(f"This is closest to {one.was}, which is no longer in force.")
        if one.waiting:
            lines.append(f"{one.path} is to replace it, and is still a draft: nothing says yet.")
            lines.append("")
            continue
        if one.written:
            called = f' ("{_short(one.title, 100)}")' if one.title else ""
            lines.append(f"{one.path}{called} replaced it, and says:")
            lines += [*_indented(one.written, "  "), ""]
            continue
        # What the answer below already says is not said twice.
        said = {claim.id for claim in response.current_memories}
        more = [line for line in one.lines if line.claim_id not in said]
        called = f' ("{_short(one.title, 100)}")' if one.title else ""
        lines.append(f"{one.path}{called} replaced it{', and says:' if more else '.'}")
        lines += [f"  - {_sentence(line.claim)}" for line in more]
        lines.append("")
    return lines


def _changed(response: MemoryResponse) -> list[str]:
    """What newer documents changed in the ones the answer comes from."""
    lines: list[str] = []
    for one in getattr(response, "changed_later", None) or []:
        lines.append(f"A part of {one.path} was changed later by {one.by}.")
        if one.said:
            lines.append(f'  In the words of its author: "{one.said}"')
        if one.written:
            lines.append(f"  {one.by} decided:")
            lines += _indented(one.written, "    ")
    return ["", *lines] if lines else []


def _confidence_line(response: MemoryResponse) -> list[str]:
    """How far the ranking can be acted on, and what to read if it cannot.

    A single top hit is the whole answer as far as the response is concerned, and
    that is not enough to act on. Rank 1 is wrong for 58 of the 175 answerable dev
    questions, and nothing in a lone score says so, so the confidence and the
    shortlist behind it are part of the answer rather than a debug aid.
    """
    lines: list[str] = []
    disagreements = getattr(response, "disagreements", None) or []
    if disagreements:
        answered = {claim.id: claim for claim in response.current_memories}
        lines.append("")
        lines.append("Another approved line may disagree with this answer:")
        for item in disagreements:
            if len(answered) > 1 and item.claim_id in answered:
                lines.append(f"  {_short(answered[item.claim_id].claim, 72)}")
            lines.append(f"  - {_sentence(item.other_claim)}")
            lines.append(f"      {item.other_path} ({'; '.join(item.reasons)})")
        lines.append(
            "\nNothing here says which is right. `verilore review` lists the pair; reject or\n"
            "supersede the wrong line to settle it."
        )
        if not _near_tie(response):
            return lines
    if response.match_status == "ambiguous":
        lines.append("")
        if len(response.candidates) < 2:
            # Ambiguous with one candidate means the best match is weak in
            # absolute terms, not that another claim is close to it. Saying
            # "two or more" above a list of one was a contradiction (B5), and the
            # one line is printed above already.
            lines.append(
                "This is the best match and not a certain one. Read the line before you use it."
            )
            beside = _beside(response)
            lines += ["Also close:", *beside] if beside else []
            return lines
        lines.append(
            "Two or more claims score almost the same, so the top one is not safe to "
            "act on alone. Check the quote that matches your case:"
        )
        for candidate in response.candidates:
            mark = " " if candidate.status == "CURRENT" else "?"
            # The claim id is here so `--supersedes` can name it without a JSON
            # detour, which is the whole point of printing a shortlist.
            ids = " ".join(c[:12] for c in candidate.claim_ids)
            lines.append(f"  {mark} {candidate.score:.3f}  {_short(candidate.quotes[0], 72)}")
            lines.append(f"      {candidate.path} ({candidate.status.lower()}) claim {ids}")
        beside = _beside(response)
        lines += ["Also close:", *beside] if beside else []
        lines.append(
            "\nRead the source for the one you meant, or retire the wrong one with\n"
            'verilore remember "<new fact>" --supersedes <claim-id>'
        )
    elif getattr(response, "unmatched_subparts", None):
        lines.append("")
        lines.append(
            "Partial answer: the following part(s) of the question had no matching memory:"
        )
        for part in response.unmatched_subparts:
            lines.append(f"  - {part}")
    elif response.match_margin is not None:
        lines.append("")
        lines.append("clear answer")
        beside = _beside(response)
        lines += ["\nAlso near the question:", *beside] if beside else []
    return lines


#: How each pack section is named in a sentence, singular and plural.
_SECTION_NAMES = {
    "current_memories": ("current memory", "current memories"),
    "changes": ("change", "changes"),
    "historical_memories": ("historical memory", "historical memories"),
    "conflicts": ("conflict", "conflicts"),
    "uncertain_memories": ("uncertain memory", "uncertain memories"),
}


def _truncation_note(response: MemoryResponse) -> str:
    """What a truncated pack left out, so a reader knows whether it was the answer."""
    omitted = getattr(response, "omitted_counts", None) or {}
    parts = [
        f"{count} {_SECTION_NAMES.get(field, (field, field))[count != 1]}"
        for field, count in omitted.items()
        if count
    ]
    if not parts:
        return "(truncated to fit the response budget)"
    return f"(truncated to fit the response budget: left out {', '.join(parts)})"


def render_recall(
    response: MemoryResponse, *, explain: bool = False, budget: int | None = None
) -> str:
    """The answer, its source and its time. Plus why, on request."""
    lines = []
    if response.truncated:
        lines.append(_truncation_note(response))

    current = list(response.current_memories)
    historical = list(response.historical_memories)
    conflicts = response.conflicts

    lines.extend(_led_to(response))
    if not conflicts and any(o.written for o in getattr(response, "moved", None) or []):
        near = _around(response)
        if near:
            lines += [ELSE, *near]
        elif not current:
            # The decision above is the answer, so this must not say that there is none.
            lines.append("If that is not what was asked, no approved line is about it.")
        lines += _changed(response)
        return "\n".join(lines).rstrip()
    if not current:
        if conflicts:
            # A conflict is not an absence. Two documents declaring the same key
            # give exactly this: no current claim, two disagreeing ones. Saying
            # "nothing matched" sends the reader looking for a missing document
            # when the documents are both there and disagreeing.
            lines.append(f"{len(conflicts)} key(s) have sources that disagree:")
            for conflict in conflicts:
                claims = getattr(conflict, "claims", []) or []
                lines.append(f"  {getattr(conflict, 'key', 'unknown')}:")
                for claim in claims:
                    where = getattr(claim, "path", "unknown")
                    short = str(getattr(claim, "id", ""))[:12]
                    lines.append(f"    - {_short(claim.claim)}  ({where}, {short})")
            lines.append(
                "\nNo answer is given while sources disagree. To settle it:\n"
                "  one replaced the other:  write `supersedes: <the old file>` in the newer one,\n"
                "                           or `amends:` if only some lines changed, and sync\n"
                "  one is wrong:            verilore reject --claim <id>\n"
                "  each is right somewhere: ask with --path-prefix <folder>"
            )
            return "\n".join(lines)
        lines.extend(_nothing_answers(response))
        lines.extend(_changed(response))
        return "\n".join(lines)

    for index, claim in enumerate(current, 1):
        prefix = f"{index}. " if len(current) > 1 else ""
        written = (getattr(response, "written", None) or {}).get(claim.id)
        if written:
            lines.append(f"{prefix}{claim.path} decided:")
            lines += _indented(written, "   ")
        else:
            lines.append(f"{prefix}{_sentence(claim.claim)}")
        lines.append(f"   source: {_source_line(response, claim)}")
        if claim.id in (getattr(response, "considered", None) or ()):
            lines.append(f"   note:   {OPTION[1:-1]}")
        lines.append(f"   time:   {_time_line(response)}")

    lines.extend(_changed(response))
    lines.extend(_confidence_line(response))

    if historical:
        lines.append("")
        lines.append("No longer current:")
        for claim in historical:
            lines.append(f"  - {claim.status}: {_short(claim.claim)}")

    if conflicts:
        lines.append("")
        lines.append("Sources disagree:")
        for group in conflicts:
            for claim in group.claims:
                lines.append(f"  - {_short(claim.claim)}  ({claim.path})")

    if budget is not None:
        lines.append("")
        lines.append(f"budget: {len(response.canonical_json())}/{budget} unicode characters")

    if explain:
        lines.append("")
        lines.append(render_explain(response))
    else:
        lines.append("")
        lines.append('Ask for the basis with: verilore explain "<question>"')
    return "\n".join(lines)


def render_explain(response: MemoryResponse, *, changes=None) -> str:
    """Why this answer: source, time, evidence, history, and what can be verified.

    This is the recorded provenance of the answer, not a reasoning trace. No model
    internals, prompts or ranking scores are exposed, because none of them are
    what makes the answer trustworthy.

    `changes` is passed in rather than read from `response.changes`, so a caller
    can add the change set without mutating a response whose receipt digest
    already covers it.
    """
    sections: list[str] = []
    current = list(response.current_memories)
    sections.append(_explain_answer(response, current))
    sections.append(_explain_time(response))
    sections.append(_explain_evidence(response, current))
    sections.append(_explain_history(changes if changes is not None else response.changes))
    sections.append(_explain_verification(response))
    sections.append(
        "This explains the recorded provenance and temporal basis for the memory. "
        "It does not establish that the original source was factually correct."
    )
    return "\n\n".join(section for section in sections if section)


def _explain_answer(response: MemoryResponse, current: list) -> str:
    if not current:
        return "ANSWER\n  " + "\n".join(_nothing_answers(response)).replace("\n", "\n  ")
    lines = ["ANSWER"]
    for claim in current:
        lines.append(f"  {_sentence(claim.claim)}")
        if claim.status != "CURRENT":
            lines.append(f"    status: {claim.status}")
    unmatched = getattr(response, "unmatched_subparts", None) or []
    if unmatched:
        lines.append("")
        lines.append(
            "  Partial answer: the following part(s) of the question had no matching memory:"
        )
        for part in unmatched:
            lines.append(f"    - {part}")
    return "\n".join(lines)


def _explain_time(response: MemoryResponse) -> str:
    state = response.state
    lines = ["TIME"]
    if state.as_of:
        lines.append(f"  reconstructed as of: {state.as_of:%Y-%m-%d %H:%M} UTC")
    if state.valid_at:
        lines.append(f"  answer true at:       {state.valid_at:%Y-%m-%d %H:%M} UTC")
    if state.snapshot:
        lines.append(f"  snapshot:             {state.snapshot}")
    if not any((state.as_of, state.valid_at, state.snapshot)):
        lines.append("  now (the latest recorded state)")
    return "\n".join(lines)


def _explain_evidence(response: MemoryResponse, current: list) -> str:
    if not current:
        return ""
    # Ordered by the claims, not by evidence id, so the evidence under each answer
    # reads in the same order as the answers themselves.
    by_id = {e.id: e for e in response.evidence}
    rows = [by_id[eid] for claim in current for eid in claim.evidence_ids if eid in by_id]
    if not rows:
        return ""
    lines = ["EVIDENCE"]
    for evidence in rows:
        heading = f" > {evidence.heading}" if evidence.heading else ""
        lines.append(f"  {evidence.path}{heading}")
        lines.append(f'    "{_short(evidence.text, 160)}"')
        lines.append(
            f"    characters {evidence.start_offset}-{evidence.end_offset} "
            f"of version {evidence.version_id[:12]}"
        )
    return "\n".join(lines)


def _explain_history(changes) -> str:
    """The chain that produced this answer. A truncation notice is stated, not hidden."""
    if not changes:
        return ""
    lines = ["HISTORY"]
    for change in changes:
        stamp = f"{change.observed_at:%Y-%m-%d %H:%M} UTC"
        if change.event == "TRUNCATED":
            lines.append(f"  ({change.path})")
            continue
        if not change.previous:
            # The first version of a document records memory; it does not replace
            # any. A version can carry several answered claims, so record each.
            if change.current:
                for claim in change.current:
                    lines.append(f"  {stamp}  recorded  {_sentence(claim.claim)}")
            else:
                lines.append(f"  {stamp}  recorded  {change.path}")
        elif change.memory_changed and change.current:
            if len(change.previous) == 1 and len(change.current) == 1:
                lines.append(f"  {stamp}  {_short(change.previous[0].claim)}")
                lines.append(f"             superseded by  {_sentence(change.current[0].claim)}")
            else:
                for claim in change.current:
                    lines.append(f"  {stamp}  recorded  {_sentence(claim.claim)}")
        elif change.event == "DELETED":
            lines.append(f"  {stamp}  {change.path} was deleted")
        else:
            # A document edited without changing its memory: worth seeing, but not a
            # supersession, and not dressed up as one.
            lines.append(f"  {stamp}  {change.event} {change.path} (memory unchanged)")
    return "\n".join(lines)


def _explain_verification(response: MemoryResponse) -> str:
    """What can be proved, and how. Never overstates what verification covers."""
    lines = ["VERIFICATION"]
    if not response.receipt:
        lines.append("  no receipt on this response")
        lines.append(
            '  Get one with: verilore receipt "' + (response.query or "your question") + '"'
        )
        return "\n".join(lines)
    digest = response.receipt.get("memory_pack_digest")
    count = response.receipt.get("receipt_count", 0)
    lines.append(f"  receipt available: yes ({count} receipt(s))")
    lines.append(f"  authoritative digest: {digest}")
    lines.append("  export and verify offline with:")
    lines.append(f'    verilore receipt "{response.query}" -o receipt.json')
    lines.append("    verilore verify receipt.json")
    lines.append("  Authenticity is not established without a trust anchor you pinned yourself.")
    return "\n".join(lines)


def _says_the_same(one, other) -> bool:
    """Whether a new version of a file carried this line over as it was."""
    fields = ("claim", "value", "valid_from", "valid_until", "info_state")
    return all(getattr(one, name, None) == getattr(other, name, None) for name in fields)


def _turned(previous, current) -> list:
    """The lines an edit kept but gave another status, such as approved to draft."""
    before = {claim.claim: claim.info_state for claim in previous}
    return [c for c in current if before.get(c.claim, c.info_state) != c.info_state]


def _removed(change, claims) -> list[tuple[str, str]]:
    """The claims this change took out of its document, each with the reason.

    A deleted file and a line that left its file are both removals. An edit that
    kept the line, under a new version, is not one.
    """
    if change.event == "DELETED":
        return [(claim.claim, f"{change.path} was deleted") for claim in claims]
    kept = {claim.claim for claim in change.current}
    replaced = {claim.supersedes_id for claim in change.current}
    return [
        (claim.claim, f"{change.path} no longer says it")
        for claim in claims
        if claim.claim not in kept and claim.id not in replaced
    ]


def _matched_ids(response) -> set[str]:
    """Every claim the question matched, both sides of a disagreement included."""
    groups = ("current_memories", "historical_memories", "uncertain_memories")
    matched = [claim for name in groups for claim in getattr(response, name, None) or []]
    for conflict in getattr(response, "conflicts", None) or []:
        matched.extend(conflict.claims)
    return {claim.id for claim in matched}


def _in_force(changes, response=None) -> list:
    """The claims the chain ends on: the last one, or every side of a disagreement.

    The last version in the timeline is not always the one holding the claim
    that ended the chain, and a version can hold several claims. What the
    reader is told is current has to be a claim the archive still holds live,
    because a superseded claim printed under "current now" states the opposite
    of what the archive knows. A claim whose file was deleted, whose line left the
    file, or which became a draft is no more current than a replaced one.
    """
    from verilore.api.services.markdown_claims import UNSEARCHABLE_STATES

    relevant_ids = None
    if response is not None:
        relevant_ids = _matched_ids(response)
    timeline = []
    for change in changes:
        timeline.extend(change.previous)
        timeline.extend(change.current)
    if relevant_ids:
        timeline = [claim for claim in timeline if claim.id in relevant_ids]
    # The archive has already decided which claims are live: its last version of the
    # document holds them, nothing replaced them, and their dates include today. A
    # draft or a rejected line is withheld from every read, so it is not in force.
    live = [
        claim
        for claim in timeline
        if claim.status in ("CURRENT", "CONFLICTING")
        and claim.info_state not in UNSEARCHABLE_STATES
    ]
    if not live or live[-1].status != "CONFLICTING":
        return live[-1:]
    sides = {claim.claim: claim for claim in live if claim.status == "CONFLICTING"}
    return list(sides.values())


def _never_in_force(claim) -> str:
    """What a recorded line was, when it was not approved: "(draft, notes/call.md)".

    Without it a proposal and an archived policy read like values that once held.
    """
    state = getattr(claim, "info_state", None)
    if state in (None, "approved"):
        return ""
    return f"  ({state}, {getattr(claim, 'path', 'unknown')})"


def render_history(response: MemoryResponse) -> str:
    """The supersession chain, oldest first, as a readable progression.

    Reads the version graph directly rather than the query's current selection, so
    the last line of the chain is the last line of the archive -- not whichever
    claim happened to match the question most strongly.
    """
    changes = list(response.changes)
    if not changes:
        return "No recorded history for that memory."

    # Only the claims on the matched lineage belong in this timeline. A version
    # can carry several claims, and without this filter an unrelated sibling
    # claim that happens to sit at ordinal 0 of the superseding document is
    # printed as the transition for the claim the question actually named.
    relevant_ids = None
    if response is not None:
        relevant_ids = _matched_ids(response)
    if not relevant_ids:
        relevant_ids = None

    lines = []
    for change in changes:
        previous = (
            [claim for claim in change.previous if relevant_ids is None or claim.id in relevant_ids]
            if getattr(change, "previous", None)
            else []
        )
        current = (
            [claim for claim in change.current if relevant_ids is None or claim.id in relevant_ids]
            if getattr(change, "current", None)
            else []
        )
        if not previous and not current:
            continue
        stamp = f"{change.observed_at:%Y-%m-%d %H:%M} UTC"
        removed = _removed(change, previous)
        if not previous:
            for claim in current:
                lines.append(f"{stamp}  recorded  {_sentence(claim.claim)}{_never_in_force(claim)}")
            if not current:
                lines.append(f"{stamp}  recorded  {change.path}")
        elif change.memory_changed and current:
            by_id = {claim.id: claim for claim in previous}
            for claim in current:
                target = by_id.get(getattr(claim, "supersedes_id", None))
                if target is None and len(previous) == 1 and len(current) == 1:
                    target = previous[0]
                if target is not None and _says_the_same(target, claim):
                    # Another line of the file changed. This one replaced nothing.
                    continue
                if target is not None:
                    lines.append(f"{stamp}  {_sentence(target.claim)}")
                    lines.append(f"            superseded by  {_sentence(claim.claim)}")
                else:
                    lines.append(
                        f"{stamp}  recorded  {_sentence(claim.claim)}{_never_in_force(claim)}"
                    )
        elif turned := _turned(previous, current):
            for claim in turned:
                lines.append(f"{stamp}  now {claim.info_state}  {_sentence(claim.claim)}")
        elif not removed:
            lines.append(f"{stamp}  {change.event} {change.path} (memory unchanged)")
        for claim, reason in removed:
            lines.append(f"{stamp}  removed  {_sentence(claim)}")
            lines.append(f"            because {reason}")

    ends = _in_force(changes, response)
    lines.append("")
    if len(ends) > 1:
        lines.append("current now: the sources disagree")
        lines.extend(f"  {_sentence(claim.claim)}  ({claim.path})" for claim in ends)
    else:
        lines.append(f"current now: {_sentence(ends[0].claim) if ends else 'nothing in force'}")
    return "\n".join(lines)


def render_remember(result: dict, *, corpus: str) -> str:
    """Confirm what was written, be explicit when nothing was, and name near-misses."""
    event = result.get("event", "NEW")
    if event == "UNCHANGED":
        return "\n".join(
            [
                "Already remembered. Nothing changed, so no new version was recorded.",
                f"  version: {result.get('version_id', '')[:12]}",
                f"  corpus:  {corpus}",
            ]
        )
    lines = [
        "Remembered.",
        f"  version: {result.get('version_id', '')[:12]} ({event.lower()})",
        f"  corpus:  {corpus}",
        f"  path:    {result.get('path', '')}",
    ]
    related = result.get("related_active_claims") or []
    if related:
        # The archive cannot tell whether one of these contradicts the new claim or
        # should have been replaced by it. Saying so is more useful than picking.
        lines.append("")
        lines.append(f"{len(related)} live claim(s) already read like this one:")
        for item in related:
            lines.append(f"  {item['score']:.2f}  {_short(item['claim'], 88)}")
            lines.append(f"      claim {item['claim_id'][:12]} on key {item['key']}")
        lines.append(
            "\nIf one of them is now wrong, record the replacement with "
            "`--supersedes <claim-id>`."
        )
    return "\n".join(lines)
