"""Supersession ordering and unresolved references, both of which used to be fatal.

Two ways a repository in mid-migration could not be ingested at all:

* `ad-002.md` supersedes `adr/0001.md`, and it sorts first, because `-` is below
  `r`. `sorted()` put the superseder ahead of its target, the reference resolved
  against nothing, and the document was rejected. The order is now derived from
  the declarations rather than from the filename, so the author never has to
  rename a file to suit `strcmp`.

* A reference to a document that genuinely is not there. That is not a mistake --
  it is what a repository looks like halfway through a migration -- and aborting
  the whole document over it loses the claims it does state, which is the part a
  reader wants. It is a warning now, named on the report.

A reference that resolves to *several* things is an author mistake, and guessing would
retire a live fact, so it resolves to nothing and is named on the report the same way.
"""

import pytest

from verilore.api.services import markdown_claims, replacements
from verilore.api.services.ingestion import _reference_order
from verilore.api.services.parser import parse_markdown

TRIPLE_BACKTICK = "```"


def _write(tmp_path, name, body):
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text(body, encoding="utf-8")
    return tmp_path / name


def _order(tmp_path):
    """The order `sync_repo` would ingest `tmp_path` in, as relative paths."""
    parsed = {
        path.relative_to(tmp_path).as_posix(): parse_markdown(path.read_text())[:2]
        for path in sorted(tmp_path.rglob("*.md"))
    }
    links = {rel: markdown_claims.document_links(*parts) for rel, parts in parsed.items()}
    plan = replacements.plan({rel: m for rel, (m, _) in parsed.items()}, links, lambda rel: [])
    return _reference_order(list(parsed), plan.references)


def test_a_superseder_is_ingested_after_its_target(tmp_path):
    """The accident, named: `-` is below `r`, so `sorted()` gets this backwards."""
    _write(
        tmp_path,
        "ad-002.md",
        "# Two\n\n- The datastore is PostgreSQL 16.\n\nSupersedes: adr/0001.md\n",
    )
    _write(tmp_path, "adr/0001.md", "# One\n\n- The datastore is PostgreSQL 15.\n")
    assert _order(tmp_path) == ["adr/0001.md", "ad-002.md"]


def test_a_superseded_by_declaration_orders_the_same_way(tmp_path):
    """Whichever document says it, the one that was replaced comes first."""
    _write(
        tmp_path,
        "adr/0001.md",
        "# One\n\n- The datastore is PostgreSQL 15.\n\nSuperseded-by: ad/0002.md\n",
    )
    _write(tmp_path, "ad/0002.md", "# Two\n\n- The datastore is PostgreSQL 16.\n")
    assert _order(tmp_path) == ["adr/0001.md", "ad/0002.md"]


def test_an_abbreviated_path_resolves(tmp_path):
    """An author writes the shortest thing that identifies a document."""
    _write(
        tmp_path,
        "ad-002.md",
        "# Two\n\n- PostgreSQL 16 is the datastore.\n\nSupersedes: 0001-use-pg15.md\n",
    )
    _write(
        tmp_path, "examples/adr/0001-use-pg15.md", "# One\n\n- PostgreSQL 15 is the datastore.\n"
    )
    assert _order(tmp_path) == ["examples/adr/0001-use-pg15.md", "ad-002.md"]


def test_an_unrelated_repository_keeps_its_sorted_order(tmp_path):
    """Nothing declared, nothing reordered. The cost is one pass and no change."""
    for name in ("c.md", "a.md", "b.md"):
        _write(tmp_path, name, f"# {name}\n\n- The value is {name[0]}.\n")
    assert _order(tmp_path) == ["a.md", "b.md", "c.md"]


def test_a_cycle_keeps_every_file_rather_than_dropping_one(tmp_path):
    """A and B superseding each other is broken input, not a reason to lose a file."""
    _write(tmp_path, "a.md", "# A\n\n- The value is one.\n\nSupersedes: b.md\n")
    _write(tmp_path, "b.md", "# B\n\n- The value is two.\n\nSupersedes: a.md\n")
    assert sorted(_order(tmp_path)) == ["a.md", "b.md"]


def test_a_reference_to_nothing_leaves_both_documents_in_place(tmp_path):
    """Ordering cannot invent the missing file, so the cycle case covers both paths."""
    _write(
        tmp_path,
        "ad-002.md",
        "# Two\n\n- The datastore is PostgreSQL 16.\n\nSupersedes: 9999-gone.md\n",
    )
    _write(tmp_path, "adr/0001.md", "# One\n\n- The datastore is PostgreSQL 15.\n")
    assert sorted(_order(tmp_path)) == ["ad-002.md", "adr/0001.md"]


def test_a_claim_key_is_not_ordered_because_a_filename_cannot_resolve_it(tmp_path):
    """`architecture.postgres` names a claim, and the file holding it is not knowable."""
    _write(
        tmp_path,
        "ad-002.md",
        "# Two\n\n- The datastore is PostgreSQL 16.\n\nSupersedes: architecture.postgres\n",
    )
    _write(tmp_path, "adr/0001.md", "# One\n\n- The datastore is PostgreSQL 15.\n")
    assert _order(tmp_path) == ["ad-002.md", "adr/0001.md"]


def test_a_fenced_declaration_does_not_create_an_edge(tmp_path):
    """A worked example in a code block is an example, not a declaration."""
    body = (
        "# Two\n\n- The datastore is PostgreSQL 16.\n\n"
        f"{TRIPLE_BACKTICK}markdown\n---\nsupersedes: adr/0001.md\n---\n{TRIPLE_BACKTICK}\n"
    )
    _write(tmp_path, "ad-002.md", body)
    _write(tmp_path, "adr/0001.md", "# One\n\n- The datastore is PostgreSQL 15.\n")
    assert _order(tmp_path) == ["ad-002.md", "adr/0001.md"]


@pytest.mark.parametrize(
    "reference, expected",
    [
        ("./adr/0001.md", "adr/0001.md"),
        ("../adr/0001.md#decision", "adr/0001.md"),
        ("ADR-2", None),  # numbers are read beside the document that names them
        ("adr/0001.md", "adr/0001.md"),
        ("adr/0002.md", "adr/0002.md"),
        ("examples/adr/0001.md", "examples/adr/0001.md"),
        # Two documents end in `0001.md`. A reference that could mean either is an
        # ambiguous reference, and resolving it anyway would land the supersession
        # on whichever happened to sort first.
        ("0001.md", None),
        ("architecture.postgres", None),
        ("9999-gone.md", None),
    ],
)
def test_reference_resolution(reference, expected):
    """Exact first, then a unique suffix."""
    rels = ["adr/0001.md", "examples/adr/0001.md", "adr/0002.md"]
    base = "notes/new.md" if reference.startswith("../") else "new.md"
    assert replacements.resolve(rels, reference, base) == expected


def test_a_file_beside_the_document_is_meant_before_one_elsewhere():
    paths = ["adr/0001-db.md", "old/adr/0001-db.md", "old/adr/0002-db.md"]
    assert replacements.resolve(paths, "0001-db.md", "old/adr/0002-db.md") == paths[1]


@pytest.mark.parametrize("number", ["ADR-0003", "adr 3", "0003", "3"])
def test_a_decisions_number_names_the_one_file_beside_it_with_that_number(number):
    paths = ["adr/0003-queue.md", "adr/0004-queue.md", "notes/3-things.md"]
    assert replacements.resolve(paths, number, "adr/0004-queue.md") == "adr/0003-queue.md"
    twice = [*paths, "adr/0003-other.md"]
    assert replacements.resolve(twice, number, "adr/0004-queue.md") is None
