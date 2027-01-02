"""Question relevance over immutable claims; scores never establish authority.

Uses the configured sentence-transformer, not live chunk embeddings (which vanish
on deletion). Vectors are transient: no persistence contract or ingestion changes.
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol, Sequence

from verilore.api.models.memory import ChangedLater, Closest, MemoryRequest, MemoryResponse, Moved
from verilore.words import mostly_another_script, words
from verilore.api.services.as_written import ROOM, decision, said_of
from verilore.api.services.read_cache import once

logger = logging.getLogger("verilore.ops")


class ClaimEmbedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True)
class RankedClaim:
    id: str
    score: float


def tokens(text: str) -> set[str]:
    return set(words(text))


def rank_claims(
    full: MemoryResponse, question: str, embedder: ClaimEmbedder, strategy: str = "embedding"
) -> list[RankedClaim]:
    """Rank archived claim representations; return IDs, never reinterpret status.

    Hybrid uses the existing retrieval service's reciprocal rank fusion constant.
    Lexical is token overlap, with the original AND lookup measured separately.
    """
    from verilore.api.services.memory_public import _claims

    claims = {c.id: c for c in _claims(full)}
    ids = sorted(claims)
    if not ids:
        return []
    texts = [f"{claims[c].claim} {claims[c].key} {claims[c].path}" for c in ids]
    query_tokens = tokens(question)
    lexical = {
        cid: len(query_tokens & tokens(text)) / max(1, len(query_tokens))
        for cid, text in zip(ids, texts)
    }
    if strategy == "lexical":
        scores = lexical
    else:
        vectors = embedder.embed([question] + texts)
        semantic = {
            cid: sum(a * b for a, b in zip(vectors[0], vector))
            for cid, vector in zip(ids, vectors[1:])
        }
        if strategy == "embedding":
            scores = semantic
        elif strategy == "hybrid":
            scores = dict.fromkeys(ids, 0.0)
            for ranking in (lexical, semantic):
                for rank, cid in enumerate(sorted(ids, key=lambda c: (-ranking[c], c)), 1):
                    scores[cid] += 1 / (60 + rank)
        else:
            raise ValueError("Unknown memory ranking strategy")
    return [RankedClaim(cid, scores[cid]) for cid in sorted(ids, key=lambda c: (-scores[c], c))]


@dataclass(frozen=True)
class QueryIntent:
    name: str
    as_of: datetime | None = None


def interpret(request: MemoryRequest) -> QueryIntent:
    """Structured selectors win. Date-only questions mean midnight UTC observed time.

    Relative phrases select history, not invented valid dates. Stage labels need
    an explicit as_of/snapshot selector from the caller's own stage mapping.
    """
    from verilore.api.services.memory_public import MemoryError

    question = request.query.casefold()
    if not question:
        raise MemoryError("invalid_query", "A nonempty question is required", 422)
    cutoff = request.as_of
    explicit_time = request.as_of is not None or request.snapshot_id is not None
    if not explicit_time:
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question)
        if len(dates) > 1:
            raise MemoryError("invalid_timestamp", "Use one explicit as_of timestamp", 422)
        if dates:
            try:
                cutoff = datetime.fromisoformat(dates[0]).replace(tzinfo=timezone.utc)
            except ValueError as exc:
                raise MemoryError("invalid_timestamp", "Invalid question date", 422) from exc
        elif re.search(
            r"(?:^|\b(?:in|at|during|before|after)\s+(?:the\s+)?)stage\s+[a-z]\b", question
        ):
            # "Stage B" names a moment only the caller can date. "Stage the release" and
            # "stage 2 of onboarding" are what the question is about.
            raise MemoryError("invalid_timestamp", "Stage names require as_of or snapshot_id", 422)
    if request.intent != "auto":
        name = request.intent
    elif cutoff or request.snapshot_id:
        name = "temporal"
    elif re.search(r"\b(conflict\w*|disagree\w*|contradict\w*)\b", question):
        name = "conflict"
    elif re.search(r"\b(evidence|provenance|source|sources|quote)\b", question):
        name = "provenance"
    elif re.search(r"\b(changed?|replaced?|supersed\w*)\b", question):
        name = "change"
    elif re.search(r"\b(now|currently|current)\b", question):
        name = "current"
    elif re.search(
        r"\b(before|after|previous(ly)?|former(ly)?|used to|histor(y|ical|ies)|"
        r"history|earlier|old(er)?|prior)\b",
        question,
    ):
        name = "historical"
    else:
        name = "current"
    if name == "temporal" and cutoff is None and request.snapshot_id is None:
        raise MemoryError(
            "invalid_timestamp", "Temporal questions require as_of or snapshot_id", 422
        )
    return QueryIntent(name, cutoff)


#: How many lines a question puts in front of a reader, the answer included, and how many
#: of them may come from one document.
SHOWN_LINES = 5
LINES_OF_ONE_DOCUMENT = 2


def nearest(
    full: MemoryResponse,
    request: MemoryRequest,
    scored: dict[str, float],
    *,
    beside: MemoryResponse | None = None,
) -> list[Closest]:
    """The lines in force that came nearest to a question nothing clearly answers.

    An abstention that says only "nothing matched" leaves the reader, and the model
    reading for them, no better off than before, when the line that settles it is often
    the first one below the gate. Three lines are few enough to read and say which.
    Only lines that `brief` would print are here: approved, in force and undisputed.

    `beside` is an answer that is not certain. The lines it already shows are left out,
    and there are fewer, so that the two together are what an abstention would show.
    """
    from verilore.api.services.memory_public import _in_scope, _prefixes
    from verilore.api.services.markdown_claims import is_own_status
    from verilore.api.services.memory_relevance import CANDIDATE_FLOOR

    shown = set()
    if beside is not None:
        shown = {claim.claim for claim in beside.current_memories}
        shown |= {quote for one in beside.candidates for quote in one.quotes}
        documents = Counter(claim.path for claim in beside.current_memories)
    else:
        documents = Counter()
    room = max(0, SHOWN_LINES - len(shown))
    found: dict[str, Closest] = {}
    about_status = "status" in request.query.casefold()
    for claim in full.current_memories:
        if claim.claim in shown or (not about_status and is_own_status(claim.claim)):
            continue
        score = scored.get(claim.key, 0.0)
        if score < CANDIDATE_FLOOR or claim.status != "CURRENT":
            continue
        if request.path and claim.path != request.path:
            continue
        if request.path_prefix is not None and not _in_scope(claim.path, _prefixes(request)):
            continue
        found.setdefault(
            claim.claim,
            Closest(claim_id=claim.id, claim=claim.claim, path=claim.path, score=round(score, 6)),
        )
    # A document that is about the subject has many lines near the question. Two of them
    # say so; the third is worth less than the first line of another document.
    kept: list[Closest] = []
    for one in sorted(found.values(), key=lambda c: (-c.score, c.path, c.claim)):
        if len(kept) == room:
            break
        if documents[one.path] < LINES_OF_ONE_DOCUMENT:
            documents[one.path] += 1
            kept.append(one)
    return kept


#: "[0007: One owner](0007-one-owner.md)", a row of an index.
_NAMES_A_FILE = re.compile(r"\(\s*<?(?:\./)?(?P<path>[^()<>\s#]+\.md)[^()]*\)")


def _called(full: MemoryResponse, question: str) -> str | None:
    """The document in force whose title the question is, give or take a word."""
    from verilore.api.services.memory_relevance import terms

    asked = terms(question)
    if len(asked) < 2:
        return None
    in_force = {claim.path for claim in full.current_memories}
    best, found = 0.0, None
    for path, title in sorted(full.titles.items()):
        if path in in_force:
            said = {word for word in terms(title) if not word.isdigit()} - {"adr", "rfc"}
            alike = len(asked & said) / len(asked | said) if said else 0.0
            if alike > best:
                best, found = alike, path
    return found if best >= 0.75 else None


def say_what_was_decided(
    full: MemoryResponse,
    request: MemoryRequest,
    result: MemoryResponse,
    scored: dict[str, float],
) -> None:
    """Put what a record decided beside an answer that comes from the rest of it.

    Asked about a decision in the words of its title, the nearest line is as often its
    context or its consequences: "The tool ships as a 90 MB bundle", in a record that decided
    to end that. The first line of its Decision joins them.
    """
    from verilore.api.services.markdown_claims import is_decided_heading

    shown = [(c.path, c.id, c.claim) for c in result.current_memories]
    shown += [(line.path, line.claim_id, line.claim) for line in result.closest]
    if not shown:
        return
    path, _id, claim = shown[0]
    named = _NAMES_A_FILE.search(claim)
    called = _called(full, request.query)
    if called:
        path = called
    elif named:
        # The row of an index leads to the record it is about.
        folder = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
        path = folder + named["path"]
    headings = {one.claim_id: one.heading for one in full.evidence if one.path == path}
    if not any(map(is_decided_heading, headings.values())):
        return
    held = [c for c in full.current_memories if c.path == path and c.status == "CURRENT"]
    first = next(iter(_what_it_decided(held, full, {c.id: 0.0 for c in held})), None)
    if first is None or not is_decided_heading(headings.get(first.id)):
        return
    if any(first.id == one for _path, one, _claim in shown):
        result.decided = [first.id]
        return
    line = Closest(
        claim_id=first.id,
        claim=first.claim,
        path=first.path,
        score=round(max(0.0, scored.get(first.key, 0.0)), 6),
    )
    room = max(1, SHOWN_LINES - len(result.current_memories))
    result.closest = [line, *result.closest][:room]
    result.decided = [line.claim_id]


def adjudicate(
    full: MemoryResponse,
    result: MemoryResponse,
    scored: dict[str, float],
    policy,
    *,
    dated: bool = False,
    ranked: dict[str, float] | None = None,
    parts=None,
    topics=None,
    topic_winners=None,
    key_parts=None,
    subparts=None,
    part_winners=None,
    subpart_winners=None,
    by_likeness: Sequence[str] = (),
    **kwargs,
) -> None:
    """Say how far the ranking can be trusted, and carry the near-misses with it.

    A response that returns only its top hit cannot be acted on when that hit is
    wrong, and it cannot be detected as wrong either. On the 175 answerable dev
    questions, rank 1 is right for 116 and wrong for 59, and the median
    `score_1 - score_2` of a wrong rank 1 is 0.046 against 0.095 for a right one --
    overlapping distributions, so no single score separates them.

    So the answer carries its own confidence and the three best claims behind it,
    each with the exact quote that backs it. `ambiguous` is not a refusal: it says
    the ranking cannot choose on its own, and hands over what it would need to.

    Three states, in the order they are decided:

    `abstained`   nothing cleared the floor. Nothing to adjudicate, so nothing is
                  listed. An abstention that advertised sixty weak candidates
                  would be describing the corpus, not the answer.
    `ambiguous`   rank 1 is near the floor, or a competitor carrying a *different*
                  value came within the margin of it.
    `confident`   otherwise.

    The second ambiguous condition compares canonical values, not claim ids. Two
    claims holding the same value are interchangeable, so a near-tie between them
    needs no adjudication and does not earn the warning.

    The margin and the scores in the candidate list are on one scale. The CLI
    prints a candidate's score beside the banner that calls it a near-tie, and a
    margin measured on a different scale than the score beside it is a
    contradiction the reader can see: it said "two claims score almost the same"
    beside 0.755 and 0.556, a gap of 0.199, because the margin was the
    raw-cosine difference and the scores were the coverage-adjusted ones. The
    scale the candidate list shows is the scale the margin measures. The
    absolute floor checks stay on the raw cosine, because they ask whether a
    claim is strong enough at all, and the coverage weight can carry a score
    above 1, which no floor can be compared against.

    `dated` says the question names a time. It switches off the one thing this
    function knows that the scorer does not: with no time constraint in the
    question, a claim scoped to an interval is not the standing answer. See
    `memory_relevance.authority_order` for what that is worth, and for why it is
    the only such rule that measured better than doing nothing.
    """
    from verilore.api.models.memory import Candidate
    from verilore.api.services.memory_relevance import (
        CANDIDATE_FLOOR,
        CANDIDATE_LIMIT,
        authority_order,
        margin_threshold,
        near_floor,
        terms as _relevance_terms,
    )
    from verilore.api.services.memory_public import _claims

    result.match_status = "abstained"
    result.match_margin = None
    result.candidates = []
    result.unmatched_subparts = []
    if not scored or not _claims(result):
        # A compound query that returned nothing left every sub-part
        # unanswered; record them so the caller can see which parts had no
        # evidence rather than only an undifferentiated abstention.
        parts_for_absence = parts if parts is not None else topics
        if parts_for_absence is not None:
            parts_list_for_absence = list(parts_for_absence)
            if len(parts_list_for_absence) > 1:
                result.unmatched_subparts = [
                    str(p).strip().rstrip("?").strip() for p in parts_list_for_absence
                ]
        return

    from verilore.api.services.memory import _canonical

    # Normalize multi-part inputs. `parts` may arrive under several names; collapse
    # them so the compound-query rule below has one list to test.
    if parts is None:
        parts = topics
    if parts is None:
        parts = kwargs.get("parts", kwargs.get("topics", kwargs.get("subparts")))
    if topic_winners is None:
        topic_winners = subpart_winners if subpart_winners is not None else part_winners
    if topic_winners is None:
        topic_winners = kwargs.get(
            "topic_winners", kwargs.get("subpart_winners", kwargs.get("part_winners"))
        )
    if key_parts is None:
        key_parts = kwargs.get("key_parts", kwargs.get("part_of", kwargs.get("subpart_map")))
    parts_list = list(parts) if parts is not None else []
    if topic_winners is not None and not isinstance(topic_winners, (list, tuple)):
        topic_winners = [topic_winners]
    multi_part = len(parts_list) > 1

    # The margin and the scores the candidate list displays have to be on one
    # scale, or the CLI contradicts itself in front of the reader. It printed
    # "two claims score almost the same" beside 0.755 and 0.556 -- a gap of
    # 0.199 -- because the margin was the raw-cosine difference (0.032) while
    # the scores beside it were the coverage-adjusted ones.
    #
    # `ranked` is the ordering score: how alike a claim is, and how much of the
    # question it answers. That is the scale the candidate list shows, so it is
    # the scale the margin measures. The absolute floor checks below stay on the
    # raw cosine, because they ask whether a claim is strong enough at all and
    # the coverage weight can carry a score above 1, which no floor can be
    # compared against.
    order = ranked if ranked is not None else scored
    ordered = sorted(order.items(), key=lambda item: (-item[1], item[0]))
    # The shortlist is what the response returned, in score order -- not the top
    # of the whole ranking. Two things follow from that, and both were wrong
    # before.
    #
    # A key the caller cannot see is not a competitor it can adjudicate
    # against, so a key that is not in the response is not listed -- unless it
    # is the competitor that decides the verdict, in which case it is listed too.
    # A near-tie the reader is not shown is a near-tie they cannot adjudicate.
    #
    # A key the caller CAN see, but that the global ranking put outside the top
    # three, is a competitor the margin has to describe. Taking the global top
    # three first and then filtering it to the response produced a shortlist of
    # one for a response of three, and a margin of `score - 0.0` -- a number
    # that reads like a decisive win over a field that was never in the
    # ranking.
    returned = {c.key for c in _claims(result)}
    shortlist = [entry for entry in ordered if entry[0] in returned][:CANDIDATE_LIMIT]
    # Only claims the response can actually vouch for. A candidate the caller
    # cannot check the source of is worse than no candidate.
    live = {key: [c for c in _claims(result) if c.key == key] for key, _score in shortlist}
    # `vouchable` is the shortlist the response can back up. Every key in it is
    # in the response by construction, so it is the shortlist itself.
    vouchable = list(shortlist)
    if not vouchable:
        return
    quotes = {e.id: e.text for e in full.evidence}
    # The live claims the archive holds for each key, so a competitor the
    # response did not carry can still be listed with its quote and its source.
    # A key whose claims are all superseded is not a competitor: it is history,
    # and the margin measures the field the answer beat, not the field it
    # replaced.
    held: dict[str, list] = {}
    for claim in full.current_memories:
        held.setdefault(claim.key, []).append(claim)

    def _candidate(key, score, claims) -> Candidate:
        seen: list[str] = []
        for claim in sorted(claims, key=lambda c: c.id):
            for eid in claim.evidence_ids:
                text = quotes.get(eid)
                if text and text not in seen:
                    seen.append(text)
        return Candidate(
            key=key,
            # Six places, because a score printed at full precision implies a
            # discrimination the scorer does not have.
            score=round(min(1.0, max(0.0, float(score))), 6),
            status=claims[0].status,
            value=claims[0].value,
            claim_ids=sorted(c.id for c in claims),
            version_ids=sorted({c.version_id for c in claims}),
            path=claims[0].path,
            quotes=seen[:3],
        )

    # Which one the caller reads first, and which pair the margin describes, are
    # two different questions. `authority_order` may put a lower-scoring claim
    # first, so the margin below is taken from the score order of `vouchable`,
    # never from the order the candidates are listed in. A near-tie that has been
    # re-ordered by scope is still a near-tie, and reporting it as `confident`
    # would launder the scorer's uncertainty into a confident-sounding number.
    listed = authority_order(vouchable, live, dated=dated, band=margin_threshold())
    candidates: list[Candidate] = []
    for key, score in listed:
        claims = live.get(key) or []
        if not claims:
            continue
        candidates.append(_candidate(key, score, claims))
    if not candidates:
        return

    # The runner-up the margin measures against.
    #
    # With two claims in the response, the runner-up is the second of them: a
    # competitor the caller can see.
    #
    # With one, it is the best of the claims the answer actually beat -- the
    # next one down the ranking. A response of one scored `score - 0.0` against
    # nobody and reported itself a decisive win over a field that was never in
    # the ranking. The ranking is the field, and the ranking is what the caller
    # is being asked to adjudicate against.
    leader_key, leader_score = vouchable[0]
    leader_at = next((index for index, entry in enumerate(ordered) if entry[0] == leader_key), 0)
    # The field the answer beat. The claims above the leader lost the relative
    # band and were never in the response, so they are not what the answer was
    # chosen over.
    beaten = ordered[leader_at + 1 :]
    if len(vouchable) > 1:
        runner_score = vouchable[1][1]
    elif beaten:
        runner_score = beaten[0][1]
    else:
        runner_score = 0.0
    margin = leader_score - runner_score
    result.match_margin = round(margin, 6)

    # The absolute strength of the leader, on the scale the floors were measured
    # on: the raw cosine.
    best = max((scored.get(key, value) for key, value in vouchable), default=0.0)

    if best < CANDIDATE_FLOOR:
        # Nothing this far above nothing is a near-tie. Reporting one would be
        # noise dressed as caution.
        result.match_status = "confident"
        result.candidates = candidates
        return
    if best < max(policy.minimum, 0.0) + near_floor() or leader_key in by_likeness:
        # Weak in absolute terms, whatever beat it, or close to the question without a
        # word in common. Either may be the answer, and a reader can tell at a glance.
        result.match_status = "ambiguous"
        result.candidates = candidates
        return
    # Build a sub-part map for compound queries, so complementary winners are
    # not mistaken for a near-tie.
    part_of: dict[str, int] = {}
    if isinstance(key_parts, dict):
        for key, value in key_parts.items():
            part_of[key] = value[0] if isinstance(value, (list, tuple)) and value else value
    elif topic_winners is not None:
        for index, winner in enumerate(topic_winners):
            if winner is not None:
                part_of[winner] = index
    if multi_part and not part_of and all(isinstance(part, str) for part in parts_list):
        for candidate in candidates:
            best_index = None
            best_overlap = -1
            for index, part in enumerate(parts_list):
                overlap = len(
                    _relevance_terms(part) & _relevance_terms(f"{candidate.key} {candidate.value}")
                )
                if overlap > best_overlap:
                    best_overlap = overlap
                    best_index = index
            if best_index is not None:
                part_of[candidate.key] = best_index
    if multi_part and not part_of:
        for index, candidate in enumerate(candidates):
            part_of[candidate.key] = index

    if multi_part:
        # Rivals are listed only when they decide a verdict, same as the
        # single-part path. The ambiguity test itself is per sub-part.
        rivals: list[Candidate] = []
        shown = {c.key for c in candidates}
        for key, score in beaten:
            if len(candidates) + len(rivals) >= CANDIDATE_LIMIT:
                break
            if key in shown:
                continue
            claims = held.get(key) or []
            if not claims:
                continue
            rivals.append(_candidate(key, score, claims))
            shown.add(key)
        for rival in rivals:
            if rival.key in part_of:
                continue
            if all(isinstance(part, str) for part in parts_list):
                best_index = None
                best_overlap = -1
                for index, part in enumerate(parts_list):
                    overlap = len(
                        _relevance_terms(part) & _relevance_terms(f"{rival.key} {rival.value}")
                    )
                    if overlap > best_overlap:
                        best_overlap = overlap
                        best_index = index
                if best_index is not None and best_overlap > 0:
                    part_of[rival.key] = best_index
            else:
                part_of[rival.key] = len(part_of)
        # A near-tie only counts when the two claims compete for the *same*
        # sub-part. Complementary winners of different sub-parts are not a tie.
        from collections import defaultdict

        groups: dict[int, list[Candidate]] = defaultdict(list)
        for candidate in list(candidates) + rivals:
            index = part_of.get(candidate.key)
            if index is None:
                continue
            groups[index].append(candidate)
        # Which sub-parts of a compound query had no supporting evidence.
        # A topic winner of None means relevance found no accepted claim for
        # that sub-part, so it is explicitly reported as unmatched instead of
        # being folded into an unqualified "clear answer".
        if topic_winners is not None:
            tw = list(topic_winners)
            unmatched_indices = [
                index for index in range(len(parts_list)) if index >= len(tw) or tw[index] is None
            ]
        else:
            matched_indices = set(groups.keys())
            unmatched_indices = [
                index for index in range(len(parts_list)) if index not in matched_indices
            ]
        result.unmatched_subparts = [
            str(parts_list[index]).strip().rstrip("?").strip() for index in unmatched_indices
        ]

        ambiguous = False
        for group in groups.values():
            if len(group) < 2:
                continue
            ordered_group = sorted(group, key=lambda item: -order.get(item.key, 0.0))
            gap = order.get(ordered_group[0].key, 0.0) - order.get(ordered_group[1].key, 0.0)
            if gap < margin_threshold() and _canonical(ordered_group[0].value) != _canonical(
                ordered_group[1].value
            ):
                ambiguous = True
                break
        if ambiguous:
            result.match_status = "ambiguous"
            result.candidates = candidates + rivals
            return
        result.match_status = "confident"
        result.candidates = candidates
        return

    if margin < margin_threshold():
        # The competitors that decide the verdict have to be visible. If the
        # response carried one claim and the ranking found a near-tie with
        # another, the reader is asked to adjudicate between two claims, so
        # both are listed -- up to the shortlist limit.
        rivals: list[Candidate] = []
        shown = {c.key for c in candidates}
        for key, score in beaten:
            if len(candidates) + len(rivals) >= CANDIDATE_LIMIT:
                break
            if key in shown:
                continue
            claims = held.get(key) or []
            if not claims:
                continue
            rivals.append(_candidate(key, score, claims))
            shown.add(key)
        top_value = _canonical(candidates[0].value)
        for candidate in candidates[1:] + rivals:
            # Two claims holding the same value are interchangeable, so a near-tie
            # between them needs no adjudication and does not earn the warning.
            if _canonical(candidate.value) == top_value:
                continue
            result.match_status = "ambiguous"
            result.candidates = candidates + rivals
            return
    result.match_status = "confident"
    result.candidates = candidates


def _grouped(claims) -> dict[str, list]:
    out: dict[str, list] = {}
    for claim in claims:
        out.setdefault(claim.key, []).append(claim)
    return out


def note_disagreements(
    full: MemoryResponse, result: MemoryResponse, derived: dict | None = None
) -> None:
    """Name the approved lines that `review` pairs with a line in the answer.

    A protocol says 48 adults and its amendment says 60. Each is approved, under its
    own key, so neither is a conflict, and `recall` answered 48 with "clear answer".
    Where the two state a difference, the verdict is `ambiguous`. Where they only give
    one instruction with other details, the line is named and the verdict stands.
    """
    from verilore.api.models.memory import Disagreement
    from verilore.review import Lines, pairs_with

    if not result.current_memories:
        return
    lines = once(derived, "lines", lambda: Lines(full.current_memories))
    listed: set[frozenset[str]] = set()
    for claim in result.current_memories[:3]:
        for pair in pairs_with(claim, lines):
            names = frozenset((claim.id, pair.right["id"]))
            if names in listed:
                continue
            listed.add(names)
            result.disagreements.append(
                Disagreement(
                    claim_id=claim.id,
                    other_id=pair.right["id"],
                    other_claim=pair.right["claim"],
                    other_path=pair.right["path"],
                    reasons=list(pair.reasons),
                )
            )
            stated = any(not reason.startswith("the same instruction") for reason in pair.reasons)
            if stated and result.match_status == "confident":
                result.match_status = "ambiguous"


def select(
    full: MemoryResponse,
    request: MemoryRequest,
    intent: QueryIntent,
    embedder: ClaimEmbedder,
    policy=None,
    lexical: bool = False,
    claim_vectors: dict[str, list[float]] | None = None,
    fresh: dict[str, list[float]] | None = None,
    derived: dict | None = None,
) -> MemoryResponse:
    """Resolve first, then select relevant authored keys and complete conflict groups.

    Historical vocabulary can find an authored key, but only the persistence
    projection determines which claim in that key is CURRENT. A 0.30 cosine floor
    and 90% top-score band are relevance heuristics, not truth/authority scores.
    """
    from verilore.api.services.memory_public import _attach, _claims, _in_scope, _prefixes

    from verilore.api.services.memory_relevance import RelevancePolicy, relevance

    claims = once(derived, "claims", lambda: {c.id: c for c in _claims(full)})

    policy = policy or RelevancePolicy.configured()
    key_scores, interpreted, counters = relevance(
        full,
        request,
        intent.name,
        embedder,
        policy,
        lexical=lexical,
        claim_vectors=claim_vectors,
        fresh=fresh,
        derived=derived,
    )
    keys = set(key_scores)
    by_key = once(derived, "by_key", lambda: _grouped(claims.values()))
    selected = {
        c.id
        for key in keys
        for c in by_key.get(key, ())
        if (not request.path or c.path == request.path)
        and (request.path_prefix is None or _in_scope(c.path, _prefixes(request)))
    }
    if intent.name in {"historical", "change", "provenance"}:
        # Follow the supersession edges backwards. A claim read out of plain
        # Markdown carries a positional key derived from its own heading path, so
        # the claim it replaced almost always sits under a *different* key and was
        # never going to be selected on its own. Without this, `adr-002` superseding
        # `adr-001` retires the older decision correctly and then hides it: `history`
        # reports nothing, and the reader cannot see that anything was replaced.
        #
        # Only edges leaving a claim that was itself selected. Following every edge in
        # the corpus would drag unrelated history into any answer that mentioned the
        # word "database".
        selected |= {
            claim.supersedes_id
            for claim in claims.values()
            if claim.key in keys
            and claim.supersedes_id
            and (not request.path or claim.path == request.path)
            and (request.path_prefix is None or _in_scope(claim.path, _prefixes(request)))
        }
    result = MemoryResponse(query=request.query, corpus=full.corpus, state=full.state)
    fields = ["current_memories"]
    if intent.name in {"historical", "change", "provenance"}:
        fields += ["historical_memories", "uncertain_memories"]
    for field in fields:
        # Claims that score the same and were stored together are put in the
        # order of their keys, paths and text, which follow the documents, not
        # of their ids, which are random: the same kit synced into two databases gave the same
        # question different answers once a budget cut the list (#38).
        setattr(
            result,
            field,
            sorted(
                [c for c in getattr(full, field) if c.id in selected],
                key=lambda c: (
                    -key_scores.get(c.key, 0),
                    c.observed_at,
                    c.key,
                    c.path,
                    c.claim,
                    c.id,
                ),
            ),
        )
    if intent.name in {"historical", "change"}:
        result.changes = [
            change
            for change in full.changes
            if any(c.id in selected for c in change.previous + change.current)
        ]
    connected = selected | {c.id for c in _claims(result)}
    while True:
        groups = [g for g in full.conflicts if any(c.id in connected for c in g.claims)]
        expanded = connected | {c.id for g in groups for c in g.claims}
        if expanded == connected:
            break
        connected = expanded
    result.conflicts = groups
    _attach(result, once(derived, "evidence", lambda: {e.id: e for e in full.evidence}))
    if not _claims(result):
        result.constraints = ["NO_RELEVANT_MEMORY"]
        result.closest = nearest(full, request, counters.get("scored") or {})
    else:
        adjudicate(
            full,
            result,
            counters.get("scored") or {},
            policy,
            dated=intent.as_of is not None or request.as_of is not None,
            ranked=counters.get("ranked") or None,
            parts=interpreted.topics[1:] if len(interpreted.topics) > 1 else None,
            topic_winners=counters.get("subpart_winners"),
            by_likeness=counters.get("by_likeness") or (),
        )
        # Beside a clear answer too: rank 1 is wrong for one question in three, and the
        # line that settles it is most often among the next few.
        result.closest = nearest(full, request, counters.get("scored") or {}, beside=result)
    say_what_was_decided(full, request, result, counters.get("scored") or {})
    note_disagreements(full, result, derived)
    return result


def outside_the_model(question: str) -> bool:
    """Whether the default model was never trained on the script of this question.

    It reads English. Asked in Hindi or Tamil its scores say little about the
    subject, while the words of the question are in the line that answers it. A
    deployment that sets `EMBEDDING_MODEL` to a multilingual model keeps the model.
    """
    from verilore.api.services.embedder import DEFAULT_MODEL

    model = os.getenv("EMBEDDING_MODEL") or DEFAULT_MODEL
    return model.endswith(DEFAULT_MODEL) and mostly_another_script(question)


async def _known_vectors(full, db, corpus_id: str, derived: dict | None):
    """The model, what each claim of `full` hashes to, and the vectors already kept."""
    from verilore.api.services.claim_embeddings import (
        load_cached,
        representation,
        representation_hash,
    )
    from verilore.api.services.embedder import Embedder
    from verilore.api.services.memory_public import _claims

    embedder = Embedder()
    wanted = once(
        derived,
        "hashes",
        lambda: {c.id: representation_hash(representation(c)) for c in _claims(full)},
    )
    # Every vector of this view, once all of them were found: a vector for a
    # given text and model never changes.
    held = f"vectors:{embedder.model_name}:{embedder.dimension}"
    cached = (derived or {}).get(held)
    if cached is None:
        cached = await load_cached(db, corpus_id, wanted, embedder.model_name, embedder.dimension)
        if derived is not None and len(cached) == len(wanted):
            derived[held] = cached
    return embedder, wanted, cached


async def likeness(
    full: MemoryResponse, about: str, *, db, corpus_id: str, derived: dict | None = None
) -> dict[str, float] | None:
    """How close each current claim is to `about`, or None when no model can say.

    For a brief that cannot carry every line. Words alone left the cancellation rule out
    of the brief for "a customer who erased their workspace yesterday" when the line says
    "deleted workspaces": of 21 lines that writers needed, a brief of 300 tokens carried
    11 by words and 15 with this.

    It ranks and never decides: nothing is withheld, approved or rejected by it, and
    without the model a brief is ranked by its words, as it was.
    """
    from asyncio import to_thread

    import numpy as np

    from verilore.api.services.claim_embeddings import representation
    from verilore.api.services.retrieval_mode import lexical_requested

    claims = full.current_memories
    if not claims or not about.strip() or lexical_requested() or outside_the_model(about):
        return None
    try:
        embedder, wanted, cached = await _known_vectors(full, db, corpus_id, derived)
        missing = [claim for claim in claims if claim.id not in cached]
        texts = [about, *(representation(claim) for claim in missing)]
        asked, *made = await to_thread(embedder.embed, texts)
        fresh = {claim.id: vector for claim, vector in zip(missing, made)}
        rows = [fresh[c.id] if c.id in fresh else cached[c.id] for c in claims]
        scores = np.asarray(rows, dtype=np.float64) @ np.asarray(asked, dtype=np.float64)
    except Exception:  # noqa: BLE001 - a brief is worth having without the ranking
        _note_degraded()
        return None
    if fresh:
        await _warm_claim_cache(db, corpus_id, wanted, fresh, embedder)
    # Four places: a kept vector and one made just now differ after the sixth.
    return {claim.id: round(float(score), 4) for claim, score in zip(claims, scores)}


#: Questions about now. "Single source of truth" reads as one about provenance, and "what
#: replaced it" as one about change; both want the document in force.
_LEADS_ON = frozenset({"current", "provenance", "change"})
#: How many documents an answer may be led to, and how many lines of each it shows.
MOVED_LIMIT, MOVED_LINES = 1, 3


async def led_to(
    full: MemoryResponse,
    request: MemoryRequest,
    result: MemoryResponse,
    *,
    db,
    corpus_id: str,
    embedder=None,
    derived: dict | None = None,
    known: dict | None = None,
) -> list[Moved]:
    """The document that replaced the one a question is really about.

    People ask in the words of the decision they remember. "Which fetch library do we use
    in Node?" is closest to the decision to use node-fetch, which was replaced by one that
    never says "library". Leaving the old document out of the ranking is right, and it left
    the reader with whatever came next. The folder says which document took its place, so
    the question is ranked against the replaced lines too, and only to find the way: when
    one of them is closer than every line in force, the lines of its replacement nearest to
    the question are shown, with both names. No replaced line is.

    What it decided comes first: the lines nearest to a question about the old decision are
    often about the old decision too, its problem and what was wrong with it.
    """
    from asyncio import to_thread

    from verilore.api.services.claim_embeddings import (
        load_cached_by_hash,
        representation,
        representation_hash,
    )
    from verilore.api.services.memory_relevance import RelevancePolicy, claim_terms, terms

    now_in: dict[str, list] = {}
    for claim in full.current_memories:
        now_in.setdefault(claim.path, []).append(claim)
    ways, waiting, _changed = await _ways(db, corpus_id, derived)
    lead = {
        path: _in_force(path, ways, now_in) or waiting.get(path)
        for path in {claim.path for claim in full.gone}
    }
    gone = [claim for claim in full.gone if lead[claim.path]]
    if not gone:
        return []
    claims = gone + full.current_memories
    if embedder is None:
        words = terms(request.query)
        if not words:
            return []
        scores = [
            len(words & claim_terms(f"{c.claim} {c.key} {c.path}")) / len(words) for c in claims
        ]
        named = {
            path: len(words & claim_terms(title)) / len(words)
            for path, title in full.titles.items()
        }
    else:
        import numpy as np

        kept = (derived or {}).get("gone")
        if kept is None:
            # The lines in force were ranked a moment ago. Only the others are looked up.
            known = known or {}
            missing = [claim for claim in claims if claim.id not in known]
            texts = [representation(claim) for claim in missing]
            hashes = [representation_hash(text) for text in texts]
            held = await load_cached_by_hash(
                db, corpus_id, set(hashes), embedder.model_name, embedder.dimension
            )
            new = {h: text for h, text in zip(hashes, texts) if h not in held}
            if new:
                held = {
                    **held,
                    **dict(zip(new, await to_thread(embedder.embed, list(new.values())))),
                }
            rows = {claim.id: held[one] for claim, one in zip(missing, hashes)}
            kept = np.asarray(
                [known[c.id] if c.id in known else rows[c.id] for c in claims], dtype=np.float64
            )
            if derived is not None:
                derived["gone"] = kept
        # What a document is called says best what it is about, and is in none of its lines.
        # The titles of the replaced ones, and of those the answer comes from, to compare.
        near = {claim.path for claim in gone} | {
            line.path for line in [*result.current_memories, *result.closest]
        }
        called = sorted(path for path in near if path in full.titles)
        asked, *rows = await to_thread(
            embedder.embed, [request.query, *(full.titles[path] for path in called)]
        )
        asked = np.asarray(asked, dtype=np.float64)
        scores = (kept @ asked).tolist()
        named = {
            path: float(np.asarray(row, dtype=np.float64) @ asked)
            for path, row in zip(called, rows)
        }
    at = len(gone)
    # An index says "[0007: One owner](0007-one-owner.md): Superseded". It is approved, it
    # has the title in it, and it is about the old document, not an answer.
    files = {claim.path.rsplit("/", 1)[-1] for claim in gone}
    best_now = max(
        [
            *(
                score
                for claim, score in zip(full.current_memories, scores[at:])
                if not any(file in claim.claim for file in files)
            ),
            *(score for path, score in named.items() if path in now_in),
        ],
        default=0.0,
    )
    best: dict[str, float] = {}
    for claim, score in zip(gone, scores):
        best[claim.path] = max(best.get(claim.path, named.get(claim.path, 0.0)), score)
    floor = max(best_now, RelevancePolicy.configured().unaided)
    value = dict(zip((claim.id for claim in full.current_memories), scores[at:]))
    out: list[Moved] = []
    for path, score in sorted(best.items(), key=lambda item: (-item[1], item[0])):
        if score < floor or len(out) == MOVED_LIMIT:
            break
        lines = _what_it_decided(now_in.get(lead[path], ()), full, value)
        written = await decision(db, corpus_id, full, lead[path], lines[0].id) if lines else ""
        out.append(
            Moved(
                was=path,
                path=lead[path],
                title=full.titles.get(lead[path], ""),
                written=written,
                waiting=lead[path] not in now_in,
                score=round(score, 6),
                lines=[
                    Closest(
                        claim_id=c.id,
                        claim=c.claim,
                        path=c.path,
                        score=round(max(0.0, value[c.id]), 6),
                    )
                    for c in lines[:MOVED_LINES]
                ],
            )
        )
    return out


def _what_it_decided(claims, full: MemoryResponse, value: dict[str, float]) -> list:
    """The lines of a document that say what it decided, and then the ones nearest to the
    question: the first line of its Decision, the others there by nearness, then the rest."""
    from verilore.api.services.markdown_claims import (
        is_background_heading,
        is_decided_heading,
        is_own_status,
    )

    from verilore.review import about_the_document

    headings = {one.claim_id: one.heading for one in full.evidence}

    said = [c for c in claims if not is_own_status(c.claim)]
    decided = [c for c in said if is_decided_heading(headings.get(c.id))]
    first = min(decided, key=lambda c: (full.places.get(c.id, (0, 0)), c.key), default=None)
    return sorted(
        said,
        key=lambda c: (
            c is not first,
            not is_decided_heading(headings.get(c.id)),
            about_the_document(c.claim) is not None,
            is_background_heading(headings.get(c.id)),
            -value[c.id],
            c.key,
            c.claim,
        ),
    )


def _in_force(path: str, ways: dict[str, str], now_in: dict[str, list]) -> str | None:
    """The document in force at the end of the chain that begins at `path`."""
    seen = {path}
    while path in ways:
        path = ways[path]
        if path in now_in:
            return path
        if path in seen:
            return None
        seen.add(path)
    return None


async def _ways(db, corpus_id: str, derived: dict | None) -> tuple[dict, dict, dict]:
    """`replaced_by`, read once for a view that is kept."""
    ways = (derived or {}).get("ways")
    if ways is None:
        ways = await replaced_by(db, corpus_id)
        if derived is not None:
            derived["ways"] = ways
    return ways


#: Of how many documents of an answer it is said that a part has changed, and by how many.
CHANGED_LIMIT = 3


def _changes(paths, ways: dict, changed: dict, now_in: dict) -> list[tuple[str, str]]:
    """Each of `paths` with every document in force that changed a part of it, newest first."""
    from datetime import datetime, timezone

    from verilore.api.services.markdown_claims import _moment

    now = datetime.now(timezone.utc)
    pairs: list[tuple[str, str]] = []
    for path in paths:
        by = [
            note["by"] if note["by"] in now_in else _in_force(note["by"], ways, now_in)
            for note in changed.get(path, ())
            if not note.get("since") or _moment(note["since"]) <= now
        ]
        newest = sorted({one for one in by if one and one != path}, reverse=True)
        pairs += [(path, one) for one in newest[:CHANGED_LIMIT]]
    return pairs


async def changed_in_a_brief(
    full: MemoryResponse, *, db, corpus_id: str, derived: dict | None = None
) -> list[ChangedLater]:
    """The same for every document that a brief quotes, by name alone."""
    ways, _waiting, changed = await _ways(db, corpus_id, derived)
    now_in = dict.fromkeys(claim.path for claim in full.current_memories)
    return [ChangedLater(path=a, by=b) for a, b in _changes(now_in, ways, changed, now_in)]


async def changed_later(
    full: MemoryResponse, result: MemoryResponse, *, db, corpus_id: str, derived: dict | None = None
) -> list[ChangedLater]:
    """What newer documents changed in the ones an answer comes from.

    "Accepted; the choice of model is superseded by 0014" leaves the decision in force, and
    whoever is shown it without 0014 takes the old model for the current one. The first document
    comes first, and what changed it is quoted as well.
    """
    from sqlalchemy import text

    named = [one.path for one in result.moved if not one.waiting]
    if not named:
        # What stands beside a replacement is not what the question is about.
        named = [claim.path for claim in result.current_memories]
        named = named or [line.path for line in result.closest]
    ways, _waiting, changed = await _ways(db, corpus_id, derived)
    named = [path for path in dict.fromkeys(named) if path in changed]
    if not named:
        return []
    now_in = dict.fromkeys(claim.path for claim in full.current_memories)
    pairs = _changes(named[:CHANGED_LIMIT], ways, changed, now_in)
    if not pairs:
        return []
    rows = await db.execute(
        text(
            "SELECT DISTINCT ON (d.id) d.path, v.content "
            "FROM memory_versions v JOIN memory_documents d "
            "ON d.corpus_id = v.corpus_id AND d.id = v.memory_document_id "
            "WHERE v.corpus_id = :corpus AND d.path = ANY(:paths) "
            "ORDER BY d.id, v.version_number DESC"
        ),
        {"corpus": corpus_id, "paths": sorted({path for pair in pairs for path in pair})},
    )
    bodies = {path: content or "" for path, content in rows}
    asked = [pair for pair in pairs if pair[0] == pairs[0][0]]
    shown = {one.path for one in result.moved if one.written}
    out = []
    for path, by in pairs:
        quote = (path, by) in asked and by not in shown
        out.append(
            ChangedLater(
                path=path,
                by=by,
                title=full.titles.get(by, ""),
                said=said_of(bodies.get(path, ""), by) or said_of(bodies.get(by, ""), path),
                written=(
                    await decision(db, corpus_id, full, by, room=ROOM // len(asked))
                    if quote
                    else ""
                ),
            )
        )
    return out


async def replaced_by(
    db, corpus_id: str
) -> tuple[dict[str, str], dict[str, str], dict[str, list[dict]]]:
    """Which document replaced which, as the last sync of the folder worked it out, which
    replaced ones wait for a document that is still a draft, and what changed a part of one."""
    from sqlalchemy import text

    from verilore.api.services.markdown_claims import REPLACED_KEY

    rows = await db.execute(
        text(
            "SELECT DISTINCT ON (d.id) d.path, v.metadata -> CAST(:key AS text) AS mark "
            "FROM memory_versions v JOIN memory_documents d "
            "ON d.corpus_id = v.corpus_id AND d.id = v.memory_document_id "
            "WHERE v.corpus_id = :corpus ORDER BY d.id, v.version_number DESC"
        ),
        {"corpus": corpus_id, "key": REPLACED_KEY},
    )
    found: dict[str, str] = {}
    waiting: dict[str, str] = {}
    changed: dict[str, list[dict]] = {}
    for path, mark in rows:
        documents = (mark or {}).get("document") or []
        if documents:
            found[path] = documents[-1]["by"]
        elif (mark or {}).get("waiting"):
            waiting[path] = mark["waiting"]
        if (mark or {}).get("changed") and path not in found:
            changed[path] = mark["changed"]
    return found, waiting, changed


async def query(
    full: MemoryResponse,
    request: MemoryRequest,
    *,
    db=None,
    corpus_id: str | None = None,
    derived: dict | None = None,
) -> MemoryResponse:
    """Keep model inference off the async database/event-loop thread.

    If the embedding model cannot load, fall back to lexical relevance instead of
    failing. Ranking degrades; authority does not. Claim status, validity, conflicts
    and evidence all still come from the persistence projection.

    When a session and corpus are supplied, claim representations are read from the
    L2 cache so a warm corpus embeds only the question. The read is done here, on
    the async side, so the scoring thread does no I/O.

    Vectors this query has to embed are written back to that cache. The encoder
    already computed them, so persisting them costs one insert per claim and saves
    the next query the whole batch. The alternative -- filling the cache only on
    write -- leaves any corpus authored without embeddings re-encoded on every
    single read: measured at 3.2 s per recall at 200 statements, against 94 ms once
    the cache is warm. `verilore remember` deliberately does not embed, because
    importing the model costs 5.3 s and a first memory must not pay that.

    The write-back is bounded three ways, because a read that writes is a real
    hazard and has to be contained rather than merely intended. It runs in its own
    SAVEPOINT, so a failure cannot poison the caller's transaction. It is skipped on
    a read-only session, so a read-only connection still answers. And it is
    best-effort, so nothing here can fail a query that has already been answered.
    The cache holds no authority -- deleting the table costs latency and nothing else
    -- and `verilore reindex` still rebuilds every row from immutable claim text.
    """
    from asyncio import to_thread

    from verilore.api.services.memory_public import MemoryError, bounded_pack
    from verilore.api.services.retrieval_mode import lexical_requested

    intent = interpret(request)

    # The one place the two relevance modes diverge. Both go through `select` and
    # through the same acceptance gates; this only chooses the scorer.
    lexical_only = lexical_requested() or outside_the_model(request.query)

    embedder = None
    cached: dict[str, list[float]] = {}
    wanted: dict[str, str] = {}
    # In lexical mode the cache is not even read. Answering that read needs the
    # model's dimension, and reaching for the model is the thing being avoided --
    # which is the whole point of asking for this mode.
    if db is not None and corpus_id is not None and not lexical_only:
        try:
            embedder, wanted, cached = await _known_vectors(full, db, corpus_id, derived)
        except Exception:  # noqa: BLE001 - a cache miss or a dead model is not a failure
            embedder, cached = None, {}

    fresh: dict[str, list[float]] = {}

    def retrieve():
        if lexical_only:
            # The model-free rung, reached on purpose rather than by failure. This is
            # the same call the no-model degradation makes.
            return select(full, request, intent, None, lexical=True, derived=derived)
        if embedder is None:
            from verilore.api.services.embedder import Embedder as Lazy

            return select(
                full,
                request,
                intent,
                Lazy(),
                claim_vectors=cached or None,
                fresh=fresh,
                derived=derived,
            )
        return select(
            full,
            request,
            intent,
            embedder,
            claim_vectors=cached or None,
            fresh=fresh,
            derived=derived,
        )

    def retrieve_lexically():
        return select(full, request, intent, None, lexical=True, derived=derived)

    try:
        result = await to_thread(retrieve)
    except (OSError, RuntimeError, ValueError, ImportError):
        # A partial batch must not be cached: the fallback scored a different way.
        fresh.clear()
        _note_degraded()
        try:
            result = await to_thread(retrieve_lexically)
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            raise MemoryError("memory_unavailable", "Memory retrieval unavailable", 503) from exc

    if full.gone and intent.name in _LEADS_ON and request.as_of is None and db is not None:
        result.moved = await led_to(
            full,
            request,
            result,
            db=db,
            corpus_id=corpus_id,
            embedder=embedder,
            derived=derived,
            known={**cached, **fresh},
        )

    if result.decided and db is not None:
        told = {claim.id: (claim.path, claim.claim) for claim in result.current_memories}
        told |= {line.claim_id: (line.path, line.claim) for line in result.closest}
        for one in result.decided:
            path, line = told.get(one, ("", ""))
            said = await decision(db, corpus_id, full, path) if path else ""
            if len(said) > len(line) + 40:
                result.written[one] = said

    if intent.name in {*_LEADS_ON, "conflict"} and request.as_of is None and db is not None:
        result.changed_later = await changed_later(
            full, result, db=db, corpus_id=corpus_id, derived=derived
        )

    # `wanted` is empty when the cache lookup above failed, and `store` matches on
    # it, so warming then would encode the corpus and persist nothing.
    if fresh and wanted and embedder is not None and db is not None and corpus_id is not None:
        await _warm_claim_cache(db, corpus_id, wanted, fresh, embedder)

    return bounded_pack(result, request.budget)


def _note_degraded() -> None:
    """Say, once, that a semantic read answered lexically because no model loaded.

    The degradation is correct and long-standing: ranking degrades, authority does
    not. What was missing was that it was silent, so a user could not tell a lexical
    answer from a semantic one -- and the two select differently. On stderr, once
    per process, because a query loop would otherwise repeat it forever.
    """
    import sys

    global _DEGRADED_NOTED
    if _DEGRADED_NOTED:
        return
    _DEGRADED_NOTED = True
    print(
        "retrieval: lexical (the embedding model could not be loaded, so relevance "
        "fell back to token overlap; set VERILORE_LEXICAL=1 to choose this on "
        "purpose, or install the model for semantic ranking)",
        file=sys.stderr,
    )


_DEGRADED_NOTED = False


async def _warm_claim_cache(db, corpus_id: str, wanted: dict, fresh: dict, embedder) -> None:
    """Persist the vectors this query just encoded. Best-effort, and never raises.

    A cache that cannot be written costs the next query some latency. Failing the
    query that has already been answered would cost a great deal more.
    """
    from verilore.api.services.claim_embeddings import store

    try:
        if _read_only(db):
            return
        async with db.begin_nested():
            await store(
                db,
                corpus_id,
                wanted,
                fresh,
                embedder.model_name,
                embedder.dimension,
                getattr(embedder, "version", "query"),
                commit=False,
            )
    except Exception as exc:  # noqa: BLE001 - a cache write must never fail a read
        logger.debug(
            "claim_embedding_cache_warm_failed error=%s",
            type(exc).__name__,
            # No traceback -- it would carry the claim text. See
            # `unexpected_error` in api/main.py.
        )


def _read_only(db) -> bool:
    """True when this session was opened for reading, so it must not write.

    Asked of the engine rather than carried on a flag, because the session may have
    been created by a caller this code never sees.
    """
    try:
        engine = db.get_bind()
        return bool(engine.sync_engine.get_execution_options().get("postgresql_readonly"))
    except Exception:  # noqa: BLE001 - a probe about the session never raises
        return False
