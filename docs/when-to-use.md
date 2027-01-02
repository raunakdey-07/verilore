# When to use Verilore, and when not to

One page, for somebody deciding whether to install this rather than read the rest
of the documentation. Every number here is measured; the command that produced
each one is named.

## The one job

Hold your AI to your docs: it works from the approved lines, hears when one changes, and
has what it writes checked against them. Everything Verilore does serves one of these steps:

1. **Read** the folder you already keep, and keep every version of it.
2. **Settle** what is a draft and where two documents disagree. A person does that.
3. **Hand over** the approved lines a task needs, or one answer with its source.
4. **Check** what the model wrote against them, and name the line it breaks.

It is good at documents that change and state things: decisions and runbooks, policies
and prices, protocols and specs, brand rules. It is not a chatbot, not a store for what a
user said in a conversation, and not a search engine for a pile of text where being
roughly right is enough.

## Use it when

- **The facts change, and a wrong one costs something.** A refund window, a price, a
  database, a dose. Verilore keeps what held before, so it can say what replaced it and
  answer for an earlier day (`--as-of`).
- **More than one document says it.** A policy, its proposal, last year's and the notes from
  a call. A search returns all four.
- **An agent works for hours.** What it read at the start stays in its context after you
  change it. `verilore hook` tells it.
- **Somebody has to check the answer.** Each line has its file and its place in it, and
  `receipt` writes an answer that verifies later with no database, model or network.

## Do not use it when

- **You only need the current line, and one field of every document says whether it is in
  force.** A search that filters on that field finds it as well: 0.939 each on our 33
  questions, where any line Verilore returned counted and only the search's first did
  ([measured](evaluation/stale-facts.md)). Few folders are like that: in 18 public
  repositories such a filter served 206 of 303 documents that were no longer in force, or
  not yet ([measured](../benchmarks/stated_status/README.md)). What Verilore adds is reading
  the status where people write it, the review of what has none, telling a running agent
  what changed, and the check on what was written.
- **A good search is already in place, and all you want is the right answer about a replaced
  decision.** In two blind tests a model was right 38 times of 43 with either
  ([measured](../benchmarks/replaced_decisions/README.md#with-a-model)).
- **You need an answer to everything.** When no approved line clearly answers, Verilore says
  so and shows the closest ones. On 90 everyday questions it gave the answer for 43 and
  showed the line among the closest for 42 more
  ([measured](../benchmarks/everyday_words/README.md)). An interface that cannot say "I am
  not certain" should not hide it.
- **The answer is spread over a document.** Verilore quotes lines. It does not summarise a
  page, combine three sentences into a conclusion or explain why, unless a line says why.
- **You want a chat history or a user's preferences.** It holds documents and facts, and a
  person approves them.
- **Two people must not see each other's lines in one corpus.** Whoever can reach a corpus
  can read all of it. Use one corpus for each confidentiality boundary, and one database for
  each tenant who does not trust the others ([deployment](deployment.md)).
- **You must prove that something was erased.** `verilore corpus forget` removes a document
  and every version of it from the database, and not from your backups and replicas
  ([deletion and erasure](deletion-and-erasure.md)).

## What it costs

- **One status line in each document**, and a person who settles what `review` lists.
- **A download of about 90 MB** on the first question, for the model that finds lines by
  meaning. `VERILORE_LEXICAL=1` does without it and goes by shared words.
- **0.3 seconds** for a command once the background process is up, and about 1.5 for the
  first. 25,000 lines work; [speed and scale](STATUS.md) has the figures.

## What it cannot see

Two lines that disagree are found when they state different amounts about the same thing, or
nearly the same words. "Refunds take five days" and "we never give refunds" are not paired.
`check` finds amounts, dates, times and banned words, and not a wrong claim in other words:
"we store everything in Virginia" passes when the approved line says Frankfurt.
[Limits](limits.md) has the rest.
