# Stated status

A document says somewhere whether it is still in force. Does Verilore read it?

A plain search cannot do this. It finds what a question is about, and a
replaced decision is about the same thing as the one that replaced it. A metadata filter
settles that only when every file has a correct field for it, and in public repositories
the status is in the frontmatter, under a heading, in a list, in a code block or behind an
emoji, in each team's own words.

`projects.json` names 70 public repositories of decision records and proposals and one
commit of each: Swift, Kubernetes, OpenShift, Teleport, Ethereum, Bitcoin, Stellar, NEAR,
Hyperledger, the UK government and others. `measure.py` finds the status each author wrote
and says by its words alone whether it means "in force"; it shares no code with Verilore.
A status that means neither, or whose meaning depends on the project, is left out.

    python -m benchmarks.stated_status.measure --projects /somewhere/with/2GB --missed

## The number to quote

The rules were written while looking at earlier projects, so a score on those says little.
Each round fetched projects nobody had looked at, scored them **once**, and only then was
anything changed. These are those first scores.

| Round | Not in force, and served: 0.12.5 | this change, unseen | In force, and held back: unseen |
|---|---|---|---|
| 2 | 311 of 779 | 249 of 779 | 0 of 1,035 |
| 3 | 437 of 768 | 80 of 768 | 79 of 674 |
| 4 | 77 of 178 | 62 of 178 | 5 of 375 |
| 5 | 171 of 303 | **28 of 303** | **0 of 460** |

Round 5 is the one to quote: about one in eleven of the documents that are not in force was
still served, on projects the rules had never met. Version 0.12.5 served more than half. In round 3 all 79 were one project's word,
"Activated". In round 5, 27 of the 28 were one project's word, "Stalled". Expect the next
project to have a word of its own too. In frontmatter it is now held back and named; in the
text it is served and named.

## After every round

What was wrong was then fixed, so this table says that nothing broke, and not how well
Verilore will read yours. It is `results.json`.

| Served although not in force | Round 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| a filter on the frontmatter | 65 of 164 | 390 of 779 | 479 of 768 | 152 of 178 | 206 of 303 |
| a search for 8 words in the status | 4 | 314 | 392 | 29 | 143 |
| a search for 17 words | 3 | 232 | 312 | 24 | 122 |
| Verilore | 0 | 6 | 3 | 4 | 2 |

Of 2,766 documents in force, Verilore holds back 1 and the two word searches 14 and 16. The one is a
record that says "Implemented. Superseded by ADR-013", which the first word gets wrong.

## What it does not show

- The projects are decision records and proposals, which state a status more often than a
  handbook or a wiki does. A document that states none is served, right or wrong.
- An author who forgot to change the status is not caught. Nothing here checks whether the
  status is true.
- These 70 projects have no template with an empty "Superseded by:" or one that says "none".
  Read on 74,000 other public documents that plainly say "Accepted", an unreleased version had
  withdrawn hundreds for such a field, and nothing here showed it. A test does now.
- A person who knows one project's words can write the script for it in minutes. The 8
  words here are those of round 1, where they do nearly as well as Verilore. The 17 were
  chosen after reading more projects.
