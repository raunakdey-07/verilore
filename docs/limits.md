# What Verilore does not do

The limits worth knowing before you build on it, in one place. The README
lists the few that decide whether it fits; this is the full list.

- **It does not decide what is true.** It records what was written, attributed.
  Correctness of the original source is never established — only its provenance.
- **It does not infer claims.** Every claim is a line from a document (a list
  item, a table row, a `Key: Value` line or a sentence of a paragraph) or a
  statement you gave it, quoted back unchanged.
- **It is not a vector store.** Retrieval is one stage of a pipeline that ends in
  provenance, not the product.
- **It does not authenticate its own history.** A receipt proves internal
  consistency. Trust requires an anchor you pinned yourself, outside this system.
- **A draft section of an approved document is searchable.** Search and the
  other chunk routes skip draft, rejected and superseded documents, but not a
  `## Brainstorm` section inside an approved one (#138).
- **An option is known by its heading.** What a record turned down is left out when it stands
  under "Alternatives considered" or a heading like it. In a sentence of the decision itself
  ("We looked at Kafka, which is faster") it is a line like any other. Read by hand, 69 of 70
  lines left out were options, and 2 of 90 lines kept were.
- **A pack's budget is characters.** `pack`'s `budget` is a character count of
  the JSON response. A brief, which is what a prompt gets, takes `max_tokens`.
- **`check` is exact, not a reader.** It finds banned words and marks, values
  that differ from approved ones, are past a limit or are stated nowhere, and
  channel limits. It compares a value when the draft names the subject in enough
  of the approved line's words. A number, time, day or month it cannot place is listed
  under "Not compared", beside the nearest approved line, and the check still passes: of 65
  drafts in everyday words with one fact wrong, it calls 16 wrong and lists 42. A wrong
  word with no value in it ("We deploy by hand") is found only where approved memory
  once said it and a newer line replaced it. Tone, voice, a rule about an action ("Never
  claim health benefits") and what a sentence implies stay with a reviewer; its report
  lists those rules under "Needs a reviewer".
- **The model reads English.** A question written mostly in another script (Hindi,
  Bengali, Tamil, Arabic, Cyrillic) is matched on its words instead, against lines
  in that script. It finds a line that uses the question's words and says it found
  nothing otherwise; it does not translate, and it does not know that two forms of
  a word are one. Set `EMBEDDING_MODEL` to a multilingual model for that. Chinese,
  Japanese and Thai put no spaces between words, so a line there is found only by
  a whole run of its characters. `check` compares numbers, prices and dates in any
  of these; the rules it reads for banned words are written in English.
- **No metadata filters.** Scoping is by corpus and `path_prefix`.
- **No single-claim deletion.** The archive is append-only. A line is withdrawn
  by rejecting it (`verilore reject`, or a new `rejected` version of the same
  key), which withholds it from every read and keeps it in `history`. A whole
  document can be erased, every version of it, with `verilore corpus forget`: see
  [a password got into a synced file](deletion-and-erasure.md#a-password-got-into-a-synced-file).
- **No model result for the brief yet.** The hard benchmark's model-free
  measures are committed ([measures](../benchmarks/governed_context/hard/measures.md)):
  what a brief, a `grep` and the whole kit carry at a fixed size. The same tasks
  run through a model, which would show the difference in what it writes, are
  not committed yet (#207).
- **Every sentence in a paragraph becomes a claim.** Verilore reads prose
  sentence by sentence and cannot tell a rule from a remark. Notes written as
  narrative will add lines nobody meant as rules; give such a document
  `prose: rules` or `prose: off` in its frontmatter.
- **Without the model, a text-only document is found by keyword only.** Under
  `VERILORE_LEXICAL=1`, or when the model is not installed (the ingest then warns
  `embedding_unavailable`), its text is stored without a vector until
  `verilore reindex` adds one (#173).
- **It does not guess which of two documents is newer.** A document replaces another
  when it says so ([`supersedes:` and `amends:`](authoring.md#letting-the-document-say-it-itself)).
  Where two disagree and neither says anything, recall reports the disagreement
  rather than picking one. An amendment written in quite different words than the line
  it changes is served beside it; the sync says how many lines it replaced.
- **A `claims:` block is YAML, and YAML is strict.** A backtick, a colon-space or
  a leading `@` in an evidence quote discards the whole block. Quote the value.
  The ingest now says `frontmatter_unparseable` instead of `no_claims_declared`.
- **An agent can write memory, as a draft.** Of the MCP tools offered by default,
  only `memory_remember` writes. What it saves is a draft: stored with its
  evidence and withheld from `brief`, `current` and `pack` until a person
  approves it (`verilore approve`, or the file's `status:`). Approving is not an
  MCP tool: a model can suggest a line, never approve one. Without `file=` the
  evidence for the claim is the statement itself, so it proves what the agent was
  told and not that it is true
  ([why, and the review it needs](authoring.md#memory_remember)).
- **The install is 216 MB, not gigabytes**, unless you ask. Every latency and size
  figure recorded up to v0.9.1 measured a `sentence-transformers` import, because
  that was the default then; those figures describe the opt-in `[torch]` stack, not
  what you get now. See [the quickstart](quickstart.md) for both sizes and what the extra
  is for.
- **`--as-of` queries need a timestamp you actually wrote at.** Memory is stamped
  when it is recorded, so a time-travel query dated before the write returns
  nothing. There is no backdating.
- **Retrieval quality is measured on small frozen sets**, not on your corpus.
  See [evaluation](evaluation/) for what was actually measured, including
  the questions the current system gets wrong.
