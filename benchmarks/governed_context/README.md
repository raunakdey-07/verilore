# Governed-context benchmark

Does a small model follow a brand's rules better when it is given only the
approved lines? This runs eight writing tasks against one brand kit, with the
kit handed to the model three ways:

| Context | What the model is given |
|---|---|
| `dump` | Every file in `kit/`, whole: what an agent with file access reads. |
| `grep` | The lines a keyword search finds: what `grep -rn` answers. |
| `brief` | `verilore brief --path-prefix brand --path-prefix campaigns/spring`: the current, approved lines in scope. |

The kit holds an approved guide, a draft proposing a different voice, a rejected
headline, a second campaign, and old notes that disagree with the specs. Each
task in `tasks.json` lists text an answer must contain and text it must not
(the rejected headline, the other campaign's date, the draft's adjectives). The
checks are regular expressions, written before any model was run.

## Run it

No model, no key: the size of each context, per task.

```bash
python -m benchmarks.governed_context.run --dry-run
```

With a model. Pick any model id on OpenRouter; the free ones end in `:free`.

```bash
export OPENROUTER_API_KEY=...   # your key
model=...                       # a model id from OpenRouter, such as one ending in :free
python -m benchmarks.governed_context.run --model "$model"
```

One model is 24 calls, at temperature 0, 3.5 seconds apart. OpenRouter's free
tier allows 20 requests a minute and 50 a day, so one model fits in a day and
two do not. If the provider refuses, the run stops, keeps what it has, and
continues from there the next time you run the same command. Every raw answer
is in `governed-context-results/results.jsonl`, and `summary.md` beside it holds
the table: tasks passed, rule violations, invalid answers and context size, by
context.

Each row also records the suite, the commit, the date, the token limit, the model
and provider that answered, and why the answer ended. An answer with no text, or
one cut off at the limit, is `invalid`: it is counted and not scored, and the next
run of the same command asks only for it. The last row for an answer is the one
that counts; the invalid row stays in the file. If answers are cut off at the
limit, run that model again with a larger `--max-tokens` (2,000 by default, the
model's thinking included) and a new `--out`.

A folder holds one suite at one commit, and one token limit for each model; a run
that would mix them is refused. So is a run with uncommitted changes in
`benchmarks/` or `verilore/`.

| Exit code | Meaning |
|---|---|
| 0 | every answer is there and valid |
| 2 | nothing was asked: an option, the key or the checkout is wrong |
| 3 | stopped early; run the same command again to continue |
| 4 | finished, with invalid answers; run the same command again to ask for those |

## The hard kit, and two measures that need no model

`hard/` is a second kit, written the way a brand writes one: a voice guide in
paragraphs, a channel table, product facts under product headings, legal lines,
a draft proposing another voice, a campaign that has ended (`valid_until`), and
2025 notes with old prices. `hard/rules.json` marks, by hand, the 47 lines a
writer needs and the 13 that must never reach a model; `hard/tasks.json` lists
eight writing tasks and the rules each one needs.

```bash
DATABASE_URL=... python -m benchmarks.governed_context.measure
```

syncs the kit into a scratch corpus and reports, with no model and no key:

1. how many marked rules became current, approved lines, and how many lines that
   must not be served were served;
2. for each task, how many of its rules three contexts carry when each is cut to
   the same size (250, 500 and 1,000 tokens): the kit dumped whole, the lines
   `grep` finds for the task, and `verilore brief --task`; and how many lines
   that must not be served each lets through.

The result is in `hard/measures.md`, and `tests/test_governed_context_measures.py`
holds it equal to what the code computes. `hard/briefs/` holds the brief each task
gets at 500 tokens, which is what a model run sends:

```bash
python -m benchmarks.governed_context.run --suite hard --model "$model"
```

The hard suite adds a fourth condition, `checked`: the same brief, then
`verilore check` of the draft against the kit's approved lines
(`hard/approved.json`) and one revision with exactly what to change, the loop
`vl.memory.write` runs. It costs a second call only for a task whose first draft
had a finding, so the eight tasks take 32 to 40 calls in all, inside the free
tier's 50 a day.

`checked` changes two things at once: its prompt carries the instructions of
`verilore.write`, and its draft is checked. So its first draft is scored too, as
`brief+instructions`, at no extra call. `brief` against `brief+instructions` is
what the prompt did; `brief+instructions` against `checked` is what the check did.

## What it does and does not show

It shows whether a model, given this kit each way, wrote an answer that broke a
rule the kit's approved documents state. It is one small kit and eight tasks:
enough to see the effect, not enough to rank models or to claim a size. The kit
is small on purpose, so the whole-folder dump still fits any model; on a real
corpus the dump stops fitting long before the brief does.

The table in `hard/measures.md` leaves out the strongest alternative: an embedding search
over only the lines that are approved, in scope and in date. Its best of four variants
carries 22, 27, 35 and 47 of the 47 rules at 150, 250, 500 and 1,000 tokens, and leaks
none; with the same embedding model the brief carries 16, 29, 45 and 46. The whole approved kit is 897 tokens, so at
1,000 the two are equal by design. That filter needs what this kit has and most folders do
not: a correct `status`, scope and end date on every file. The kit was also the example
Verilore was built against, so this is not a fair test between the two.

`brief.txt` is what Verilore returns for this kit, and
`tests/test_governed_context_benchmark.py` fails if it stops being so.
No result is committed here. A number belongs in the repository only with the
`results.jsonl` it came from.
