"""A question in the asker's own words reaches the line that answers it.

Six sets of everyday documents were asked 90 questions they answer. The right line ranked
first for most of them and was returned for 30: the rest shared no word with it, and a line
with no word in common had to score as high as one that nearly repeats the question.
"""

from __future__ import annotations

import pytest

from verilore.api.models.memory import MemoryRequest, MemoryResponse
from verilore.api.services.memory_relevance import RelevancePolicy, _bar, named_terms, terms
from verilore.brief import brief_of, ranked_by
from verilore.words import stem


@pytest.mark.parametrize(
    "forms",
    [
        "cancel cancels cancelled canceled cancelling cancellation",
        "store stores stored storing",
        "price prices priced pricing",
        "policy policies",
        "reply replies replied",
        "class classes",
        "refill refills refilled",
        "address addresses addressed",
        "configure configured configuration",
    ],
)
def test_the_forms_of_a_word_are_one_word(forms):
    assert len({stem(word) for word in forms.split()}) == 1, [stem(w) for w in forms.split()]


@pytest.mark.parametrize("word", ["x200", "कीमत", "run", "7q22", "fee"])
def test_what_has_no_ending_is_left_alone(word):
    assert stem(word) == word


def test_run_and_runs_stay_apart():
    """ "Cannot run without" is not about "runs at tier 1"."""
    assert not terms("cannot run without") & terms("runs at tier")


def test_a_line_that_shares_no_word_needs_less_than_a_near_repeat():
    policy = RelevancePolicy()
    assert _bar(set(), {}, policy, False) == policy.unaided < policy.strong


def test_a_thing_the_documents_never_name_still_needs_a_near_repeat():
    policy = RelevancePolicy()
    named = named_terms("How does it use Kubernetes?")
    assert _bar(named, {}, policy, False) == policy.strong
    assert _bar(named, {token: 1 for token in named}, policy, False) == policy.unaided


def test_words_alone_keep_the_old_bar():
    policy = RelevancePolicy()
    assert _bar(set(), {}, policy, True) == policy.strong


def test_a_threshold_someone_set_for_their_own_model_is_kept():
    policy = RelevancePolicy(minimum=0.55, strong=0.8)
    assert _bar(set(), {}, policy, False) == 0.55


def _entry(claim_id, sentence):
    return {"sentence": sentence, "heading": None, "paths": ["a.md"], "ids": [claim_id]}


LINES = [
    _entry("deleted", "Deleted workspaces can be restored for 30 days."),
    _entry("people", "A workspace holds at most 500 people."),
    _entry("eu", "Customer data is stored in Frankfurt."),
]


def test_a_brief_goes_by_meaning_and_not_only_by_shared_words():
    task = "Help someone who erased their workspace"
    ranked = ranked_by(task, LINES, {"deleted": 0.61, "people": 0.33, "eu": 0.12})
    assert [about for about, _score in ranked] == [True, True, False]
    assert ranked[0][1] > ranked[1][1]


def test_without_a_model_the_words_decide():
    ranked = ranked_by("Help someone who erased their workspace", LINES, None)
    assert [about for about, _score in ranked] == [True, True, False]


def test_a_shared_word_alone_does_not_make_a_line_about_the_task():
    ranked = ranked_by("Explain the workspace", LINES, {"deleted": 0.4, "people": 0.05, "eu": 0})
    assert [about for about, _score in ranked] == [True, False, False]


def _current(count):
    claims = [
        {"id": str(n), "claim": f"Line {n} of the handbook says this.", "path": "a.md"}
        for n in range(count)
    ]
    return {"corpus": "c", "current_memories": claims, "evidence": [], "conflicts": []}


@pytest.mark.parametrize("count,asked", [(3, [""]), (400, ["", "refunds"])])
def test_the_model_is_asked_only_when_lines_have_to_be_left_out(count, asked):
    seen = []

    def ask(about):
        seen.append(about)
        return _current(count)

    brief_of(ask, task="refunds", max_tokens=300)
    assert seen == asked


def test_an_empty_about_is_not_sent():
    """A server from before `about` refuses a field it does not know."""
    assert "about" not in MemoryRequest(corpus="c").model_dump(mode="json")


def test_the_diagnostics_do_not_move_the_digest():
    plain, asked = (MemoryResponse(query="q", corpus="c") for _ in range(2))
    asked.likeness = {"a": 0.5}
    asked.closest = [{"claim_id": "a", "claim": "x", "path": "a.md", "score": 0.4}]
    assert plain.canonical_json() == asked.canonical_json()


# --------------------------------------------------------------- with the model


@pytest.fixture(scope="module")
def clinic(tmp_path_factory):
    import uuid

    from benchmarks.everyday_words.measure import DOCUMENTS
    from verilore import Verilore

    client = Verilore(f"clinic-{uuid.uuid4().hex[:10]}", runtime=False)
    client.sync(str(DOCUMENTS / "clinic"))
    return client.memory


def test_a_question_that_shares_no_word_is_answered_and_says_it_is_not_certain(clinic):
    answer = clinic.recall("How much is a video call with the doctor?")
    assert "Telehealth: Price: $60" in answer.current_memories[0].claim
    assert answer.match_status == "ambiguous"
    assert answer.closest, "an uncertain answer shows what else was near"


def test_a_refusal_shows_the_closest_lines_and_calls_none_of_them_an_answer(clinic):
    from verilore.cli.render import render_recall

    answer = clinic.recall("What happens if I don't show up?")
    assert not answer.current_memories and answer.match_status == "abstained"
    assert any("missed appointment costs $40" in line.claim for line in answer.closest)
    text = render_recall(answer)
    assert "No approved line clearly answers that." in text
    assert "A missed appointment costs $40" in text


def test_the_figures_in_the_readme_hold():
    """Two questions of room: another processor's arithmetic can swap two close lines."""
    import json

    from benchmarks.everyday_words.measure import HERE, ask, write

    published = json.loads((HERE / "results.json").read_text())
    asked, written = ask(), write()
    assert asked["line shown"] >= published["line shown"] - 2, asked
    assert asked["answered"] >= published["as the answer"] - 2, asked
    assert asked["answered anyway"] <= published["answered anyway"] + 1, asked
    assert written["in 300 tokens"] >= 32, f"{written['in 300 tokens']}/40 was 33"
    assert written["told"] >= 94, f"{written['told']}/130 was 96"


def test_a_policy_frozen_before_there_was_a_second_bar_keeps_its_one():
    """The figures published for it are about that policy, and have to go on being so."""
    from pathlib import Path

    from verilore.api.services.memory_query_benchmark import _frozen_policy

    root = Path(__file__).resolve().parents[1]
    before, _freeze = _frozen_policy(root / "eval" / "memory_query_policy.json")
    now, _freeze = _frozen_policy(root / "benchmarks" / "everyday_words" / "policy.json")
    assert before.unaided == before.strong == 0.65
    assert now == RelevancePolicy()
