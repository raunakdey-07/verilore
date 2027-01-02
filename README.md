<a href="https://verilore.vercel.app/"><picture><source media="(prefers-color-scheme: dark)" srcset="site/logo-dark.svg"><img alt="Verilore" src="site/logo-light.svg" width="232" height="56"></picture></a>

**Hold your AI to your docs.**

[![PyPI](https://img.shields.io/pypi/v/verilore)](https://pypi.org/project/verilore/)
[![Release](https://img.shields.io/github/v/release/raunakdey-07/verilore)](https://github.com/raunakdey-07/verilore/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/raunakdey-07/verilore/ci.yml?branch=main&label=CI)](https://github.com/raunakdey-07/verilore/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

[Website](https://verilore.vercel.app/) · [Quickstart](docs/quickstart.md) · [Developer guide](docs/integration/guide.md) · [Changelog](CHANGELOG.md)

Your AI can answer from an old policy or a draft nobody approved. Verilore reads your docs,
gives it what is approved now, and checks what it writes.

Say that your refund window was 60 days and is now 30, somebody has proposed 14, and the
notes of a call mention 45. A search hands your AI all four. Verilore answers with one, and
says where it stands:

```text
Customers can ask for a refund within 30 days of paying.
   source: policies/refunds.md
```

When a reply gets it wrong, Verilore names the mistake and the line it breaks:

```text
- The draft says 60 days where approved memory says 30 days (duration).
    rule: Customers can ask for a refund within 30 days of paying.  [policies/refunds.md]
```

It reads Markdown, Word, PowerPoint and PDF, and keeps every version. It runs on your machine,
works with whichever model you use, and sends your documents nowhere.

## Quickstart

You need macOS, Linux or WSL, and [uv](docs/quickstart.md#your-system) or pipx.

<!-- quickstart-commands: CI runs every command in the bash blocks below, verbatim -->

**1. Install it.** `init` makes a database of its own, so there is nothing else to install.

```bash
uv tool install --python 3.13 verilore
verilore init
```

**2. Add your documents, and see what your AI will get.** They stay as they are. `brief` prints
the approved lines that Verilore read in them, and how many it left out and why.

```bash
verilore ingest-repo ./docs
verilore brief
```

<!-- /quickstart-commands -->

**3. Connect your agent.** For Claude Code:

```bash
claude mcp add verilore -- verilore-mcp
```

[Any other agent](docs/mcp.md) takes the same program. If something does not work, run
`verilore doctor`.

To try it on documents that disagree with each other, clone this repository and use
[the example folders](examples/README.md).

## The commands

| | |
|---|---|
| `verilore recall "a question"` | one answer, with its source. The first one downloads a small search model (90 MB) |
| `verilore brief --task "what you are writing"` | the approved lines for a model's prompt |
| `verilore check reply.txt` | what a draft gets wrong, and the line it breaks. It exits 1 |
| `verilore review` | what waits for a person, and lines that disagree |
| `verilore history "a word"` | what a line said before |
| `verilore remember "a fact" --key name` | one line without a document |
| `verilore receipt "a question" -o answer.json` | an answer in a file that `verilore verify` checks offline |

## How it knows what is current

- **The document says so.** `status: approved`, `draft` or `superseded` at its top, or the status
  line of a decision record (MADR, adr-tools).
- **A newer document says so.** `supersedes: old-file.md` replaces all of it, and
  `amends: old-file.md` only the lines that it restates.
- **A person says so**, with `verilore approve` and `verilore reject`. `verilore review` lists what
  is waiting.

Folders with no status at all are served as they are. Once some files have one, a file without it
waits for a person. [Writing documents](docs/authoring.md) has the details.

Ask about something that was replaced, and you get what replaced it. In
[`examples/decisions`](examples/README.md#decisions-for-a-coding-agent), this is the answer to
"Do we use MySQL?":

```text
This is closest to adr/0001-datastore.md, which is no longer in force.
adr/0004-datastore.md ("4. Use PostgreSQL for orders") replaced it, and says:
  - Orders are stored in PostgreSQL 16.
  - A request to the orders database times out after 30 seconds.
  - Never use "SELECT *" in application code.
```

## In a coding agent

An agent that read the policy this morning goes on using it after you change it. In Claude Code and
Codex, `verilore hook` tells it, with your next message:

```text
These lines were given earlier in this session and no longer hold:
- Customers can ask for a refund within 30 days of paying.
  Now: Customers can ask for a refund within 14 days of paying. [policies/refunds.md]
```

It also checks the files that the agent writes. [Set it up](docs/mcp.md#without-it-asking).

## In an app

```python
from verilore import Verilore

client = Verilore("default")
client.remember("Support answers within one business day.", key="support.sla")
memory = client.recall("What is the support SLA?").current_memories[0]
print(f"{memory.claim}  [{memory.status}]")
```

`client.memory.brief(task=...)` gives the approved lines for a prompt, and
`client.memory.check(draft)` checks what came back. Both are there [over HTTP](docs/integration/http.md)
too, and the same check can [stop a pull request](docs/integration/ci-gate.md).

## Where it fits

| Your documents | What it guards against |
|---|---|
| **Decisions and runbooks** ([example](examples/README.md#decisions-for-a-coding-agent)) | an agent following a decision you replaced, or a note it wrote itself |
| **Policies, prices and support answers** ([example](examples/README.md#handbook-the-landing-pages-folder)) | a reply with last year's refund window, an old price, or a proposal |
| **Protocols and specs that get amended** ([example](examples/README.md#protocol-a-study-and-its-amendment)) | one number from the protocol and another from its amendment |
| **Brand rules and copy** ([example](examples/README.md#trailhead-brand-rules-and-campaign-copy)) | a banned word, a post over its channel's limit, an offer that has ended |

If your documents rarely change, a search is enough.
[When to use it, and when not to](docs/when-to-use.md).

## What is measured

It is better at telling what is current from what is not. On public projects it had not met, scored
once, beside the best alternative we could build:

| | a filter or plain search | the best alternative | Verilore |
|---|---:|---:|---:|
| Outdated or unapproved documents, served as current; fewer is better ([method](benchmarks/stated_status/README.md)) | 206 of 303 | 122 | **28** |
| Questions that led to the current decision, and not the old one ([method](benchmarks/replaced_decisions/README.md)) | 66 of 172 | 138 | **163** |
| Most of a decision shown, when it replaced another | 20 of 78 | 43 | **66** |
| Most of a decision shown, for one that still holds | 72 of 115 | 75 | **102** |

It is not better at everything:

- **A model did not answer better with it.** In two blind tests on 43 replaced decisions, a model was
  right 38 times with Verilore, 38 with the best search and 39 with every file. It read about 1,300
  characters from Verilore, 2,400 from the search and 63,000 from the files
  ([how it was judged](benchmarks/replaced_decisions/README.md#with-a-model)).
- **On an ordinary question a plain search does as well.** Both show the right line for 85 of 90
  ([method](benchmarks/everyday_words/README.md)).
- **`check` is careful, and misses things.** Of 65 drafts with one fact wrong, it calls 16 wrong, shows
  42 beside the line to compare, and passes 7 in silence. It calls 2 of 65 correct ones wrong.

The last two are short documents and questions by one person, so expect other numbers on yours.

## What it does not do

- **It does not decide what is true.** It keeps what was written and quotes it back.
- **It knows only what documents say about themselves and each other.** A policy that nobody marked as
  old is served.
- **It does not judge tone**, or what a sentence implies.
- **It searches best in English.** Other languages are matched on their words.

[The full list](docs/limits.md).

## Read next

[Quickstart](docs/quickstart.md) · [Writing documents](docs/authoring.md) ·
[Agents](docs/mcp.md) · [Apps](docs/integration/guide.md) · [HTTP](docs/integration/http.md) ·
[Pull requests](docs/integration/ci-gate.md) · [Examples](examples/README.md) ·
[Speed](docs/runtime.md) · [Running it for a team](docs/deployment.md) ·
[Security](docs/security.md) · [Errors](docs/errors.md)

## Contributing

```bash
git clone https://github.com/raunakdey-07/verilore.git && cd verilore
uv venv --python 3.13 && . .venv/bin/activate
uv pip install -e '.[cli,mcp,dev]'
pytest -q
```

The suite needs PostgreSQL with pgvector: `verilore init` starts one, or from the
checkout `docker compose up -d postgresql` starts the one in `docker-compose.yml`.
[CONTRIBUTING.md](CONTRIBUTING.md) has the rest, and [SECURITY.md](SECURITY.md)
says how to report a vulnerability privately. Verilore was called Mind Palace until
v0.10.0.

## License

Apache 2.0. See [LICENSE](LICENSE).
