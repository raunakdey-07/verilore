# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""Remembering what was read from each line of a corpus.

A brief and a check read the same things from every line on every call: its words, its
values, whether it is a rule. Each is a pure function of the line's text, so a
remembered answer is never stale.

The bound has to be above the number of lines, not near it. Every call goes through the
lines in the same order, and a cache that keeps the most recent ones, when it is one
line too small, has always just dropped the line it is asked for next: at 40,000 lines
and a bound of 65,536 texts (a line and its heading are two), a second brief was as slow
as the first.
"""

from __future__ import annotations

from functools import lru_cache

#: Two texts for each of 100,000 lines. An entry is a few hundred bytes, so a corpus of
#: 40,000 lines takes tens of megabytes, and only a corpus that large does.
LINES = 200_000

per_line = lru_cache(maxsize=LINES)
