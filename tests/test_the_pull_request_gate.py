"""The workflow in docs/integration/ci-gate.md does what the page says.

Its own steps are taken from the page and run on a pull request made here, all but
`pip install` and `verilore init`: this suite brings both.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import yaml

PAGE = Path(__file__).resolve().parents[1] / "docs/integration/ci-gate.md"

POLICY = "---\nstatus: approved\n---\n# Refunds\n\n- Refunds are accepted within 30 days.\n"


def _steps() -> tuple[str, str]:
    block = PAGE.read_text(encoding="utf-8").split("```yaml\n")[1].split("```")[0]
    steps = yaml.safe_load(block)["jobs"]["check"]["steps"]
    runs = [step["run"] for step in steps if "run" in step]
    assert runs[:2] == ["pip install verilore", "verilore init"]
    return runs[2], runs[3]


@pytest.fixture
def pull_request(tmp_path):
    repo, tools = tmp_path / "repo", tmp_path / "bin"
    repo.mkdir(), tools.mkdir()
    verilore = tools / "verilore"
    verilore.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m verilore.cli.main "$@"\n')
    verilore.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "VERILORE_LEXICAL": "1",
        "VERILORE_RUNTIME": "0",
    }
    corpus = f"gate-{uuid.uuid4().hex[:12]}"

    def git(*words):
        who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
        ran = subprocess.run(["git", *who, *words], cwd=repo, capture_output=True, text=True)
        assert ran.returncode == 0, ran.stderr
        return ran.stdout.strip()

    def opened(files: dict[str, str]):
        git("init", "-q")
        (repo / "policies").mkdir()
        (repo / "policies/refunds.md").write_text(POLICY)
        (repo / "old post.md").write_text("Refunds are accepted within 7 days.\n")
        git("add", "-A"), git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        for name, body in files.items():
            (repo / name).parent.mkdir(exist_ok=True)
            (repo / name).write_text(body)
        git("add", "-A"), git("commit", "-qm", "change")
        ran = None
        for step in _steps():
            ran = subprocess.run(
                ["bash", "-e", "-o", "pipefail", "-c", step.replace("approved", corpus)],
                cwd=repo,
                env={**env, "BASE": base},
                capture_output=True,
                text=True,
                timeout=120,
            )
            if ran.returncode:
                break
        return ran

    return opened


@pytest.mark.skipif(not (shutil.which("bash") and shutil.which("git")), reason="needs bash and git")
@pytest.mark.parametrize(
    "files, passes, said",
    [
        ({"site/f a q.md": "Refunds are accepted within 30 days.\n"}, True, ""),
        ({"site/f a q.md": "Refunds are accepted within 60 days.\n"}, False, "60 days"),
        (
            {"a.md": "Refunds are accepted within 60 days.\n", "z.md": "Hello.\n"},
            False,
            "60 days",
        ),
        # The policy changes in the same pull request as the page that quotes it.
        (
            {
                "policies/refunds.md": POLICY.replace("30", "60"),
                "faq.md": "Refunds are accepted within 60 days.\n",
            },
            True,
            "",
        ),
        ({"policies/bad.md": "---\nstatus: [\n---\n- A line.\n"}, False, "bad.md"),
    ],
)
def test_the_gate(pull_request, files, passes, said):
    ran = pull_request(files)
    assert (ran.returncode == 0) is passes, ran.stdout + ran.stderr
    assert said in ran.stdout + ran.stderr
    assert "old post" not in ran.stdout
