"""The names a name box offers as a name is typed (src/server/name_matches.py).

Typing a name that a person already has made a second person of that name:
nothing said they were there. The people named like what's being typed are
offered now, nearest first: the name itself, names that start with it, names
a word of which starts with it, names it's in, and last the near misses.
"""
from __future__ import annotations

import pytest

from src.server.name_matches import (
    CONTAINS,
    EXACT,
    NEAR,
    STARTS,
    WORD_STARTS,
    closeness,
    nearest,
    slips,
)

pytestmark = pytest.mark.fast

FAMILY = [("Ottilie Quill", 1129), ("Benedict Quill", 657), ("Marion Quill", 578), ("Kim Marion", 40),
          ("Mat Olsen", 12), ("Omar", 9), ("Mar", 3), ("Zoë Lindqvist", 2)]


def offered(typed: str, people=FAMILY, limit: int = 8) -> list[str]:
    return nearest(typed, [(name, photos, name) for name, photos in people], limit)


@pytest.mark.parametrize(("typed", "name", "how"), [
    ("Marion Quill", "Marion Quill", EXACT),
    ("marion  quill ", "Marion Quill", EXACT),
    ("Mari", "Marion Quill", STARTS),
    ("marion q", "Marion Quill", STARTS),
    ("qui", "Marion Quill", WORD_STARTS),
    ("ma qu", "Marion Quill", WORD_STARTS),
    ("quill marion", "Marion Quill", WORD_STARTS),
    ("arion", "Marion Quill", CONTAINS),
    ("ion qui", "Marion Quill", CONTAINS),
    ("Maron", "Marion Quill", NEAR),
])
def test_how_near_a_name_is_to_what_was_typed(typed, name, how):
    assert closeness(typed, name)[0] == how


def test_the_name_itself_comes_first_then_what_starts_with_it_then_the_rest():
    assert offered("mar") == ["Mar", "Marion Quill", "Kim Marion", "Omar", "Mat Olsen"]
    #                         itself  starts with it  a word does   it's in  a slip away


def test_among_the_equally_near_those_in_more_photos_come_first():
    assert offered("qui") == ["Ottilie Quill", "Benedict Quill", "Marion Quill"]
    assert offered("qui", [("Marion Quill", 578), ("Benedict Quill", 657), ("Ottilie Quill", 1129)]) == offered("qui")
    assert offered("ann", [("Ann B", 5), ("Ann A", 5)]) == ["Ann A", "Ann B"], "then by name, so the order holds still"


def test_case_and_accents_make_no_difference():
    assert offered("zoe") == ["Zoë Lindqvist"] and offered("ZOË L") == ["Zoë Lindqvist"]
    assert closeness("jose", "José")[0] == EXACT and closeness("José", "Jose")[0] == EXACT
    assert closeness("STRASSE", "Straße")[0] == EXACT


@pytest.mark.parametrize(("typed", "name"), [
    ("Maron", "Marion Quill"),  # a letter missing
    ("Marrion", "Marion Quill"),  # one too many
    ("Mairon", "Marion Quill"),  # two swapped
    ("Maryon", "Marion Quill"),  # one wrong
    ("Quoll", "Marion Quill"),  # in a later word
    ("Benad", "Benedict Quill"),  # part-way through the name, one wrong
    ("Bendi", "Benedict Quill"),  # part-way through, one missing
    ("marion quoll", "Marion Quill"),  # the whole name
    ("Benadikt", "Benedict Quill"),  # two slips in a longer word
])
def test_a_slip_of_the_keyboard_still_finds_them(typed, name):
    assert closeness(typed, name)[0] == NEAR


def test_a_near_miss_comes_after_every_name_it_is_really_in():
    people = [("Maron Park", 1), ("Marion Quill", 578), ("Tamaron Moss", 900)]
    assert offered("Maron", people) == ["Maron Park", "Tamaron Moss", "Marion Quill"]


def test_fewer_slips_come_before_more():
    assert offered("Benedikt", [("Banedixt Vance", 99), ("Benedict Quill", 1)]) == ["Benedict Quill", "Banedixt Vance"]
    assert closeness("Benedikt", "Banedixt Vance") == (NEAR, 2) and closeness("Benedikt", "Benedict Quill") == (NEAR, 1)


def test_how_many_slips_still_count_goes_by_how_much_was_typed():
    assert [slips("x" * n) for n in (0, 1, 2, 3, 5, 6, 20)] == [0, 0, 0, 1, 1, 2, 2]
    assert closeness("ab", "Al Stone") is None, "two letters are near most names"
    assert closeness("morion", "Marion")[0] == NEAR and closeness("morian", "Marion")[0] == NEAR
    assert closeness("moriam", "Marion") is None, "three slips in six letters is another name"
    assert closeness("mabx", "Marion") is None and closeness("xyz", "Marion Quill") is None


@pytest.mark.parametrize("typed", ["", "   ", "\t"])
def test_nothing_typed_offers_no_one(typed):
    assert offered(typed) == [] and closeness(typed, "Marion Quill") is None


def test_a_person_with_no_name_is_never_offered():
    assert offered("mar", [("", 9), ("   ", 9), ("Mar", 1)]) == ["Mar"]


def test_no_more_are_offered_than_asked_for_and_the_nearest_are_kept():
    crowd = [(f"Marion {n:03d}", n) for n in range(50)] + [("Marion", 0)]
    assert offered("marion", crowd, limit=3) == ["Marion", "Marion 049", "Marion 048"]
    assert offered("marion", crowd, limit=0) == []


def test_what_is_typed_is_taken_as_letters():
    assert offered("%") == [] and offered("_") == [] and offered(".*") == [] and offered("%%%") == []
    assert offered("o'b", [("Pat O'Brien", 1)]) == ["Pat O'Brien"]
