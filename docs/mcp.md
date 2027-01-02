# Connect an agent

`VERILORE_QUERY_LOG: "1"` is the flight recorder. It is off by default and
off everywhere unless you set it. Turn it on when you are dogfooding the archive
and want `verilore feedback <query_id> --verdict right|wrong|abstained_wrongly`
to grade real questions; it appends one row per call to
`~/.verilore/logs/queries.jsonl`, which holds the query text to 512 characters
plus the corpus, the ranking and the returned claim ids — never claim text. The
file is `0600` inside a `0700` directory, and nothing leaves the machine. Leave it
out of a shared or deployed configuration; `docs/security.md` has the boundary.

```jsonc
// ~/.config/opencode/opencode.json   (OpenCode v2)
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "verilore": {
        "type": "local",
        "command": ["verilore-mcp"],
        "environment": {
          "DATABASE_URL": "postgresql://mpadmin:secret@localhost:5432/verilore",
          "VERILORE_INGEST_ROOTS": "/home/you/projects",
          "VERILORE_QUERY_LOG": "1"
        }
      }
    }
  }
}
```

OpenCode v1 puts the server directly under `mcp` instead of under `mcp.servers`,
and spells the environment block `environment` in both. From a shell:

```bash
opencode mcp add verilore \
  --env DATABASE_URL="$DATABASE_URL" \
  --env VERILORE_INGEST_ROOTS="$PWD" \
  -- verilore-mcp
```

```jsonc
// .mcp.json, or ~/Library/Application Support/Claude/claude_desktop_config.json
{
  "mcpServers": {
    "verilore": {
      "command": "verilore-mcp",
      "env": {
        "DATABASE_URL": "postgresql://mpadmin:secret@localhost:5432/verilore",
        "VERILORE_INGEST_ROOTS": "/home/you/projects"
      }
    }
  }
}
```

```jsonc
// Zed: settings.json, via "agent: open settings" then AI, then MCP Servers
{
  "context_servers": {
    "verilore": {
      "command": "verilore-mcp",
      "args": [],
      "env": {
        "DATABASE_URL": "postgresql://mpadmin:secret@localhost:5432/verilore",
        "VERILORE_INGEST_ROOTS": "/home/you/projects"
      }
    }
  }
}
```

Check the connection before trusting it. `verilore-mcp` speaks JSON-RPC over
stdio, so it prints nothing on a successful start; the client is what tells you
whether it connected. `opencode mcp list` in OpenCode, or Settings, AI, MCP
Servers in Zed, and a failed server usually means a `command` that is not on the
path the client sees.

**Six tools are offered**, which is the whole job: `memory_brief` (what is approved),
`memory_check` (does this draft agree with it), `memory_recall` (one answer, with its
source), `memory_history` (what a line said before), `memory_remember` (propose a
line) and `list_corpora`. They cost a model under 3,000 tokens to read, once.
At connection the server also says what to do: brief before writing, check after,
recall to answer, "I do not know" when memory is silent, and no price, percentage or
date that memory does not state.

Thirteen more are there for `"VERILORE_MCP_TOOLS": "all"` in the server's `env`:
`memory_query`, `memory_explain`, `memory_current`, `memory_changes`,
`memory_evidence`, `memory_as_of`, `memory_replay`, `memory_pack`, `memory_snapshot`,
`memory_revalidate`, `search`, `sync` and `context`. A comma-separated list of names
offers those, `writer` is the six without `memory_history`, and a name that is not a
tool stops the server with the list of real ones.

`memory_brief` is the one to call first. It asks no question: it returns every
current, approved claim in a corpus, or in the folders named by `path_prefix`, as
plain text lines under the file they come from, sized for a prompt (`max_chars`,
6,000 by default). Pass `task`, a few words on what is about to be written, and
when not everything fits it keeps the lines closest to the task, and a sixth of the
room for rules that hold for any task;
`must` names folders or files whose lines are kept before anything else; one that does not fit
is counted in the last line as "marked must". Drafts, rejected and replaced statements are counted in its last line and
never quoted. Use `memory_recall` when you need one fact and its evidence.

`memory_check` is the one to call after writing. Give it the draft, and it returns
each exact problem with the approved rule it breaks: text a rule bans, a price, date,
weight, percentage or duration that differs from an approved fact about the same thing
or is past a limit a rule sets ("not under 48 hours"), and a price, percentage or date
that no approved line states. For a post or an email, `channel` adds that channel's
limits ([channel rules](integration/channel-rules.md)). The result ends with exactly
what to change; an agent makes those changes, nothing else, and checks again.
Pass `task`, the request the agent was given, so values the person asked for are
not reported. "No problems found" covers only these exact checks; the rules none
of them can test ("Never claim health benefits", "Use Indian English spelling")
are listed after it under "Needs a reviewer", and tone and voice are a reviewer's.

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

The second is what a long session needs. When the refund window changes at noon, the
morning's answer is still in the model's context, so the next prompt carries:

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

It informs a model and does not force one. To stop a wrong value from being merged, run
`verilore check` in CI. In your own agent, `client.memory.catch_up(corpus, known=lines)`
gives the same difference.

## What comes back

`memory_recall` and `memory_history` answer in the short form the command line prints:
the line, its document and version, its date, and whether the answer is clear. With
`"full": true`, and from every other read tool, the whole object comes back, in both
`content` and `structuredContent`. These fields are worth an agent's attention:

`match_status` is `confident`, `ambiguous` or `abstained`. Treat `ambiguous` as an
instruction to read `candidates` rather than as an error. It means the ranking
scored two claims too close to separate, which on the dev corpus is a correct
warning more often than a wrong answer. It is also `ambiguous` when another approved
line says something else.

`moved` is filled when the question is about a document that was replaced. `was` is that
document, and `path` and `title` the one that replaced it. `written` is what the new one
decided, as it stands there: the lines in force in their own order, with the code or formula
they introduce. A record that has no section for that is quoted from the one nearest to the
question. `lines` are single lines of it. Answer from `written`, and say that the old one no
longer holds. `waiting` is
true when the replacement is itself still a draft: then nothing on the subject is in force.

`closest` holds approved lines that came near and are not the answer, best first, each with
its `claim`, `path` and `score`: with the answer there are at most five, and at most two from
one document. None of them is an answer until you have read it. If none answers, the
documents do not say, and that is what to tell the person. `decided` names the one that is
there because it is what the answer's document decided, `written` has that decision in full
under the same id, and `considered` the lines, there or
in the answer, that say what a decision was chosen from: never repeat one as what is done.

`changed_later` is filled when a document of the answer still holds and a newer one has changed
a part of it. `path` is that document, `by` and `title` the newer one, `said` the sentence in
which one of the two says so, and `written` what `by` decided. Read both before you answer: a line
of `path` can be the part that changed.

`disagreements` names those lines: `other_claim`, `other_path` and the reasons, such
as "different numbers: 48 / 60". Report both; do not choose.

`candidates` carries the top three with `score`, `status`, `claim_ids`,
`version_ids`, `path` and up to three verbatim `quotes`. The quotes are the point:
they are what makes a candidate checkable without trusting the score.

`related_active_claims` comes back from `memory_remember` whenever the corpus
already holds claims that read like the one being written. Each row carries
`channel`, which is `vector` for a cosine over the whole corpus or `lexical` for
token overlap. A lexical row is noisier; a vector row is not.

**What an agent saves is a draft.** `memory_remember` stores the statement with
its evidence and marks it `draft`, so it is withheld from `memory_brief`,
`memory_current` and `memory_pack` until a person approves it; the result says
so in `state` and `note`. An agent passes `state="approved"` only when the
person it works for told it to. The SDK's and the CLI's `remember` are called
by an application or a person and keep the server's default.

`memory_remember` also accepts `state` ("draft", "approved" or "rejected") and
`scope` (a relative folder such as "campaigns/spring"). With `scope`, the stored
claim key is `"<scope>/<key>"`, so the same key in two campaigns is two memories
that never supersede or conflict. A `state` or `scope` that the SDK refuses
comes back as a readable refusal (`invalid_state` / `invalid_scope`) rather than
a broken server, and `file=` cannot be combined with `state` or `scope`.

`query_id` appears on both reads and writes, and is what `verilore feedback`
grades.

## How to ask

```json
{
  "name": "memory_recall",
  "arguments": { "question": "Which datastore?", "corpus": "default" }
}
```

`memory_history` takes the same two. The nested form,
`{"request": {"corpus": "default", "query": "Which datastore?"}}`, still works on both
and returns the whole object, as it did. The tools offered only with `all` take the
nested form and nothing else.
