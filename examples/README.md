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
