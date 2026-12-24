"""A document that says it replaces another, or part of one, is believed.

Each case was a wrong answer. "Supersedes: 0001-datastore.md" in an accepted decision was
refused unless both files had the same number of lines, and the old decision went on
answering. An amendment took out whichever line came first under the same heading.
"""

from __future__ import annotations

import uuid

import pytest

from verilore import Verilore
from verilore.api.services import markdown_claims, replacements

PROTOCOL = """---
status: approved
---
# Protocol
- Samples are stored for 48 hours.
- The dose is 5 mg.
- Visits happen every 2 weeks.
"""


def _amendment(says: str, line: str = "Samples are stored for 60 hours.", title="Amendment 1"):
    return f"---\nstatus: approved\n{says}\n---\n# {title}\n- {line}\n"


def _decision(title: str, status: str, *lines: str) -> str:
    return f"# {title}\n\n## Status\n\n{status}\n\n## Decision\n\n" + "".join(
        f"- {line}\n" for line in lines
    )


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """Write files, sync the folder, and read what is in force."""
    monkeypatch.setenv("VERILORE_LEXICAL", "1")
    monkeypatch.setenv("VERILORE_RUNTIME", "0")

    class Folder:
        client = Verilore(f"replaces-{uuid.uuid4().hex[:12]}")

        def sync(self, **files):
            for name, text in files.items():
                path = tmp_path / (name.replace("__", "/") + ".md")
                path.parent.mkdir(parents=True, exist_ok=True)
                if text is None:
                    path.unlink()
                else:
                    path.write_text(text, encoding="utf-8")
            self.summary = self.client.sync(str(tmp_path))
            assert self.summary.failed == 0, self.summary.errors
            return self

        def lines(self, **when):
            found = self.client.memory.current(**when).current_memories
            return sorted(claim.claim for claim in found)

        def ingest(self, text, path):
            self.client._run(
                self.client._ingestion.ingest_file(
                    content=text, path=path, corpus_id=self.client._corpus_id(write=True)
                )
            )

    return Folder()


STORED = "Samples are stored for {} hours."
REST = ["The dose is 5 mg.", "Visits happen every 2 weeks."]


def test_an_amendment_replaces_the_line_it_restates_and_nothing_else(folder):
    folder.sync(protocol=PROTOCOL, amendment=_amendment("amends: protocol.md"))
    assert folder.lines() == [STORED.format(60), *REST]
    assert folder.summary.replaced == [
        {
            "by": "amendment.md",
            "of": "protocol.md",
            "kind": "amends",
            "lines": [STORED.format(48)],
            "since": None,
            "problem": None,
        }
    ]
    assert folder.client.memory.review().open_items == 0
    draft = folder.client.memory.check("Samples are stored for 48 hours.")
    assert [finding.quote for finding in draft.findings] == ["48 hours"]
    old = folder.client.memory.history(query="samples stored").historical_memories
    assert STORED.format(48) in [claim.claim for claim in old]


def test_the_same_heading_and_position_is_not_the_same_line(folder):
    """The dose replaced the storage time, because both came first under "Protocol"."""
    line = "The dose is 10 mg."
    folder.sync(protocol=PROTOCOL, z=_amendment("amends: protocol.md", line, "Protocol"))
    assert folder.lines() == [STORED.format(48), line, "Visits happen every 2 weeks."]


def test_what_was_replaced_stays_replaced_until_the_amendment_goes(folder):
    folder.sync(protocol=PROTOCOL).sync(amendment=_amendment("amends: protocol.md"))
    assert STORED.format(48) not in folder.lines()
    folder.sync(protocol=PROTOCOL + "- Follow-up is by phone.\n")
    assert folder.lines() == ["Follow-up is by phone.", STORED.format(60), *REST]
    folder.sync()
    assert (folder.summary.changed, folder.summary.unchanged) == (0, 2)
    folder.sync(amendment=None)
    assert folder.lines() == ["Follow-up is by phone.", STORED.format(48), *REST]


def test_one_file_ingested_again_by_itself_keeps_what_the_sync_found(folder):
    folder.sync(protocol=PROTOCOL, amendment=_amendment("amends: protocol.md"))
    folder.ingest(PROTOCOL + "- Follow-up is by phone.\n", path="protocol.md")
    assert folder.lines() == ["Follow-up is by phone.", STORED.format(60), *REST]


def test_an_amendment_ingested_by_itself_replaces_its_line(folder):
    folder.ingest(PROTOCOL, path="protocol.md")
    folder.ingest(_amendment("amends: protocol.md"), path="amendment.md")
    assert folder.lines() == [STORED.format(60), *REST]


def test_a_replacement_with_a_start_date_waits_for_it(folder):
    says = "amends: protocol.md\nvalid_from: 2031-03-01"
    folder.sync(protocol=PROTOCOL, amendment=_amendment(says))
    assert folder.lines(valid_at="2031-02-28T00:00:00Z") == [STORED.format(48), *REST]
    assert folder.lines(valid_at="2031-03-01T00:00:00Z") == [STORED.format(60), *REST]


def test_a_new_document_from_a_date_leaves_no_gap(folder):
    new = "# Protocol 2\n- Samples are frozen on the day.\n"
    says = "---\nstatus: approved\nsupersedes: protocol.md\nvalid_from: 2031-03-01\n---\n"
    folder.sync(protocol=PROTOCOL, protocol2=says + new)
    assert len(folder.lines(valid_at="2031-02-28T00:00:00Z")) == 3
    assert folder.lines(valid_at="2031-03-01T00:00:00Z") == ["Samples are frozen on the day."]


@pytest.mark.parametrize("says", ["Supersedes: 0001-db.md", "Supersedes ADR-0001"])
def test_an_accepted_decision_replaces_the_whole_of_the_one_it_names(folder, says):
    """However many lines each has: this was refused, and MySQL went on being served."""
    old = _decision("1. Database", "Accepted", "Orders are stored in MySQL.", "Use InnoDB.")
    new = _decision("2. Database again", f"Accepted\n\n{says}", "Orders are stored in Postgres.")
    linked = new.replace("Supersedes ADR-0001", "Supersedes [1. Database](0001-db.md)")
    folder.sync(**{"0001-db": old, "0002-db": linked})
    assert folder.lines() == ["Orders are stored in Postgres."]
    assert "superseded" in folder.client.memory.brief().withheld


def test_a_proposal_replaces_nothing_until_it_is_accepted(folder):
    old = _decision("1. Database", "Accepted", "Orders are stored in MySQL.")
    new = _decision("2. Database", "Proposed, supersedes ADR-0001", "Orders are in Postgres.")
    folder.sync(**{"0001-db": old, "0002-db": new})
    assert folder.lines() == ["Orders are stored in MySQL."]
    assert folder.summary.replaced == []
    folder.sync(**{"0002-db": new.replace("Proposed", "Accepted")})
    assert folder.lines() == ["Orders are in Postgres."]


def test_the_first_of_three_does_not_come_back(folder):
    texts = {
        "0001-db": _decision("1. Database", "Accepted", "Orders are stored in MySQL."),
        "0002-db": _decision("2. Database", "Superseded by ADR-3\n\nSupersedes: 0001-db.md", "B."),
        "0003-db": _decision("3. Database", "Accepted", "Orders are stored in SQLite."),
    }
    folder.sync(**texts)
    assert folder.lines() == ["Orders are stored in SQLite."]


def test_the_way_adr_tools_writes_it(folder):
    pool = "The connection pool holds {} connections."
    folder.sync(
        **{
            "0001-db": _decision(
                "1. Database",
                "Accepted\n\nAmended by [2. Pool](0002-pool.md)",
                "Orders are stored in MySQL.",
                pool.format(10),
            ),
            "0002-pool": _decision(
                "2. Pool", "Accepted\n\nAmends [1. Database](0001-db.md)", pool.format(40)
            ),
        }
    )
    assert folder.lines() == ["Orders are stored in MySQL.", pool.format(40)]


def test_what_replaces_nothing_says_why(folder):
    folder.sync(protocol=PROTOCOL, amendment=_amendment("amends: protocol.md", "Use gloves."))
    assert len(folder.lines()) == 4
    assert folder.summary.ok and folder.summary.warnings == []
    assert [one["lines"] for one in folder.summary.replaced] == [[]]
    folder.sync(amendment=_amendment("amends: protocol.md\nvalid_until: 2031-01-01"))
    assert folder.summary.warnings == ["amendment.md: only_for_a_time"]
    folder.sync(amendment=_amendment("amends: gone.md"))
    assert folder.summary.warnings == ["amendment.md: supersession_unresolved"]
    assert "gone.md is not one document here" in folder.summary.errors[0]


def test_two_that_replace_each_other_are_both_served(folder):
    folder.sync(
        a=_amendment("supersedes: b.md", "The door code changes weekly."),
        b=_amendment("supersedes: a.md", "Lunch is at noon."),
    )
    assert folder.lines() == ["Lunch is at noon.", "The door code changes weekly."]
    assert sorted(folder.summary.warnings) == [
        "a.md: each_replaces_the_other",
        "b.md: each_replaces_the_other",
    ]


@pytest.mark.parametrize(
    "line, links",
    [
        ("Amends: 0003-pool.md", ["0003-pool.md"]),
        ("**Amends:** [3](0003-pool.md), [4](0004-db.md)", ["0003-pool.md", "0004-db.md"]),
        ("Amends [3. Pool](0003-pool.md)", ["0003-pool.md"]),
        ("Amends the 2024 contract.", []),
        ("Amends: the 2024 contract", []),
        ("Amends [the law](https://example.org/law).", []),
        ("This amends [3](0003-pool.md) in one place.", []),
    ],
)
def test_which_lines_declare_an_amendment(line, links):
    assert markdown_claims.document_links({}, f"# T\n\n{line}\n").amends == links
    assert markdown_claims.is_declaration(line) == bool(links)


def test_two_lines_that_could_each_be_meant_are_left_for_a_person():
    old = ["The north room holds 40 people.", "The south room holds 40 people."]
    assert replacements.pair_lines(["The room holds 60 people."], old) == {}
    assert replacements.pair_lines(["The south room holds 60 people."], old) == {0: 1}
    assert replacements.pair_lines([old[0]], old) == {}


@pytest.mark.parametrize(
    "new, old, replaces",
    [
        ("Orders are stored in PostgreSQL.", "Orders are stored in MySQL.", True),
        ("Samples are kept in the fridge.", "Samples are kept in the freezer.", True),
        ("Refunds are paid by card.", "Refunds are paid within 14 days.", False),
        ("Samples are shipped in dry ice.", "Samples are stored for 48 hours.", False),
        ("Never share a password by email.", "Never share a password by phone.", True),
        ("Database: PostgreSQL", "Database: MySQL", True),
        ("Database: PostgreSQL", "Queue: RabbitMQ", False),
        ("Date: 2026-06-01", "Date: 2026-01-10", False),
    ],
)
def test_what_counts_as_restating_a_line(new, old, replaces):
    assert bool(replacements.pair_lines([new], [old])) is replaces
