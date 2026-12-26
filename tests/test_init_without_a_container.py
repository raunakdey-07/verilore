"""`verilore init` on a machine with no database and no container engine.

The first thing the quickstart asked of a new user was to install Podman, and on a Mac to
create and start its virtual machine. The PostgreSQL that comes with the package replaces
that, and these run it for real: a home of its own, nothing exported, no engine on PATH.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from verilore.cli import bundled_postgres, postgres

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    bundled_postgres.impossible() is not None,
    reason=f"cannot run PostgreSQL here: {bundled_postgres.impossible()}",
)


#: The tests' own PostgreSQL answers at the default address, with the default password. A
#: new laptop has nothing there, so the default is moved to a port nothing listens on.
MAIN = """
from verilore.cli import config
config.DEFAULT_LOCAL_DATABASE_URL = "postgresql://mpadmin:secret@localhost:1/verilore"
from verilore.cli.main import app
app(prog_name="verilore")
"""


class Laptop:
    def __init__(self, home: Path) -> None:
        self.data = home / ".verilore"
        self.env = {
            "HOME": str(home),
            # No podman or docker to find.
            "PATH": str(home / "bin"),
            "PYTHONPATH": str(ROOT),
            "VERILORE_DATA_DIR": str(self.data),
            "VERILORE_STATE_DIR": str(home / "state"),
            "VERILORE_LEXICAL": "1",
            "VERILORE_RUNTIME": "0",
        }

    def __call__(self, *args: str, ok: bool = True, **env: str) -> str:
        done = subprocess.run(
            [sys.executable, "-c", MAIN, *args],
            env={**self.env, **env},
            capture_output=True,
            text=True,
            timeout=180,
        )
        assert (done.returncode == 0) is ok, done.stdout + done.stderr
        return done.stdout + done.stderr


@pytest.fixture
def laptop(tmp_path):
    machine = Laptop(tmp_path)
    yield machine
    if (machine.data / "postgres").exists():
        machine("database", "stop")


def test_the_first_commands_need_nothing_else(laptop):
    first = laptop("init")
    assert "Created a local PostgreSQL in" in first and "Verilore is ready." in first
    # Twenty lines of migration log were the first thing a new user saw.
    assert "alembic" not in first
    laptop("remember", "Production uses PostgreSQL.", "--key", "datastore")
    assert "Production uses PostgreSQL." in laptop("recall", "What database does production use?")
    assert "11/11 passed" in laptop("doctor")
    assert "running: 127.0.0.1:" in laptop("database", "status")


def test_it_starts_again_after_the_machine_restarts_and_init_changes_nothing(laptop):
    laptop("init")
    laptop("remember", "Production uses PostgreSQL.", "--key", "datastore")
    config = (laptop.data / "config.toml").read_text()
    assert "Stopped." in laptop("database", "stop")
    assert "stopped: 127.0.0.1:" in laptop("database", "status")
    assert "Production uses PostgreSQL." in laptop("recall", "What database does production use?")
    assert "Created" not in laptop("init")
    assert (laptop.data / "config.toml").read_text() == config

    # A lost config file loses nothing: the same database is found and recorded.
    (laptop.data / "config.toml").unlink()
    laptop("init")
    assert (laptop.data / "config.toml").read_text() == config
    assert "Production uses PostgreSQL." in laptop("recall", "What database does production use?")


def test_only_its_owner_can_read_it_and_only_this_machine_can_reach_it(laptop):
    laptop("init")
    assert (laptop.data / "postgres").stat().st_mode & 0o077 == 0
    assert (laptop.data / "config.toml").stat().st_mode & 0o077 == 0
    address = (laptop.data / "postgres" / "verilore.url").read_text().strip()
    user, _, rest = address.removeprefix("postgresql://").partition(":")
    password, _, place = rest.partition("@")
    assert user == "mpadmin" and password != "secret" and len(password) > 24
    assert place.startswith("127.0.0.1:")
    settings = (laptop.data / "postgres" / "postgresql.conf").read_text()
    assert "listen_addresses = '127.0.0.1'" in settings
    wrong = address.replace(password, "secret")
    assert "rejected the credentials" in laptop("recall", "anything", ok=False, DATABASE_URL=wrong)


def test_a_database_someone_named_is_the_one_used(laptop):
    """An exported address, or `--database-url`, is never swapped for a new database."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        nobody = f"postgresql://me:me@127.0.0.1:{probe.getsockname()[1]}/mine"
    laptop("init", ok=False, DATABASE_URL=nobody)
    laptop("init", "--database-url", nobody, ok=False)
    assert not (laptop.data / "postgres").exists()


def test_a_container_can_still_be_asked_for(laptop):
    said = laptop("init", ok=False, VERILORE_LOCAL_DATABASE="container")
    assert "No container engine" in said and not (laptop.data / "postgres").exists()


def _made_to_crash(library: Path) -> None:
    """Fill a library's code with `ud2`, which every x86 processor refuses, or with zeros,
    which every ARM one does: what AVX-512 is to a processor that has none."""
    held = bytearray(library.read_bytes())
    table, size, count, names = struct.unpack_from("<Q", held, 40) + struct.unpack_from(
        "<3H", held, 58
    )
    sections = [struct.unpack_from("<2I4Q", held, table + size * n) for n in range(count)]
    for name, _, _, _, start, length in sections:
        if held[sections[names][4] + name :].startswith(b".text\0"):
            crash = b"\x0f\x0b" if platform.machine() == "x86_64" else b"\0\0"
            held[start : start + length] = crash * (length // 2) + b"\0" * (length % 2)
    library.write_bytes(held)


@pytest.mark.skipif(sys.platform != "linux", reason="edits a Linux library")
def test_a_processor_that_cannot_run_it_gets_a_container_instead(laptop, tmp_path):
    """The pgvector of one published version is compiled with AVX-512. Without it the
    server was killed inside `init`, which said "Migration failed"."""
    package = bundled_postgres._programs().parents[1]
    copy = tmp_path / "site" / package.name
    shutil.copytree(package / "pginstall", copy / "pginstall", symlinks=True)
    (copy / "__init__.py").touch()
    libraries = package.with_name(f"{package.name}.libs")
    if libraries.exists():
        shutil.copytree(libraries, copy.with_name(libraries.name))
    _made_to_crash(copy / "pginstall" / "lib" / "postgresql" / "vector.so")
    works = laptop.env["PYTHONPATH"]
    laptop.env["PYTHONPATH"] = f"{copy.parent}{os.pathsep}{ROOT}"
    why = "does not run on this computer (signal 4: Illegal instruction)"

    said = laptop("init", ok=False)
    assert why in said and "No container engine" in said
    assert "Migration failed" not in said and "Using a container" not in said
    # Nothing is left that a later `init` would take for a database.
    assert not (laptop.data / "postgres").exists()

    # Every later command knows too, and does not send anyone back to `init`.
    assert why in laptop("doctor", ok=False)
    refused = laptop("recall", "anything", ok=False)
    assert postgres.runtime_install_command() in refused

    # With an engine, `init` goes on to it.
    engine = tmp_path / "bin" / "podman"
    engine.parent.mkdir()
    engine.write_text(f"#!/bin/sh\necho \"$1\" >> '{tmp_path}/asked'\n")
    engine.chmod(0o755)
    said = laptop("init", ok=False)
    assert why in said and "Using a container instead." in said
    assert "ps" in (tmp_path / "asked").read_text()
    engine.unlink()

    # A later version of the package may run here. `init` tries, and that is forgotten.
    laptop.env["PYTHONPATH"] = works
    assert "Created a local PostgreSQL" in laptop("init")
    assert "11/11 passed" in laptop("doctor")


@pytest.mark.skipif(
    platform.machine() != "x86_64" or sys.platform != "linux" or not shutil.which("objdump"),
    reason="reads x86 code with objdump",
)
def test_the_pgvector_in_the_wheel_needs_no_avx_512():
    """Most laptops have none. A new version is compiled by whatever machine built it, so
    this is what an update of the package has to pass."""
    library = bundled_postgres._programs().parent / "lib" / "postgresql" / "vector.so"
    code = subprocess.run(["objdump", "-d", str(library)], capture_output=True, text=True)
    assert code.returncode == 0
    needing, function = set(), ""
    for line in code.stdout.splitlines():
        named = re.match(r"[0-9a-f]+ <(.+)>:", line)
        if named:
            function = named.group(1)
            continue
        parts = line.split("\t")
        # 62 begins an AVX-512 instruction, all of whose names begin with a "v".
        if len(parts) > 2 and parts[1].startswith("62 ") and parts[2].startswith("v"):
            needing.add(function)
    # These two are called only after asking the processor.
    assert {name for name in needing if "Avx512" not in name} == set()


def test_the_wheel_holds_the_version_the_data_is_written_by():
    """A new major version cannot read the data an older one wrote. A dependency update
    that brings one has to come with a way to move the data, so it fails here first."""
    said = bundled_postgres._run("postgres", "--version").stdout
    assert said.split()[2].split(".")[0] == "16", said
