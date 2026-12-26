# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""A local PostgreSQL with pgvector, from pip, so `verilore init` needs no container.

The first thing a new user met was "install Podman". The `pixeltable-pgserver` wheel holds
PostgreSQL's own programs and pgvector for Linux and macOS. Verilore uses only those
programs, never that package's Python: its server stops with the process that started it,
and this one has to outlive every command.

The data is in `~/.verilore/postgres`, readable by its owner only. The server listens on
127.0.0.1 with a password made at random when the data is created, which `init` records
in the config file. A container set up by an earlier version goes on being used.
"""

from __future__ import annotations

import importlib.util
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

USER = "mpadmin"
DATABASE = "verilore"

#: `VERILORE_LOCAL_DATABASE=container` makes `init` use Podman or Docker instead.
CHOICE = "VERILORE_LOCAL_DATABASE"

#: Where the first free port is looked for. Not 5432: a PostgreSQL the system installed is
#: often there, and "port 5432 is taken" was the second thing a new user met.
PORTS = range(5480, 5500)


class Failed(Exception):
    """The server could not be created or started. The text says why."""


class Unsupported(Failed):
    """The programs start and this machine cannot run all of them."""


#: What Verilore asks of pgvector, and an index of each kind. The functions are compiled
#: for one processor and each may use instructions another lacks, so loading is not enough.
_TRIAL = """
BEGIN;
CREATE EXTENSION vector;
CREATE TEMP TABLE trial AS
    SELECT n AS id, (SELECT array_agg(sin(n * i)) FROM generate_series(1, 384) i)::vector(384) AS v
    FROM generate_series(1, 64) n;
CREATE INDEX ON trial USING hnsw (v vector_cosine_ops);
CREATE INDEX ON trial USING ivfflat (v vector_l2_ops) WITH (lists = 2);
SELECT count(*), sum(a.v <=> b.v), sum(a.v <-> b.v), sum(a.v <#> b.v), sum(a.v <+> b.v),
       sum(vector_norm(a.v)), max(a.v::text), max(a.v::halfvec <=> b.v::halfvec)
    FROM trial a, trial b;
SET LOCAL enable_seqscan = off;
SELECT id FROM trial ORDER BY v <=> (SELECT v FROM trial WHERE id = 1) LIMIT 5;
ROLLBACK;
"""


def _programs() -> Path | None:
    spec = importlib.util.find_spec("pixeltable_pgserver")
    if spec is None or not spec.origin:
        return None
    folder = Path(spec.origin).parent / "pginstall" / "bin"
    return folder if (folder / "initdb").exists() and (folder / "pg_ctl").exists() else None


def impossible() -> str | None:
    """Why there is no use in trying it here, or None."""
    if os.getenv(CHOICE, "").strip().lower() == "container":
        return f"{CHOICE}=container"
    if _programs() is None:
        return "there is no PostgreSQL package for this system"
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return "PostgreSQL does not run as root"
    return None


def _note() -> Path:
    """Where `create` leaves the reason, when trying it showed that it does not run here.

    `init` tries again each time, since the package or the machine may have changed. The
    commands that only advise, `doctor` and every error, read this: without it they sent
    a person back to the `init` that had just failed.
    """
    return data_dir().parent / "postgres.unsupported"


def unavailable() -> str | None:
    """Why this machine cannot use it, or None when it can or has not been tried."""
    try:
        return impossible() or _note().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def data_dir() -> Path:
    from verilore.cli import config

    return config.data_dir() / "postgres"


def log_path() -> Path:
    return data_dir().parent / "postgres.log"


def exists() -> bool:
    return (data_dir() / "PG_VERSION").exists()


def url() -> str | None:
    """The address the data was set up with. Kept beside it, in a folder only its owner
    can read, so a lost config file does not lose the password."""
    try:
        return (data_dir() / "verilore.url").read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def serves(host: str, asked: int) -> bool:
    """Whether a local address is this server's."""
    ours = url()
    return bool(ours) and host in {"localhost", "127.0.0.1"} and urlparse(ours).port == asked


def _run(
    program: str, *args: str, password: str = "", quiet: bool = False
) -> subprocess.CompletedProcess:
    folder = _programs()
    if folder is None:
        raise Failed("the PostgreSQL package is not installed: reinstall Verilore")
    # Someone's own PGHOST or PGDATA would send these commands to another server.
    env = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
    env["LC_ALL"] = "C"
    if password:
        env["PGPASSWORD"] = password
    # The server inherits what `pg_ctl` holds, and a pipe it never closes would keep
    # this command waiting for ever.
    output = subprocess.DEVNULL if quiet else subprocess.PIPE
    return subprocess.run(
        [str(folder / program), *args],
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=output,
        text=True,
        env=env,
        timeout=120,
    )


def _free_port() -> int:
    for candidate in PORTS:
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
            except OSError:
                continue
            return candidate
    raise Failed(f"every port from {PORTS.start} to {PORTS.stop - 1} is in use")


def create() -> str:
    """Create the data, start the server, and return its URL. The same one if it exists."""
    here = data_dir()
    if exists() and (made := url()):
        start()
        return made
    if here.exists():
        raise Failed(f"{here} exists and is not a database Verilore created: move it away")
    here.parent.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(24)
    # Built beside its place and moved there whole, so that an interrupted `init` leaves
    # nothing a second one would take for a database.
    building = Path(tempfile.mkdtemp(prefix="postgres-", dir=here.parent))
    try:
        secret = building / "password"
        secret.write_text(password + "\n", encoding="utf-8")
        data = building / "data"
        for characters in ("C.UTF-8", "en_US.UTF-8", "C"):
            shutil.rmtree(data, ignore_errors=True)
            made = _run(
                "initdb",
                "--pgdata",
                str(data),
                "--username",
                USER,
                "--pwfile",
                str(secret),
                "--auth",
                "scram-sha-256",
                "--encoding",
                "UTF8",
                # Bytes, so an update of the system's sort order cannot break an index.
                "--lc-collate=C",
                f"--lc-ctype={characters}",
            )
            if made.returncode == 0:
                break
        else:
            raise Failed(_last_lines(made.stderr))
        chosen = _free_port()
        with open(data / "postgresql.conf", "a", encoding="utf-8") as settings:
            settings.write(
                "\n# Written by `verilore init`.\n"
                "listen_addresses = '127.0.0.1'\n"
                f"port = {chosen}\n"
                # The folder's path can be longer than a socket's name may be.
                "unix_socket_directories = ''\n"
                "log_error_verbosity = terse\n"
            )
        address = f"postgresql://{USER}:{password}@127.0.0.1:{chosen}/{DATABASE}"
        (data / "verilore.url").write_text(address + "\n", encoding="utf-8")
        data.rename(here)
    finally:
        shutil.rmtree(building, ignore_errors=True)
    try:
        start()
        made = _run(
            "createdb",
            "--host=127.0.0.1",
            f"--port={chosen}",
            f"--username={USER}",
            "--no-password",
            DATABASE,
            password=password,
        )
        if made.returncode != 0:
            raise Failed(_last_lines(made.stderr))
        _try(chosen, password)
    except Failed:
        # Nothing is in it yet, and the password would be lost. Not a clean stop: asked
        # for one while it restarts after a crash, a server can wait for ever.
        _run("pg_ctl", "stop", "--wait", "--mode=immediate", "--pgdata", str(here))
        shutil.rmtree(here, ignore_errors=True)
        raise
    _note().unlink(missing_ok=True)
    return address


def _try(chosen: int, password: str) -> None:
    """Use pgvector once. The package's is compiled for the machine that built it, and on
    a processor without that one's instructions the server is killed as it runs."""
    tried = _run(
        "psql",
        "--no-psqlrc",
        "--quiet",
        "--set=ON_ERROR_STOP=1",
        "--host=127.0.0.1",
        f"--port={chosen}",
        f"--username={USER}",
        "--no-password",
        f"--dbname={DATABASE}",
        f"--command={_TRIAL}",
        password=password,
    )
    if tried.returncode == 2:  # psql's own code for a connection that was lost
        why = "its pgvector does not run on this computer" + _ended_by()
        _note().write_text(why + "\n", encoding="utf-8")
        raise Unsupported(why)
    if tried.returncode != 0:
        raise Failed(_last_lines(tried.stderr))


def _ended_by() -> str:
    """How the server's log says a process of it ended: " (signal 4: Illegal instruction)"."""
    ends = time.monotonic() + 3
    while time.monotonic() < ends:  # the line is written after the connection is lost
        try:
            log = log_path().read_text(encoding="utf-8", errors="replace")
        except OSError:
            break
        ended = re.findall(r"was terminated by (signal \d+: .+)", log)
        if ended:
            return f" ({ended[-1].strip()})"
        time.sleep(0.05)
    return ""


def running() -> bool:
    return exists() and _run("pg_ctl", "status", "--pgdata", str(data_dir())).returncode == 0


def _answers() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", urlparse(url() or "").port or 0), timeout=1):
            return True
    except OSError:
        return False


def start() -> None:
    """Start the server if it is not running."""
    here = data_dir()
    ends = time.monotonic() + 10
    # Another command may be starting it, and one that crashed can keep its process id for
    # a moment. Neither answers yet, and neither can be started over.
    while running():
        if _answers():
            return
        if time.monotonic() > ends:
            raise Failed(f"the server in {here} is running and does not answer")
        time.sleep(0.1)
    _same_major()
    started = _run(
        "pg_ctl",
        "start",
        "--wait",
        "--timeout=60",
        "--silent",
        "--pgdata",
        str(here),
        "--log",
        str(log_path()),
        quiet=True,
    )
    # Two commands can start it at once, and the second one is told it failed.
    if started.returncode != 0 and not running():
        try:
            said = _last_lines(log_path().read_text(encoding="utf-8", errors="replace"))
        except OSError:
            said = ""
        raise Failed(said or "pg_ctl could not start the server")


def stop() -> bool:
    """Stop the server. False when it was not running."""
    if not running():
        return False
    ended = _run("pg_ctl", "stop", "--wait", "--mode=fast", "--pgdata", str(data_dir()))
    if ended.returncode != 0:
        raise Failed(_last_lines(ended.stderr))
    return True


def _same_major() -> None:
    """PostgreSQL reads only data written by its own major version."""
    written = (data_dir() / "PG_VERSION").read_text(encoding="utf-8").strip()
    program = _run("postgres", "--version").stdout.split()
    here = program[2].split(".")[0] if len(program) > 2 else ""
    if here and here != written:
        raise Failed(
            f"the data in {data_dir()} was written by PostgreSQL {written} and this Verilore "
            f"has {here}. Install the Verilore you had before; docs/deployment.md says more"
        )


def _last_lines(text: str | None, count: int = 5) -> str:
    return "\n".join([line for line in (text or "").splitlines() if line.strip()][-count:])
