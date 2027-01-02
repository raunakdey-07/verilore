# Speed, the background process and working without a model

The first `verilore` command starts a small background process. It keeps the search model and
the database connections ready, so the next command is faster. You do not have to manage it,
and nothing depends on it: without it, every command does the same work in its own process.

Seconds for one command, as a person in a terminal waits for it. Median of 5, on 2 processor
cores, v0.12.6:

| | without the process | with it | `VERILORE_LEXICAL=1` |
|---|---:|---:|---:|
| `verilore recall` | 0.95 | 0.29 | 0.60 |
| `verilore receipt` | 0.88 | 0.31 | |
| `verilore brief` | 0.52 | 0.32 | |
| `verilore --help` | 0.19 | | |

The answers are the same, byte for byte (`tests/test_runtime_equivalence.py`). On a large
collection the process also keeps what it read until something changes: a second question
about 25,000 lines takes 0.2 s where it took 2.5 s, for about 150 MB of memory.
`VERILORE_READ_CACHE=0` turns that off. `verilore-mcp` does the same.

An install is 321 MB on Linux with Python 3.13, and 73 MB of that is the PostgreSQL that
`verilore init` starts. The search model is another 90 MB, downloaded with the first question.

## The background process

```bash
verilore runtime status
verilore runtime start --wait
verilore runtime stop
```

`init`, `remember` and every command that reads start it if it is not there, after they have
printed their answer. It ends after 15 minutes without a request. `VERILORE_RUNTIME=0` keeps it
from starting, for the command line and for Python. In Python, `Verilore(runtime=True)` uses
it; an application that stays running has no need of it, because it keeps the model itself.

A process that was killed leaves a socket file behind. The next command removes it and starts
a new one. A process from another version is refused, with the command that restarts it. If the
model cannot be loaded, `verilore runtime status` says why, and a question gets the same error
as without the process.

### Security boundary

- It listens on a Unix socket and never on a network port. The socket is in
  `$XDG_RUNTIME_DIR/verilore` or `~/.cache/verilore`, in a folder that only you can open
  (`0700`, and `0600` for the socket).
- Each request carries a token from a file that only you can read. The token is never a
  command-line argument, which other users could see.
- On Linux the client asks who is listening before it sends the token, and talks to no other
  user's process. Elsewhere the folder's permissions are the boundary.
- It logs nothing about your documents or questions.
- `VERILORE_STATE_DIR` moves the folder. A socket's path can have about 100 characters, so
  under a long home folder it goes to `$TMPDIR/verilore-<uid>/` or `/tmp/verilore-<uid>/`, and
  only into a folder that is yours and closed to others. If there is none, the process does not
  start, and the error says why.

## Model-free lexical mode

```bash
VERILORE_LEXICAL=1 verilore recall "What datastore does production use?"
```

Verilore then matches words and loads no model. Use it in a CI job, or on a machine that cannot
download one. It is the same path that a question takes when the model cannot be loaded, and it
says so once, on standard error.

It finds a line only when the question and the line share words:

```text
"When did we last change the backup schedule?"
    with the model      Backups run nightly at 02:00 UTC and are retained for 35 days.
    VERILORE_LEXICAL=1  NO_RELEVANT_MEMORY
```

- A word that is in every line cannot tell them apart. "What is Acme?" on a file where each
  line names Acme lists the lines and picks none. "What does Acme charge per transaction?"
  picks one.
- A question that names something the documents never mention gets no answer, whatever other
  words it shares with them.
- A text-only document that is added in this mode has no vector, and `verilore reindex` adds it.

### Why not a lexical fast path

Verilore could try words first and load the model only when they do not settle it. That gave the
same answer to 15 of 16 kinds of question, and nothing to the backup question above. Whether
there is an answer would then depend on what was already loaded, so the mode is one that you
choose.

## The search model

The model is `all-MiniLM-L6-v2`, run by ONNX Runtime on your processor. `EMBEDDING_MODEL` names
another one ([providers](providers.md)). `pip install "verilore[torch]"` adds
`sentence-transformers` and PyTorch, more than 1 GB, and `MEMORY_EMBEDDER=torch` then uses them.
The vectors are the same to five decimal places, so a collection written with one is read with the
other (`tests/test_embedder_backend_equivalence.py`).

## The query log

Off unless you set `VERILORE_QUERY_LOG=1`. It keeps your questions, to 512 characters, so that
you can grade the answers ([how](mcp.md#keep-a-log-of-the-questions)).
`VERILORE_QUERY_LOG=/path/to/file.jsonl` names another file. Lines and paths from your documents
are never in it, and a disk that is full never stops a question.
