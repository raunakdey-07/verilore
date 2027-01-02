# Milestone and release map

Milestone identifiers describe engineering and evaluation work. Semantic
version tags describe public repository releases. A milestone is not renamed
when it is included in a release; the mapping below is the authoritative
relationship between the two numbering systems.

| Milestone | Scope | Public release |
|---|---|---|
| M004 | Persistent versioned memory foundation | `v0.2.0` |
| M005 | Public REST, Python SDK, MCP, and CLI memory interfaces | `v0.4.0` |
| M006 | Persistent-memory evaluation infrastructure | `v0.5.0` |
| M006.5 | Natural-language memory query and relevance layer | `v0.5.0` |
| M006.75 | Frozen reproducible memory-query benchmark | `v0.5.0` |
| M007 / M007.1 | Independent-adjudication handoff infrastructure | `v0.5.1` |
| M009 | Durable corpus-scoped operational memory feed | `v0.6.0` |
| M010 | Unified authoritative `context()` product surface | `v0.7.0` |
| M011 | Memory Pack portability and rebuildability proof | `v0.7.0` |
| M011.5 | Retrieval architecture experiments and rejected rewrites | `v0.7.0` |
| M012 / M012.3 | Claim-representation cache, cached-query fix, release gate | `v0.7.0` |
| M013 | Retrieval research: measured arms and rejected rewrites | `v0.8.0` |
| M014 / M014.1 | Verifiable Memory: portable proofs, receipt contract, CLI and packaging | `v0.8.0` |
| M014.2 | Memory Receipt, the three-property trust model, historical receipts | `v0.8.0` |
| M015 / M015.1 | Receipts on every public surface, cross-surface equivalence, release | `v0.8.0` |
| M015.2 | The five-minute memory path | `v0.9.0` |
| M016 | Instant recall, explicit model-free mode, real-project dogfooding | `v0.9.0` |
| M016.1 | Final limitation audit: reproducible CI, a smaller wheel, Python 3.15 evaluated | `v0.9.1` |
| M017 | Prose ingestion, authority states, task-aware retrieval, tenant hardening, benchmark | `v0.10.0` |
| — | First PyPI release; one-command setup; every platform tested; claim-key, withholding and extraction fixes | `v0.11.0` |
| — | Brief, check and review; Word, PowerPoint and PDF; lines that end; drafts from agents | `v0.12.0` |
| — | An outside evaluation: sibling prices, eight more rules, unmarked files, the runtime | `v0.12.1` |
| — | Hosted databases, discounts and differences, rule edges, one order for ties, the one-file route | `v0.12.2` |
| — | Approve and reject, HTTP brief and check, spans, competitor lists, a folder boundary, speed at scale | `v0.12.3` |
| — | New installs work again; drafts, Office text, short rules, false disagreements, amounts in `check`; quick unchanged syncs | `v0.12.4` |
| — | A running agent is told what changed; documents that replace and amend; answers to everyday questions; no container | `v0.12.5` |
| — | An old decision leads to the new one; options are not decisions; a decision is shown as written; statuses read where authors write them | `v0.12.6` |

### The trust boundary, stated here

Verification establishes integrity and recorded provenance. It does not
establish that the original source was factually correct, and it does not
establish authenticity unless a digest pinned out of band is supplied. This is
repeated in [the changelog](../CHANGELOG.md), in the README, and on every verdict
Verilore prints, because it is the easiest thing for a release to overclaim.

### Why M015.2 and M016 are one release

They are one milestone for a product, and were
consolidated into a single public release rather than shipped as `v0.9.0` and
`v0.10.0`.

```
        easy to start
              +
        fast repeated reads
              +
        inspectable and verifiable output
              +
        real project dogfooding
              =
        one thing a developer decides to keep
```

Splitting them would have put the *fast* half in a release without the *usable*
half — a runtime that makes 6 s commands fast is not interesting if the first
command still needs a corpus flag. One release means one install, one tag, and one
version whose changelog tells a single story. No earlier release was changed, moved
or re-tagged.

### Why the five-minute path is M015.2 and not M016

It was developed under the working name "M015", which is already a released
identifier in this table — it shipped as `v0.8.0` and is immutable. Rather than
leave two different milestones called M015, the unreleased five-minute work follows
the existing `M015` / `M015.1` pattern for the same release line and is recorded as
`M015.2`.

## Current release

**The current release is `v0.12.6`.** [The changelog](../CHANGELOG.md) says what each one
changed. `v0.11.0` was the first on PyPI; `v0.10.0`, tagged at `1fad1e8`, installs from its
tag only (`uv tool install git+https://github.com/raunakdey-07/verilore@v0.10.0`).

`v0.11.0` and the `v0.12` releases have no milestone identifier: their work was tracked as
GitHub issues and pull requests.

## Numbering rules

- Use `M###` or `M###.#` for development milestones and evaluation reports.
- Use semantic versioning (`vMAJOR.MINOR.PATCH`) for public releases.
- Record the public release in each milestone document instead of renaming
  historical milestone identifiers.
- A milestone marked **Unreleased** must not be described as stable product
  functionality.
