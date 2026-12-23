"""The Docker image copies the source and does not install it, so the API must
start where no `verilore` package metadata exists."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

WITHOUT_METADATA = """
import importlib.metadata as metadata
real = metadata.version
def version(name):
    if name == "verilore":
        raise metadata.PackageNotFoundError(name)
    return real(name)
metadata.version = version
from verilore.api.main import app
print(app.version)
"""


def test_the_api_starts_from_a_source_tree_that_is_not_installed():
    ran = subprocess.run(
        [sys.executable, "-c", WITHOUT_METADATA],
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
        env={**os.environ, "VERILORE_LEXICAL": "1"},
    )
    assert ran.returncode == 0, ran.stderr[-600:]
    declared = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    assert ran.stdout.split()[-1] == declared["project"]["version"]
