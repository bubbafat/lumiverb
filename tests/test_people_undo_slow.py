"""Undoing what was done to people (src/server/repository/people_changes.py): a merge, a delete, and naming, adding to
someone or dismissing a group of faces go back as they were, but for what a person has said since."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from src.server.repository import people_changes
from src.server.repository.faces import FaceRepository
from src.server.repository.people import PersonRepository
from src.shared.utils import utcnow
from tests.test_people_api_slow import (  # noqa: F401 (a fixture)
    _create_asset_with_faces,
    people_client,
)

pytestmark = pytest.mark.slow

ANA = [1.0] + [0.0] * 511
BO = [0.0, 1.0] + [0.0] * 510
BETWEEN = [1.0, 1.0] + [0.0] * 510  # as near Ana as Bo


class People:
    """An account's people: made, looked at whole, and changed through the API."""

    def __init__(self, client, tenant_url: str, library_id: str) -> None:
        self.client, self.url, self.library = client, tenant_url, library_id
        self.db = create_engine(tenant_url)

    def faces(self, name: str, n: int, like: list[float] | None = None) -> list[str]:
        _, ids = _create_asset_with_faces(self.client, self.url, self.library, name, n_faces=n)
        with self.db.begin() as conn:
            for i, face_id in enumerate(ids if like else []):
                conn.execute(text("UPDATE faces SET embedding_vector = CAST(:v AS vector) WHERE face_id = :f"),
                             {"f": face_id, "v": str([x + 0.001 * i for x in like])})
        return ids

    def named(self, name: str, face_ids: list[str]) -> str:
        """Someone named before the test begins: their naming isn't among the changes."""
        with Session(self.db) as s:
            person_id = PersonRepository(s).create(name, face_ids=face_ids).person_id
            s.execute(text("DELETE FROM people_changes WHERE into_id = :p"), {"p": person_id})
            s.commit()
        return person_id

    def guessed(self, face_id: str, person_id: str) -> None:
        with Session(self.db) as s:
            PersonRepository(s).assign_face(face_id, person_id, confidence=0.7)

    def isnt(self, face_id: str, person_id: str) -> None:
        """Someone names a face, then takes the name off: "not this person"."""
        with Session(self.db) as s:
            PersonRepository(s).assign_face(face_id, person_id, confirmed=True)
        assert self.client.delete(f"/v1/faces/{face_id}/assign").status_code == 204

    def spread(self) -> None:
        with Session(self.db) as s:
            FaceRepository(s).propagate_assignments()

    def whose(self, *face_ids: str) -> list[str | None]:
        with self.db.begin() as conn:
            theirs = dict(conn.execute(text("SELECT face_id, person_id FROM faces WHERE face_id = ANY(:f)"),
                                       {"f": list(face_ids)}).all())
            matched = dict(conn.execute(text("SELECT face_id, person_id FROM face_person_matches"
                                             " WHERE face_id = ANY(:f)"), {"f": list(face_ids)}).all())
        assert {f: p for f, p in theirs.items() if p} == matched, "faces.person_id says what the matches say"
        return [theirs[f] for f in face_ids]

    def everything(self) -> dict[str, list]:
        """All that says who anyone is: people, their faces' names, and the "not this person" marks."""
        with self.db.begin() as conn:
            return {what: [tuple(r) for r in conn.execute(text(sql))] for what, sql in {
                "people": "SELECT person_id, display_name, dismissed, created_at, representative_face_id,"
                          " confirmation_count, centroid_vector::text, centroid_model FROM people ORDER BY 1",
                "faces": "SELECT face_id, person_id FROM faces ORDER BY 1",
                "matches": "SELECT match_id, face_id, person_id, confidence, confirmed, confirmed_at, created_at"
                           " FROM face_person_matches ORDER BY 1",
                "marks": "SELECT face_id, person_id, created_at FROM face_person_rejections ORDER BY 1, 2"}.items()}

    def merge(self, into: str, gone: str) -> str:
        r = self.client.post(f"/v1/people/{into}/merge", json={"source_person_id": gone})
        assert r.status_code == 200, r.text
        return r.json()["change_id"]

    def delete(self, person_id: str) -> str:
        r = self.client.delete(f"/v1/people/{person_id}")
        assert r.status_code == 200, r.text
        return r.json()["change_id"]

    def undo(self, change_id: str) -> dict:
        r = self.client.post(f"/v1/people/changes/{change_id}/undo")
        assert r.status_code == 200, r.text
        return r.json()

    def refused(self, change_id: str) -> dict:
        r = self.client.post(f"/v1/people/changes/{change_id}/undo")
        assert r.status_code == 409, r.text
        return r.json()["error"]

    def listed(self) -> list[dict]:
        r = self.client.get("/v1/people/changes")
        assert r.status_code == 200, r.text
        return r.json()["items"]

    def group_of(self, face_ids: list[str]) -> str | None:
        """The unnamed group these faces are in, as People shows it (upkeep computes them)."""
        assert self.client.post("/v1/upkeep/recluster").status_code == 200
        r = self.client.get("/v1/faces/clusters", params={"limit": 50, "faces_per_cluster": 20})
        found = [c["cluster_id"] for c in r.json()["clusters"] if {f["face_id"] for f in c["faces"]} & set(face_ids)]
        return found[0] if found else None


@pytest.fixture
def people(people_client) -> People:  # noqa: F811
    client, library_id, tenant_url = people_client
    here = People(client, tenant_url, library_id)
    with here.db.begin() as conn:  # nobody from another test
        conn.execute(text("UPDATE people SET representative_face_id = NULL"))
        conn.execute(text("DELETE FROM face_person_matches"))
        conn.execute(text("DELETE FROM faces"))
        conn.execute(text("DELETE FROM people"))
        conn.execute(text("DELETE FROM people_changes"))
    return here


def test_a_merge_goes_back_whole(people: People) -> None:
    """Who each face was, who said so and when, and every "not this person", on both sides."""
    b = people.faces("undo_b", 4)
    a = people.faces("undo_a", 3)
    other = people.faces("undo_other", 2)
    bo, ana = people.named("Bo", b[:2]), people.named("Ana", a[:2])
    people.isnt(other[0], bo)  # becomes "not Ana" with the merge
    people.isnt(b[2], ana)
    people.guessed(b[2], bo)  # a guess, which "not Ana" beats: the merge takes the name off
    people.isnt(b[3], ana)
    with Session(people.db) as s:
        PersonRepository(s).assign_face(b[3], bo, confirmed=True)  # said later than "not Ana": the merge drops the mark
    people.isnt(a[2], bo)
    people.guessed(a[2], ana)  # Ana's own, which "not Bo" takes off her
    before = people.everything()

    change = people.merge(ana, bo)
    assert people.whose(*b, *a, *other) == [ana, ana, None, ana, ana, ana, None, None, None]
    [listed] = people.listed()
    assert (listed["change_id"], listed["action"], listed["name"], listed["into_name"], listed["faces"]) == (
        change, "merge", "Bo", "Ana", 4)

    said = people.undo(change)
    assert (said["returned"], said["stayed"]) == (4, 0)
    assert people.everything() == before
    assert people.listed() == []
    assert people.refused(change)["code"] == "already_undone"


def test_a_delete_goes_back_whole(people: People) -> None:
    b = people.faces("undo_del", 3)
    bo = people.named("Bo", b[:2])
    people.isnt(b[2], bo)
    before = people.everything()
    change = people.delete(bo)
    assert people.whose(*b) == [None, None, None]
    assert [(c["action"], c["name"], c["into_name"]) for c in people.listed()] == [("delete", "Bo", None)]
    people.undo(change)
    assert people.everything() == before


def test_what_someone_said_since_stays(people: People) -> None:
    """Named since, or a name taken off since: theirs. A guess since isn't anyone's word."""
    b = people.faces("undo_since", 4)
    bo, cy = people.named("Bo", b), people.named("Cy", people.faces("undo_cy", 2))
    change = people.delete(bo)
    assert people.client.post(f"/v1/faces/{b[0]}/assign", json={"person_id": cy}).status_code == 200
    people.guessed(b[1], cy)
    said = people.undo(change)
    assert people.whose(*b) == [cy, bo, bo, bo]
    assert (said["returned"], said["stayed"]) == (3, 1)

    ana = people.named("Ana", people.faces("undo_since_ana", 2))
    change = people.merge(ana, bo)
    assert people.client.delete(f"/v1/faces/{b[1]}/assign").status_code == 204  # "not Ana", and Ana was Bo too
    people.guessed(b[1], cy)
    assert people.client.delete(f"/v1/faces/{b[2]}/assign").status_code == 204
    assert people.client.post(f"/v1/faces/{b[2]}/assign", json={"person_id": ana}).status_code == 200
    said = people.undo(change)
    assert people.whose(*b) == [cy, cy, ana, bo], "a name taken off and one given again since both stay"
    assert (said["returned"], said["stayed"]) == (1, 2)


def test_guesses_the_merged_average_made_are_made_again(people: People) -> None:
    """Ana, with Bo's faces in her, is given a face that's Bo's: after the undo it's his."""
    ana = people.named("Ana", people.faces("undo_like_a", 2, like=ANA))
    own = people.faces("undo_like_a2", 1, like=ANA)
    people.spread()
    assert people.whose(*own) == [ana]
    bo = people.named("Bo", people.faces("undo_like_b", 2, like=BO))
    change = people.merge(ana, bo)
    new = people.faces("undo_like_new", 1, like=BO) + people.faces("undo_like_new2", 1, like=ANA)
    people.spread()
    assert people.whose(*new) == [ana, ana]
    people.undo(change)
    assert people.whose(*new, *own) == [bo, ana, ana]


def test_changes_that_rest_on_each_other_go_back_newest_first(people: People) -> None:
    b, a, c = (people.faces(f"undo_chain_{x}", 2) for x in "bac")
    bo, ana, cy = people.named("Bo", b), people.named("Ana", a), people.named("Cy", c)
    before = people.everything()
    first, second = people.merge(ana, bo), people.merge(cy, ana)
    error = people.refused(first)
    assert (error["code"], error["details"]) == ("undo_later_first", {"change_id": second})
    assert error["message"] == "Undo the later change first: Ana merged into Cy."
    assert people.whose(*b) == [cy, cy], "nothing moved"
    people.undo(second)
    people.undo(first)
    assert people.everything() == before


def test_a_named_group_goes_back_to_unnamed(people: People) -> None:
    faces = people.faces("undo_group", 4, like=ANA)
    before = people.everything()
    r = people.client.post(f"/v1/faces/clusters/{people.group_of(faces)}/name", json={"display_name": "Ana"})
    assert r.status_code == 201, r.text
    assert people.group_of(faces) is None
    absorbed = people.faces("undo_group_more", 1, like=ANA)
    people.spread()
    assert people.whose(*absorbed) == [r.json()["person_id"]]
    assert people.client.delete(f"/v1/faces/{faces[0]}/assign").status_code == 204  # "not Ana", who goes with the undo
    people.undo(r.json()["change_id"])
    assert people.whose(*faces, *absorbed) == [None] * 5
    assert people.everything()["people"] == before["people"] == []
    assert people.group_of(faces) is not None, "shown among the unnamed groups again"


def test_a_group_added_to_someone_comes_off_them(people: People) -> None:
    ana = people.named("Ana", people.faces("undo_add_ana", 2, like=ANA))
    faces = people.faces("undo_add", 4, like=BO)
    before = people.everything()
    r = people.client.post(f"/v1/faces/clusters/{people.group_of(faces)}/name", json={"person_id": ana})
    assert r.status_code == 201, r.text
    assert people.whose(*faces).count(ana) >= 3, "the group's (it may leave one of the four out)"
    people.undo(r.json()["change_id"])
    assert people.everything() == before


def test_a_group_of_faces_that_arent_them_changes_nothing(people: People) -> None:
    ana = people.named("Ana", people.faces("undo_not_ana", 2, like=ANA))
    faces = people.faces("undo_not", 4, like=BO)
    group = people.group_of(faces)
    for face_id in faces:
        people.isnt(face_id, ana)
    r = people.client.post(f"/v1/faces/clusters/{group}/name", json={"person_id": ana})
    assert r.status_code == 201 and r.json()["change_id"] is None, "nothing to undo"
    assert people.client.get("/v1/people/changes").json()["items"] == []


def test_nobody_is_merged_into_a_dismissed_group(people: People) -> None:
    bo = people.named("Bo", people.faces("undo_into_bo", 2, like=BO))
    group = people.group_of(people.faces("undo_into", 4, like=ANA))
    dismissed = people.client.post(f"/v1/faces/clusters/{group}/dismiss").json()["person_id"]
    r = people.client.post(f"/v1/people/{dismissed}/merge", json={"source_person_id": bo})
    assert r.status_code == 400, r.text


def test_a_dismissal_goes_back_until_the_group_is_named(people: People) -> None:
    faces = people.faces("undo_dismiss", 4, like=BO)

    def dismiss() -> dict:
        r = people.client.post(f"/v1/faces/clusters/{people.group_of(faces)}/dismiss", json={})
        assert r.status_code == 200, r.text
        return r.json()

    people.undo(dismiss()["change_id"])
    assert people.everything()["people"] == [] and people.group_of(faces) is not None

    gone = dismiss()
    r = people.client.post(f"/v1/people/{gone['person_id']}/undismiss", json={"display_name": "Bo"})
    assert r.status_code == 200, r.text
    assert people.listed() == [], "Bo's name is what to change now"
    assert people.client.post(f"/v1/people/changes/{gone['change_id']}/undo").status_code == 404


def test_a_dismissed_group_given_to_someone_comes_back_dismissed(people: People) -> None:
    ana = people.named("Ana", people.faces("undo_dis_ana", 2))
    with Session(people.db) as s:
        dismissed = PersonRepository(s).create_dismissed(face_ids=people.faces("undo_dis", 2)).person_id
    before = people.everything()
    change = people.merge(ana, dismissed)
    listed = people.listed()
    assert (listed[0]["dismissed"], listed[0]["name"]) == (True, None)
    assert people.refused(listed[1]["change_id"])["message"] == (
        "Undo the later change first: a dismissed group merged into Ana.")
    people.undo(change)
    assert people.everything() == before


def test_a_face_that_went_stays_gone(people: People) -> None:
    b = people.faces("undo_gone", 2) + people.faces("undo_gone2", 1)
    bo = people.named("Bo", b)
    change = people.delete(bo)
    with people.db.begin() as conn:
        conn.execute(text("DELETE FROM faces WHERE face_id = :f"), {"f": b[0]})
    said = people.undo(change)
    assert (said["returned"], said["stayed"]) == (2, 0)
    assert people.whose(*b[1:]) == [bo, bo]


def test_one_face_named_isnt_kept(people: People) -> None:
    people.named("Bo", people.faces("undo_one", 1))
    assert people.listed() == []


def test_kept_as_long_as_the_trash(people: People, monkeypatch) -> None:
    from src.server.api.routers.trash import purge_expired_trash

    old, new = (people.delete(people.named(n, people.faces(f"undo_keep_{n}", 2))) for n in ("Bo", "Ana"))
    with people.db.begin() as conn:
        conn.execute(text("UPDATE people_changes SET made_at = :t WHERE change_id = :c"),
                     {"c": old, "t": utcnow() - timedelta(days=31)})
    days = {"days": None}
    monkeypatch.setattr("src.server.tenant_settings.get_trash_days", lambda session: days["days"])
    with Session(people.db) as s:
        purge_expired_trash(s, "ten_x")
        assert {c["change_id"] for c in people.listed()} == {old, new}, "the trash is kept for good: so are these"
        days["days"] = 30
        purge_expired_trash(s, "ten_x")
    assert [c["change_id"] for c in people.listed()] == [new]
    with people.db.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM people_change_faces")).scalar() == 2, "its faces' rows too"


def test_a_change_that_fails_leaves_no_record(people: People, monkeypatch) -> None:
    bo, ana = (people.named(n, people.faces(f"undo_fail_{n}", 2)) for n in ("Bo", "Ana"))
    before = people.everything()

    def fails(self, person_id):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(PersonRepository, "_recompute_centroid", fails)
    with Session(people.db) as s, pytest.raises(RuntimeError):
        PersonRepository(s).merge(ana, bo)
    assert people.everything() == before and people.listed() == []


def test_pages_and_nothing_there(people: People) -> None:
    changes = [people.delete(people.named(f"P{i}", people.faces(f"undo_page_{i}", 2))) for i in range(3)]
    first = people.client.get("/v1/people/changes", params={"limit": 2}).json()
    assert [c["change_id"] for c in first["items"]] == sorted(changes, reverse=True)[:2]
    rest = people.client.get("/v1/people/changes", params={"limit": 2, "after": first["next_cursor"]}).json()
    assert [c["change_id"] for c in rest["items"]] == [min(changes)] and rest["next_cursor"] is None
    assert people.client.post("/v1/people/changes/pch_none/undo").status_code == 404


def test_every_action_is_one_the_database_takes(people: People) -> None:
    """The actions here are the migration's: each is recorded without a refusal."""
    with Session(people.db) as s:
        for action in people_changes.ACTIONS:
            people_changes.record(s, action, by=None, face_ids=[])
        s.rollback()
