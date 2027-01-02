"""A decision is shown the way its author wrote it, and nothing withheld comes with it.

Three lines picked out of a decision by likeness gave a model "is a function of five inputs:"
without the inputs, and two of four points without the other two. In a model test that lost to
a search that shows the section as it stands.
"""

from __future__ import annotations

import pytest

from verilore.api.services.as_written import CODE_LINES, fitted, section


def _spans(text, *parts):
    return [(text.index(one), text.index(one) + len(one)) for one in parts]


def test_a_formula_comes_with_the_line_over_it():
    text = "It has two inputs:\n\n    f(Method, Data)\n\n**Data** is pinned."
    shown = section(text, _spans(text, "It has two inputs:", "**Data** is pinned."))
    assert shown == ["It has two inputs:", "    f(Method, Data)", "**Data** is pinned."]


def test_code_under_a_line_that_is_not_in_force_stays_out():
    text = "Use Go:\n\n```\ngo build\n```\n\nWe use Rust."
    assert section(text, _spans(text, "We use Rust."), _spans(text, "Use Go:")) == ["We use Rust."]


def test_a_long_block_is_cut_and_says_so():
    code = "\n".join(f"setting_{n} = {n}" for n in range(30))
    text = f"Set this:\n\n```toml\n{code}\n```"
    shown = section(text, _spans(text, "Set this:"))
    assert len(shown) == CODE_LINES + 4 and "... (22 more lines)" in shown and shown[-1] == "```"


def test_points_keep_their_order_and_the_line_over_them():
    text = "1. **Linting**:\n   - Markdown is linted.\n   - YAML is linted.\n2. We keep Prettier."
    parts = ("Markdown is linted.", "YAML is linted.", "We keep Prettier.")
    assert section(text, _spans(text, *parts)) == text.splitlines()


def test_a_heading_over_nothing_in_force_is_not_shown():
    text = "1. **Later**:\n   - Go is used.\n2. We keep Prettier."
    shown = section(text, _spans(text, "We keep Prettier."), _spans(text, "Go is used."))
    assert shown == ["2. We keep Prettier."]


def test_the_end_of_a_wrapped_sentence_is_kept():
    text = "The ports are `Quote`,\n`Alert` and `Watchlist`.\n\nNot read."
    assert section(text, _spans(text, "The ports are `Quote`,")) == text.splitlines()[:2]


@pytest.mark.parametrize("end", ["~~and Go~~ as well", "TBD: the port", "<!-- and Go -->"])
def test_an_open_or_withdrawn_end_is_not(end):
    text = f"We use Rust\n{end}"
    assert section(text, _spans(text, "We use Rust")) == ["We use Rust"]


def test_a_line_that_also_says_something_withheld_is_cut_to_what_holds():
    text = "- We use Rust. The tool ships as 90 MB."
    shown = section(text, _spans(text, "We use Rust."), _spans(text, "The tool ships as 90 MB."))
    assert shown == ["- We use Rust."]


def test_a_point_that_fits_is_kept_whole_and_the_others_by_how_they_begin():
    long = "- Second point. " + "It has much more to say about that. " * 30
    shown, missing = fitted(["- First.", long, "- Third.", "- Fourth."], room=200)
    assert shown[0] == "- First." and shown[2:] == ["- Third.", "- Fourth."] and not missing
    assert shown[1].startswith("- Second point. It has") and shown[1].endswith("that. ...")
    assert sum(map(len, shown)) < 200 + 500


def test_what_is_not_there_at_all_is_counted():
    points = [f"- Point {n} {'says a good deal ' * 20}." for n in range(9)]
    shown, missing = fitted(points, room=800)
    assert len(shown) + missing == 9 and missing and all(one in points for one in shown)
    assert fitted(["a" * 50], room=10) == (["a" * 50], 0)


def test_a_table_is_shown_by_its_rows():
    rows = [f"| Part {n} | {'what it is for ' * 6}|" for n in range(12)]
    shown, missing = fitted(["It has twelve parts:", *rows], room=300)
    assert shown[1:] == rows[: len(shown) - 1] and len(shown) > 4
    assert len(shown) + missing == 13


def test_code_is_never_run_into_a_sentence():
    lines = ["Run it:", "```", "make a", "make b", "```", "- And then stop."]
    assert fitted(lines) == (lines, 0)
    shown, _ = fitted(["- One.", "Run it:", "```", "x" * 900, "```", "- Stop."], room=100)
    assert shown == ["- One.", "Run it: ...", "- Stop."]


OLD = "# 1. Four inputs\n\nStatus: Superseded by [2](0002-five.md)\n\n## Decision\n\nA score is a pure function of four inputs.\n"  # noqa: E501
NEW = """# 2. The environment is an input

Status: Accepted. Supersedes [1](0001-four.md)

## Context

The first record said that a score is a pure function of four inputs. That was false.

## Decision

A score is a function of five inputs:

    score = f(Method, Data, Labels, Protocol, Environment)

- The environment pins the interpreter version.
- ~~The platform is pinned too.~~
- [ ] The network card is pinned.
- The platform is recorded and not pinned.

### Alternatives considered

Pin the whole machine image.
"""


@pytest.fixture
def folder(tmp_path, monkeypatch):
    from verilore import Verilore

    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    (tmp_path / "0001-four.md").write_text(OLD, encoding="utf-8")
    (tmp_path / "0002-five.md").write_text(NEW, encoding="utf-8")
    client = Verilore(f"written-{tmp_path.name}", runtime=False)
    client.sync(str(tmp_path))
    return client


def test_the_replacement_says_all_of_what_it_decided(folder):
    from verilore.cli.render import render_recall

    answer = folder.memory.recall("Is a score a pure function of four inputs?")
    shown = render_recall(answer)
    assert "Protocol, Environment)" in shown
    assert (
        shown.index("five inputs") < shown.index("pins the interpreter") < shown.index("recorded")
    )
    for withheld in ("platform is pinned too", "network card", "machine image"):
        assert withheld not in shown
    # Its background says how things were, in the words of the question. It is no answer.
    assert "pure function of four" not in shown and "clear answer" not in shown


def test_an_answer_is_not_followed_by_there_is_none(folder):
    """It quoted the decision in force, and under it stood "No approved line is about that."."""
    from verilore.cli.render import render_recall

    answer = folder.memory.recall("Is a score a pure function of four inputs?")
    alone = answer.model_copy(update={"current_memories": []})
    for name in ("closest", "changed_later"):
        object.__setattr__(alone, name, [])
    shown = render_recall(alone)
    assert "five inputs" in shown and "NO_RELEVANT_MEMORY" not in shown
    assert shown.endswith("If that is not what was asked, no approved line is about it.")


def test_a_decision_in_force_is_shown_whole_too(folder):
    from verilore.cli.render import render_recall

    shown = render_recall(folder.memory.recall("The environment is an input"))
    assert "Protocol, Environment)" in shown and "machine image" not in shown


def test_what_is_written_is_not_part_of_the_receipt(folder):
    answer = folder.memory.recall("Is a score a pure function of four inputs?")
    assert answer.moved[0].written and '"written":' not in answer.canonical_json()
    assert answer.diagnostics()["moved"][0]["written"] == answer.moved[0].written


def test_the_readme_shows_what_the_example_folder_answers(tmp_path, monkeypatch):
    from pathlib import Path

    from verilore import Verilore
    from verilore.cli.render import render_recall

    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    root = Path(__file__).resolve().parents[1]
    client = Verilore(f"example-{tmp_path.name}", runtime=False)
    client.sync(str(root / "examples" / "decisions"))
    shown = render_recall(client.memory.recall("Do we use MySQL?"))
    readme = (root / "README.md").read_text(encoding="utf-8")
    example = readme.split('"Do we use MySQL?"')[1].split("```text\n")[1].split("\n```")[0]
    assert shown.startswith(example)
