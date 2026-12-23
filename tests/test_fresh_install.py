"""The daily install check: what it caps, and what it opens on GitHub."""

from __future__ import annotations

import json

import pytest

from scripts.ci import fresh_install as fi

PYPROJECT = """dependencies = [
    "tokenizers>=0.15.0",
    "sqlalchemy[asyncio]>=2.0.0,<3",
    "mcp>=2.1.0",
]
mcp = ["mcp>=2.1.0"]
"""


@pytest.fixture
def root(tmp_path):
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    (tmp_path / "requirements.txt").write_text("-r requirements-runtime.txt\nblack>=24.0.0\n")
    (tmp_path / "requirements-runtime.txt").write_text("tokenizers>=0.15.0\nfastapi>=0.110.0\n")
    return tmp_path


@pytest.mark.parametrize(
    "old, new, bound", [("0.23.3", "1.0.0", "1"), ("2.3.0", "2.4.0", "2.4.0"), ("1.9", "3.0", "3")]
)
def test_a_cap_stops_at_the_major_that_broke_or_at_the_exact_version(old, new, bound):
    assert fi.upper_bound(old, new) == bound


def test_a_cap_goes_into_every_file_that_declares_the_package(root):
    touched = fi.add_cap(root, "tokenizers", "0.23.3", "1.0.0", "2026-12-22")

    assert [path.name for path in touched] == ["pyproject.toml", "requirements-runtime.txt"]
    assert '    "tokenizers>=0.15.0,<1",\n' in (root / "pyproject.toml").read_text()
    assert "\ntokenizers>=0.15.0,<1\n" in (root / "requirements-runtime.txt").read_text()
    assert "fastapi>=0.110.0\n" in (root / "requirements-runtime.txt").read_text()


def test_a_cap_replaces_an_older_one_and_keeps_the_extra(root):
    fi.add_cap(root, "SQLAlchemy", "2.1.0", "2.2.0", "2026-12-22")
    assert '    "sqlalchemy[asyncio]>=2.0.0,<2.2.0",\n' in (root / "pyproject.toml").read_text()


def test_a_package_nothing_declares_is_left_alone(root):
    assert fi.add_cap(root, "starlette", "1.10.0", "1.11.0", "2026-12-22") == []


def test_the_culprit_is_the_one_package_whose_old_version_works(monkeypatch):
    good = fi.Result(True, versions={"tokenizers": "0.23.3", "mcp": "2.3.0", "tqdm": "4.70.1"})
    bad = fi.Result(False, versions={"tokenizers": "1.0.0", "mcp": "2.4.0", "tqdm": "4.70.2"})
    tried = []

    def install(source, *, pins):
        tried.extend(pins)
        return fi.Result("tokenizers" in pins)

    monkeypatch.setattr(fi, "try_install", install)
    assert fi.find_culprit(".", bad, good) == ("tokenizers", "0.23.3", "1.0.0")
    assert tried == ["mcp", "tokenizers"]  # declared packages first, so never tqdm


BROKEN = {"ok": False, "step": "verilore recall", "output": "no attribute"}
WORKS = {"ok": True, "step": "", "output": ""}


@pytest.fixture
def github(monkeypatch):
    """`gh` and `git`, recorded. `github.issues` is what is already open."""

    class Recorder:
        issues: list[dict] = []
        pulls: list[dict] = []
        calls: list[tuple] = []

    recorder = Recorder()
    recorder.calls = []

    def gh(*arguments):
        recorder.calls.append(arguments)
        if arguments[:2] == ("issue", "list"):
            return json.dumps(recorder.issues)
        if arguments[:2] == ("pr", "list"):
            return json.dumps(recorder.pulls)
        return "https://github.com/o/r/issues/7"

    monkeypatch.setattr(fi, "_gh", gh)
    monkeypatch.setattr(fi, "add_cap", lambda root, *culprit: [root / "pyproject.toml"])
    monkeypatch.setattr(fi, "_git", lambda *arguments: recorder.calls.append(("git", *arguments)))
    recorder.made = lambda: [c[:2] for c in recorder.calls if c[1] in ("create", "close")][1:]
    return recorder


FIXED = {
    "published": BROKEN,
    "main": BROKEN,
    "culprit": ("tokenizers", "0.23.3", "1.0.0"),
    "fixed": ["pyproject.toml"],
    "found_on": "2026-12-22",
}


def test_a_fix_that_passed_becomes_an_issue_and_a_pull_request_that_closes_it(github):
    fi.publish(FIXED)
    assert github.made() == [("issue", "create"), ("pr", "create")]
    assert "Closes #7" in github.calls[-1][-1]


def test_the_next_day_opens_nothing_twice(github):
    github.issues = [{"number": 7, "title": "tokenizers 1.0.0 breaks a fresh install"}]
    github.pulls = [{"number": 8}]
    fi.publish(FIXED)
    assert github.made() == []


def test_a_fix_that_is_only_on_main_asks_for_a_release(github):
    fi.publish({"published": BROKEN, "main": WORKS})
    assert github.made() == [("issue", "create")]
    assert fi.RELEASE_ISSUE in github.calls[-1]


def test_a_working_release_closes_the_request_for_one(github):
    github.issues = [{"number": 9, "title": fi.RELEASE_ISSUE}]
    fi.publish({"published": WORKS, "main": WORKS})
    assert github.made() == [("issue", "close")]


def test_a_break_nothing_explains_is_still_reported(github):
    fi.publish({"published": WORKS, "main": BROKEN})
    assert github.made() == [("issue", "create")]
    assert fi.UNKNOWN_ISSUE in github.calls[-1]
