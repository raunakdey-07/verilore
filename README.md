<a href="https://verilore.vercel.app/"><picture><source media="(prefers-color-scheme: dark)" srcset="site/logo-dark.svg"><img alt="Verilore" src="site/logo-light.svg" width="232" height="56"></picture></a>

**Hold your AI to your docs.**

[![PyPI](https://img.shields.io/pypi/v/verilore)](https://pypi.org/project/verilore/)
[![Release](https://img.shields.io/github/v/release/raunakdey-07/verilore)](https://github.com/raunakdey-07/verilore/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/raunakdey-07/verilore/ci.yml?branch=main&label=CI)](https://github.com/raunakdey-07/verilore/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)

[Website](https://verilore.vercel.app/) · [Demo, 2 minutes](https://verilore.vercel.app/demo.mp4) · [Changelog](CHANGELOG.md) · [Quickstart](#quickstart) · [Developer guide](docs/integration/guide.md)

An AI can't tell your current policy from last year's, a proposal or somebody's notes. In a
long session it goes on repeating what it read this morning, however often you change it.

Verilore reads the folder you already keep: decisions, policies, prices, specs or brand
rules, in Markdown, Word, PowerPoint or PDF. It keeps every version, and then it does
three things:

- **Before:** the model gets only the approved lines a task needs, each with its document.
- **During:** a running session is told when a line it was given has changed, and to what.
- **After:** what the model wrote is checked, and sent back with the line it got wrong.

A person decides what is approved. It does not catch everything, and
[the misses are counted](#what-is-measured). Verilore calls no language model, sends your
documents nowhere, and is free and open source.

## One folder, four refund policies

[`examples/handbook`](examples/README.md) holds a refund policy, a proposal to change it,
the policy it replaced, and notes from a call. A search for "ask for a refund" finds four
answers: 30, 14, 60 and 45 days. Verilore serves one.

```bash
verilore ingest-repo ./examples/handbook --corpus handbook
verilore recall "How long do customers have to ask for a refund?" --corpus handbook
verilore brief --corpus handbook --task "Reply to a customer who wants a refund" --max-tokens 500
verilore check reply.txt --corpus handbook
verilore review --corpus handbook
```

`recall` answers 30 days and names `policies/refunds.md`. `brief` is what goes into a
model's prompt. `check` exits 1 when a reply says "within 60 days of paying", and names the
rule and the words, with their position for an app to underline. A reply that says it quite
differently is shown beside the line it should agree with. `review` lists what waits for a
person: the proposal and the notes.

How does it know? From the documents: a `status:` line at the top (`approved`, `draft`,
`superseded`), a newer file that says it `supersedes:` an older one or `amends:` some of
its lines, or a person's `verilore approve` and `reject`. It reads the statuses of
Markdown decision records (MADR, adr-tools) too. Beside documents that declare a status, a
file with none waits for a person.

## In a coding agent

In Claude Code and Codex, `verilore hook` works without the agent asking. Say the refund
window changes from 30 days to 14 while a session is open. With your next message the
agent is given:

```text
These lines were given earlier in this session and no longer hold:
- Customers can ask for a refund within 30 days of paying.
  Now: Customers can ask for a refund within 14 days of paying. [policies/refunds.md]
```

and if it still writes 30 days into a file:

```text
reply.md differs from approved memory.
- Replace 30 days with 14 days. Approved: Customers can ask for a refund within 14 days of paying.
```

[Set it up](docs/mcp.md#without-it-asking), or connect any assistant over MCP:
`verilore-mcp` gives it `memory_brief`, `memory_recall` and `memory_check`, and what it
writes waits as a draft until you approve it. The JSON for OpenCode, Zed and Claude Code
is in [connecting an agent](docs/mcp.md).

---

## Quickstart

CI runs these commands against a built wheel (`scripts/cleanroom_quickstart.py`), and its
`Laptop path` job runs the first three on a machine with no database, no container engine
and nothing exported.

**1. Install.** Verilore runs on Python 3.11 to 3.14, and uv downloads 3.13 if
you do not have it. [Your system](docs/quickstart.md#your-system) says how to
get uv on macOS, Ubuntu, WSL, Debian, Fedora and Arch.

```bash
uv tool install --python 3.13 verilore
```

With a Python from 3.11 to 3.14, `pipx install verilore` works too. Fedora's uv
downloads a Python only when asked, so run `uv python install 3.13` first.
Python 3.15 is not supported yet: onnxruntime, which runs the embedding model,
publishes no wheel for it, so the package says "requires Python <3.15" before
an install can fail halfway. A weekly CI job says when that changes.

<!-- quickstart-commands: the five-minute path runs every command in the bash blocks below, verbatim -->

**2. Set up.** `init` creates a PostgreSQL of its own in `~/.verilore`, applies the
schema, creates your first corpus and records the database for every later command.
There is nothing else to install. Running it again changes nothing.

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

**4. Ask.** When no approved line clearly answers, it says so and shows the closest ones.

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

`init` records the database in `~/.verilore/config.toml` for every later command. To use
a PostgreSQL you already run, `verilore init --database-url ...` once
([your own PostgreSQL](docs/deployment.md#running-against-your-own-postgresql)). The first
question loads a small embedding model (90 MB, downloaded once); a background process keeps
it warm after that, and `verilore runtime status` says whether it is up. `VERILORE_LEXICAL=1`
runs with no model at all. Something wrong? Run `verilore doctor`.

### Where it fits

| Your documents | What it prevents |
|---|---|
| **Decisions and runbooks, for a coding agent** ([example](examples/README.md#decisions-for-a-coding-agent)) | an agent following a decision you replaced, or its own note: that waits for your approval |
| **Policies, prices and support answers** ([example](examples/README.md#handbook-the-landing-pages-folder)) | a reply quoting last year's refund window, an old price, or a proposal nobody approved |
| **Protocols and specs that get amended** ([example](examples/README.md#protocol-a-study-and-its-amendment)) | one number from the protocol and another from its amendment, with nobody told |
| **Brand rules and copy** ([example](examples/README.md#trailhead-brand-rules-and-campaign-copy)) | a banned word, a post over its [channel's limit](docs/integration/channel-rules.md), an offer that has ended |

Two approved documents can still disagree. `verilore review` lists the pairs it finds,
`review --html` writes them as one page to share, and a person settles them. Until then a
question about them gets both lines.

The same check can [stop a pull request](docs/integration/ci-gate.md) that contradicts an
approved line, whoever or whatever wrote it.

### In an app

```python
from verilore import Verilore

client = Verilore("default")
client.remember("Support answers within one business day.", key="support.sla")
memory = client.recall("What is the support SLA?").current_memories[0]
print(f"{memory.claim}  [{memory.status}]")
```

`client.memory.brief(task=...)` and `client.memory.check(draft)` are the two calls most
apps need, and `verilore.write` runs brief, draft, check and one revision with a model of
your own. Over HTTP they are `POST /api/memory/brief` and `/check`
([developer guide](docs/integration/guide.md)). Any answer can be exported as a receipt
that verifies offline, with no database, model or network.

## What it does not do

- **It does not decide what is true.** It records what was written, by whom it was
  approved, and quotes it back unchanged. Nothing is inferred, summarised or merged.
- **It reads a status, not a sentence.** `status: superseded` withholds a document, and so
  does a `Status` section in its text. A sentence that says "this was superseded" does
  not: `verilore reject` does. What a decision record turned down is known by its heading,
  such as "Alternatives considered", and left out.
- **`check` is exact, not a reader.** It calls a draft wrong only when it is sure. A value
  it cannot place is shown beside the approved line nearest to it. Tone, and what a
  sentence implies, stay with a reviewer.
- **It does not translate.** The model it searches with reads English; other languages are
  matched on their words.
- **It does not authenticate its own history.** A receipt proves internal consistency;
  trust needs an anchor you pinned yourself.

[The full list](docs/limits.md).

## What is measured

**With a language model, Verilore did as well as a good search, and not better.** In two blind
tests on 43 replaced decisions, a model given Verilore's answer was right 38 times, one given
the best search we could build 38 times, and one that read every file 39 times. In the second
test, Verilore handed it about 1,300 characters, the search 2,400 and the files 63,000
([how it was judged](benchmarks/replaced_decisions/README.md#with-a-model)).

The figures below count what is shown, not what a model makes of it. Each stands beside the best
simple alternative we could build, on projects Verilore had not met, scored once and before
anything was changed for them.

**Getting the decision in force.** Somebody asks about a decision in the words of its title,
and it has since been replaced. 86 public projects, two questions each. The alternative is a
search by meaning and by words that leaves out every document saying "superseded by",
"replaced by" or "deprecated" near its top ([method](benchmarks/replaced_decisions/README.md)):

| | plain search, frontmatter filtered | the best search | Verilore |
|---|---|---|---|
| Shows the one in force, and not the old one | 66 of 172 | 138 | **163** |

An earlier round gave 101 and 95 of 108: ahead, and by little. Verilore names the document
that was replaced and the one that replaced it, so the reader sees that something changed.

**Showing the whole decision**, and not its first line, its background or an option it turned
down. 99 more public projects, asked in the words of a title. At least 70% of the words of the
decision have to be there:

| | plain search | the best search | Verilore |
|---|---|---|---|
| A decision that has been replaced | 20 of 78 | 43 | **66** |
| A decision in force | 72 of 115 | 75 | **102** |

**Knowing what is in force at all**, whatever word its author used
([method](benchmarks/stated_status/README.md)):

| 18 public projects | a filter on the frontmatter | a search for twenty words | Verilore |
|---|---|---|---|
| 303 documents not in force: served anyway | 206 | 122 | **28** |
| 460 in force: held back | 0 | 10 | 0 |

**Finding a line that nobody replaced.** As good as a plain search, and no better: for 90
questions in everyday words, both show the line that answers among five for 85. Verilore
gives it as *the* answer for 43, and answers 4 of the 24 questions the documents do not
([method](benchmarks/everyday_words/README.md)).

**Checking a draft.** Of 65 drafts with one fact wrong, `check` calls 16 wrong, lists 42
beside the approved line for a person to read, and passes 7 in silence. It calls 2 of 65
correct ones wrong.

The last two are short documents and questions written by one person, so they show whether a
change helped, not what to expect on yours. Whether a model *writes* better with a brief is
[not measured](https://github.com/raunakdey-07/verilore/issues/207). The older research sets,
with what they found wrong, are in [Status](docs/STATUS.md).

## Read next

| | |
|---|---|
| [Quickstart](docs/quickstart.md) | installing on each system, and getting a folder in |
| [When to use it](docs/when-to-use.md) | and when not to |
| [Writing documents](docs/authoring.md) | what is read as a statement, statuses, replacing and amending |
| [Agents](docs/mcp.md) · [Apps](docs/integration/guide.md) · [CI](docs/integration/ci-gate.md) | connecting each |
| [Examples](examples/) | the four folders above, and two programs: [decision memory](examples/decision-memory/), [project log](examples/project-log/) |
| [Runtime](docs/runtime.md) · [Deployment](docs/deployment.md) · [Security](docs/security.md) · [Errors](docs/errors.md) | running it, and running it for a team |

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
