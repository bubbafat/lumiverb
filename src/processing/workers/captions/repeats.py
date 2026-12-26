"""Whether a model has begun to repeat itself: some photos make one say the same thing again and again until its
answer has no room left (Robert's library, 26 December 2026: one photo in a hundred, its few texts read and then the
last of them 140 to 197 times over; a fifth of the AI's time). An answer is stopped there, and what it said before is
kept (openai_caption.py). Off, or sooner or later: LUMIVERB_AI_REPEATS_CHARS (src/processing/machine.py)."""

from __future__ import annotations

# How many times over, at least, the end of an answer says the same: a long passage said twice may be a page's own.
TIMES = 5


def said_once(text: str, at_least: int) -> str | None:
    """text up to where its end begins to say the same again and again, and that twice: once whole, wherever in it
    the repeating began. None when its last at_least characters, and TIMES of whatever they repeat, aren't that."""
    # The end's shortest repeat, by the longest prefix of the text backwards that's also its suffix (Knuth, Morris
    # and Pratt's failure function), for every length of the end in turn.
    back = text[::-1]
    matched = [0] * len(back)
    longest = 0
    for n in range(1, len(back)):
        while longest and back[n] != back[longest]:
            longest = matched[longest - 1]
        if back[n] == back[longest]:
            longest += 1
        matched[n] = longest
        length, every = n + 1, n + 1 - longest
        if length >= at_least and length >= TIMES * every:
            begins = len(text) - length
            while begins and text[begins - 1] == text[begins - 1 + every]:
                begins -= 1
            return text[:begins + 2 * every]
    return None
