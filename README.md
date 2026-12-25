<a href="https://verilore.vercel.app/"><picture><source media="(prefers-color-scheme: dark)" srcset="site/logo-dark.svg"><img alt="Verilore" src="site/logo-light.svg" width="232" height="56"></picture></a>

**Memory your AI can cite.**

[![PyPI](https://img.shields.io/pypi/v/verilore)](https://pypi.org/project/verilore/)
[![Release](https://img.shields.io/github/v/release/raunakdey-07/verilore)](https://github.com/raunakdey-07/verilore/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/raunakdey-07/verilore/ci.yml?branch=main&label=CI)](https://github.com/raunakdey-07/verilore/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

Verilore was called Mind Palace until v0.10.0.

[Website](https://verilore.vercel.app/) · [Current release: v0.12.4](docs/release-map.md) · [Changelog](CHANGELOG.md)


**Give a model the version in force, and check what it wrote.**

Documents change, and a model can't tell the current one from last year's, a
proposal or somebody's notes. Point Verilore at the folder you already keep:
policies, specs, prices, decisions or brand rules, in Markdown, Word, PowerPoint
or PDF. It keeps every version, hands a model only the current, approved lines a
task needs, and names the document behind each one. Drafts, replaced versions and
anything past its end date stay out.

```text
brief      the approved lines a task needs, sized for a prompt
check      what a model wrote, against them: wrong or made-up values, banned words
review     what a person should settle: drafts, and lines that disagree
approve    settle it, without editing a file (and reject)
recall     one answer, its source, and the time it was true
history    what changed, and what it replaced
verify     a receipt, offline: no database, no model, no network
```

Free and open source, and it runs on your own machine.

### One folder, four refund policies

[`examples/handbook`](examples/README.md) holds a refund policy, a proposal to
change it, the policy it replaced, and notes from a call. A search for "ask for a
refund" finds four answers: 30, 14, 60 and 45 days. Verilore serves one:

```bash
verilore ingest-repo ./examples/handbook --corpus handbook
verilore recall "How long do customers have to ask for a refund?" --corpus handbook
verilore brief --corpus handbook --task "Reply to a customer who wants a refund" --max-tokens 500
verilore check reply.txt --corpus handbook
verilore review --corpus handbook
```

`recall` answers 30 days and names `policies/refunds.md`. `brief` is what goes into
a model's prompt. `check` exits 1 when a reply says 60 days, and names the rule and
the exact words, with their position for a UI to underline. `review` lists what
waits for a person: the proposal and the notes.

How does it know? From the documents: a `status:` line at the top (`approved`,
`draft`, `superseded`), a newer file that says it `supersedes:` an older one or
`amends:` some of its lines, or a person's `verilore approve` and `reject`. Beside
documents that declare a status, a file with none waits for a person.

### Where it fits

| Your documents | What it prevents |
|---|---|
| **Decisions and runbooks, for a coding agent** ([example](examples/README.md#decisions-for-a-coding-agent), [MCP](docs/mcp.md)) | an agent following a decision you replaced, or its own note: that waits for your approval |
| **Policies, prices and support answers** ([example](examples/README.md#handbook-the-landing-pages-folder)) | a reply quoting last year's refund window, an old price, or a proposal nobody approved |
| **Protocols and specs that get amended** ([example](examples/README.md#protocol-a-study-and-its-amendment)) | one number from the protocol and another from its amendment, with nobody told |
| **Brand rules and copy** ([example](examples/README.md#trailhead-brand-rules-and-campaign-copy)) | a banned word, a post over its [channel's limit](docs/integration/channel-rules.md), an offer that has ended |

Two approved documents can still disagree. `verilore review` lists the pairs it
finds, `review --html` writes them as one page to share, and a person settles them.

The same calls are `POST /api/memory/brief`, `/check`, `/check/batch`, `/approve`
and `/reject` for an app, `vl.memory.*` in Python
([developer guide](docs/integration/guide.md)), and the MCP tools `memory_brief`
and `memory_check` for an assistant.

On a kit of brand rules, a 500-token brief carries 44 of the 47 rules eight writing
tasks need, and none of the 13 lines that must not reach a model; the same kit cut
to 500 tokens carries 22 rules and 32 such lines
([measured without a model](benchmarks/governed_context/hard/measures.md)).

### For a developer

Record a fact, and get back an answer with its source, the time it was true, and
the exact characters that support it:

```python
from verilore import Verilore

client = Verilore("default")
client.remember("Support answers within one business day.", key="support.sla")
memory = client.recall("What is the support SLA?").current_memories[0]
print(f"{memory.claim}  [{memory.status}]")
```

Export a receipt and verify it on a machine that has never heard of Verilore. Run
`verilore` with no arguments and it prints the first three commands, in the order a
newcomer needs them.

---

## Quickstart

The same commands work on any folder; these use a project's decisions. CI runs these commands against a built wheel (`scripts/cleanroom_quickstart.py`),
and its `Laptop path on Podman` job runs the first three on a machine with no
database and nothing exported.

Lines starting with `$ ` are the commands CI runs; type them without the `$ `.

**1. Install.** Verilore runs on Python 3.11 to 3.14, and uv downloads 3.13 if
you do not have it. [Your system](docs/quickstart.md#your-system) says how to
get uv and Podman on macOS, Ubuntu, WSL, Debian, Fedora and Arch.

```bash
uv tool install --python 3.13 verilore
```

With a Python from 3.11 to 3.14, `pipx install verilore` works too. Fedora's uv
downloads a Python only when asked, so run `uv python install 3.13` first.
Python 3.15 is not supported yet: onnxruntime, which runs the embedding model,
publishes no wheel for it, so the package says "requires Python <3.15" before
an install can fail halfway. A weekly CI job says when that changes.

<!-- quickstart-commands: the five-minute path runs every command in the bash blocks below, verbatim -->

**2. Set up.** With Podman or Docker installed, `init` starts a local PostgreSQL
(its image downloads once), applies the schema, creates your first corpus and
records the database for every later command. Running it again changes nothing.

```bash
verilore init
```

**3. Ingest a document.** No frontmatter and no `claims:` block are needed:
headings, list items and `Key: Value` lines become claims, each quoted from the
file it came from. `docs/adr/001-datastore.md` is the worked example; point this
at your own folder.

```bash
verilore ingest-repo ./docs/adr --corpus project
```

**4. Ask.** An ambiguous answer lists the claims it could not separate, with
their ids.

```bash
verilore recall "What is the primary datastore?" --corpus project
```

**5. Record what replaces it.** `--topic-key` retires whatever is live under that
key, across files, so the new statement can come from a different document.

```bash
verilore remember "The primary datastore is PostgreSQL 16." \
  --corpus project --key architecture.datastore --topic-key architecture.datastore
```

**6. See what is true now, and what it displaced.**

```bash
verilore recall "What is the primary datastore?" --corpus project
verilore history "" --corpus project
```

**7. Verify the answer offline**, with no database, model or network.

```bash
verilore receipt "What is the primary datastore?" --corpus project -o receipt.json
verilore verify receipt.json
```

<!-- /quickstart-commands -->

Nothing needs exporting: `init` records the database in `~/.verilore/config.toml`
(mode 0600) for every command and `verilore-mcp`; an exported `DATABASE_URL`
still wins. To use a PostgreSQL you already run, `verilore init --database-url
...` once ([your own PostgreSQL](docs/deployment.md#running-against-your-own-postgresql)).
The first `recall` builds an ONNX session, about 1.4 s; a background runtime keeps
it warm after that, and `verilore runtime status` says whether one is up.
`VERILORE_LEXICAL=1` runs with no model at all.
Something wrong? Run `verilore doctor`.

In Claude Code or Codex, [`verilore hook`](docs/mcp.md#without-it-asking) gives the agent
what is in force as it works, and names any line it was given earlier that has since
changed. Your coding agent gets the same commands over MCP: point it at `verilore-mcp`
(the JSON for OpenCode, Zed and Claude Code is in [connecting an agent](docs/mcp.md)).
`VERILORE_INGEST_ROOTS` limits the folders it may read.

Working on Verilore itself? Install from a clone instead, then run the same commands:

```bash
git clone https://github.com/raunakdey-07/verilore.git && cd verilore
uv venv --python 3.13 && . .venv/bin/activate && uv pip install -e '.[cli,mcp]'
```

## What it does not do

- **It does not decide what is true.** It records what was written, attributed,
  and quotes it back unchanged; nothing is inferred, summarised or merged.
- **It reads a status, not a sentence.** `status: superseded` at the top withholds a
  document, and so does a `Status` line or section in its text. A sentence that says
  "this was superseded" does not: `verilore reject` does.
- **`check` is exact, not a reader.** Banned words, wrong or made-up values,
  limits and channel rules. A number it cannot place is listed beside the nearest
  approved line, not called right. Tone, voice and what a sentence implies stay
  with a reviewer, and the report lists those rules under "Needs a reviewer".
- **It does not authenticate its own history.** A receipt proves internal
  consistency; trust needs an anchor you pinned yourself.
- **Retrieval quality is measured on small frozen sets**, not on your corpus.

[The full list](docs/limits.md) covers prose, YAML, model-free mode, time travel
and the rest.

## What is measured

| benchmark | result | 95% interval |
|---|---|---|
| M006.75 frozen held-out, exact on current source | **45/60 (75.0%)** | 62.8–84.2% |
| independently authored, 157 questions | **131/157 (83.4%)** | 76.8–88.4% |

Both are reported, because reporting only the better one would be the dishonest
choice; safety invariants hold at 60/60 ([evaluation](docs/evaluation/),
[reproducibility](docs/evaluation/m00675-reproducibility.md)). Speed and scale,
with the corpus each figure was measured on, are in [Status](docs/STATUS.md).
A head-to-head with plain RAG on stale facts is a regression check written by
this project's author, not evidence of comparative quality
([stale facts](docs/evaluation/stale-facts.md)).

## Read next

| | |
|---|---|
| [Quickstart](docs/quickstart.md) | the commands, expanded; every `$ ` line in it runs in CI |
| [Integration guide](docs/integration/guide.md) | wiring Verilore into an app: brief, check, review, approve |
| [Authoring memory](docs/authoring.md) | how to write a document that answers |
| [Runtime and model-free mode](docs/runtime.md) | the warm process, and running with no model |
| [Deployment](docs/deployment.md) · [Security](docs/security.md) · [Errors](docs/errors.md) | running it for a team |
| [Examples](examples/) | the product in one file: [decision memory](examples/decision-memory/), [project log](examples/project-log/) |
| [Status](docs/STATUS.md) · [Changelog](CHANGELOG.md) · [Release map](docs/release-map.md) | what is measured, and what changed |

## Contributing

```bash
uv venv --python 3.13 && . .venv/bin/activate
uv pip install -e '.[cli,mcp,dev]'
pytest -q
```

The suite needs PostgreSQL with pgvector: `verilore init` starts one, or from the
checkout `docker compose up -d postgresql` starts the one in `docker-compose.yml`.
[CONTRIBUTING.md](CONTRIBUTING.md) has the rest, and [SECURITY.md](SECURITY.md)
says how to report a vulnerability privately.

## License

Apache 2.0. See [LICENSE](LICENSE).
