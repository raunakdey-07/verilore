# Authoring memory

What you write determines what Verilore can answer. This document says
which shapes work, what each one stores today, and what the rejection messages
mean.

**Everything here was measured on 2026-10-14** by
`scripts/wedge/ingestion_inventory.py`, on a disposable corpus and a disposable
PostgreSQL. "Claims" is what `memory_claims` gained. "Passages" is the number of
`memory_evidence` rows. "Recall" is the product's own `query` operation against
that corpus.

---

## The short version

| input shape | claims | passages | recall |
|---|---:|---:|---|
| Markdown with a `claims:` frontmatter block | **2** | **2** | **answered, and correct** |
| Plain Markdown, no frontmatter | **0** | **0** | **abstains** |
| A conversation transcript, five sessions | **0** | **0** | **abstains** |

**Unstructured prose is extracted, not just stored.** Verilore reads ordinary
paragraphs in every document, one sentence at a time, and records each sentence
that states something as a claim whose evidence is the sentence itself. A
question, a lead-in ending in a colon and a one- or two-word line are left out.
A bullet under 12 characters is left out too, unless it is a rule (`No emojis`) or
a labelled number (`Price: $20`).
`prose: rules` in a document's frontmatter keeps only sentences with a word such
as must/avoid/never/should, and `prose: off` reads no paragraphs at all. Each extracted
record carries a provenance state — `direct_claim` when the sentence is a
verbatim normative statement, `candidate_interpretation` when an external
semantic provider proposes it — so unverified inference never masquerades as an
authoritative fact.

The historical note below is retained for context: before the structural
extractor (M016) and the prose path (M017), unstructured text yielded zero
claims and `query` abstained. That is no longer the case for prose that
contains normative or declarative statements.

---

## Shape 1: claims frontmatter — the supported one

A YAML `claims:` block in the frontmatter, plus a body. Each claim needs four
things:

* `key` — a stable identifier, unique within the version.
* `value` — the short form, what you want quoted back.
* `claim` — a sentence, and **the document's own words**.
* `evidence` — a quote that is an **exact substring** of the body.

### A worked example that passes

```markdown
---
title: "Checkout rewrite"
document_type: decision
status: Accepted
claims:
  - key: checkout.primary_datastore
    value: "PostgreSQL"
    claim: "The checkout service uses PostgreSQL."
    evidence: "The checkout service uses PostgreSQL."
  - key: checkout.retry_policy
    value: "two attempts"
    claim: "Checkout retries a failed payment twice before giving up."
    evidence: "Checkout retries a failed payment twice before giving up."
---

# Checkout rewrite

The checkout service uses PostgreSQL. We moved it in March.

Checkout retries a failed payment twice before giving up. The third failure
surfaces to the customer as a declined card rather than a server error.
```

This ingests to **2 claims, 2 passages**, and answers
*"Which datastore does the checkout service use?"* with
*"The checkout service uses PostgreSQL."*

Note what it does **not** do: the claim sentences do not appear in the
frontmatter only, they appear in the body. That is the whole rule.

## The rule, stated once

`verilore/api/services/memory.py` enforces two things before anything is written:

1. **The `evidence` quote must be an exact substring of an archived chunk.**
2. **The `claim` text must appear in the chunk that quote matched.**

The second is the one people do not expect. A claim cannot be a paraphrase, a
summary, or an inference. It has to be a sentence the document already contains.
That is deliberate — it is what makes the claim auditable against its source,
and it is checked again by a database trigger at insert time, so it cannot be
bypassed by writing SQL.

---

## Shape 2: plain Markdown — stored, unanswerable

A document with no `claims:` block is chunked and stored. `current` returns
nothing. `query` abstains.

This is the gap the competitive review names: competitors take raw documents and
conversations, and we need an authored claim. Until there is an extractor, the
cost of that gap is **authoring**, and it is paid once per fact.

## Shape 3: a conversation transcript — the same

A five-session support log ingested as Markdown produced **0 claims, 0
passages**, and abstained, even though the answer was in the text verbatim.

Treating a transcript as memory means authoring the claims from it: the fact,
its evidence quote, and the date it stopped being true.

---

## The two rejections you will hit

Both messages come from `verilore/api/services/memory.py`, are wrapped in
`ClaimValidationError` with the document path and a version fingerprint, and
**never contain your document's text** — a rejection has to be identifiable in a
log without putting customer prose in one.

### 1. The quote is not in the document

```
document=docs/claims-frontmatter.md version=8daae9ad…:
claim[0] evidence must be an exact substring of an archived chunk;
searched 1 chunk(s). Copy the sentence character for character from the
document body -- paraphrasing, re-wrapping, smart quotes and em dashes are
all rejected
```

**What went wrong.** The quote is not a substring. Almost always one of:
re-wrapping a sentence across a line break, replacing `--` with an em dash,
curly quotes instead of straight ones, or copying from a source that formats
differently from the file.

**The fix.** Open the file, select the exact span with the cursor, paste it into
`evidence`. Do not retype it and do not retype it from memory.

### 2. The claim is not the document's words

```
document=docs/claims-frontmatter.md version=335a0cd9…:
claim[0] text must appear in the supporting chunk that its evidence matched;
semantic inference is not supported. The claim must reuse the document's own
wording
```

**What went wrong.** The quote matched, but the `claim` sentence is not in that
same chunk. Usually you wrote a clearer sentence than the document has.

**The fix.** Make `claim` a sentence from the body — the same one `evidence`
quotes, or another from the same chunk. Put the paraphrase in `value` if you
want a short form; put your reasoning in the document body, where it can be
quoted.

### How often

Measured while building this document's example: **two of three drafted
documents were rejected**, one for each rule. That is not a defect in the
checker. It is the cost of the guarantee, and it is the thing the guarantee buys.

---

## What a rejection does not do

A rejected document writes **nothing**. Validation runs before the write, and the
error names a version fingerprint so you can tell which draft failed. Nothing is
partially stored, and a later successful ingest is not affected.

## Checklist

- [ ] `key` is unique within the version and stable over time.
- [ ] `value` is the short form you want quoted back.
- [ ] `claim` is a sentence copied from the document body, not a paraphrase.
- [ ] `evidence` was pasted with the cursor from the body, not retyped.
- [ ] `evidence` does not cross a line break, and uses the document's own
      punctuation.
- [ ] A change of truth is a **new version with a new claim**, not an edit of the
      old one — supersession is what makes "what changed" answerable.

## What this document does not tell you

How to write claims *from* unstructured text. `docs/archive/wedge-decision-note.md` argues
that a structural extractor was a later decision; one now exists and is described
under "Plain Markdown" below.

## Plain Markdown needs no `claims:` block

A document with no authored block is read for structure, with no model and no
inference. A heading path scopes what follows it, and the claims under it are:

- list items: `- `, `* `, `+ `
- numbered entries: `1.`
- `Key: Value` lines: `Status: Accepted`, `Superseded-by: ADR-003`

Each becomes one claim whose evidence is the line, quoted back from the archived
chunk, with real character offsets. Nothing is summarised, reworded or merged.

```markdown
# ADR 001: primary datastore

- The primary datastore is PostgreSQL 15.
- Writes go through the repository layer.

## Status

Status: Accepted
```

**A nested item is its own claim, read with the item above it.** "Uploads:" with
"Free users get 5 GB." and "Pro users get 100 GB." under it gives two claims:
"Uploads: Free users get 5 GB." and "Uploads: Pro users get 100 GB.". A short item
with others under it, such as "Uploads:", only names them. One that states something
is a claim too.

**What is not decided is not approved.** An unticked task (`- [ ]`), a line that
starts with TODO, TBD, TBC, TBA or FIXME, a field whose whole value is one of them,
and everything nested under such a line are drafts: `review` lists them and no brief
has them. A ticked task is read without its box. Struck-out text (`~~like this~~`) is
not read, and neither is a list item that only asks a question.

A table row is one claim per row, read against its header: `| Solo | $9 | 5 GB |`
under `| Plan | Price a month | Storage |` is "Solo: Price a month: $9; Storage: 5
GB". The pipes at the two ends of a row can be left out, as Markdown allows, when the
header and the dashes under it have the same number of cells. A table of channels and
their limits is also what `check` counts a post against
([channel rules](integration/channel-rules.md)).

**A decision's own Status is read.** When the document has no `status:` in its
frontmatter and its own Status says it is superseded, deprecated, obsolete, archived,
replaced by another or rejected, no read serves it, as if the frontmatter said so.
`Proposed`, `Draft`, `In review` and `Pending approval` make it a draft, which `review`
lists. `Accepted` and `Approved` serve it, also beside files that say `status:
approved`. Two places count: a `Status:` line above the first section, and the lines
of one `## Status` section, which is where adr-tools and MADR put it. In a section that
is a log, what withdraws the decision counts first, then what accepts it. A sync names
each file it withholds. "This was superseded in 2024" in a sentence changes nothing,
and neither does "Superseded in part".

**Not extracted:** fenced and indented code, HTML comments, link reference
definitions, horizontal rules, block quotes, and a document's own `# title`. A
code block holds example commands, which are not decisions.

**Frontmatter from another tool is fine.** Hugo's times, Jekyll's tags on one line,
Obsidian's notes with no title and fields Verilore does not know are read as they are;
a document with no title is called what its first heading says, or its file. A field that
only describes a document and cannot be read is named in the sync's report and left
out. When it is `status:` or `state:` that cannot be read, or the block is not YAML, the
document could be a draft, so none of its lines is served.

**Identity follows the item, not its position.** A claim's key is
`md:<heading path>:<ordinal>`. On a document's first ingest the ordinal counts the
extracted claims under that heading path. On every later ingest the new claims are
matched against the previous version: a bullet whose text did not change keeps
its key wherever it moved, a bullet edited in place keeps its key and supersedes
its old text, and a new bullet gets an ordinal the document has never used. So
inserting, moving or deleting a bullet leaves the history of the others alone
(#160). A bullet moved to a different heading gets a new key, because the heading
is part of what it says.

**A heading is a subject; a position is not.** Two documents with the same heading
path share keys, so `- Our voice is warm.` under `# Voice` in `brand/voice.md` and
`- Our voice is loud.` under `# Voice` in `old/voice.md` are a conflict, and
neither is served as current until a person settles it. Lines that share a key and
less than a third of their words, such as `- Kafka runs in Mumbai.` and
`- Refunds take 30 days.` under `# Notes`, are about different things and never
conflict. Prose sentences, and lines
in a document with no heading at all, name no subject but their own document, so
they are keyed by that document and never paired with another's:
`md:file-<path>:prose:<ordinal>` and `md:file-<path>:<ordinal>`.

**An authored `claims:` block wins outright.** The reader does not run on a
document that has one. An author's key is a decision, and the tool does not
produce a second opinion beside it.

**A line that cannot be quoted is dropped and named.** A chunk holds whole lines
where it can, so this is now rare; it happens when a single line is longer than the
chunk window and has to be split. The claim is not stored with evidence nobody can
verify; the ingest reports `claim_extraction_no_quote` with the line number and no
content.

**A document whose frontmatter did not parse is read as no claims at all**, and
reports `frontmatter_unparseable`. TOML frontmatter (`+++`) is not read and reports the same. That is deliberate. When frontmatter fails to
parse there is no way to tell where the block was supposed to end, so the parser
hands back the whole file, block included, as the body. Reading structure out of
that would build claims from the very `claims:` block that was just discarded.

**A supersession reference to a document that is not there is a warning.** The
document lands with the claims it does state, and the ingest reports
`supersession_unresolved` naming the reference. This is the normal state of a
repository partway through a migration, so refusing the whole document over it
would throw away the readable part over an edge that cannot be drawn yet. An
*ambiguous* reference — two documents the name could mean — is reported the same way
and replaces neither, because retiring one on a coin flip would put a live fact into
history.

## When a line stops being true

A document can say when its lines are true, in its frontmatter. Every line in
it gets the window, unless an authored claim sets its own.

```markdown
---
status: approved
valid_until: 2026-11-06
---

# Diwali brief

- Orders close on 5 November 2026.
```

`valid_until` is the first moment a line is no longer true: an offer that ends on
5 November is `valid_until: 2026-11-06`. A date is midnight UTC; for another
zone write the time with it, `2026-11-06T00:00:00+05:30`. A time with no zone is
refused, as is anything that is not a date, and the document is not ingested:
an expiry that cannot be read would otherwise be served forever. `valid_from` is
when the lines start being true.

Past its end a line is history. `brief`, `current` and `pack` do not serve it,
and count it instead (`Not included: 1 expired.`, `expired_count`). Moving the
date and syncing again brings it back. `remember` takes the same two bounds:
`--valid-until 2026-11-06` in the CLI, `valid_until=` in the SDK, the HTTP
route and the MCP tool.

## Folders that other tools write

Decision records from adr-tools and MADR, and Open Knowledge Format folders, are read as
those tools mean them. There is nothing to convert.

- **A status can be a sentence.** `status: superseded by ADR-0008`, or with a link as MADR writes it,
  withholds the record, and `accepted, 2026-03-01` serves it.
- **A document's own fields are its own.** Every record has a `Date:`, and two records
  with different dates do not disagree. That holds for a line that starts with Date,
  Status, Version, Author, Owner, Decider, Reviewer, Updated and the like, so two
  documents that name different owners of one thing are not paired either.

[Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format)
is a way for people and agents to share notes as Markdown. A folder whose `index.md` has
`okf_version` is read by that format's rules:

| It says | Verilore |
| --- | --- |
| `status: stable`, or a `type` and no status | serves it |
| `status: draft` or `deprecated` | withholds it; `superseded_by:` names what replaced it |
| `generated:` by an agent, with no person under `verified:` since | holds it as a draft |
| `stale_after:` has passed | serves it, and every sync says that it is due to be checked |
| `index.md`, `log.md` | does not read them: they list the other files |

The third row is stricter than the format, which leaves it to the reader. A note that an
agent wrote for itself is what a person should see before another agent relies on it. To
serve one, add `verified: { by: "human:you", at: "2026-06-25T09:00:00Z" }`, with a time
after the one in `generated`. The same is true of those two fields in any folder.

## Word, PowerPoint and PDF files

`ingest-repo` reads `.docx`, `.pptx` and `.pdf` files beside the Markdown, so a
brand kit can be synced as it arrived. Each is converted to Markdown first, and
the claims quote the converted text:

| File | What becomes a line |
|---|---|
| Word | Headings stay headings, bulleted and numbered paragraphs are a list, tables are tables, and each other paragraph is prose. Struck-out, hidden and deleted text is left out. |
| PowerPoint | Each slide is a heading with its paragraphs as a list, and tables are tables. Hidden slides are left out. Speaker notes are kept as a quote, which is not read as a line. |
| PDF | The text layer, page by page. A bullet glyph starts a list item, a short line with no punctuation is a label, and a sentence wrapped across lines stays one sentence. Tables come out as loose text: for a table that matters, sync the Word file instead. |

A file cannot carry frontmatter, so a sidecar beside it does: `rules.pdf.yaml`
holding `status: draft`, `valid_until: 2026-11-06` or `prose: rules` applies to
`rules.pdf`. A PDF with no text layer (a scan) is refused with the reason, and the
rest of the folder still syncs. Word's `~$` lock files and macOS `._` files are
skipped. A file over 50 MB, or one that unpacks to more than 200 MB, is refused
the same way: split it.

`--formats md,docx,pptx,pdf` is the default. Plain text is read only when asked
for, `--formats md,txt`, because a code repository's `.txt` files are licences and
requirements. A sync removes only documents of the formats it read, so syncing
once with fewer formats does not delete the others.

## Quote your evidence: YAML will try to read it

A `claims:` block is YAML. Four characters will silently discard the **entire**
block — not just the one field — and the document is then stored as text that
answers nothing.

The four: a **backtick**, a **colon followed by a space**, a **leading `@`**,
and a **leading `-`/`?`/`:`**. All are ordinary in Markdown prose and all are
reserved at the start of a YAML plain scalar.

```console
$ mkdir -p ./quotecheck && printf '%s\n' '---' 'title: Bad quoting' 'claims:' '  - key: a.b' '    value: v' '    claim: c' '    evidence: `get-shit-done-cc` is the sole npm package.' '---' '' '# Bad quoting' '' 'The sole npm package is get-shit-done-cc.' > ./quotecheck/bad.md

$ verilore ingest-repo ./quotecheck --corpus quoting
[FAIL] sync: +1 ~0 =0 -0 !0, 2 chunks
  - bad.md: frontmatter_unparseable
```

The fix is to wrap the value in double quotes and escape any double quotes it
contains. Quoted scalars have none of these restrictions:

```yaml
    evidence: "The sole npm package is `get-shit-done-cc`."
```

Those `$ ` lines run on every push. Change the quoting and the job fails.

Since 2026-10-15 the ingest names the file and says `frontmatter_unparseable`
rather than `no_claims_declared`, which told the author the opposite of the
truth — that they had written no claims, rather than that their claims had been
discarded. The message carries a reason code and a line number and never the
document's content.

## How supersession works

A key identifies **one fact**. There are three ways a fact changes.

**1. A new version of the same document.** Re-ingest the same path with different
text. The archive keeps both, and `history` shows the chain:

```console
$ verilore history gsd.package_boundary
2026-10-15 03:53 UTC  recorded  Every Shared Module has exactly one hand-authored source of truth.
2026-10-15 03:56 UTC  Every Shared Module has exactly one hand-authored source of truth.
            superseded by  The sole npm package is get-shit-done-cc.

current now: The sole npm package is get-shit-done-cc.
```

**2. `verilore remember` with the same `--key`.** Same chain, same
`superseded by` line, produced without a document.

**3. `--supersedes <claim-id>` or `--topic-key <key>`, across files.** These retire
a claim in a *different* document, which is the case a new ADR needs:

```console
$ verilore remember "The primary datastore is PostgreSQL 16." \
    --corpus project --key architecture.datastore --topic-key architecture.datastore
Remembered.
  version: fbf3ef524536 (new)
  corpus:  project
  path:    memory/text-77760dda7e82.md

1 live claim(s) already read like this one:
  0.75  The primary datastore is PostgreSQL 15.
      claim 10864d5681f2 on key md:adr-001-primary-datastore-3a0fe8be:0
```

The trailing block is the near-miss hint, described under `memory_remember` below.
The retired claim is the one it names.

`recall` prints the claim id on every answer, so it is also where you find the id to
retire. Naming one is the other form, and it is the form to reach for when the claim
you want retired was written without a key:

```
verilore remember "The primary datastore is PostgreSQL 16." \
    --corpus project --supersedes 10864d5681f2
```

That block is not a `$ ` line, so the clean room does not run it, and the reason is
the same as for the phrase below: an id is worth nothing until it names a claim in
*your* archive. Any fixed one in this file would be stale the moment the corpus
changed, and `scripts/cleanroom_quickstart.py` runs every `$ ` line on this page
against an empty database, where a fixed id is guaranteed to name nothing and the
command fails. The runnable form above is the one that works without knowing an id
in advance.

`--topic-key` retires whatever is live under a key without naming one; it
must be a key the new write authors, and it is refused when two documents hold a
live claim under it, because retiring one of two would leave a disagreement and
look resolved.

Either argument takes a **prefix** of a claim id, which is the 12 characters
`recall` prints. A prefix matching more than one claim is refused rather than
resolved to the first.

`--supersedes` also takes a **phrase from the claim's own text**, for when you have
the sentence in front of you and the id on another screen:

```
verilore remember "The primary datastore is PostgreSQL 16." \
    --corpus project --supersedes "primary datastore is PostgreSQL 15"
```

That block is not a `$ ` line, so the clean room does not run it, and the reason is
worth knowing rather than working around. A phrase is matched on content words, so
it cannot separate two claims that differ only in a version number — which is
exactly the case this section is about. Both of these describe the datastore, so
either phrase clears the threshold against both:

```
supersedes_claim_id 'primary datastore is PostgreSQL 15' matches 2 active claims
(cd16caa552bd6a0c, f4eaa44120c20d41); use more of the id.
```

Adding the version does not help, because the version is the only term that
differs and it carries too little of the sentence's weight. When two live claims
read alike, the id is the only form that can name one of them, and `recall` prints
it on every answer. `--topic-key`, above, is the form to reach for when the write
has a key.

A 64-character lowercase-hex string is used as an id. A shorter hex string is a
prefix. Anything else is a phrase, matched on content words at the same 0.60
threshold the near-miss hint uses. A phrase matching two live claims is refused
and the error names their ids.

Both arguments are refused rather than guessed at when they do not resolve to exactly
one target. A supersession that lands on the wrong claim moves a live fact into
history, which is worse than one that does not land.

### Letting the document say it itself

A document that replaces another one can say so, and `ingest-repo` does the rest. There
are two statements:

| write in the newer document | what stops being served |
|---|---|
| `supersedes: 0001-use-postgres15.md` | the whole of the older document |
| `amends: protocol.md` | only the lines the newer one restates |

```markdown
---
status: approved
amends: protocol.md
---

# Amendment 2

- Samples are stored for 60 hours.
```

If `protocol.md` says "Samples are stored for 48 hours" and "The dose is 5 mg", the 48
is replaced and the dose still holds. The sync names each line it replaced:

```
  amendment-2.md amends protocol.md: 1 line replaced, the rest still holds.
    no longer: Samples are stored for 48 hours.
```

**When a line is replaced.** An amendment's line replaces the one line of the older
document it restates: the same subject with another number, the same `Field:` with
another value, or at least half of the same words. A line that could mean two of them
replaces neither, and `verilore review` lists the pair. A line that restates nothing is
added. So write the new rule in the old one's words, and read what the sync prints.

**When it takes effect.** At once, or on the newer document's `valid_from:` if it has
one. Until that day the old text answers, and a question about an earlier day still gets
it. A document that is a draft, proposed or rejected replaces nothing until that
changes. One with a `valid_until:` replaces nothing either: both are served.

**It is worked out again on every sync**, from the files in the folder. Editing the older
file does not bring a replaced line back. Removing the newer file does. A single file
ingested on its own (`verilore ingest`, the API) keeps what the last sync found; one that
supersedes a document retires the lines it restates and warns `supersession_partial` if
others are left.

**Where to write it.** In the frontmatter, as one name or a list; on a line of its own
(`Supersedes: 0001-use-postgres15.md`); or the way decision records do, under `## Status`:
`Supersedes` or `Amends` and a Markdown link to the older record, as adr-tools writes it,
or `Accepted, supersedes ADR-0001`. The older document may say it instead, with
`superseded_by:` or `amended_by:`. A Word or PDF file says it in its
[sidecar](#word-powerpoint-and-pdf-files).

**What the name may be.** A path, or the end of one that only one file has. A decision's
number (`ADR-0001`, `0001`) names the one file beside this document that starts with it.
A claim key, for `supersedes:`. A name that fits two files, or none, replaces nothing,
and the sync says `supersession_unresolved` with the name. `none`, `n/a`, `tbd` and `-`
are read as "not replaced".

The line has to start with the word, after any indentation and an optional `-`, `*` or
`+`, and may be bold. A mention in running prose is not a declaration, and neither is one
inside backticks, which is how this paragraph would otherwise read. A declaration is not a
claim either: recall will not hand it back as a decision.

`ingest-repo` reads the files in the order the declarations need, so nothing has to be
renamed. An explicit `--supersedes` or `--topic-key` outranks a declaration.

**Where two documents disagree and neither is retired**, recall reports the
disagreement rather than picking one:

```console
$ verilore recall "What is the sole npm package?"
1 key(s) have sources that disagree:
  gsd.package_boundary:
    - The sole npm package is get-shit-done-cc.  (adr-0174.md)
    - Every Shared Module has exactly one hand-authored source of truth.  (adr-3524.md)

No answer is given while sources disagree.
```

### The pattern that works for decision records

Architecture decision records are a chain of decisions about one subject, written
as separate numbered files. Ingest them as documents, where the structural reader
gives each record its own claims, and retire the old one with `--supersedes` or
`--topic-key`.

### `memory_remember`

An agent can now call `memory_remember` over MCP. It is the sixteenth tool and the
first one that writes memory:

```
memory_remember(statement: str, corpus: str, key: str | None = None,
                file: str | None = None,
                supersedes_claim_id: str | None = None,
                topic_key: str | None = None)
```

The arguments and the code path are the SDK's `remember()`, so an agent and a
script cannot write memory differently, with one exception: since v0.12 a
statement saved through this tool is a `draft` unless the call passes
`state="approved"`. A model can be handed text by anyone, so what it writes is a
proposal until a person approves it. Idempotent: the identical call again
returns the same `version_id` and `event: UNCHANGED`. A changed value on the same
`key` supersedes the old one, and `supersedes_claim_id` / `topic_key` do the same
across files.

**The receipt names near-misses.** When a write lands close to claims the corpus
already holds, the result carries `related_active_claims`:

```json
{
  "corpus": "project",
  "version_id": "d76cccde8d83",
  "event": "NEW",
  "path": "memory/text-4c1e2b8a9f03.md",
  "related_active_claims": [
    {
      "claim_id": "471df2dd20ed...",
      "key": "md:adr-002-move-the-primary-datastore-a9daa0f1:0",
      "score": 1.0,
      "hint": "Possible supersession or conflict with claim 471df2dd20ed..."
    }
  ],
  "query_id": "b062424783ba"
}
```

The archive cannot tell a supersession from a contradiction, so it says which live
claims read like this one and lets the caller decide in the same turn. It is
lexical rather than semantic because `remember` deliberately runs without the
embedding model; a hint that needed a five-second model load would not appear on
the first write, which is where it is most useful.

`query_id` is the handle for `verilore feedback <query_id> --verdict right|wrong`.
See [runtime.md](runtime.md#the-query-log).

It takes no credential. The caller's identity is whatever
`VERILORE_MCP_CREDENTIAL` resolves to, and that identity needs write access to
the corpus — a read-only credential is refused.

**Running the server.** There is no `verilore mcp` command. The server is an
executable on the path, `verilore-mcp`, installed with Verilore. It speaks
JSON-RPC over stdin/stdout; `--help` prints its usage, and an `initialize`
request is how to check that it serves.

**Getting a credential.** Mint one with the CLI; the raw `mpk_...` secret is what
goes in the variable:

```console
$ verilore-mcp --help
verilore-mcp -- Verilore over the Model Context Protocol
...

$ verilore credential issue my-agent -c default -r read_write
$ export VERILORE_MCP_CREDENTIAL=mpk_...
```

**Without `file`, the evidence for the claim is the statement itself.** That is a
real limitation and worth being plain about: the evidence proves *what you were
told*, not that it is true. A model that writes `"The production root password is
hunter2"` into memory has recorded a perfectly verified claim that is entirely
false. Provenance is what this system offers, not truth.

With `file=`, the statement must appear **verbatim** in that file, and the file
must be inside `VERILORE_INGEST_ROOTS` — the same bound that governs
`ingest-repo`. That is the stronger form: the claim is then anchored to a document
someone else wrote.

**Untrusted text should not become claims without review.** `statement` is
attacker-controllable wherever a model has ingested a document and been asked to
remember something from it. Nothing in this tool prevents a model from writing
something a user merely read. If the content is not yours — a fetched page, a
support ticket, a scraped repo — then `remember` is the wrong call, and
`VERILORE_INGEST_ROOTS` plus human or policy review is the right one. An agent
given this tool should be given the review step too, not just the tool.

## How an agent writes claims

An agent has two ways to write memory. The older is to write a document with a
`claims:` block and call `sync(corpus, path)`. The newer is `memory_remember`,
described below. The one-statement write also exists on the CLI
(`verilore remember "..." --key k`), the SDK
(`Verilore(name).remember(statement, *, corpus, key, file)`) and REST
(`POST /remember`).

`remember` asserts a statement is a fact, and handing that assertion to a model is
the thing this system exists to prevent — which is why it was the last write path
to reach MCP rather than the first.

The rule, for an agent: `evidence` must appear **verbatim** in the text the agent
wrote. Not a paraphrase, not a re-wrap, not a smart quote. Generate the prose
first, then copy the sentence out of the file into both `claim` and `evidence`.

```console
$ mkdir -p ./docs && printf '%s\n' '---' 'title: Deployment architecture' 'claims:' '  - key: architecture.datastore' '    value: PostgreSQL' '    claim: The primary datastore is PostgreSQL.' '    evidence: The primary datastore is PostgreSQL.' '---' '' '# Deployment architecture' '' 'The primary datastore is PostgreSQL. It runs in three availability zones.' > ./docs/deployment.md

$ verilore ingest-repo ./docs --corpus agentdemo
[OK] sync: +1 ~0 =0 -0 !0, 1 chunks

$ verilore recall "What is the primary datastore?" --corpus agentdemo
The primary datastore is PostgreSQL.
   source: deployment.md @ 178141e34f2d
   time:   true as of 2026-10-14 06:54 UTC
```

`evidence` is a copy of the sentence in the body of that file. Nothing is
inferred: if the two ever differ, the ingest is rejected and the document is
stored but answers nothing. An agent that generates a claim and its document
separately will produce an almost-substring and hit exactly that.

The abstention, which is what a question no document answers gives:

```console
$ verilore recall "What is our incident response SLA?" --corpus agentdemo
No memory matched that question.
  NO_RELEVANT_MEMORY

A document becomes memory from its list items, `Key: Value` lines,
table rows and the sentences of its paragraphs, or from an authored
`claims:` block. A document marked `prose: off` with none of those
contributes nothing here. See docs/authoring.md.
```
