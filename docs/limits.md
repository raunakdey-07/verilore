# What Verilore does not do

The [README](../README.md#what-it-does-not-do) has the few limits that decide whether it fits.
This is the full list.

## What it takes as true

- **It does not decide what is true.** It keeps what was written, and by which document. Nobody
  checks the document for you.
- **It does not guess which of two documents is newer.** A document replaces another when one of
  them says so ([how](authoring.md#letting-the-document-say-it-itself)). When two disagree and
  neither says anything, `recall` shows the disagreement and picks neither. An amendment in quite
  different words than the line it changes is served beside that line, and the sync says how many
  lines it replaced.
- **It adds nothing of its own.** Every line is from a document, or is a statement you gave it,
  word for word.
- **Every sentence of a paragraph becomes a line.** It cannot tell a rule from a remark. Give
  notes that are written as a story `prose: rules` or `prose: off` at their top.
- **An option is known by its heading.** What a record turned down is left out when it stands
  under "Alternatives considered" or a heading like it. In a sentence of the decision itself ("We
  looked at Kafka, which is faster") it is a line like any other. Read by hand, 69 of 70 lines
  left out were options, and so were 2 of 90 lines kept.
- **A receipt proves that an answer was not altered**, and not who wrote it. For that, keep its
  fingerprint somewhere else.

## Finding a line

- **The model reads English.** A question in another script (Hindi, Bengali, Tamil, Arabic,
  Cyrillic) is matched on its words, with lines in that script. It is not translated, and two forms
  of one word are two words. `EMBEDDING_MODEL` can name a multilingual model. Chinese, Japanese and
  Thai put no spaces between words, so a line is found there only by a whole run of its characters.
- **Without the model, only shared words find a line**
  ([what that costs](runtime.md#model-free-lexical-mode)).
- **There are no filters on metadata.** You narrow a question by corpus and by folder
  (`--path-prefix`).
- **`search` can show a draft section of an approved document.** It leaves out draft, rejected and
  replaced documents, and not a `## Brainstorm` inside an approved one
  ([#138](https://github.com/raunakdey-07/verilore/issues/138)).
- **It was measured on small, fixed sets of questions**, and not on your documents. The
  [results](../README.md#what-is-measured) include what it gets wrong.

## Checking a draft

- **`check` compares exact things**: banned words and marks, channel limits, and a value that
  differs from an approved one, is past a limit, or is stated nowhere.
- **It compares a value only when the draft names its subject** in enough of the approved line's
  words. Any other number, time or date is listed under "Not compared", beside the nearest approved
  line, and the check passes. Of 65 drafts in everyday words with one fact wrong, it calls 16 wrong
  and lists 42.
- **A wrong word with no value in it** ("We deploy by hand") is found only where approved memory once
  said it and a newer line replaced it.
- **Tone, voice, what a sentence implies and rules about an action** ("Never claim health benefits")
  are for a person. The report lists those rules under "Needs a reviewer".
- **Rules about banned words are read in English.** Numbers, prices and dates are compared in any
  script named above.

## Keeping and removing

- **One line cannot be deleted.** You withdraw it with `verilore reject`: nothing serves it, and the
  history keeps it. A whole document can be erased with every version of it
  ([after a password got in, for example](deletion-and-erasure.md#a-password-got-into-a-synced-file)).
- **`--as-of` goes back to what Verilore had recorded by then.** A date before the first sync returns
  nothing.
- **An agent can suggest a line and not approve one**, unless a person tells it to. Without `file=`,
  the evidence for its line is the statement itself: it shows what the agent was told, and not that
  it is true ([the review it needs](authoring.md#memory_remember)).
- **A `claims:` block is YAML, and YAML is strict.** A backtick, a colon with a space or a leading `@`
  in a quote discards the block, and the sync says `frontmatter_unparseable`. Put the value in quotes.
- **The `budget` of a `pack` counts characters** of its JSON. A `brief` takes `max_tokens`.

## Not known

- **Whether a model writes better with a brief** has not been measured
  ([#207](https://github.com/raunakdey-07/verilore/issues/207)).
