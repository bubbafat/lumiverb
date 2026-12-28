"""Which people's names are near what someone typed, nearest first.

For a name box (naming a face, picking who to merge into): the people already
named like what's being typed are offered as it's typed, so a face goes to the
person there is, and no second person of the same name is made by typing it
again. Nearest first: the name itself, then names that start with it, names a
word of which starts with it, names it's somewhere in, and last the near
misses (a slip or two of the keyboard). Compared without case or accents.

No database here: PersonRepository.named_like reads the names.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable

# How near a name is, nearest first.
EXACT, STARTS, WORD_STARTS, CONTAINS, NEAR = range(5)


def plain(name: str) -> str:
    """A name as it's compared: no case, no accents, one space between words."""
    letters = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return " ".join(letters.casefold().split())


def slips(typed: str) -> int:
    """How many slips of the keyboard (a letter wrong, missing, added, or two swapped) still count as near. None
    under three letters: that near, most names are."""
    return 0 if len(typed) < 3 else 1 if len(typed) < 6 else 2


def closeness(typed: str, name: str) -> tuple[int, int] | None:
    """How near a name is to what was typed: (EXACT to NEAR, slips), smaller nearer. None when it isn't near, or
    nothing was typed."""
    typed, name = plain(typed), plain(name)
    if not typed or not name:
        return None
    if name == typed:
        return EXACT, 0
    if name.startswith(typed):
        return STARTS, 0
    words = name.split()
    # Each word typed starts a word of the name: "qui", "ma qu" for Marion Quill.
    if all(any(word.startswith(part) for word in words) for part in typed.split()):
        return WORD_STARTS, 0
    if typed in name:
        return CONTAINS, 0
    off = _off(typed, name, words)
    return None if off is None else (NEAR, off)


def nearest[T](typed: str, people: Iterable[tuple[str, int, T]], limit: int) -> list[T]:
    """Of (name, photos, who), the `limit` whose names are nearest what was typed: nearest first, and among the
    equally near, those in more photos first."""
    near = []
    for name, photos, who in people:
        how = closeness(typed, name)
        if how is not None:
            near.append((how, -photos, plain(name), who))
    near.sort(key=lambda found: found[:3])
    return [found[3] for found in near[:limit]]


def _off(typed: str, name: str, words: list[str]) -> int | None:
    """The fewest slips between what was typed and the name, one of its words, or the start of either as long as
    what was typed (someone part-way through a name has typed its start). None over slips(typed)."""
    most = slips(typed)
    if not most:
        return None
    best: int | None = None
    for whole in dict.fromkeys([name, *words]):
        for size in {len(whole), len(typed) - 1, len(typed), len(typed) + 1}:
            if not 0 < size <= len(whole) or abs(size - len(typed)) > most:
                continue
            apart = _apart(typed, whole[:size], most if best is None else best)
            if apart is not None and (best is None or apart < best):
                best = apart
    return best


def _apart(a: str, b: str, most: int) -> int | None:
    """How many slips turn a into b: letters changed, added, dropped, or two neighbours swapped (optimal string
    alignment). None when over `most`."""
    before: list[int] | None = None
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            cost = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if before is not None and i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            new.append(cost)
        if min(new) > most:
            return None
        before, row = row, new
    return row[-1] if row[-1] <= most else None
