"""A link to a heading that was renamed fails the documentation check."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "check_doc_paths", ROOT / "scripts" / "check_doc_paths.py"
)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_headings_are_named_as_github_names_them():
    assert check.anchors(
        "# Model-free / lexical mode\n## What's new?\n## Limits\n## Limits\n"
        "```bash\n# a comment\n```\n## The [guide](a.md) for `brief`\n"
    ) == {
        "model-free--lexical-mode",
        "whats-new",
        "limits",
        "limits-1",
        "the-guide-for-brief",
    }


def test_a_dead_heading_is_named_and_a_live_one_is_not(tmp_path):
    (tmp_path / "a.md").write_text(
        "# A\n\n[here](#a) [there](b.md#install) [gone](b.md#setup)\n"
        "`[an example](b.md#nothing)` [elsewhere](https://example.com/x.md#y)\n"
        f"[full]({check.HERE}b.md#gone)\n"
    )
    (tmp_path / "b.md").write_text("# B\n\n## Install\n")
    assert check.dead_anchors({"a.md", "b.md"}, tmp_path) == [
        "a.md: links to b.md#setup, and no heading has it",
        "a.md: links to b.md#gone, and no heading has it",
    ]


def test_every_link_in_this_repository_lands():
    assert check.dead_anchors(check.tracked()) == []
