![Verilore](https://verilore.vercel.app/logo-light.svg)

[Website](https://verilore.vercel.app/) · [GitHub](https://github.com/raunakdey-07/verilore) · [Changelog](https://github.com/raunakdey-07/verilore/blob/main/CHANGELOG.md)

**Hold your AI to your docs.**

Your AI can answer from an old policy or a draft nobody approved. Verilore reads your docs,
gives it what is approved now, and checks what it writes.

It reads Markdown, Word, PowerPoint and PDF, and keeps every version. It runs on your machine,
works with whichever model you use, and sends your documents nowhere.

## Install

```bash
uv tool install --python 3.13 verilore
verilore init
```

Or `pipx install verilore` for the first line. It runs on macOS, Linux and WSL 2, with Python 3.11 to 3.14
([how to get uv on each system](https://github.com/raunakdey-07/verilore/blob/main/docs/quickstart.md#your-system)).

## Use it

Add your documents, and see what your AI will get from them:

```bash
verilore ingest-repo ./docs
verilore brief
```

Connect Claude Code, or [any other agent](https://github.com/raunakdey-07/verilore/blob/main/docs/mcp.md):

```bash
claude mcp add verilore -- verilore-mcp
```

Or call it from Python:

```python
from verilore import Verilore

client = Verilore("default")
client.remember("Support answers within one business day.", key="support.sla")
print(client.recall("What is the support SLA?").current_memories[0].claim)
```

## What was measured

Of 303 outdated or unapproved documents in public projects, it served 28 as current. A filter on
the status field served 206. A language model then answered no better than with a good search: 38
of 43 each. Of 65 drafts with one fact wrong, `check` calls 16 wrong and points 42 more to the right
line ([all figures](https://github.com/raunakdey-07/verilore#what-is-measured)).

[What it does not do](https://github.com/raunakdey-07/verilore#what-it-does-not-do) · [Developer guide](https://github.com/raunakdey-07/verilore/blob/main/docs/integration/guide.md) · [License: Apache-2.0](https://github.com/raunakdey-07/verilore/blob/main/LICENSE)
