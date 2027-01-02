"""A chunk boundary never falls inside a list item.

The chunker cuts a long run of bullets at the start of a statement, so each bullet
lands whole in one chunk and its claim has quotable evidence. It then trimmed a
trailing conjunction or preposition off every cut -- including a cut that already
sat on a statement boundary -- so a bullet ending "is for." was cut after "is",
split across two chunks, and its claim was lost with `claim_extraction_no_quote`.
The README and CHANGELOG both lost claims that way.
"""

from verilore.api.services.markdown_claims import claims_for
from verilore.api.services.parser import (
    chunk_with_heading_paths,
    extract_sections_with_paths,
    parse_markdown,
)

ENDINGS = ["what it is for.", "what it was built on.", "who it is with.", "the extra is for."]


def _bullets(count: int = 16) -> list[str]:
    return [
        f"- **Limit number {n} is written here.** This line is long enough to wrap\n"
        f"  onto a second line, and it ends by saying {ENDINGS[n % len(ENDINGS)]}"
        for n in range(count)
    ]


def _document(bullets: list[str]) -> str:
    return "# What it does not do\n\n" + "\n".join(bullets) + "\n"


def _chunks(document: str) -> list[str]:
    _, body = parse_markdown(document)
    return [c["text"] for c in chunk_with_heading_paths(extract_sections_with_paths(body))]


def test_the_list_is_long_enough_to_be_split():
    assert len(_chunks(_document(_bullets()))) > 1


def test_every_bullet_lands_whole_in_one_chunk():
    bullets = _bullets()
    chunks = _chunks(_document(bullets))
    for bullet in bullets:
        assert any(bullet in chunk for chunk in chunks), bullet


def test_no_claim_is_lost_to_a_boundary():
    metadata, body = parse_markdown(_document(_bullets()))
    records = [
        {**chunk, "order_index": i}
        for i, chunk in enumerate(chunk_with_heading_paths(extract_sections_with_paths(body)))
    ]
    derived, warnings = claims_for(metadata, body, records, path="limits.md")
    assert [w.as_dict() for w in warnings] == []
    assert len(derived["claims"]) == 16


def test_an_item_that_begins_early_in_a_long_run_is_not_cut():
    """Only a boundary past the middle of a chunk was used, and the item after it was cut."""
    short = "5. " + "We use vendors to run the service, and a list says who they are. " * 8
    long = "6. " + "The law says what we may do with data you share, and we do only that. " * 10
    last = "7. The addendum applies when the regulation does."
    short, long = short.strip(), long.strip()
    assert len(short) < 600 and len(short) + len(long) > 1200
    document = "\n".join(["# Terms", "", short, long, last, ""])
    _, body = parse_markdown(document)
    chunks = chunk_with_heading_paths(extract_sections_with_paths(body))
    assert all(any(item in c["text"] for c in chunks) for item in (short, long, last))
