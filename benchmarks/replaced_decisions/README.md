# Replaced decisions

A team replaced a decision. Somebody asks about it in the words they remember. Do they get
the one in force?

`decisions.json` holds 218 pairs from 218 public repositories, each at one commit: a document,
and the one that replaced it by its author's own words. Each pair is asked about twice, with
the old title and with the new one. When the new document is in force, the right outcome is
that it is shown and the old one is not. When its author still calls it a draft or a proposal,
it is that neither is shown as approved. `measure.py` reads that status without Verilore.

Beside Verilore stand the searches a competent person builds in an afternoon, over the same
files and with the same embedding model. The strongest is a search by meaning and by words that
leaves out every document whose first 45 lines say "superseded by", "replaced by", "obsoleted
by" or "deprecated". Here it is called `script`.

    python -m benchmarks.replaced_decisions.measure --projects /somewhere/with/5GB --missed

## The numbers to quote

The mark was written down before each round: ahead of the best alternative by five points or
more, and not behind it where the replacement is in force. Then projects nobody had looked at
were drawn from GitHub's code search, by a rule on wording alone, and scored **once**. What was
wrong was changed only after that. These are those first scores.

| Round | Projects | Verilore | `script` | Search alone | |
|---|---|---|---|---|---|
| 1 | 56 | 105 of 112 | 90 of 112 | 27 of 112 | passed |
| 2 | 54 | 101 of 108 | 95 of 108 | 37 of 108 | ahead, and it did **not** pass |
| 3 | 86 | **163 of 172** | **138 of 172** | 66 of 172 | passed |

"Search alone" is the better of a plain search and one with a filter on the frontmatter.
Round 3 is the one to quote. One of its misses was a question that Verilore refused because
it had the word "stage" in it, which is fixed.

Before these rounds came two that it lost. On 35 pairs, version 0.12.5 was right for 39 of 70
and `script` for 63.

`results.json` has every pair scored again with the code as it is now: 378 of 392 right, and
322 for `script`. It says that nothing broke, and not how well Verilore will do on yours.

## The right document is not yet the right line

Everything above asks whether the right *document* is shown. Read by hand, the lines shown
from it were often not what it decided: they were its background, or an option it had turned
down. "Keep JavaScript with Bun binaries" was quoted from the record that chose Rust.

So `decided.py` asks for more: the first sentence under the document's own `Decision` heading
has to be there. It finds that sentence without Verilore.

    python -m benchmarks.replaced_decisions.decided --projects /somewhere/with/5GB

Decisions in force, asked about by title, in 60 public projects that are in none of the pairs.
The mark was five points or more, and the code was frozen before they were drawn:

| 180 questions | Plain search | `script` | Verilore |
|---|---|---|---|
| Shows what was decided | 132 | 139 | **162** |

On these the code of two days before had 52. Two faults explain it. The sentence that
opens a list, "We will store orders in PostgreSQL, with:", was read as an announcement and
dropped, in 409 of 2,516 records. And nothing knew which line of a record is the decision.

A third was worse, and no score here had shown it. In 5,008 of 14,393 decision records, from
1,602 of 3,028 projects, options that had been turned down were served as approved lines. They
are now left out of briefs, checks and answers, and shown, marked, to somebody who asks about
them. Read by hand on fresh projects, 69 of 70 lines left out were such options, and 2 of 90
lines kept should have been.

## The first line is not yet the decision

`decided.py` was too kind as well. A test with a model (below) lost two answers on records whose
first sentence was there and whose content was not: "is a function of five inputs:", and nothing
about the five. Lines were picked one by one, by likeness, and a formula is not a line.

So `whole.py` takes the `Decision` section as it stands, up to the next heading and at most 1,000
characters, and asks for 70% of its words. By that measure, on 56 questions about replaced
decisions, version 0.12.5 showed 2, the code that lost the model test 20, and `script` 28.

Verilore now shows the section the way its author wrote it: the lines in force, in their order,
with the code or formula they introduce. Then 120 projects that no earlier round had used were
drawn, with the code frozen and the mark written down (five points ahead overall, behind on
neither kind, at most 1.3 times the text of `script`), and scored once:

    python -m benchmarks.replaced_decisions.whole --projects /somewhere/with/5GB

| | Plain search | `script` | Verilore |
|---|---|---|---|
| A decision that has been replaced, asked by its old and its new title | 20 of 78 | 43 | **66** |
| A decision in force, asked by its title | 72 of 115 | 75 | **102** |
| Characters shown, all questions | 374,276 | 389,845 | 363,286 |

The measure was made after the fault was known, so it asks for what was missing. It counts what
is shown, and not whether a model answers better with it.

## A correction

The first version of this page counted 218 pairs: 109, 109 and 182 for Verilore, and 92, 106
and 154 for `script`. The rule on wording had let in 22 pairs that do not belong, and they are
marked `left_out` in `decisions.json`.

- In 16 the old decision **still holds**. Its author says that a part of it was replaced, or, in
  one, "Superseded By: None". The test called it right to hide them, and Verilore hid most.
  Asked for by its own title, such a decision was shown in 6 of 16 cases, and by `script` in 3.
- In 6 the new decision has itself been replaced since.

The table above is the same first answers without those pairs. On round 2 the mark is the one
that was judged on the day, by 109 against 106: a correction does not make it a pass.

**The same mistake again.** The 120 projects of `whole.py` were drawn without that check. In 21 of
the 60 replaced pairs only a part had been replaced. The page first said 32, 64 and 88 of 120; the
table above leaves those 21 out, by the same answers.

Verilore now reads such sentences, and shows 15 of the 16. They are the cases it was changed
for, so that number says the fault is gone and not how often it will be right on yours.

## When only a part was replaced

"Accepted; the choice of model is superseded by 0014" leaves a decision in force, and `script`
hides it: of 18 such decisions it showed none, and Verilore 13. But Verilore then said nothing of
0014, and a reader took the old model for the current one. Now the answer names the newer document,
quotes the sentence that says so, and shows what it decided.

100 pairs from 100 other projects, asked by the older title, with the code frozen and the mark, 80,
written down before:

    python -m benchmarks.replaced_decisions.in_part --projects /somewhere/with/5GB

| The newer document is named | Without the note | With it |
|---|---|---|
| The older record says that a part was replaced | 13 of 50 | **44** |
| Only the newer record says it | 9 of 50 | **40** |

Of 40 notes read by hand, none was wrong about which document changed which, and one had no
sentence to quote. Such an answer is half as long again. Three of the projects have changed since
(`changed_since`), so they can score otherwise today.

## Where the difference comes from

- **The way from the old document to the new one.** Verilore ranks the question against the
  replaced documents too, and only to find the way: when one of them is what the question is
  about, it names it, says what replaced it and shows that document's lines. A script that
  drops the old document leaves the reader with whatever comes next.
- **A replacement nobody approved.** `script` shows a proposal as if it were in force.
- **Less to read.** The answers of round 1 are 1,460 characters long on average, and five
  results of the search about 2,000.

## What it does not show

- The pairs were found by words such as "superseded by", which is also what `script` looks for.
  Documents that say it another way are in [stated status](../stated_status/README.md), and
  documents that were replaced without a word are in neither: nothing here can find those.
- They are decision records, with a few specifications and guides. Folders have 5 to 40
  documents.
- Whether a model does better with the answer than with the files is what `run.py` asks.

## With a model

    python -m benchmarks.replaced_decisions.run --projects DIR --prepare
    python -m benchmarks.replaced_decisions.run --projects DIR

Thirty questions, each asked with every file of the folder in front of the model, with what
`script` shows, and with what Verilore shows. The first is the strongest form of an agent that
opens the files itself, since it has read all of them.

**Verilore has not passed it.** Three tests were run with `recursive/flint-v1.1:free`, each with
its mark written down before.

| The right file, and what it decided | `files` | `script` | Verilore | The mark against `script` |
|---|---|---|---|---|
| First, 18 of 25 questions answered all three ways | 17 | 11 | 13 | two ahead |
| Second, 15 questions | 13 | 15 | 13 | two ahead |
| Third, 28 questions | 26 | 23 | 25 | four ahead |
| The third, judged by another model | 24 | 23 | 24 | four ahead |

- **The first decides nothing.** It needed 20 questions answered all three ways, and with 4,000
  tokens the model often thought until it had no room left to answer. Whoever judged what the
  answers said could see which way each had come from.
- **In the second and the third** nobody who judged knew the way, and the marks were fixed before
  that was opened. Together, `script` and Verilore have 38 of 43 each, and `files` 39.
- **Verilore was close enough to reading every file** in the third, where it could be two behind,
  with 1,300 characters where the files had 63,000 and `script` 2,400.
- The third began with 30 questions. In 12 of the first draw only a part of the decision had been
  replaced, and they were exchanged before they counted. In 2 of the final 30 that was found by
  another model, before any answer was read, and they are left out.
- One question of the third is known to have gone to Verilore and not to `script` before the
  answers were judged, because a table with labels was opened by mistake.

What it lost in the third led to two changes: a point that is long, or has three links or more,
is no longer left out without a word, and a decision that does not fit is shown by how each of its
points begins. They were made knowing those answers, so the test says nothing about them.
