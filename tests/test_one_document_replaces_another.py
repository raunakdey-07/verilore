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
from verilore.cli.render import render_recall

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


NODE_FETCH = "Backend packages must use node-fetch for HTTP data fetching."
NATIVE = "Code that runs in Node.js uses the built-in fetch function."


def _shown(answer) -> set[str]:
    return (
        {claim.claim for claim in answer.current_memories}
        | {line.claim for line in answer.closest}
        | {quote for one in answer.candidates for quote in one.quotes}
        | {line.claim for one in answer.moved for line in one.lines}
    )


def test_a_question_about_a_replaced_decision_leads_to_the_one_in_force(folder):
    """People ask in the words of the decision they remember."""
    folder.sync(
        **{
            "0013-use-node-fetch": _decision(
                "Use node-fetch", "Superseded by [14](0014-use-fetch.md)", NODE_FETCH
            ),
            "0014-use-fetch": _decision("Use fetch", "Accepted", NATIVE),
            "0020-tables": _decision("Tables", "Accepted", "Tables have a header row."),
        }
    )
    answer = folder.client.recall("Which packages must use node-fetch for HTTP data fetching?")
    (moved,) = answer.moved
    assert (moved.was, moved.path) == ("0013-use-node-fetch.md", "0014-use-fetch.md")
    assert NATIVE in {line.claim for line in moved.lines}
    # The old line is named by its document and never repeated.
    assert NODE_FETCH not in _shown(answer)
    assert NODE_FETCH not in answer.canonical_json()
    printed = render_recall(answer)
    assert '0014-use-fetch.md ("Use fetch") replaced it' in printed and NODE_FETCH not in printed
    # A question the documents in force answer best is not sent anywhere.
    assert folder.client.recall("Do tables have a header row?").moved == []


def test_a_documents_own_status_is_not_what_it_says(folder):
    """The reader was told that the replacement "says: Status: Accepted"."""
    folder.sync(
        **{
            "0013-node-fetch": f"# Use node-fetch\n\nStatus: Superseded by [14](0014-fetch.md)\n\n"
            f"- {NODE_FETCH}\n",
            "0014-fetch": f"# Use fetch\n\nStatus: Accepted\n\n- {NATIVE}\n",
        }
    )
    answer = folder.client.recall("Which packages must use node-fetch for HTTP data fetching?")
    (moved,) = answer.moved
    assert [line.claim for line in moved.lines] == [NATIVE]
    assert "Status: Accepted" not in render_recall(answer)


def test_it_follows_a_chain_to_its_end(folder):
    folder.sync(
        **{
            "0001-a": _decision("Queue", "Superseded by [2](0002-b.md)", "Jobs go to RabbitMQ."),
            "0002-b": _decision("Queue", "Superseded by [3](0003-c.md)", "Jobs go to Kafka."),
            "0003-c": _decision("Queue", "Accepted", "Work is stored in Postgres."),
        }
    )
    (moved,) = folder.client.recall("Do jobs go to RabbitMQ?").moved
    assert (moved.was, moved.path, moved.waiting) == ("0001-a.md", "0003-c.md", False)


def test_a_replacement_that_is_still_a_draft_is_named_and_not_quoted(folder):
    folder.sync(
        **{
            "0001-a": _decision("Queue", "Superseded by [2](0002-b.md)", "Jobs go to RabbitMQ."),
            "0002-b": _decision("Queue", "Proposed", "Jobs go to Kafka."),
        }
    )
    answer = folder.client.recall("Where do jobs go to?")
    (moved,) = answer.moved
    assert (moved.path, moved.waiting, moved.lines) == ("0002-b.md", True, [])
    assert _shown(answer) == set()
    assert "still a draft" in render_recall(answer)


def test_only_folders_in_scope_are_led_to(folder):
    folder.sync(
        **{
            "a__0001-a": _decision("Queue", "Superseded by [2](0002-b.md)", "Jobs go to RabbitMQ."),
            "a__0002-b": _decision("Queue", "Accepted", "Work is stored in Postgres."),
            "b__0003-c": _decision("Tables", "Accepted", "Tables have a header row."),
        }
    )
    assert folder.client.recall("Do jobs go to RabbitMQ?", path_prefix="b").moved == []
    assert folder.client.recall("Do jobs go to RabbitMQ?", path_prefix="a").moved


def test_the_next_nearest_lines_come_from_more_than_one_document(folder):
    plans = ("annual", "monthly", "trial", "school", "family")
    folder.sync(
        a="---\nstatus: approved\n---\n# Plans\n"
        + "".join(f"- Refunds for {plan} plans take some days.\n" for plan in plans),
        b="---\nstatus: approved\n---\n# Cards\n- Refunds go back to the card that paid.\n",
        c="---\nstatus: approved\n---\n# Tables\n- Tables have a header row.\n",
    )
    answer = folder.client.recall("How long do refunds for annual plans take?")
    shown = [claim.path for claim in answer.current_memories] + [x.path for x in answer.closest]
    assert answer.current_memories[0].claim == "Refunds for annual plans take some days."
    assert "b.md" in shown


#: Each of these withdrew the whole of a decision whose author says that the rest holds. The
#: wordings are from public decision records.
PARTS = [
    "Accepted; its list of required checks is superseded by [ADR-0081](0081-checks.md)",
    "Accepted — except the DMA rule, which was\nsuperseded by [ADR-0081](0081-checks.md)",
    'Decided; "any other type is valid" is\n  superseded by [ADR 81](0081-checks.md)',
    "Accepted (§3's empty field superseded by [ADR-0081](0081-checks.md))",
    "Accepted. Decisions 3 and 4 superseded by ADR-0081",
    "Accepted; its run path (every run saves) is replaced by ADR-0081. The editor stays.",
    "Superseded by [ADR-0081](0081-checks.md) for import spelling",
    "Superseded by ADR-0081 concerning the implementation of access rules",
    "Runtime version gating is superseded by\n[ADR-0081](0081-checks.md).",
    "Accepted (the cadence note superseded by ADR-0081)",
    "Accepted \u2014 **mechanism superseded by [ADR-0081](0081-checks.md)** (2026-07-20)",
    "Accepted. Scope amended in May, and the role half\nsuperseded by [ADR-0081](0081-a.md)",
    "Superseded by: decision 7's rule for a read that fails, replaced by [ADR-0081](0081-a.md)",
    "Accepted. Its terminal boundary is superseded by [ADR-0081](0081-checks.md); the rest stands.",
    "Superseded by ADR-0081 (the inference part) for engine decisions",
]


@pytest.mark.parametrize("status", PARTS)
def test_a_decision_replaced_in_part_still_holds(status):
    body = f"# 12. Checks\n\n## Status\n\n{status}\n\n## Decision\n\n- Run the tests.\n"
    links = markdown_claims.document_links({}, body)
    assert (links.superseded_by, len(links.amended_by)) == ([], 1)
    assert markdown_claims.stated_state(body) != "superseded"


@pytest.mark.parametrize(
    "status",
    [
        "Superseded by [ADR-0081](0081-checks.md)",
        "This decision is superseded by\n[ADR-0081](0081-checks.md), which replaces the script.",
        "Accepted on 2026-10-01, superseded by ADR-0081",
        "Superseded by [ADR-0081](0081-checks.md) for the reasons given there",
        "**ARCHIVED:** This document has been superseded by [ADR-0081](0081-checks.md)",
        "This document has been superseded by [ADR-0081](0081-checks.md) for ongoing work",
        "Superseded by ADR-0081 (flows are now compiled, the old engine was removed)",
        "Superseded by [ADR-0081](0081-checks.md) \u2014 there is no server here any more",
        "Superseded by [ADR-0081](0081-checks.md) (2026-06-17) \u2014 its rules were not kept",
        "Deprecated, superseded by [ADR-0081](0081-checks.md) \u00a77: a chain is a range",
    ],
)
def test_a_decision_replaced_whole_is_still_read_as_that(status):
    body = f"# 12. Checks\n\n## Status\n\n{status}\n\n## Decision\n\n- Run the tests.\n"
    links = markdown_claims.document_links({}, body)
    assert len(links.superseded_by) == 1
    if not status.startswith("Accepted"):
        assert markdown_claims.stated_state(body) == "superseded"


@pytest.mark.parametrize(
    "line",
    [
        "- **Superseded By**: None ([ADR-0014](0014-v3.md) adds v3 alongside v2)",
        "- Supersedes: none (extends [ADR-0014](0014-v3.md))",
        "- Supersedes: — (refines ADR-0014)",
        "**Supersedes:** nothing. It fixes how ADR-0014's outcomes are produced.",
    ],
)
def test_none_with_a_note_names_no_document(line):
    links = markdown_claims.document_links({}, f"# 2. Format v2\n\n{line}\n\nText.\n")
    assert not any(links)


def test_how_much_was_replaced_is_said_on_a_line_of_its_own():
    body = (
        "# 21. Examples\n\n- Status: accepted, supersedes ADR-0020\n"
        "- Supersedes: ADR-0020 (only its decision on the queue; the others stand)\n"
    )
    links = markdown_claims.document_links({}, body)
    assert (links.supersedes, links.amends) == ([], ["ADR-0020"])
    section = "# Drivers\n\nSupersedes: [storage](0001-storage.md#drivers)\n"
    assert markdown_claims.document_links({}, section).supersedes == []


def test_a_rule_replaced_inside_a_list_item_is_that_rule():
    body = (
        "# 13. State\n\n## Decision\n\n- Marks key on the hash of the group.\n"
        "  Superseded by [ADR 25](0025-marks.md): marks key on the hunk.\n- Keep a sidecar.\n"
    )
    assert markdown_claims.document_links({}, body).superseded_by == []


def test_a_decision_that_says_nothing_replaced_it_is_served(folder):
    note = "Superseded By: None ([ADR-0014](0014-v3.md) adds v3 alongside v2)"
    old = f"# 2. Format v2\n\n- **Status**: Accepted\n- {note}\n\n## Decision\n\n"
    folder.sync(
        **{
            "0002-v2": f"{old}- The trailer of format v2 has 56 bytes.\n",
            "0014-v3": _decision("14. Format v3", "Accepted", "Format v3 shares its blocks."),
        }
    )
    assert "The trailer of format v2 has 56 bytes." in folder.lines()


def test_a_proposal_replaced_in_part_is_still_a_proposal():
    for said in ("Proposed; its queue is superseded by ADR-0081", "Proposed, 11 December 2026."):
        body = f"# 12. Checks\n\n## Status\n\n{said}\n\nSupersedes: ADR-0008 (the queue only).\n"
        assert markdown_claims.stated_state(body) == "draft"


@pytest.mark.parametrize(
    "top, whole",
    [
        (
            "Supersedes ADR-0002 (kinds), ADR-0003 and ADR-0008.",
            ["ADR-0002", "ADR-0003", "ADR-0008"],
        ),
        ("Status: Accepted\nSupersedes 0002", ["0002"]),
        ("## Status\n\nAccepted. Supersedes ADR-0002 (a file) for the format of the file.", []),
        ("Status: accepted (clarifies ADR-0013; supersedes ADR-0012 \u00a713)", []),
        ("Status: accepted. Supersedes ADR 13 D13.", []),
        ("- Supersedes: the synchronous access in [0002](0002-store.md)", []),
        ("Supersedes ADR-0054. It keeps ADR-0054 in full except its last rule.", []),
        ("The change was made in October and\nsupersedes ADR-0030. It is in use.", []),
    ],
)
def test_a_newer_document_names_what_it_replaces_by_number(top, whole):
    assert markdown_claims.document_links({}, f"# 14. Files\n\n{top}\n").supersedes == whole
    titled = "# 14. Files (supersedes ADR-0002)\n\nStatus: Accepted\n"
    assert markdown_claims.document_links({}, titled).supersedes == ["ADR-0002"]


def test_a_field_left_empty_replaces_nothing():
    """Every template has the field, and a dash in it had withdrawn an accepted decision."""
    for empty in ("\u2014", "-", "none", "N/A", "nothing", "", "*(none)*", "~", "\u306a\u3057"):
        body = (
            f"# 7. Paper\n\n**Status:** Accepted\n**Superseded by:** {empty}\n\n## Decision\n\nx\n"
        )
        links = markdown_claims.document_links({}, body)
        assert (markdown_claims.stated_state(body), links.superseded_by) == ("approved", [])


def test_a_file_of_several_decisions_is_not_replaced_with_one_of_them():
    body = (
        "# Decisions\n\n## 4. Queue\n\nStatus: Superseded by ADR-5\n\nJobs go to RabbitMQ.\n\n"
        "## 5. Queue again\n\nStatus: Accepted\n\nJobs go to Postgres.\n"
    )
    assert markdown_claims.document_links({}, body).superseded_by == []


def test_what_is_said_of_one_rule_is_not_said_of_the_record():
    body = (
        "# 26. Words\n\nStatus: Accepted\nThe presentation decision in this record is superseded "
        "by\n[0086](0086-popup.md). The rest is in use.\n\n## Context\n\nx\n"
    )
    assert markdown_claims.stated_state(body) == "approved"
    limited = (
        "# 17. D1\n\nStatus: Accepted\nSuperseded by: [ADR 51](0051-d1.md) for the later stages\n"
    )
    assert markdown_claims.stated_state(limited) == "approved"
    titled = "# 5. `CurlForm` is the old form, marked `[Obsolete]`\n\nStatus: Accepted\n"
    assert markdown_claims.stated_state(titled) == "approved"
