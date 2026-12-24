# Rules for posts, emails and other channels

Brand rules and campaign copy are one kind of document Verilore serves and checks. This
page holds what only they need: limits per channel, hashtags, emoji and exclamation
marks. [`examples/trailhead`](../../examples/README.md#trailhead-brand-rules-and-campaign-copy)
is a folder that uses all of it. Everything else is in the [integration guide](guide.md).

## Write the limits as a table

```markdown
| Channel | Length | Hashtags | Emojis |
|---|---|---|---|
| Instagram | 150 characters | 3 at most | none |
| LinkedIn | 80 to 120 words | 5 to 8 | |
```

A row is one line, read against its header: "Instagram: Length: 150 characters;
Hashtags: 3 at most; Emojis: none". A sentence works too: "Keep LinkedIn posts under 120
words". A plain number under `Hashtags` is a count, not a limit, and is not checked.

A range ("Hashtags: 5 to 8") or a minimum ("at least 3 hashtags") counts both ways: a
draft with too few is a finding, and the instruction says to add.

## Name the channel when you check

```bash
verilore check post.txt --corpus trailhead --channel Instagram
```

In Python it is `check(draft, channel="Instagram")`, over HTTP the `channel` field, over
MCP the `channel` argument.

- The channel's own limits are counted. A longer draft, or one with more hashtags or
  emojis than its row allows, is a finding of kind `limit`.
- A ban written for one channel ("Never use hashtags on LinkedIn", "no emojis in
  emails") is skipped when `channel` names another. Without `channel` it is still
  checked, and the finding names the channel it is for.
- "When a channel is not listed here, follow the email rules" makes a draft for a
  channel no line names follow the email lines, and `result.rules_from` says so.
- `check_many` and `POST /api/memory/check/batch` take one draft per channel and read
  memory once.

## What bans a mark

"No emojis", "Avoid exclamation marks" and "Never use hashtags on LinkedIn" ban the
mark. "Never more than one exclamation mark at a time" bans two in a row. An emoji is
banned by itself or by its name ("the wand emoji").

## Keep one campaign out of another

Give each campaign its folder and name the ones a draft needs:
`path_prefix=["brand", "campaigns/spring"]`. Put `valid_until: 2027-04-30` at the top of
a brief whose offer ends, and its lines stop being served that day.
