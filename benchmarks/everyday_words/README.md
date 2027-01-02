# Questions in everyday words

Does the line that answers a question reach the person who asked it in their own words?

"How do I get my money back?" shares no word with "Refunds go back to the card that paid
within 5 business days." A customer, a patient or a new colleague asks the first; a
document says the second.

Six sets of short documents (a clinic, a software product, a staff handbook, a rental
building, a school, an operations runbook) with 114 questions and 31 writing tasks, all
written before any code was changed. 24 of the questions have no answer in the documents.
Three sets, the open half, were used to choose the thresholds. The other three were
scored once the thresholds were set. That run led to one change: an answer that is not
certain now shows what else was close. No threshold was moved after it.

    python -m benchmarks.everyday_words.measure --missed

| | v0.12.4, open | now, open | v0.12.4, held | now, held |
|---|---|---|---|---|
| `recall` shows the line that answers | 20/45 | **43/45** | 10/45 | **42/45** |
| ... as the answer, not as a close line | 20 | 27 | 10 | 16 |
| answers a question the documents do not | 1/12 | 1/12 | 3/12 | 3/12 |
| `brief --task`, 300 tokens, lines the writer needs | 11/21 | **16/21** | 8/19 | **18/19** |
| `verilore hook`, lines a prompt is about | 34/66 * | **49/66** | 22/64 * | **47/64** |
| ... and lines told for each prompt | 6.0 * | 6.5 | 5.1 * | 4.8 |

\* v0.12.4 has no hook. These are the hook as it was first written, going by shared words.

Read the second row before quoting the first. For about half of these questions Verilore
does not claim an answer. It says that nothing clearly answers and shows the five
nearest approved lines, and the reader, or the model reading for them, decides. The
briefs are cut from one corpus of all six sets, 93 lines, of which 300 tokens hold about
18.

**A plain search does as well here.** An embedding search over the same lines, filtered to
the approved ones and ranked by likeness alone, also shows the line for 85 of the 90
questions in its first five. For the writing tasks it carries 32, 34 and 37 of the 40
lines at 150, 300 and 600 tokens, where the brief carries 28, 34 and 40. So this set shows
that Verilore finds what a good search finds. It does not show that it finds more, and
nobody should choose it for that. What it adds is deciding which lines are in force
([stated status](../stated_status/README.md)).

The two older question sets were scored as well. The 157 go from 123 to 128. The frozen 60
stay at 45, with none of the ten that have no answer answered; `policy.json` is the policy
that run names.

## Drafts

`drafts.json` has 65 correct drafts in everyday words, and each again with one fact
wrong. 48 were used while the check was changed. The other 17, about two more sets of
documents (`more/`), were written afterwards, and led to one fix.

| `verilore check` | v0.12.4 | now |
|---|---|---|
| wrong drafts called wrong | 16/65 | 16/65 |
| ... listed for a person, beside the approved line | 0 | **42** |
| ... passed in silence | 49 | **7** |
| right drafts called wrong | 2/65 | 2/65 |
| right drafts with a value listed | 0 | 3 |

`check` runs no model and calls a draft wrong only when the approved line's own words are
in it. In everyday words that is a quarter of them. What it can do for the rest is not say
"no problems" and stop: it names the value and the line to read it against. The two right
drafts it calls wrong are letters that mention a date no approved line states.

These are small documents and one person wrote every question, so the numbers say that a
change helped or hurt. They are not the accuracy to expect on yours.
