# The HTTP API

For an app in any language. The [developer guide](guide.md) has the same in Python, and
[deployment](../deployment.md) says how to run it for more than yourself.

```bash
verilore serve --run
```

It listens on `http://localhost:8000`, for your machine only. `http://localhost:8000/docs` lists every
route with its fields. On a shared server each request carries `Authorization: Bearer mpk_...`.

## Before writing: the approved lines

```bash
curl -s localhost:8000/api/memory/brief -H 'content-type: application/json' \
  -d '{"corpus": "handbook", "task": "Reply to a customer who wants a refund", "max_tokens": 500}'
```

`text` is the block to put into your model's prompt. `omitted` counts the lines that did not fit.

| Field | |
|---|---|
| `corpus` | which set of documents |
| `task` | what is about to be written: the lines closest to it come first |
| `max_chars` or `max_tokens` | how long the block may be |
| `path_prefix` | only these folders |
| `must` | files or folders whose lines are kept before any other |
| `valid_at` | the moment it is for, when that is not now |

## After writing: what is wrong

```bash
curl -s localhost:8000/api/memory/check -H 'content-type: application/json' \
  -d '{"corpus": "handbook", "draft": "The Team plan costs $25 a month for each person."}'
```

```json
{
  "ok": false,
  "findings": [
    {
      "kind": "number",
      "claim": "The Team plan costs $20 a month for each person.",
      "path": "product/plans.md",
      "quote": "$25",
      "expected": "$20",
      "start": 20,
      "end": 23,
      "detail": "The draft says $25 where approved memory says $20 (money)."
    }
  ],
  "feedback": "Revise the draft. Change only what is listed below and keep everything else as it is.\n- Replace $25 with $20. Approved: The Team plan costs $20 a month for each person.\nReturn only the revised draft."
}
```

That is a part of the answer. `start` and `end` say where the words stand in the draft, for an app
to underline. `feedback` is what to send back to your model. `not_compared` has values that it could
not place, each beside the nearest approved line, and `needs_review` has the rules that only a person
can test. Show both to somebody: `ok` covers the exact checks alone.

`channel` adds a channel's limits, `task` leaves out values that the request itself gave, and
`"unsupported": false` allows a price or date that no approved line states. `/api/memory/check/batch`
takes `items`, a list of drafts.

## One question

```bash
curl -s localhost:8000/api/memory/query -H 'content-type: application/json' \
  -d '{"corpus": "handbook", "query": "How long do customers have to ask for a refund?"}'
```

The answer is in `current_memories`, with its `path`, and `match_status` says whether it is
`confident`, `ambiguous` or `abstained`. [What the other fields mean](../mcp.md#what-comes-back).

## Every route

All are `POST` under `/api/memory` unless it says otherwise.

| Route | |
|---|---|
| `/brief`, `/check`, `/check/batch`, `/query` | as above |
| `/remember` | record one line |
| `/approve`, `/reject` | settle a line that waits |
| `/current`, `/history`, `/changes`, `/evidence` | what holds, what held before, what changed, and the sentence each line comes from |
| `/as-of` | what was known at the moment `as_of` |
| `/snapshot`, `/replay` | keep the whole corpus as it is, and read it again by `snapshot_id` |
| `/pack` | lines and evidence as canonical JSON, with a digest |
| `/revalidate` | whether a receipt still matches |
| `GET /feed` | every version in order, a page at a time ([feed](../feed.md)) |
| `POST /api/ingest/file`, `POST /api/ingest/repo` | read a file or a folder on the server |
| `GET /api/corpora` | the sets of documents |
| `GET /health/live`, `GET /health/ready` | whether it runs, and whether it can answer |

## Errors

A refused request says why, in one form. A field that does not exist is refused, so a typing mistake
is not ignored:

```json
{
  "detail": {
    "code": "invalid_request",
    "message": "body.tsk: Extra inputs are not permitted",
    "request_id": "cd2ee15927904220"
  }
}
```

[Errors](../errors.md) lists the codes, and which are worth trying again.
