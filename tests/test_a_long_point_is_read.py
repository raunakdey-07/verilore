"""A point of a list longer than one chunk was left out, and only its author was told."""

from verilore.api.services.markdown_claims import extract
from verilore.api.services.parser import chunk_with_heading_paths, extract_sections_with_paths

LONG = " ".join(f"Server {n} holds the orders of region number {n}." for n in range(60))


def _read(body: str):
    return extract(body, chunk_with_heading_paths(extract_sections_with_paths(body)))


def test_every_sentence_of_it_is_read():
    claims, warnings = _read(f"# Orders\n\n## Decision\n\n- Use PostgreSQL.\n- {LONG}\n")
    said = [claim["claim"] for claim in claims]
    assert "Use PostgreSQL." in said
    assert all(any(f"Server {n} " in one for one in said) for n in (0, 30, 59))
    assert not [one for one in warnings if "no_quote" in str(one)]


def test_it_keeps_the_state_it_was_written_in():
    claims, _ = _read(f"# Orders\n\n## Decision\n\n- [ ] {LONG}\n")
    assert claims and all(claim.get("info_state") == "draft" for claim in claims)
    claims, _ = _read(f"# Orders\n\n## Draft\n\n- {LONG}\n")
    assert claims and all(claim.get("info_state") == "draft" for claim in claims)


def test_one_under_another_point_is_not_read_without_it():
    claims, _ = _read(f"# Orders\n\n## Decision\n\n- We turned down:\n  - {LONG}\n")
    assert all(claim["claim"].startswith("We turned down") for claim in claims)


def test_the_points_after_it_keep_their_keys():
    short, _ = _read("# Orders\n\n## Decision\n\n- Use PostgreSQL.\n- Use one server.\n")
    both, _ = _read(f"# Orders\n\n## Decision\n\n- Use PostgreSQL.\n- {LONG}\n- Use one server.\n")
    keys = {claim["claim"]: claim["key"] for claim in both}
    assert all(keys[claim["claim"]] == claim["key"] for claim in short)
