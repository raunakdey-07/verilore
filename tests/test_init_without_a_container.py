"""`verilore init` on a machine with no database and no container engine.

The first thing the quickstart asked of a new user was to install Podman, and on a Mac to
create and start its virtual machine. The PostgreSQL that comes with the package replaces
that, and these run it for real: a home of its own, nothing exported, no engine on PATH.
"""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

from verilore.cli import bundled_postgres

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    bundled_postgres.unavailable() is not None,
    reason=f"cannot run PostgreSQL here: {bundled_postgres.unavailable()}",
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


def test_the_wheel_holds_the_version_the_data_is_written_by():
    """A new major version cannot read the data an older one wrote. A dependency update
    that brings one has to come with a way to move the data, so it fails here first."""
    said = bundled_postgres._run("postgres", "--version").stdout
    assert said.split()[2].split(".")[0] == "16", said
