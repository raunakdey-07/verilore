# Connect an agent

Install Verilore, run `verilore init` and add a folder ([quickstart](quickstart.md)). Then
one command connects it. The server reads the database address that `init` wrote, so there is
nothing else to set.

Claude Code:

```bash
claude mcp add verilore -- verilore-mcp
```

Codex:

```bash
codex mcp add verilore -- verilore-mcp
```

Any other client starts the same program, `verilore-mcp`, over stdio. This is the block for
Cursor (`.cursor/mcp.json`), Claude Desktop (`claude_desktop_config.json`) and a shared
`.mcp.json`:

```json
{
  "mcpServers": {
    "verilore": {
      "command": "verilore-mcp",
      "env": { "VERILORE_INGEST_ROOTS": "/home/you/projects" }
    }
  }
}
```

OpenCode, in `opencode.json`. Version 1 has the server directly under `mcp`:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "verilore": {
        "type": "local",
        "command": ["verilore-mcp"],
        "environment": { "VERILORE_INGEST_ROOTS": "/home/you/projects" }
      }
    }
  }
}
```

Zed, in `settings.json`:

```jsonc
{
  "context_servers": {
    "verilore": {
      "command": "verilore-mcp",
      "args": [],
      "env": { "VERILORE_INGEST_ROOTS": "/home/you/projects" }
    }
  }
}
```

`VERILORE_INGEST_ROOTS` is optional. It names the folders that an agent may read files from;
without it, that is any folder you can read, and `none` allows no folder. For a database that
`verilore init` did not set up, add `DATABASE_URL`. For a shared server with accounts, add
`VERILORE_MCP_CREDENTIAL` ([deployment](deployment.md)).

If the client says that the server failed, it usually cannot find the program: a desktop app
does not see your shell's `PATH`. Give `command` the full path, which `which verilore-mcp`
prints.

## The tools

**Six tools are offered**, and they cost a model under 3,000 tokens to read, once:

| Tool | What it is for |
| --- | --- |
| `memory_brief` | before writing: the approved lines a `task` needs, sized for a prompt |
| `memory_check` | after writing: what in a draft differs from an approved line, and what to change |
| `memory_recall` | one answer, with its source |
| `memory_history` | what a line said before |
| `memory_remember` | suggest a line |
| `list_corpora` | which collections there are |

When it connects, the server tells the model to use them in that order, to say "I do not
know" when memory is silent, and to state no price, percentage or date that memory does not.

**What an agent saves is a draft.** `memory_remember` stores the line with its evidence, and
nothing serves it until a person approves it, with `verilore approve` or in the file. An agent
passes `state="approved"` only when the person it works for told it to.

`memory_brief` keeps the lines closest to the `task` when not everything fits (`max_chars`,
6,000 by default), and a sixth of the room for rules that hold for any task. `path_prefix`
limits it to some folders, and `must` names files whose lines come first. Drafts and replaced
lines are counted at its end and never quoted.

`memory_check` finds a banned word, and a price, date, weight, percentage or duration that
differs from the approved line about the same thing, is past a limit, or is stated nowhere.
Pass the `task` that the agent was given, so that values the person asked for are not
reported, and a `channel` for that channel's limits ([channel rules](integration/channel-rules.md)).
It lists the rules it cannot test under "Needs a reviewer". Tone is not its job.

Thirteen more tools are there with `"VERILORE_MCP_TOOLS": "all"` in the server's environment:
`memory_query`, `memory_explain`, `memory_current`, `memory_changes`, `memory_evidence`,
`memory_as_of`, `memory_replay`, `memory_pack`, `memory_snapshot`, `memory_revalidate`,
`search`, `sync` and `context`. Names separated by commas offer only those.

## Without it asking

A tool only helps when the model calls it, and one that is sure of an old answer does
not. Claude Code and Codex can run a command at fixed moments and add what it prints to
the model's context. `verilore hook` is that command:

```bash
verilore hook --corpus handbook --settings
```

It prints the block to paste into `.claude/settings.json` for Claude Code, or
`.codex/hooks.json` for Codex, which asks you to approve new hooks before it runs them.
`--sync docs/` reads that folder into the corpus each time a session starts, and
`--path-prefix` keeps to one folder of it.

| When | What the model is given |
| --- | --- |
| A session starts | every approved line, or only the general rules when that is too long |
| A prompt is sent | approved lines about it that this session has not had, and any line it was given that no longer holds |
| A `.md`, `.txt`, `.html` or similar file is written | where its text differs from approved memory, and the approved line for a value it could not compare |

When the refund window changes at noon, the morning's answer is still in the model's
context. The next prompt then carries:

```text
These lines were given earlier in this session and no longer hold:
- Refunds are accepted within 30 days of delivery.
  Now: Refunds are accepted within 14 days of delivery. [refunds.md]
```

No language model is called. The lines a prompt is about are chosen by their words and by
the small embedding model on your machine, and nothing leaves it except to the agent that
asked. Which lines each session has had is kept beside the background runtime's own files,
readable by you only, for 14 days at most. If the database cannot be reached the agent
works on without it, and you are told when the session starts.

It informs a model and cannot force one. To stop a wrong value from being merged, run
[`verilore check` in CI](integration/ci-gate.md). In your own agent, `client.memory.catch_up(corpus, known=lines)`
gives the same difference.

## What comes back

`memory_recall` and `memory_history` answer as the command line does: the line, its document
and version, its date, and whether the answer is clear. With `"full": true` the whole object
comes back:

```json
{
  "name": "memory_recall",
  "arguments": { "question": "Which datastore?", "corpus": "default" }
}
```

| Field | What it says | What to do with it |
| --- | --- | --- |
| `match_status` | `confident`, `ambiguous` or `abstained` | on `ambiguous`, read `candidates` and choose by their quotes |
| `candidates` | the top three, each with its score, path and exact quotes | |
| `closest` | approved lines that came near and are not the answer | if none of them answers, say that the documents do not say |
| `disagreements` | approved lines that say something else, and why ("different numbers: 48 / 60") | report both, and do not choose |
| `moved` | the question was about a document (`was`) that `path` replaced. `written` is what the new one decided, as it stands there | answer from `written`, and say that the old one no longer holds |
| `moved.waiting` | the replacement is itself a draft | say that nothing on the subject is in force |
| `changed_later` | the document holds, and a newer one (`by`) changed a part of it | read both before answering |
| `written` | the whole decision of the document that answers | |
| `considered` | lines about options that were weighed | never repeat one as what is done |

`memory_remember` returns `related_active_claims` when the corpus already has lines that read
like the new one. Its `scope` ("campaigns/spring") keeps the same key in two campaigns apart.

## Keep a log of the questions

`VERILORE_QUERY_LOG=1` in the server's environment writes one row for each question to
`~/.verilore/logs/queries.jsonl`: the question, the scores and the ids of what came back, and
never the lines themselves. It is off unless you set it, and the file is yours alone to read.
Grade a row with the `query_id` that came with the answer, and read the totals:

```bash
verilore feedback b062424783ba --verdict wrong --note "meant the cache"
verilore feedback-summary
```
