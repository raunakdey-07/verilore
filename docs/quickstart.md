# Quickstart

From nothing to an answer with its source. The [README](../README.md) says why you would
want one.

**1. Install.** Verilore runs on Python 3.11 to 3.14; uv downloads 3.13 if you
do not have it (on Fedora, see the table below). `pipx install verilore` works
too, with a Python from 3.11 to 3.14.

```bash
uv tool install --python 3.13 verilore
```

**2. Set up.** This creates a PostgreSQL of its own in `~/.verilore`, applies the
schema, creates the corpus `default` and records the database for every later
command. There is nothing else to install. Running it again changes nothing.

```bash
verilore init
```

**3. Write one fact and ask about it.**

```bash
verilore remember "Production uses PostgreSQL." --key datastore
verilore recall "What database does production use?"
```

The first `recall` downloads the embedding model, about 90 MB, once. After that
it works offline. `VERILORE_LEXICAL=1` does without it
([what that costs](runtime.md#model-free-lexical-mode)).

Nothing needs exporting: `init` records the database in
`~/.verilore/config.toml` and every command reads it. The database is in
`~/.verilore/postgres`, readable by you only, and listens on 127.0.0.1 with a
password made for it. The first command that needs it after a restart starts it
again; `verilore database status` says where it is and `verilore database stop`
stops it. To use a PostgreSQL you already run, run
`verilore init --database-url postgresql://...` once instead. When something is
wrong, `verilore doctor` checks each piece in order and says which one failed.

## Your system

Verilore runs on macOS and Linux, and on Windows through WSL 2. Step 1 needs uv;
this is how each system gets it. CI installs Verilore on every system in the table
and runs `init`, `remember` and `recall` there.

| System | uv |
|---|---|
| macOS, Apple silicon | `brew install uv` |
| macOS, Intel | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| Ubuntu, WSL | `sudo apt install pipx && pipx ensurepath && pipx install uv` |
| Debian | `sudo apt install pipx && pipx ensurepath && pipx install uv` |
| Fedora | `sudo dnf install uv && uv python install 3.13` |
| Arch | `sudo pacman -S uv` |

After `pipx ensurepath` or uv's installer, open a new terminal so `uv` is on your
PATH. Fedora's uv package downloads a Python only when asked, so the Fedora row
asks for 3.13 once. Homebrew no longer builds Intel bottles for every update, so on
an Intel Mac it may compile from source; uv's installer avoids that.

- **Python.** Verilore runs on Python 3.11 to 3.14, and on Intel Macs 3.11 to
  3.13 (onnxruntime publishes nothing newer for them). `--python 3.13` in step 1
  covers both, and a system whose own Python is newer, such as Fedora 45 with 3.15.
  Python 3.15 is not supported yet: onnxruntime, which runs the search model, publishes
  nothing for it. A weekly job says when that changes.
- **A container instead.** `VERILORE_LOCAL_DATABASE=container verilore init` uses
  Podman or Docker, whichever you have: the container `verilore-postgres` on
  127.0.0.1:5432, with its data in the `verilore-pgdata` volume. One that an earlier
  Verilore created goes on being used.
- **An older or small processor.** The PostgreSQL that comes with Verilore needs AVX2 on
  Intel and AMD, which most PCs since about 2015 have, and SVE on ARM Linux, which a
  Raspberry Pi does not have. `init` tries it, and where it does not run it says so and
  uses Podman or Docker.
- **Root.** PostgreSQL does not run as root. Run Verilore as an ordinary user, or
  point it at a PostgreSQL with pgvector: `verilore init --database-url postgresql://...`.
- **WSL.** Run every command inside your Linux distribution (Ubuntu by default),
  not in PowerShell. Windows outside WSL is not supported.
- **64-bit ARM Linux** (a Raspberry Pi 5, an ARM server, WSL on Windows on ARM)
  takes the same commands as its distribution; CI runs it too.

## Getting a folder in

`remember` is for one fact. Documents go in as a folder, and need no marking up: lists,
`Key: Value` lines, tables and sentences are read as they are, from Markdown, Word,
PowerPoint and PDF.

```bash
mkdir -p ./handbook
cat > ./handbook/refunds.md <<'EOF'
---
status: approved
---

# Refund policy

- Customers can ask for a refund within 30 days of paying.
- The money goes back to the card that paid within 5 business days.
EOF

verilore ingest-repo ./handbook --corpus handbook
verilore recall "How do I get my money back?" --corpus handbook
verilore brief --corpus handbook --task "Reply to a customer who wants a refund"
echo "You can ask for a refund within 60 days of paying." | verilore check --corpus handbook -
```

A corpus is a name for one set of documents; use one for each folder, team or client. Run
`ingest-repo` again whenever the folder changes, with `--delete-removed` if files were
deleted. A line you expected and did not get is usually a status: `verilore review` lists
what is waiting, and [writing documents](authoring.md) says what is read.

## A fact that changes

The same key means the same fact, so writing it again replaces it:

```console
$ verilore remember "The production datastore is SQLite." --key datastore
$ verilore remember "The production datastore is PostgreSQL." --key datastore
$ verilore recall "What database runs in production?"
The production datastore is PostgreSQL.
   source: memory/datastore-aa7e5b234e1d.md @ 6e4033ce02de (claim cbaf439f808f)
   time:   true as of 2026-12-26 07:31 UTC

clear answer
```

Nothing is lost. `history` shows both, and `--as-of` answers as it would have then:

```console
$ verilore history datastore
2026-12-26 07:30 UTC  recorded  The production datastore is SQLite.
2026-12-26 07:31 UTC  The production datastore is SQLite.
            superseded by  The production datastore is PostgreSQL.

current now: The production datastore is PostgreSQL.

$ verilore recall "What database runs in production?" --as-of 2026-12-26T07:30:35Z
The production datastore is SQLite.
```

In a folder of documents a newer file says it: `supersedes: old-file.md` replaces the
whole of it, `amends: old-file.md` only the lines it restates
([which line replaces which](authoring.md#letting-the-document-say-it-itself)).

When no approved line clearly answers, `recall` says so and shows the closest ones, if any
are near:

```console
$ verilore recall "What is our incident response SLA?"
No approved line is about that.
  NO_RELEVANT_MEMORY

If your documents do say it, look at the lines Verilore read from them:
  verilore brief --corpus default
```

## Prove an answer later

`verilore explain "<question>"` shows where an answer came from: the file, the sentence and
its place in it, and what it replaced. `receipt` writes that to a file, which verifies on
any machine with no database, model or network:

```console
$ verilore receipt "What database runs in production?" -o receipt.json
$ verilore verify receipt.json
VERIFIED

Integrity:      verified
Provenance:     verified
Temporal state: verified
Supersession:   verified (1 receipt(s))
Authenticity:   not established (supply --trusted-digest to check it)

This means the receipt still matches the memory it describes. It does not mean the original claim was factually true.
```

Change one word in the file and it says `REJECTED`. `verilore-proof verify receipt.json`
does the same with nothing but Python's standard library.

## When something goes wrong

A failure says what happened, why, and what to run:

```console
error: The memory database is unavailable. (database_unavailable)
  why: Verilore could not connect to PostgreSQL at localhost:5432.
  fix: verilore init
  more: verilore doctor   ·   rerun with --debug for the full traceback
```

`verilore doctor --report` prints a block to paste into an issue, with every password and
token replaced by `***`. [Errors](errors.md) lists them all.

## Next

| You have | Read |
|---|---|
| a coding agent or an assistant | [connecting an agent](mcp.md) |
| an app, in Python or over HTTP | [the developer guide](integration/guide.md) |
| pull requests to check | [the CI job](integration/ci-gate.md) |
| documents that answer nothing, or the wrong thing | [writing documents](authoring.md) |
| more than one person using it | [deployment](deployment.md), before anything else |

Working on Verilore itself? Install from a clone, then run the same steps:

```bash
git clone https://github.com/raunakdey-07/verilore.git && cd verilore
uv venv --python 3.13 && . .venv/bin/activate
uv pip install -e '.[cli,mcp,dev]'
```
