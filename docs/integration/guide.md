# Integration guide: Verilore in your app

Wire Verilore into an app whose model writes for people, using only this document.
The app here drafts replies to customers from a company's policies; the calls are the
same for a coding agent's decisions or a study's protocol. Every `python`
block below runs in CI against a live server (`tests/test_integration_guide_examples.py`);
no block is illustrative prose.

Conventions used throughout:

- `VERILORE_URL` is the server base URL (for example `http://verilore.internal:8000`)
- `VERILORE_KEY` is the server-side bearer credential for the corpus in question
- All `python` blocks run in one shared namespace, in file order, so later blocks
  may use names defined earlier.

Shell blocks are not run; each shell command must appear verbatim in
`.github/workflows/ci.yml` or the README quickstart (the test checks this).

---

## 0. On your laptop

Your web app and Verilore, both on your own machine, in two steps. First set
up the database once; `init` also creates the corpus `default`:

```bash
verilore init
```

Then start the server, in its own terminal. It listens on `127.0.0.1:8000`, so
nothing outside this machine can reach it, and it prints the command for the
next step:

```bash
verilore serve --run
```

Issue the app its key. The secret is printed once, so copy it now:

```bash
verilore credential issue my-app --corpus default
```

Your app imports the client from the same package, so add `verilore` to the
app's own dependencies (its `requirements.txt` or `pyproject.toml`). Then give
the app three environment variables: `VERILORE_URL=http://127.0.0.1:8000`,
`VERILORE_CORPUS=default`, and `VERILORE_KEY` set to that secret. The app reads
them from the environment, never from code or a checked-in file:

```python
import os
from verilore import Verilore

client = Verilore(
    os.environ["VERILORE_CORPUS"],
    base_url=os.environ["VERILORE_URL"],
    api_key=os.environ["VERILORE_KEY"],
)
print(client.memory.current(query="refund"))
```

For a shared server rather than a laptop — one deployment for a team, with
authentication and the least-privileged database role — see
[docs/deployment.md](../deployment.md).

## 1. Showing errors to your developers

A web app shows Verilore's errors to its own developers, not a stack trace.
`VeriloreError` carries the code, the message, whether retrying can work,
and the request id the server logged, so one log line says everything a
developer needs. It catches a server that refused the request and a server that
could not be reached alike; for the second, `retryable` is true:

```python
import logging
import os

from verilore import Verilore, VeriloreError

try:
    # A key the server refuses, so the handler below is the thing being shown.
    Verilore(base_url=os.environ["VERILORE_URL"], api_key="not-a-real-key").memory.current(
        query="refund", corpus=os.environ["VERILORE_CORPUS"]
    )
except VeriloreError as exc:
    logging.warning(
        "verilore error: code=%s message=%s retryable=%s request_id=%s",
        exc.code, exc.message, exc.retryable, exc.request_id,
    )
```

---

## 2. Running the service next to an app

Start PostgreSQL with pgvector, apply the schema, provision the least-privileged
runtime role, rotate the scope secret, and turn enforcement on. The exact commands
below are taken from the README quickstart and `docs/deployment.md`; they are
not invented here.

```bash
docker compose up -d postgresql
```

```bash
python -m alembic -c verilore/migrations/alembic.ini upgrade head
```

Provision the runtime role (idempotent):

```bash
psql "$ADMIN_DATABASE_URL" -v runtime_password="$PW" -f scripts/db/runtime_roles.sql
```

Rotate the scope secret and enable enforcement as the owner role. The secret
and the enforcement flag are a pair: the server computes HMAC tokens from
`VERILORE_SCOPE_SECRET`, and the database verifies them against
`memory_server_secrets.scope_hmac_secret`. They must change together, or every
tenant-scoped query returns zero rows.

```bash
verilore secret rotate --database-url "$ADMIN_DATABASE_URL" --out scope-secret.txt
```

```bash
psql "$ADMIN_DATABASE_URL" -v ON_ERROR_STOP=1 -c "SET ROLE mindpalace_owner; SELECT mp_set_scope_token_enforcement(true);"
```

```bash
VERILORE_SCOPE_SECRET="$(cat scope-secret.txt)" VERILORE_ENFORCE_SCOPE_TOKEN=on VERILORE_AUTH_MODE=required VERILORE_DEPLOYMENT=server VERILORE_INGEST_ROOTS=/srv/brand-docs uvicorn verilore.api.main:app --host 0.0.0.0 --port 8000
```

**Rotation order and the brief outage window.** Update the database row first,
then roll the env var, expecting a brief outage. The safe order is: rotating the
DB value without updating the environment makes every token fail verification,
so requests return 0 rows until both sides agree. Readiness (`/health/ready`)
reports `not_ready` while they differ.

**A faster server for a large corpus.** Add `VERILORE_READ_CACHE=1` to the
server's environment, and each worker keeps what a read builds from the corpora it
read most recently, until one of them changes or a line in it starts or ends. At
25,000 lines a recall takes 0.2 s instead of 2.5 s, with the same answer. The
background process and `verilore-mcp` do this already; a server does not unless
told, because a worker holds roughly 150 MB per 25,000 lines.

Point your app at the server:

```python
import os

VERILORE_URL = os.environ["VERILORE_URL"]
VERILORE_KEY = os.environ["VERILORE_KEY"]
client_url = VERILORE_URL
```

---

## 3. Credentials: one per corpus, server-side only

Issue one read_write credential per corpus an app may write to. Credentials are bearer
secrets: they grant access to exactly the corpora listed at issue time, and nothing else.

```python
# The credential is read from the environment. It is never sent to a browser
# and never appears in a response body.
print("credential length:", len(VERILORE_KEY))
```

Create a corpus and its credential with the operator command (the maintenance
role, not the app):

```bash
verilore corpus create northwind
verilore credential issue northwind-backend --corpus northwind --role read_write
```

Hold the secret server-side, in the same environment that serves the app. A
credential that reaches a browser is a credential that can read that company's
memory.

---

## 4. Layout: one corpus per company, folders for what a task needs

**One corpus per company** (or per customer of yours). A corpus is the tenant isolation
boundary: a credential for corpus `northwind` cannot read corpus `globex`, regardless of
what path you ask for.

**What holds everywhere lives in one folder**, here `policies/`: rules, prices, limits,
anything every reply draws on.

**What holds in one case has its own folder**, here one per region under
`regions/<id>/`. A read that names `policies` and `regions/eu` never sees the terms of
`regions/us`. Projects, products, studies or campaigns divide the same way.

**Remembered decisions use `scope`:** the stored frame the decision belongs to
(for example `regions/eu`). With scope, the stored claim key is
`"<scope>/<key>"`, so the same key in two scopes is two documents that never
supersede or conflict.

```python
# Ingest the policies and both regions' terms through the REST ingest route.
import httpx

def ingest(content: str, path: str):
    resp = httpx.post(
        f"{client_url}/api/ingest/file",
        json={"content": content, "path": path, "corpus": os.environ["VERILORE_CORPUS"]},
        headers={"Authorization": f"Bearer {VERILORE_KEY}"},
    )
    resp.raise_for_status()
    return resp

policies = (
    "---\nstatus: approved\n---\n\n# Refund policy\n\n"
    "- Refunds are paid within 5 business days.\n\n## Do not write\n\n"
    '- Never use the word "guarantee" in a reply.\n'
    "- Never promise a refund before the payments team has checked the order.\n\n"
    "## Brainstorming\n\n- Maybe try a 90 day refund window someday.\n"
)
plans = "# Plans\n\n- The Team plan costs $20 a month for each person.\n"
eu_terms = "# Terms\n\n## Refunds\n\n- Customers in the EU have 14 days to ask for a refund.\n"
us_terms = "# Terms\n\n## Refunds\n\n- Customers in the US have 30 days to ask for a refund.\n"

ingest(policies, "policies/refunds.md")
ingest(plans, "policies/plans.md")
ingest(eu_terms, "regions/eu/terms.md")
ingest(us_terms, "regions/us/terms.md")
```

---

## 5. The five calls an app needs

### Ingest documents

`POST /api/ingest/file` archives a Markdown document into the corpus. Claims
come from the document's headings, list items and `Key: Value` lines; each is
quoted back from the file byte for byte.

```python
resp = ingest(plans, "policies/plans.md")
assert resp.status_code == 200, resp.text
```

### Pack before generation — always with `path_prefix`

`pack(query="", budget=..., path_prefix=["policies", "regions/<id>"])` returns
the generation context: the current approved claims in scope, with evidence and
provenance. **Always pass a `path_prefix`** — without it, the pack sees the whole
corpus, including the terms of every other region.

```python
from verilore import Verilore

mp = Verilore(
    os.environ["VERILORE_CORPUS"],
    base_url=client_url,
    api_key=VERILORE_KEY,
    timeout=3,
    retries=1,
)

pack = mp.memory.pack(query="", budget=16000, path_prefix=["policies", "regions/eu"])
current_claims = [c.claim for c in pack.current_memories]
assert any("within 5 business days" in c for c in current_claims), current_claims
assert any("14 days" in c for c in current_claims), current_claims
```

### Brief for the prompt

`brief(path_prefix=[...])` is the same approved claims as one plain line each,
under the document they come from, and nothing else. It is what goes into the model's prompt;
the pack above is what you store next to the generated draft as its proof. A
brief asks no question, so there is no wording to get wrong, and its last line
counts what was withheld.

```python
brief = mp.memory.brief(path_prefix=["policies", "regions/eu"])
assert "- Refunds are paid within 5 business days." in brief.text.splitlines()
assert "policies/refunds.md" in brief.text.splitlines()
assert "14 days" in brief.text
assert "30 days" not in brief.text  # another region's terms
assert set(brief.claim_ids) == {c.id for c in pack.current_memories}
prompt = f"{brief.text}\n\nReply to a customer in the EU who asks for a refund."
print(f"brief chars: {len(brief.text)}, pack chars: {len(pack.canonical_json())}")
```

`max_chars` (6,000 by default, about sixty rules) bounds the text;
`max_tokens` does the same in estimated model tokens, with no tokenizer to
install. When a scope holds more than fits, the brief decides what to keep in
an order you can predict, stops at a whole line, and says what it left out:

Without a task: **rules first** (a line that says never, must, always or do
not, a line under a heading such as `## Never` or `## Legal`, and every line
under a path you name in `must`), then document order.

With `task`, a few words on what is being written:

1. Every line under a path in `must`.
2. **What the task is about**, rules and facts alike, most related first: how close the
   embedding model puts the line to the task, and the words it shares with it. "Help
   someone who erased their workspace" finds "Deleted workspaces can be restored for 30
   days." Where the model cannot run, the shared words decide alone. When every line
   fits, nothing has to be chosen and the model is not used.
3. **Rules that hold for any task**, such as "never use the word guarantee". A
   sixth of the room is kept for them, however many lines the task is about.
4. The rest, including rules about another named thing. "Never offer the
   Team plan a trial" cannot be broken by a reply about the Solo plan, so it does not
   take its room. A named thing is a section heading such as `## Solo plan` that the
   documents also name inside a sentence.

A line that leaves out what its section names is printed with it:
`Price: $9 a month.` under `## Solo plan` reads
`Solo plan: Price: $9 a month.` On the hard benchmark kit, eight
tasks at 500 tokens, the brief carries 44 of 47 applicable rules and nothing
that must not be served ([measures](../../benchmarks/governed_context/hard/measures.md)).

```python
tight = mp.memory.brief(
    path_prefix=["policies", "regions/eu"],
    must=["policies/refunds.md"],
    task="Reply about a refund in the EU",
    max_tokens=140,
)
assert tight.approx_tokens <= 140
assert "- Refunds are paid within 5 business days." in tight.text.splitlines()
assert tight.omitted_rules == 0, "a rule was cut: narrow the scope or raise the limit"
assert tight.omitted_must == 0, "a required line did not fit: raise max_tokens"
```

`brief.omitted` counts the lines left out, `brief.omitted_rules` how many of
them were rules, and `brief.omitted_must` how many were under `must`. The last
two should be zero; when `omitted_must` is not, the brief's last line says so
("including 2 marked must") and `verilore brief` warns on its error stream. A
line that does not fit is passed over, so a shorter line after it is still kept. The ranking shares words, not
meaning: "money back" does not find a line about "refunds". Put what must always be
there under `must`, and name things in the task the way the documents name them.
A line whose `valid_until` has passed is left out and counted in `brief.expired`.

### Write with your model, checked

`write` is the whole loop in one call, and Verilore still calls no model: you
pass your own, as any function from a prompt to its text. It builds the prompt
from the brief for the task, calls your model, checks the draft against the same
approved lines, and on a finding calls your model once more with the draft and
exactly what to change. A person gets the draft with the fewest findings, and
those findings.

```python
def my_model(prompt):
    # Your call: OpenRouter, a local model, anything that returns text.
    return "You have 14 days to ask for a refund, and it is paid within 5 business days."

written = mp.memory.write(
    "Reply to a customer in the EU who asks for a refund",
    my_model,
    path_prefix=["policies", "regions/eu"],
)
print(written.draft)
for finding in written.check.findings:  # empty when written.ok
    print(finding.detail)
assert written.ok and len(written.attempts) == 1
```

The prompt tells the model to use only the approved lines and to state no price,
percentage or date they do not state; `verilore.write.compose` builds it, if you
would rather call your model yourself. `retries` (default 1, at most 3) is how
many second chances a draft gets. Values the task states count as approved, so
"offer 20% off" may say 20%. A draft that still has findings is returned with
them, for a person: the loop never hides a problem it could not fix.

### Remember decisions and corrections

`remember(statement, key=..., scope=..., state=...)` records a decision as
authoritative memory. `scope` files it under a folder. `state` is
the reviewer's verdict: `"approved"`, `"draft"` or `"rejected"`.

```python
r = mp.memory.remember(
    statement="EU customers can return hardware by post.",
    key="returns.hardware",
    scope="regions/eu",
    state="approved",
)
assert r.event in ("NEW", "UNCHANGED"), r.event
```

A correction supersedes the named claim:

```python
paid_id = next(
    c.id for c in pack.current_memories if "within 5 business days" in c.claim
)
r2 = mp.memory.remember(
    statement="Refunds are paid within 3 business days.",
    key="refunds.paid",
    scope="policies",
    supersedes_claim_id=paid_id,
    state="approved",  # a person approved it; on a server, no state means draft
)
assert r2.event == "NEW", r2.event
```

### Current for a review screen

`current(query, path_prefix=...)` lists the current memories in scope for the
review UI. With `include_states`, a reviewer can opt non-approved states back in.

```python
cur = mp.memory.current(query="", path_prefix=["policies", "regions/eu"])
review_claims = [c.claim for c in cur.current_memories]
assert any("within 3 business days" in c for c in review_claims), review_claims
```

### History and evidence for audit

`history(query, path=...)` shows the supersession chain for a document.
`evidence(claim_id)` returns the exact quotes that back a claim.

```python
h = mp.memory.history(query="", path=r2.path)
prev_claims = [c.claim for change in h.changes for c in change.previous]
assert any("within 5 business days" in c for c in prev_claims), prev_claims

ev = mp.memory.evidence(paid_id, query="")
assert any(c.id == paid_id for c in ev.historical_memories), (
    "evidence must name the superseded claim"
)
```

---

## 6. State: how claims gain and lose authority

Claim state comes from frontmatter `status`/`state`/`tags`, or from heading words;
the most restrictive wins. A document under `## Brainstorming` is a `draft` and
is withheld from `brief`, `pack` and `current` by default.

**A file with no status.** In a folder sync where any document says `status:
approved`, a document that says nothing is held as a draft: the team marked what
it approved, and old notes beside the policies were not among them. The sync
names each one (`SyncSummary.unmarked`, and a line from `verilore ingest-repo`),
and `review` lists its lines as waiting. Mark one `status: approved` to serve it,
or `status: archived` to keep it for the record. A folder that marks nothing
approved serves what it holds, as before. Still pass `path_prefix` for the
folders a task needs: the scope is what keeps one region's terms out of another's
brief.

**One file at a time.** `POST /api/ingest/file` and `verilore ingest` see one
file, not the folder. By default they store it as before and say where a folder
sync would hold it differently: a file with no status beside approved ones, and
the corpus's first approved file beside stored ones with none. The response's
`warnings` name it, and `verilore ingest` prints `[WARN]`. Send
`"hold_unmarked": true` to hold the first as a sync does. It is not the default in
v0.12, because an integration that posts a folder one file at a time would serve
less than it did. A sync that lets a held note go, because the last approved file
was archived or moved, says `[WARN]` and names each note it serves again
(`SyncSummary.promoted`).

**Strict mode.** Otherwise a document with no status is approved, which suits
a folder only reviewed files are put into. Set `VERILORE_DEFAULT_STATE=draft` on
the server and it is the other way round: a document, or a `remember` call,
that does not say `approved` is a draft, counted in `withheld_counts` and never
quoted. A reviewer approving a line is then the only way it reaches a prompt.
Nothing already stored changes until its document is ingested again.

| Who wrote it | Local | Server (`VERILORE_DEPLOYMENT=server`) | `VERILORE_DEFAULT_STATE=draft` |
|---|---|---|---|
| A document with `status: approved` | approved | approved | approved |
| A document with no status | approved | approved | draft |
| A document with no status, synced beside one with `status: approved` | draft | draft | draft |
| `remember(...)` over HTTP (the SDK with `base_url`), no `state` | approved | draft | draft |
| `remember(...)` in-process (the CLI, the SDK without a server), no `state` | approved | approved | draft |
| `memory_remember` over MCP, no `state` | draft | draft | draft |
| Anything with `state="approved"` | approved | approved | approved |

On a server, then, an app that saves a correction a person approved says so:
`remember(..., state="approved")`. One that saves a suggestion leaves `state`
out, and the suggestion waits in `review` until someone approves it.

`include_states` names states the caller wants to see anyway. `withheld_counts`
reports how many were held back, per state. `not_chosen` counts the lines of a decision
record that say what it was chosen from ([which](../authoring.md#what-was-decided-and-what-stands-around-it)).

**Lines that end.** An offer, a deadline or a yearly price stops being true on a date.
Put `valid_until: 2026-11-06` in the document's frontmatter, or pass
`valid_until="2026-11-06"` to `remember`, and from that moment the line is not
served; `expired_count` and the brief's last line count it. `valid_until` is
the first moment the line is no longer true, as a date (midnight UTC) or a time
with its zone ([details](../authoring.md#when-a-line-stops-being-true)).

**Review before a model reads it.** Verilore detects a conflict only when two
claims share a key, and lines from two documents never do: "The study enrols 48
adults" in a protocol and "The study enrols 60 adults" in its amendment are both served.
`review` finds such pairs for a person, with the drafts waiting for approval and
the keyed conflicts, and resolves nothing. A pair is two approved lines from
different documents that share a subject and differ in a way it can name: two
numbers for one fact, one saying "not", the same instruction with different
details, or nearly the same words. It is lexical, so two lines that share no
word are not paired.

`recall` uses the same pairs. When the line it answers with is in one, it names the
other line and its document, and does not say "clear answer". Over HTTP, MCP and the
SDK the pair is in `disagreements`, and `match_status` is `ambiguous` when the two
state a difference.

```python
from verilore.review import render_review, render_review_html

review = mp.memory.review(path_prefix=["policies", "regions/eu"])
print(render_review(review))
assert review.open_items == (
    len(review.pairs) + len(review.drafts) + len(review.conflicts) + len(review.past)
)
page = render_review_html(review)  # one self-contained page to share
```

`review.past` lists approved lines whose latest full date has passed ("Orders
close on 5 November 2026"). They are still served: only a `valid_until` ends a
line, and few documents have one. Give an ended one `valid_until:` in
its front matter, or reject it; a line that is history ("opened its first café on
12 June 1998") can stay, its claim id passed in `review(settled=[...])`.

From the command line, `verilore review --corpus <name> --html review.html`
prints the same list and writes the page; `--strict` exits 1 while anything is
open, for a sync job.

**Settling what `review` shows, without editing files.** `mp.memory.approve(...)`
and `mp.memory.reject(...)` (`POST /api/memory/approve` and `/reject`;
`verilore approve` and `verilore reject`) record a person's decision. Name the
lines by `claim_ids` as `review` lists them, by `lines=[{"path", "claim"}]`, or
approve every waiting line of a document with `paths=[...]`. To keep one side of
a disagreement, reject the other. A decision is bound to the line's exact
wording: it survives edits elsewhere in the file, lapses if that line changes
(the line goes back to review, so an approval never covers an edited price), and
gives way to a `status:` the file itself sets later. A line that changed since
`review` listed it refuses the whole call with `409 changed_since_listed`, and
nothing is written. Settling needs write access; a read-only credential gets
403. Decisions are kept under `.verilore/` in the corpus, which no read shows and
no folder sync deletes; `history` lists them as the audit trail. They are not MCP
tools, on purpose: a model can suggest a line, never approve one.

`brief.possible_conflicts` lists the pairs inside one brief. Those that state a
difference (two values of one kind for the same
thing, or nearly the same line with "not" in one) are `brief.disagreements`, and
the brief prints them apart from its other lines, under one telling the model not
to choose between them; the header tells it to follow every other line. A pair
flagged only for sharing its words, two bans, a rule and its exception, two
products, and the same instruction with other details ("Use British
spelling", "Use American spelling") stay in the list: words cannot tell
the last from details that go together, so `review` is where it is settled. When one
line of a disagreement is under `must`, that line holds: the other is left out,
counted in `brief.overruled` and in the last line. Settle a pair by rejecting
or superseding the wrong line; a pair that agrees can be passed back by its id
in `review(settled=[...])`.

**Check the draft before a person reads it.** The brief controls what a model
is given; `check` looks at what it wrote. It reports each exact problem with the
approved rule it breaks: text a rule bans (`Never use the word "guarantee"`), a price, date, weight,
percentage or duration that differs from an approved fact about the same thing,
and a price, percentage or duration past a limit a rule sets: under "Do not
promise delivery in under 48 hours", a draft that says "delivered in 24 hours"
is a finding of kind `bound` that says the rule allows 48 hours or more.

It also knows what a line used to say. When "Orders are stored in MySQL 8" was replaced
by "Orders are stored in PostgreSQL 17", a draft that still says MySQL is a finding of
kind `replaced`, with the approved line in `expected`. The draft has to say the same
thing about the same subject: "we moved from MySQL 8", and MySQL for something else, are
left alone. A line that a file merely stopped stating has nothing in its place, so it is
not reported.

A banned term is found however its words are joined: `"world-class"` also bans
"world class". `Do not mention Initech` bans the name, and "Never mention
discounts", which names a topic, is listed for a reviewer.

```python
draft = "We guarantee your refund within 10 business days."
result = mp.memory.check(draft, path_prefix=["policies", "regions/eu"])
for finding in result.findings:
    print(finding.detail, "->", finding.claim_id)
assert {finding.kind for finding in result.findings} == {"banned", "number"}
```

**A value nothing approved states is made up.** A price, percentage or date in
the draft that no approved line in scope states is a finding too (`kind:
"unsupported"`): a weak model fills silence with numbers. Values the person's own
request states count as approved; pass it as `supported_by`. `unsupported=False`
turns this off.

**A number it could not compare is listed.** "Refunds are open for 60 days" shares
one word with "Customers can ask for a refund within 30 days of paying", too few
to call it wrong. `result.not_compared` holds each such number with the approved
line nearest to it, and the one that states the same amount if there is one
(`same_amount`), `--json` has the same list, and the report prints it. It is not
a finding, so `ok` stays true: show the list to the person who approves the draft.
Times, weekdays, months, days of the month and durations in words are listed the same way:
"open until 20:00" beside a line that says 18:00, "on Tuesdays" beside Mondays, "four days"
beside 3. A value about something no approved line covers is not listed.

**A number the sources disagree on is listed too.** Two approved documents say 48 and
60 hours, and nobody has said which holds. A draft that says 48 took a side, so
`result.disputed` has the number with the lines on both sides, and the report prints
them under "Sources disagree". `ok` stays true here as well. A draft that says 72
contradicts both, and is a finding.

Prices, percentages, dates, weights, volumes, file sizes, durations from
milliseconds to years, and counts of the same thing ("60 adults") are compared.
Versions and rates ("PostgreSQL 16", "100 per minute") are only listed.

A value inside an approved range is supported: with "Delivery takes 3-5 days", a
draft may say 4 days, and 7 days is a finding that names both ends. A numeric date
is read when it has one reading (`30/12/2026`). `5/11/2026` has two, so it is not
compared.

```python
made_up = mp.memory.check(
    "We can offer you 30% off the Team plan.",
    path_prefix=["policies", "regions/eu"],
    supported_by="Reply to a customer who asks for a discount",
)
assert [f.kind for f in made_up.findings] == ["unsupported"], made_up.as_dict()
from verilore.check import render_feedback

print(render_feedback(made_up))  # one exact instruction per finding, for a model
```

`render_feedback` turns the findings into an instruction a model can follow:
remove this word, replace this value with that one, remove a value nothing
states. `result.ok` is true when there is nothing to report, which covers only
these exact checks: tone, voice and what a line implies stay with the reviewer.
`result.untested` lists the approved rules no exact check can test ("Never promise a
refund before the payments team has checked the order"), and the report prints them
under "Needs a reviewer", so a clean result is not read as "every rule passed";
`--json` carries them as `needs_review`.

`verilore check draft.txt` does the same from a file or from standard input (`-`) and
exits 1 on a finding, so it can gate a pipeline ([a workflow to copy](ci-gate.md));
`--feedback` prints the instruction instead of the report, `--task` names the
request, `--allow-unsupported` turns off the made-up value check, and `--valid-at` checks against a later moment (`verilore brief` takes it too). Over MCP,
`memory_check` returns the report and the instruction, so an agent can fix its
own draft before anyone sees it.

**Over HTTP.** `POST /api/memory/brief`, `POST /api/memory/check` and `POST
/api/memory/check/batch` are the same calls for an app that does not run Python,
behind the same credential and scope as every other memory route. The batch
reads memory once for all its drafts (at most 16), so a page of drafts costs
one read. A check returns `feedback`, the instruction for the model, beside the
findings. `valid_at` on any of them (a date, or a time with its zone) gives the
lines approved at that moment: a draft for a launch next week is checked against
the offer that starts then, not today's.

```python
headers = {"Authorization": f"Bearer {VERILORE_KEY}"}
eu = {"corpus": os.environ["VERILORE_CORPUS"], "path_prefix": ["policies", "regions/eu"]}

http_brief = httpx.post(
    f"{client_url}/api/memory/brief",
    headers=headers,
    json={**eu, "task": "Reply about a refund in the EU", "max_tokens": 500},
)
assert http_brief.status_code == 200, http_brief.text
assert "14 days" in http_brief.json()["text"]

http_checks = httpx.post(
    f"{client_url}/api/memory/check/batch",
    headers=headers,
    json={
        **eu,
        "items": [
            {"draft": "We guarantee an answer today."},
            {"draft": "We will answer today."},
        ],
    },
)
assert http_checks.status_code == 200, http_checks.text
results = http_checks.json()["results"]
assert [r["ok"] for r in results] == [False, True], results
print(results[0]["feedback"])  # what to change in the first draft
```

**What reads as a ban.** A prohibition (never, do not, avoid, no, retire, stop
using) followed by quoted text, by "the word X", or by examples after "such as"
that start with a capital. "Write email, not e-mail" bans the other spelling,
and only the capitals when they are the difference ("Write PostgreSQL, not
Postgresql"); "Write prices as $9, never as 9 USD" bans a price written with USD. A
banned word's plural counts. Rules for posts and emails (a channel's length, hashtags,
emoji and exclamation marks) are on [their own page](channel-rules.md).

```python
default_pack = mp.memory.pack(query="", budget=16000, path_prefix=["policies", "regions/eu"])
assert (default_pack.withheld_counts or {}).get("draft", 0) >= 1, default_pack.withheld_counts
assert not any("90 day" in c.claim for c in default_pack.current_memories), (
    "draft brainstorming must be withheld"
)

# The withdraw path: a remembered rule is withdrawn by remembering the same key
# and scope with state="rejected".
r_rule = mp.memory.remember(
    statement="Never quote a competitor's price.",
    key="replies.competitors",
    scope="policies",
    state="approved",
)
assert r_rule.event == "NEW", r_rule.event

r_withdraw = mp.memory.remember(
    statement="Never quote a competitor's price.",
    key="replies.competitors",
    scope="policies",
    state="rejected",
)
assert r_withdraw.event == "MODIFIED", r_withdraw.event

p_after = mp.memory.pack(query="", budget=16000, path_prefix=["policies", "regions/eu"])
assert not any(
    "Never quote a competitor" in c.claim for c in p_after.current_memories
), "withdrawn rule must not be current"
assert (p_after.withheld_counts or {}).get("rejected", 0) >= 1, p_after.withheld_counts
```

`include_states` opts rejected claims back in for the audit view:

```python
audit = mp.memory.pack(
    query="", budget=16000, path_prefix=["policies", "regions/eu"], include_states=["rejected"]
)
found = next(
    (c for c in audit.current_memories if "Never quote a competitor" in c.claim),
    None,
)
assert found is not None, "rejected claim must be visible with include_states"
assert found.info_state == "rejected", found.info_state
```

### Writing documents Verilore can read

Write it the way you already do. Bullets, `Field: value` lines and table rows
are each one statement; a wrapped bullet is read whole, from its first line to
the last line of the wrap, and the break is preserved in the evidence.

Paragraphs are read too, in every document, one sentence at a time. A policy
written as prose and the paragraph under a list both become memory. A question, a lead-in that ends in a colon and a line of
one or two words state nothing and are left out. A paragraph under a heading
such as `## Draft` or `## Rejected` takes that state, like the bullets beside it.
Text a model must not imitate goes under `## Not like this` or `## Bad examples`
(or `## Examples to avoid`, `## Don't write like this`): it is stored as rejected
and never reaches a brief. Text under `## Write like this` is approved.

Every sentence counts, so narrative notes add lines nobody meant as rules. A
document can say how its prose is read, in its frontmatter:

| `prose:` | What is read from paragraphs |
|---|---|
| `all` (default) | Every sentence that states something. |
| `rules` | Only sentences with a word such as *must*, *never*, *always*, *should*, *avoid* or *do not*. The ingest warns `prose_not_extracted` with the number it skipped. |
| `off` | Nothing. Only bullets, fields and tables are read. |

`VERILORE_PROSE` sets the same thing for a whole server; a document's own
`prose:` wins. The ingest response's `warnings` lists what was skipped.

Word, PowerPoint and PDF files do not need converting by
hand: `verilore ingest-repo ./handbook` and `vl.sync("./handbook")` read them beside the
Markdown, and a sidecar such as `rules.pdf.yaml` gives a file the frontmatter it
cannot carry (`status: draft`, `valid_until`). A scanned PDF is reported, not
stored empty. See [authoring](../authoring.md#word-powerpoint-and-pdf-files).

```markdown
# Support handbook, 2027

## Refunds

- Refunds are paid within 5 business days.
- We never ask a customer for a card number
  in a reply or on the phone.

## Plans

Solo plan: $9 a month
```

---

## 7. Failure handling: generation never fails because memory failed

Configure the client with `timeout=3, retries=1` on the generation path. On
`MemoryClientError`, generate without memory, log it, and tell the reviewer
"approved memory unavailable".

```python
from verilore import MemoryClientError

gen_client = Verilore(
    os.environ["VERILORE_CORPUS"],
    base_url=client_url,
    api_key=VERILORE_KEY,
    timeout=3,
    retries=1,
)

try:
    gen_pack = gen_client.memory.pack(
        query="", budget=16000, path_prefix=["policies", "regions/eu"]
    )
    context_text = "\n".join(c.claim for c in gen_pack.current_memories)
    memory_available = True
except MemoryClientError as exc:
    print(f"approved memory unavailable: {exc.code} ({exc.status_code})")
    context_text = ""
    memory_available = False

assert memory_available, "live server must answer"
assert context_text, "live server must return claims"
```

`remember` retries are safe on the same day: submitting identical arguments
returns `UNCHANGED` rather than a second version, so a retried write never
duplicates.

---

## 8. Budgets: size of the JSON response, not the prompt

The `budget` argument is the size of the **whole JSON response** in characters,
including ids, evidence quotes, and provenance — not the prompt text. One current
claim costs about **1,500 characters** of response JSON (its id, version id, path,
timestamps, and evidence fields), while the claim sentence itself is about 60
characters.

Measured claims-per-budget on a corpus of 5 claims (`path_prefix` scoped pack),
CI run 41902031212:

| Budget | Current claims kept | Changes | Truncated | JSON chars |
|--------|-------------------|---------|-----------|------------|
| 4000 | 2 of 5 | 0 | yes | 3108 |
| 8000 | 5 of 5 | 0 (all dropped) | yes | 7348 |
| 16000 | 5 of 5 | 3 | no | 10821 |

Starting budget: `1,500 × (number of rules and facts the generation needs) + 500`,
never below 8000. For 5 claims, that is 8000; at 8000 the pack
fits all current claims but drops all change entries (hence `truncated: true`).
Use 16000 when you also want the change history in the same call.

**Read `omitted_counts`, not only `truncated`.** A truncated pack says what it left
out, by section: `{"changes": 3}` means every current claim is in the pack and only
the history was cut; `{"current_memories": 2}` means the answer itself is short and
the budget should grow. Like the other diagnostics it is on the REST, MCP and SDK
response and never in the receipt digest.

**Build the prompt from claim texts only.** `brief` does this for you (section 5).
By hand, the pack's `current_memories` carry each claim's sentence in `claim`;
join those sentences for the prompt. The prompt stays small (about 60 characters
per claim); the budget pays for the metadata the server attaches, not for what
your model reads.

**"4 characters per token"** is a rough approximation for the prompt text only.
It does not apply to the budget: the budget counts the full JSON response
(ids + evidence + provenance), which is about 25× the claim text.

```python
# Budget from the count of claims the generation needs.
def recommended_budget(claims_needed: int) -> int:
    return max(8000, 1500 * claims_needed + 500)

assert recommended_budget(5) == 8000
assert recommended_budget(11) == 17000

# The prompt is built from claim texts only.
pack4 = mp.memory.pack(query="", budget=16000, path_prefix=["policies", "regions/eu"])
prompt_text = "\n".join(c.claim for c in pack4.current_memories)
assert prompt_text, "prompt must be built from claim texts"
print(f"prompt chars: {len(prompt_text)}")
```

---

## 9. Measured numbers

From `tests/test_integration_brand_kit_scenario.py`, CI run 41902031212
(200 documents of ~300 words each, 20 `pack` calls at budget 16000 against a
live server on a hosted runner; runner timings vary — an earlier run,
41860425143, measured p50 64.5 ms / p95 79.4 ms):

- p50 = 87.2 ms
- p95 = 97.6 ms
- Ingest of the 200 documents: 31.2 s

`p95 < 1000 ms` is asserted in the test; the measured p95 is an order of
magnitude below the bound.

---

## 10. What it does not do

- **A draft section inside an approved document is still searchable.** A
  document whose own status (or state tag) is draft, rejected or superseded is
  kept out of the search index behind `/api/search`, `/api/query`,
  `/api/context` and the MCP `search`/`context` tools; its claims stay reachable
  through `current`, `pack` and `query` with `include_states`. A `## Brainstorm`
  section inside an approved document is indexed with the rest of it (#138).
- **Every sentence in a paragraph becomes a claim.** Prose is read sentence by
  sentence, and Verilore cannot tell a rule from a remark. Give narrative notes
  `prose: rules` or `prose: off`, or keep them outside the folders a brief reads.
- **Without the model, a text-only document is found by keyword only.** Under
  `VERILORE_LEXICAL=1`, or when the model is not installed (the ingest then warns
  `embedding_unavailable`), its text is stored without a vector until
  `verilore reindex` adds one (#173).
- **A pack's budget is characters.** `budget` is a character count of the JSON
  response. The brief, which is what the prompt gets, takes `max_tokens`.
- **`check` is exact, not a reader.** Banned words and marks, values that differ,
  are past a limit or are stated nowhere, and [channel limits](channel-rules.md). Tone, voice, a rule
  about an action and what a sentence implies stay with the approver, and the
  report lists those rules under "Needs a reviewer".
- **No metadata filters.** Scoping is by corpus and `path_prefix`; there is no
  tag or metadata filter parameter.
- **No single-claim deletion.** Withdrawing a rule is a new `rejected` version
  of the same key; the archive is append-only. The prior claim stays in
  `history`.
- **No model result for the brief yet.** The hard benchmark's model-free
  measures are committed
  ([measures](../../benchmarks/governed_context/hard/measures.md)); a run of the
  same tasks through a model is not (#207). The held-out retrieval questions have
  been seen, and no unseen question set exists.
