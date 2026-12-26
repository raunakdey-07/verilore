![Verilore](https://verilore.vercel.app/logo-light.svg)

[Website](https://verilore.vercel.app/) · [GitHub](https://github.com/raunakdey-07/verilore) · [Changelog](https://github.com/raunakdey-07/verilore/blob/main/CHANGELOG.md)

**Hold your AI to your docs.**

An AI can't tell your current policy from last year's, a proposal or somebody's notes. In a
long session it goes on repeating what it read this morning, however often you change it.

Point Verilore at the folder you already keep: decisions, policies, prices, specs or brand
rules, in Markdown, Word, PowerPoint or PDF. It keeps every version, and then it

- **before:** gives the model only the approved lines a task needs, each with its document;
- **during:** tells a Claude Code or Codex session when a line it was given has changed;
- **after:** checks what the model wrote, and sends it back with the line it got wrong.

A person decides what is approved. It calls no language model and runs on your machine.

## Install

```bash
uv tool install --python 3.13 verilore
```

Or `pipx install verilore`. It runs on macOS, Linux and WSL 2, with Python 3.11 to 3.14
([how to get uv on each system](https://github.com/raunakdey-07/verilore/blob/main/docs/quickstart.md#your-system)).
`verilore init` creates its own PostgreSQL in `~/.verilore`, so there is nothing else to
install; `--database-url` uses one you already run.

## Quickstart

```bash
verilore init
verilore ingest-repo ./handbook --corpus handbook
verilore recall "How long do customers have to ask for a refund?" --corpus handbook
verilore brief --corpus handbook --task "Reply to a customer who wants a refund" --max-tokens 500
verilore check reply.txt --corpus handbook
```

Put your own folder in place of `./handbook`. Something wrong? Run `verilore doctor`.
In Claude Code or Codex, `verilore hook --corpus handbook --settings` prints the settings that
[tell a session about changes and check what it writes](https://github.com/raunakdey-07/verilore/blob/main/docs/mcp.md#without-it-asking); `verilore-mcp` serves other MCP clients.

From Python:

```python
from verilore import Verilore

client = Verilore("default")
client.remember("Support answers within one business day.", key="support.sla")
memory = client.recall("What is the support SLA?").current_memories[0]
print(f"{memory.claim}  [{memory.status}]")
```

## Links

- [README](https://github.com/raunakdey-07/verilore#readme): what it is, what it does not do, and what was measured
- [Integration guide](https://github.com/raunakdey-07/verilore/blob/main/docs/integration/guide.md): wiring it into an app
- [Changelog](https://github.com/raunakdey-07/verilore/blob/main/CHANGELOG.md)
- [License: Apache-2.0](https://github.com/raunakdey-07/verilore/blob/main/LICENSE)
