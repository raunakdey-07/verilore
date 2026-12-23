"""A Markdown table needs no pipe at either end of a row (#419).

GitHub renders `Plan | Price` over `--- | ---` as a table. It was read as one
sentence, so "Plan | Price --- | --- Solo | $9" was served as an approved line.
"""

from __future__ import annotations

import pytest

from verilore.api.services.markdown_claims import extract
from verilore.api.services.parser import chunk_with_heading_paths, extract_sections_with_paths


def _claims(body: str) -> list[str]:
    body = f"# Plans\n\n{body}\n"
    chunks = [
        {**chunk, "order_index": index}
        for index, chunk in enumerate(chunk_with_heading_paths(extract_sections_with_paths(body)))
    ]
    found, warnings = extract(body, chunks, path="plans.md")
    assert warnings == []
    return [claim["claim"] for claim in found]


ROWS = ["Solo: Price: $9; Seats: 1", "Team: Price: $30; Seats: 5"]


@pytest.mark.parametrize(
    "table",
    [
        "Plan | Price | Seats\n--- | --- | ---\nSolo | $9 | 1\nTeam | $30 | 5",
        "Plan | Price | Seats\n:--- | :---: | ---:\nSolo | $9 | 1\nTeam | $30 | 5",
        "Plan | Price | Seats\n-|-|-\nSolo | $9 | 1\nTeam | $30 | 5",
        "| Plan | Price | Seats\n| --- | --- | ---\n| Solo | $9 | 1\n| Team | $30 | 5",
        "Plan | Price | Seats |\n--- | --- | --- |\nSolo | $9 | 1 |\nTeam | $30 | 5 |",
        "| Plan | Price | Seats |\n--- | --- | ---\nSolo | $9 | 1\n| Team | $30 | 5 |",
        "| Plan | Price | Seats |\n| --- | --- | --- |\n| Solo | $9 | 1 |\n| Team | $30 | 5 |",
    ],
    ids=["none", "aligned", "short", "left only", "right only", "mixed", "both"],
)
def test_a_table_is_read_by_row_wherever_its_pipes_are(table):
    assert _claims(table) == ROWS


def test_the_text_around_the_table_is_still_read():
    body = (
        "Prices are reviewed every January.\n\nPlan | Price\n--- | ---\nSolo | $9\n\n"
        "Annual plans are billed once."
    )
    assert sorted(_claims(body)) == [
        "Annual plans are billed once.",
        "Prices are reviewed every January.",
        "Solo: Price: $9",
    ]


def test_a_list_item_after_the_table_is_not_a_row():
    claims = sorted(
        _claims("Plan | Price\n--- | ---\nSolo | $9\n- Choose monthly | yearly billing.")
    )
    assert claims == ["Choose monthly | yearly billing.", "Solo: Price: $9"]


@pytest.mark.parametrize(
    "text",
    [
        "Run ls | grep brief to find the file.",
        # A line of dashes with another number of cells is no separator for it.
        "Use the a | b form in every report.\n--- | --- | ---",
        r"The form a \| b is written with a backslash.",
    ],
    ids=["shell", "other cell count", "escaped"],
)
def test_a_sentence_that_contains_a_pipe_stays_a_sentence(text):
    [claim] = _claims(text)
    assert claim.startswith(text.split(" | ")[0].split("\n")[0][:12])
    assert ": " not in claim
