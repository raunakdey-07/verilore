# Status

What the current release is, and what was measured about it. The page this replaces, with
the measurements and corrections of every release up to v0.12.4, is
[in the archive](archive/status-to-v0.12.4.md).

## Release

| | |
|---|---|
| package version | `0.12.6` (`pyproject.toml`) |
| latest tag | `v0.12.6`, on PyPI |
| migration head | `019_erase_one_document` |
| Memory Pack and receipt schemas | version 1, unchanged since `v0.6.0` and `v0.8.0` |
| runs on | Python 3.11 to 3.14, on macOS, Linux and WSL 2; PostgreSQL 15 or newer with pgvector, or the PostgreSQL 16 it brings |
| tests | the whole suite runs on every pull request and on `main`, with PostgreSQL and the embedding model |

## Does the reader get the decision in force?

[Replaced decisions](../benchmarks/replaced_decisions/README.md): questions about decisions of
public projects that have since been replaced, scored once on projects not seen before.

| | best search | Verilore |
|---|---:|---:|
| Round 1, 56 projects, 112 questions | 90 | 105 |
| Round 2, 54 projects, 108 questions | 95 | 101 |
| Round 3, 86 projects, 172 questions | 138 | 163 |

    python -m benchmarks.replaced_decisions.measure --projects /somewhere/with/5GB

The right document can still be quoted by the wrong line. For 180 decisions in force, in 60
more projects, the first sentence of the decision itself was among the lines shown for 162,
and for 139 with the best search.

    python -m benchmarks.replaced_decisions.decided --projects /somewhere/with/5GB
    python -m benchmarks.replaced_decisions.whole --projects /somewhere/with/5GB

These count what is shown. In two blind tests with a language model on 43 replaced decisions,
38 answers were right with Verilore, 38 with the best search and 39 with every file
([how it was judged](../benchmarks/replaced_decisions/README.md#with-a-model)). Neither test
reached the mark written down for it.

## Does it know what is in force?

[Stated status](../benchmarks/stated_status/README.md): decision records and proposals of 70
public repositories, by the status their authors wrote. The last 18 repositories were scored
once, before anything was changed for them.

| | a filter on the frontmatter | v0.12.5 | v0.12.6 |
|---|---:|---:|---:|
| 303 not in force: served anyway | 206 | 171 | 28 |
| 460 in force: held back | 0 | 0 | 0 |

    python -m benchmarks.stated_status.measure --projects /somewhere/with/2GB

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

That release showed three lines or fewer. Now an answer shows up to five and the line is among
them for 85, and so it is for an embedding search over the same approved lines that shows
five. The search carries 34 of the 40, as a brief does now. In finding a line,
Verilore is no better than a search.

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
([measures](../benchmarks/governed_context/hard/measures.md)). A search over only the
approved lines in scope and in date carries 35 and none. Verilore was built against this
kit, so it is an example and not a fair test between the two.

**Not measured:** how often a language model writes the right thing with a brief and
without one ([#207](https://github.com/raunakdey-07/verilore/issues/207)). Against a search
over the same approved lines no difference is expected: both hand the model the same lines.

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
