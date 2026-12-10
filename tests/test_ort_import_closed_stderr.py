"""A closed stderr does not fail a command over a device warning.

The CLI imports onnxruntime with stderr captured, then writes back everything but
onnxruntime's device note. When stderr is a pipe whose reader has gone
(`verilore ... 2>&1 | head`), that write raised `BrokenPipeError` and the command
failed there.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import verilore


def test_the_write_back_survives_a_closed_pipe(tmp_path):
    script = textwrap.dedent("""
        import os, types
        from verilore import ort_import

        def noisy():
            os.write(2, b"a warning someone should see\\n" * 2000)
            return types.ModuleType("onnxruntime")

        ort_import._plain = noisy
        read, write = os.pipe()
        os.close(read)            # nobody will read stderr
        os.dup2(write, 2)
        ort_import.load_dropping_device_notes()
        os.write(1, b"finished")
        """)
    # The child must import the code under test, not whichever verilore is installed.
    root = str(Path(verilore.__file__).resolve().parents[1])
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(filter(None, [root, os.getenv("PYTHONPATH")])),
    }
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, timeout=60, cwd=str(tmp_path), env=env
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == b"finished"
