"""Scale on a kit shaped the way brands write one: many keys, no conflicts.

The older scale fixture (`m0117_scale.py`) spreads every claim over a constant 291
keys, so the claims per key, and the pairs that conflict, grow with the corpus.
It is kept as a worst case for conflict detection. This one is the ordinary
case: approved Markdown, 50 bullet lines per file, each about its own subject
(a price, a delivery time, a banned word, a refund window, a plan feature).

    python scripts/benchmark/realistic_scale.py --claims 6000 --out result.json

It writes the kit to a temporary folder, syncs it into a new corpus through the
public SDK, then times recall, brief and check three times each in the same
process: the first call is what a one-off CLI command pays, the later ones what a
warm process (the runtime, the server, an app) pays. Set `VERILORE_READ_CACHE=1`
to measure with the read cache. Point `HF_HOME` at a stand-in model to time
everything but inference, which is what the published figures do.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

LINES_PER_FILE = 50
PLANS = ("Lite", "Pro", "Team", "Scale", "Enterprise")
CALLS = (
    ("recall", lambda v: v.memory.query("How much is the Pro plan?")),
    ("brief", lambda v: v.memory.brief(task="Write a LinkedIn post about the Pro plan")),
    (
        "check",
        lambda v: v.memory.check("The Pro plan is just €12 a month, with delivery in 2 days."),
    ),
)


def write_kit(root: Path, claims: int, seed: int = 5) -> int:
    """Write `claims` approved lines, 50 to a file, and return the number of files."""
    rng = random.Random(seed)
    files = max(1, claims // LINES_PER_FILE)
    for f in range(files):
        lines = ["---", "status: approved", "---", f"# Section {f}", ""]
        for i in range(LINES_PER_FILE):
            plan = rng.choice(PLANS)
            lines.append(
                (
                    f"- The {plan} plan {f}-{i} costs €{rng.randint(3, 400)} a month.",
                    f"- Delivery to city {f}-{i} takes {rng.randint(1, 9)} days.",
                    f"- Never use the word 'term{f}x{i}' in "
                    f"{rng.choice(['email', 'LinkedIn', 'Instagram'])} copy.",
                    f"- The refund window for item {f}-{i} is {rng.randint(7, 60)} days.",
                    f"- Feature {f}-{i} is included in the {plan} plan.",
                )[i % 5]
            )
        (root / f"kit{f:04d}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return files


def _commit(package_dir: str) -> str | None:
    """The commit the measured code came from: an editable install's version can lag."""
    try:
        out = subprocess.run(
            ["git", "-C", package_dir, "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip() or None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--claims", type=int, default=6000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    import verilore
    from verilore import Verilore, __version__

    corpus = f"scale-{args.claims}-{uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory() as folder:
        files = write_kit(Path(folder), args.claims)
        memory = Verilore(corpus)
        start = time.perf_counter()
        synced = memory.sync(folder)
        sync_ms = (time.perf_counter() - start) * 1000

    memory.memory.query("warm up the model")
    timings: dict[str, list[float]] = {}
    for label, call in CALLS:
        timings[label] = []
        for _ in range(args.repeats):
            start = time.perf_counter()
            call(memory)
            timings[label].append(round((time.perf_counter() - start) * 1000))

    result = {
        "verilore": __version__,
        "commit": _commit(os.path.dirname(verilore.__file__)),
        "claims": getattr(synced, "claim_count", None),
        "files": files,
        "read_cache": os.getenv("VERILORE_READ_CACHE", "") == "1",
        "sync_ms": round(sync_ms),
        "ms": timings,
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
    }
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
