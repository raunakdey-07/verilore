"""Build the wheel from a copy of the tree, never in the tree.

`python -m build` writes `build/` and rewrites `verilore.egg-info` where it runs.
The suite runs on several workers that share one checkout: two builds at once fight
over `build/`, and a test on another worker that asks for Verilore's version reads
the metadata while it is being replaced. A `build/` left over from an older run
also puts modules into the wheel that the tree no longer has.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build_wheel(folder: Path) -> Path:
    """The wheel this checkout builds, made inside `folder`."""
    source, out = folder / "source", folder / "dist"
    source.mkdir()
    # What a build reads: the package, and the files at the top (pyproject.toml, the
    # README it names, the licence and the notice).
    for entry in ROOT.iterdir():
        if entry.is_file():
            shutil.copy2(entry, source / entry.name)
    shutil.copytree(
        ROOT / "verilore", source / "verilore", ignore=shutil.ignore_patterns("__pycache__")
    )
    result = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(out)],
        cwd=source,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"wheel build failed:\n{result.stdout}\n{result.stderr}"
    wheels = list(out.glob("*.whl"))
    assert len(wheels) == 1, f"expected one wheel, got {wheels}"
    return wheels[0]
