# Writing documents

Point Verilore at a folder as it is. Lists, `Key: Value` lines, tables and ordinary
sentences are read; nothing needs marking up. This page is for when a line you expected is
missing, or one you didn't expect is there.

Two commands show what was read. `brief` prints every approved line, as a model gets it:

```bash
verilore brief --corpus handbook
```

`review` prints what waits for a person, and lines that disagree:

```bash
verilore review --corpus handbook
```

## What a folder needs

One line at the top of each document says whether it holds:

```markdown
---
status: approved
---

# Refund policy

- Customers can ask for a refund within 30 days of paying.
- The money goes back to the card that paid within 5 business days.
```

| `status:` | What happens |
|---|---|
| `approved`, `accepted`, `active`, `final`, `implemented` and the like | served |
| `draft`, `proposed`, `in review`, `deferred`, `on hold` and the like | held as a draft: `review` lists it, nothing serves it |
| `superseded`, `deprecated`, `retired`, `rejected`, `withdrawn` and the like | withheld, and kept in `history` |
| a word Verilore does not know | held as a draft, and the sync names the word |
| none, in a folder where no file has one | served |
| none, beside files that say `approved` | held as a draft, and the sync says which files |

`verilore approve` and `verilore reject` settle any of them without editing a file.

## What is read as a statement

- list items, numbered entries, and `Key: Value` lines
- table rows, each against its header
- the sentences of paragraphs, one at a time

Each becomes one line whose evidence is the text itself, quoted with its place in the file.
Nothing is summarised, reworded or merged, and no model is involved. A question, a lead-in
that ends in a colon and a line of one or two words state nothing and are left out. So is a
list item under 12 characters, unless it is a rule (`No emojis`) or a labelled number
(`Price: $20`). `prose: rules` in the frontmatter keeps only sentences with a word such as
must, avoid, never or should, and `prose: off` reads no paragraphs at all.

**One fact in one line.** "Refunds take 5 days and go to the card" is served, replaced and
checked as a whole. Two lines are two facts, and each can change without the other.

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
retired, replaced by another, rejected or withdrawn, no read serves it, as if the
frontmatter said so. `Proposed`, `Draft`, `In review`, `Deferred` and `Pending approval`
make it a draft, which `review` lists. `Accepted` and `Approved` serve it, also beside files that say `status:
approved`. These places count:

- a `Status:` line above the first section, or a `Status` row in a table there;
- the lines of one `## Status` section, which is where adr-tools and MADR put it;
- a header block at the very top of the file, as Bitcoin's and Stellar's proposals have;
- a sentence at the top in which the document speaks of itself, such as "This decision has
  been superseded by ADR 9", or a mark in the title, such as "(deprecated)".

A short status under a
heading that Verilore does not know is served and named by the sync. In a section that
is a log, what withdraws the decision counts first, then what accepts it. A sync names
each file it withholds. "This was superseded in 2024" further down changes nothing,
and neither does "Superseded in part". "Parts of this were superseded by ADR 20" is read
as an amendment: only the lines ADR 20 states anew are replaced. So are "its queue is
superseded by ADR 20", "superseded by ADR 20 for the queue" and "supersedes ADR 12 (only the
queue)". "Superseded by: none (ADR 20 extends it)" names nothing. A wiki link, as in
"Superseded by `[[0020-queue]]`", is read like any other.

### What was decided, and what stands around it

A decision record says more than its decision. Verilore reads the headings to tell them apart:

| Under a heading such as | A line there |
|---|---|
| `Decision`, `Decision outcome`, `Resolution` | is what a question about the record, or about one it replaced, is answered with, as it stands there |
| `Alternatives considered`, `Considered options`, `Pros and cons of the options`, `Why not Kafka` | was not chosen. It is left out of briefs, checks and answers. "Why did we not use Kafka?" gets it, marked as an option. An option marked `(chosen)` stays |
| `Context`, `Background`, `Problem` | is how things stood before. `recall` finds it, and a brief leaves it out unless it states a rule |

`Options` and `Alternatives` alone count only in a document that also has a section for what
it decided: the options of a command are not decisions. A document that says nothing outside
such sections keeps its lines, and so does an authored `claims:` block. The last line of a
brief counts what was left out. `include_states=["not_chosen"]` returns the options too.

**Not extracted:** fenced and indented code, HTML comments, link reference
definitions, horizontal rules, block quotes, and a document's own `# title`. A
code block holds example commands, which are not decisions. A list of links is not
one either: a line with three links or more is read only when it says more than they do.

**Frontmatter from another tool is fine.** Hugo's times, Jekyll's tags on one line,
Obsidian's notes with no title and fields Verilore does not know are read as they are;
a document with no title is called what its first heading says, or its file. A field that
only describes a document and cannot be read is named in the sync's report and left
out. When it is `status:` or `state:` that cannot be read, or the block is not YAML, the
document could be a draft, so none of its lines is served.

## Which line replaces which

Edit a file and sync again: a line you reworded replaces its old text, one you moved keeps
its history, and one you deleted stops being served. Across files, the newer document says
it.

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

From then on an answer or a brief that quotes the older document says that a part of it was
changed, and by which document. "Superseded by 0014 for the choice of model", written in the
older one, does the same.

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
ingested on its own (the HTTP API) keeps what the last sync found; one that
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

**Where two documents disagree and neither is retired**, a question gets both, and
`verilore review` lists the pair for a person to settle.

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

## Naming a fact yourself

A `claims:` block names facts instead of leaving it to the reader. Use one when a program
asks for a fact by its key, or when a fact should keep its history however the document
around it is rearranged. The reader does not run on a document that has one.

```markdown
---
title: "Checkout rewrite"
status: approved
claims:
  - key: checkout.retry_policy
    value: "two attempts"
    claim: "Checkout retries a failed payment twice before giving up."
    evidence: "Checkout retries a failed payment twice before giving up."
---

# Checkout rewrite

Checkout retries a failed payment twice before giving up. The third failure
surfaces to the customer as a declined card rather than a server error.
```

`key` is unique in the document and stays the same over time. `value` is the short form.
`claim` and `evidence` are the document's own words: `evidence` is an exact copy of a
sentence in the body, and `claim` is in the same passage. A paraphrase is refused, and a
database trigger checks it again. That is what makes a line traceable to its source.

A refused document writes nothing. The two messages you may see:

| The message says | Fix |
|---|---|
| `evidence must be an exact substring of an archived chunk` | copy the sentence out of the body, with its own quotes and dashes, and on one line |
| `text must appear in the supporting chunk that its evidence matched` | make `claim` a sentence of the body, and put your shorter form in `value` |

**Quote the values.** The block is YAML, where a backtick, a colon and a space, or a
leading `@`, `-` or `?` means something else, and one of them discards the whole block:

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

## Writing a fact without a file

`verilore remember "<statement>" --key <key>` records one line, and the same key written
again replaces it. To replace a line that came from a document, name it:

```
verilore remember "The primary datastore is PostgreSQL 16." \
    --corpus project --supersedes 10864d5681f2
```

The id is the one `recall` prints. `--topic-key <key>` replaces whatever holds that key,
and `--supersedes` also takes a phrase from the line's own text. Each is refused unless it
means exactly one line: replacing the wrong one would move a live fact into history.

When what you write reads like lines that are already there, they are listed with it, so
that you can say which it replaces.

### `memory_remember`

An agent writes the same way over MCP, with one difference: what it writes is a **draft**
until a person approves it, unless the call says `state="approved"`. A model can be handed
text by anyone, and what it was handed is not a decision.

The evidence for such a line is the statement itself. It proves what the agent was told,
and not that it is true. With `file=`, the statement has to be in that file, word for word,
and the file inside `VERILORE_INGEST_ROOTS`, which ties it to a document somebody else
wrote. Text you do not trust (a fetched page, a support ticket, a scraped repository)
should not become a line without a person reading it.

The result names lines that read like the new one in `related_active_claims`. The caller's
credential is `VERILORE_MCP_CREDENTIAL`, and it needs write access:

```console
$ verilore-mcp --help
verilore-mcp -- Verilore over the Model Context Protocol
...

$ verilore credential issue my-agent -c default -r read_write
$ export VERILORE_MCP_CREDENTIAL=mpk_...
```

An agent that writes documents with a `claims:` block has to copy each sentence out of the
file it wrote. Generated apart, the two almost match, and almost is refused:

```console
$ mkdir -p ./docs && printf '%s\n' '---' 'title: Deployment architecture' 'claims:' '  - key: architecture.datastore' '    value: PostgreSQL' '    claim: The primary datastore is PostgreSQL.' '    evidence: The primary datastore is PostgreSQL.' '---' '' '# Deployment architecture' '' 'The primary datastore is PostgreSQL. It runs in three availability zones.' > ./docs/deployment.md

$ verilore ingest-repo ./docs --corpus agentdemo
[OK] sync: +1 ~0 =0 -0 !0, 1 chunks

$ verilore recall "What is the primary datastore?" --corpus agentdemo
The primary datastore is PostgreSQL.
   source: deployment.md @ 178141e34f2d
   time:   true as of 2026-10-14 06:54 UTC
```

And a question no document answers:

```console
$ verilore recall "What is our incident response SLA?" --corpus agentdemo
No approved line is about that.
  NO_RELEVANT_MEMORY

If your documents do say it, look at the lines Verilore read from them:
  verilore brief --corpus agentdemo
```

## Details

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
