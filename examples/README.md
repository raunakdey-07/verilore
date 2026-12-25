# Verilore Examples

Minimal, reproducible examples of using Verilore as AI memory infrastructure.

All examples assume a running PostgreSQL+pgvector database (see the README
Quick Start) and `DATABASE_URL` set in your environment.

---

## Handbook: the landing page's folder

`examples/handbook` is a made-up company's handbook: a refund policy, a proposal to
change it, the policy it replaced, prices, and notes with no status. Every run on
[the landing page](https://verilore.vercel.app/) is one of these commands on it,
recorded by `scripts/site_record.py`:

```bash
verilore ingest-repo examples/handbook --corpus handbook
verilore review --corpus handbook
verilore brief --corpus handbook --task "Reply to a customer who wants a refund" --max-tokens 500
verilore recall --corpus handbook "How long do customers have to ask for a refund?"
```

## Decisions: for a coding agent

`examples/decisions` is a team's decision records and a runbook. The first record chose
MySQL and says "Superseded by" in its Status section; the fourth chose PostgreSQL and
says "Accepted". An agent has left a note of its own, which is a draft.

```bash
verilore ingest-repo examples/decisions --corpus decisions
verilore recall --corpus decisions "Where are orders stored?"
verilore brief --corpus decisions --task "Add a retry to the payment worker"
verilore check plan.txt --corpus decisions
```

`recall` answers PostgreSQL 16 and names the record. The brief has neither MySQL nor the
agent's note, and says how many lines it left out. A plan that retries a payment 5 times,
gives an orders query 5 seconds and writes `SELECT *` breaks three approved lines, and
`check` names each with its file. Over MCP these are `memory_recall`, `memory_brief` and
`memory_check` ([connect an agent](../docs/mcp.md)).

## Protocol: a study and its amendment

`examples/protocol` is a study protocol for 48 adults and an amendment that says 60.
Both are approved, and nobody has marked the first number as replaced.

```bash
verilore ingest-repo examples/protocol --corpus protocol
verilore recall --corpus protocol "How many adults does the study enrol?"
verilore review --corpus protocol
```

`recall` gives both numbers with their documents, and says that nothing here tells which
is right. `review` lists the pair with an id for each line, and `verilore reject
--claim` takes the id of the wrong one. With 48 rejected, `recall` answers 60, and a
letter that says 48 fails `check`.

An amendment can say it itself. With `amends: ../protocol.md` under its `status:` line
the next sync replaces the 48, keeps every line of the protocol that the amendment does
not restate, and leaves nothing for a person to settle.

## Trailhead: brand rules and campaign copy

`examples/trailhead` is a made-up bike brand: an approved guide, specs and two
campaign briefs, a rejected headline, a draft and old notes with no status.
`--path-prefix` keeps one campaign's offer out of another's copy, and `check`
counts a post against its channel's limits.

```bash
verilore ingest-repo examples/trailhead --corpus trailhead
verilore brief --corpus trailhead --path-prefix brand --path-prefix campaigns/spring --task "Instagram post for the spring launch" --max-tokens 500
echo "Meet the curated Trailhead 2: just 10.4 kg." | verilore check --corpus trailhead --channel Instagram -
```

## Example A — Documentation memory

A small documentation tree, ingested and queried.

```bash
python - <<'EOF'
from verilore import Verilore

mp = Verilore("product-docs")
summary = mp.sync("examples/docs")
print(summary)

pack = mp.context("How does authentication work?", budget_tokens=2000)
print(pack.context)        # bounded evidence text for your prompt
for s in pack.sources:
    print(f"source: {s.title} ({s.path})")
print(f"tokens: ~{pack.token_estimate}, truncated: {pack.truncated}")
EOF
```

## Example B — Repository memory

Point Verilore at any directory containing Markdown.

```bash
python - <<'EOF'
from verilore import Verilore

mp = Verilore("repo-memory")
mp.sync("./")   # or any repository path with .md files

pack = mp.context("Where is database initialization handled?", budget_tokens=4000)
print(pack.context)
EOF
```

## Example C — Research corpus

Papers and notes.

```bash
python - <<'EOF'
from verilore import Verilore

mp = Verilore("research")
mp.sync("~/notes/papers")   # adjust to your path

pack = mp.context("Which methods were used for class imbalance?", budget_tokens=4000)
print(pack.context)
print([s.title for s in pack.sources])
EOF
```

## Example D — MCP integration

Connect an MCP-compatible client (Claude Desktop, any MCP host):

```json
{
  "mcpServers": {
    "verilore": {
      "command": "/path/to/your/venv/bin/python",
      "args": ["-m", "verilore.mcp_server"],
      "env": {
        "DATABASE_URL": "postgresql://mpadmin:secret@localhost:5432/verilore"
      }
    }
  }
}
```

The model then has these tools available:

- `context(query, corpus, budget_tokens)` — model-ready context with attribution
- `search(query, corpus, k)` — raw ranked chunks
- `sync(corpus, path)` — synchronize a corpus with a directory
- `list_corpora()` — list available corpora
