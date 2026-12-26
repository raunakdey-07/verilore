# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Raunak Dey

"""What a word is, in every script that puts spaces between them.

Python's ``\\w`` is letters, digits and the underscore. A vowel sign is neither, so
``\\w+`` cut the Hindi for "price", कीमत, into क and मत, and a question about a price
shared no word with the line that stated it. The same holds for Bengali, Tamil and
every other script that writes vowels as marks, and for an é typed as e and an
accent.

Standard library only: `verilore.check`, `verilore.brief` and `verilore.review` run
where the draft is written, without the server's dependencies.
"""

from __future__ import annotations

import re
import unicodedata

#: The blocks that hold the marks of living scripts. The marks that turn a character
#: into an emoji (U+FE0F) are outside them on purpose.
_BLOCKS = ((0x0300, 0x1E00), (0xA66F, 0xAC00))


def _marks() -> str:
    """Every combining mark in those blocks, as the inside of a character class.

    With the two joiners that Indic and Persian spelling use inside a word.
    """
    ranges: list[list[int]] = []
    for first, end in _BLOCKS:
        for code in range(first, end):
            if unicodedata.category(chr(code)) not in ("Mn", "Mc"):
                continue
            if ranges and ranges[-1][1] == code - 1:
                ranges[-1][1] = code
            else:
                ranges.append([code, code])
    ranges.append([0x200C, 0x200D])
    return "".join(f"{chr(first)}-{chr(last)}" for first, last in ranges)


MARKS = _marks()
#: Letters, digits and underscores, with the marks written on them.
WORD = re.compile(rf"\w[\w{MARKS}]*")
#: The same without the underscore, and without digits.
PLAIN_WORD = re.compile(rf"[^\W_](?:[^\W_]|[{MARKS}])*")
LETTERS = re.compile(rf"[^\W\d_](?:[^\W\d_]|[{MARKS}])*")
#: Where a word does not start, and where it does not end.
NOT_AFTER_WORD = rf"(?<![\w{MARKS}])"
NOT_BEFORE_WORD = rf"(?![\w{MARKS}])"


def composed(text: str) -> str:
    """`text` with each letter and its accent as one character where one exists."""
    return text if text.isascii() else unicodedata.normalize("NFC", text)


def words(text: str) -> list[str]:
    """The words of `text`, lowercased."""
    return WORD.findall(composed(text.casefold()))


#: "is", "of", "in", "what", "when", "how much" and the like in Hindi, Bengali and
#: Tamil. Without them a question about the price of coffee shares most of its words
#: with the line that prices the tea. English has its own list where each is used.
INDIC_STOPWORDS = frozenset(composed("""
    का की के को में से पर है हैं हूँ था थी थे और या एक यह वह ये वे इस उस इसे उसे इन उन
    क्या कब कहाँ कहां कौन कितना कितनी कितने क्यों कैसे कैसा कैसी किस किसी जो तो भी ही तक ने हो
    होता होती होते लिए साथ बारे कर करें करना करते किया रहा रही रहे गया गई गए हम आप मैं
    हमारा हमारी हमारे आपका आपकी आपके मुझे बताएं बताओ बताइए
    এবং ও বা এই সেই এটি একটি একটা কি কী কে কেন কখন কোথায় কত কতো কোন কীভাবে কিভাবে জন্য
    থেকে সঙ্গে সাথে হয় হবে হল হলো আছে ছিল করে করা করতে করুন আমি আমরা আমাদের আপনি আপনার তার
    তাদের যে যা তা বলুন
    மற்றும் அல்லது ஒரு இந்த அந்த இது அது என்ன எப்போது எங்கே எங்கு ஏன் எப்படி யார் எவ்வளவு
    எத்தனை எது எந்த உள்ளது உள்ளன இருக்கிறது ஆகும் என்று நாம் நாங்கள் நீங்கள் எங்கள் உங்கள்
    எங்களுக்கு
    """).split())


def stem(word: str) -> str:
    """The form a word shares with its other forms: "cancelled" and "cancel" are `cancel`.

    Cutting the ending is not enough. "Cancelled" less "ed" is "cancell", "stored"
    less "ed" is "stor" and "policies" less "s" is "policie", none of which is the
    word a question uses. So a last "e" goes, a doubled last letter becomes one and a
    last "y" or "ie" becomes "i", in every form alike. The result is a key to compare
    by and not always a word.

    Words of four letters and fewer keep their endings: "runs" in "runs at tier 1" and
    "run" in "cannot run without" are not the same word, and joining them cost ten
    answers on the 157-question set.

    `word` is lowercase. A word of another script has none of these endings and comes
    back as it went in.
    """
    for ending in ("ation", "ing", "ed", "s"):
        if word.endswith(ending) and len(word) > len(ending) + 3:
            word = word[: -len(ending)]
            break
    if len(word) < 4:
        return word
    if word[-1] == "e":
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1].isalpha() and word[-1] not in "aeiou":
        word = word[:-1]
    if word[-1] == "y" and word[-2] not in "aeiou":
        word = word[:-1] + "i"
    return word


def mostly_another_script(text: str) -> bool:
    """Whether most of the letters of `text` are not Latin ones."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters or text.isascii():
        return False
    latin = sum(1 for ch in letters if ch.isascii() or unicodedata.name(ch, "").startswith("LATIN"))
    return latin * 2 < len(letters)
