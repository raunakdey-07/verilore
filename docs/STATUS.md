# Status

What the current release is, and what was measured about it. The page this replaces, with
the measurements and corrections of every release up to v0.12.4, is
[in the archive](archive/status-to-v0.12.4.md).

## Release

| | |
|---|---|
| package version | `0.12.5` (`pyproject.toml`) |
| latest tag | `v0.12.4`, on PyPI |
| migration head | `019_erase_one_document` |
| Memory Pack and receipt schemas | version 1, unchanged since `v0.6.0` and `v0.8.0` |
| runs on | Python 3.11 to 3.14, on macOS, Linux and WSL 2; PostgreSQL 15 or newer with pgvector, or the PostgreSQL 16 it brings |
| tests | the whole suite runs on every pull request and on `main`, with PostgreSQL and the embedding model |

## Does the right line reach the reader?

[Everyday words](../benchmarks/everyday_words/README.md): short documents of six kinds,
and questions, writing tasks and drafts in the words people use.

| | v0.12.4 | v0.12.5 |
|---|---:|---:|
| 90 questions: the line that answers is shown | 30 | 82 |
| ... as the answer | 30 | 43 |
| 24 questions with no answer in the documents: answered anyway | 4 | 4 |
| 40 lines that writers need, in a 300-token brief from 93 lines | 19 | 33 |
| 65 drafts with one fact wrong: called wrong | 16 | 16 |
| ... or shown beside the approved line | 0 | 42 |
| 65 correct drafts: called wrong | 2 | 2 |

    python -m benchmarks.everyday_words.measure --missed

**The older research sets.** They ask about an invented engineering project, whose
documents name every fact with a key. Both have been used to find faults, so they show
whether a change broke something and are not a measure of accuracy.

| | published | v0.12.5 |
|---|---:|---:|
| 157 questions, words first and then the model | 131, at `v0.8.0` | 128 |
| 60 frozen questions, exact | 45, at `v0.8.0` | 45 |
| ... of them the 10 with no answer, answered anyway | 0 | 0 |

The first row was quoted as 131 until this release. That was `v0.8.0`: `v0.12.4` gives 123.

    python scripts/benchmark/m0130_run_heldout.py --out /tmp/157.json
    ./scripts/benchmark/m00675.sh

**A brand kit**, eight writing tasks, 500 tokens each: a brief carries 44 of the 47 rules
that apply and none of the 13 lines that must not reach a model
([measures](../benchmarks/governed_context/hard/measures.md)).

**Not measured:** how often a language model writes the right thing with a brief and
without one. [#207](https://github.com/raunakdey-07/verilore/issues/207) is that
experiment.

## Speed

Seconds for one command, on two virtual CPUs, with the background process up. Lines are
approved Markdown bullets, 40 to a file.

| | 1,000 lines | 25,000 lines |
|---|---:|---:|
| read the folder the first time | 5 | 119 |
| read it again, unchanged | 0.9 | 5 |
| `recall`, the first after a start / later | 0.8 / 0.25 | 2.9 / 0.35 |
| `brief --task`, later | 0.4 | 1.4 |
| `check`, the first / later | 0.5 / 0.3 | 8 / 1.5 |

The first read is slow because every line is embedded once. Later reads embed only lines
that changed.

## Open work

- [#207](https://github.com/raunakdey-07/verilore/issues/207), the experiment above.
- [Limits](limits.md): what it does not do, and why.
- 0.13 removes seven commands that need a running server: `ask`, `summarize`, `interview`,
  `related`, `timeline`, `ingest` and `search`. Each names what to use instead.
