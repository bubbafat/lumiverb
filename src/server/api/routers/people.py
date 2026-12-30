"""People endpoints: CRUD for named people, face clustering."""

from __future__ import annotations

import base64
import json
import logging
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlmodel import Session

from src.server.api.answers import FaceBox
from src.server.api.dependencies import (
    get_current_user_id,
    get_tenant_session,
    require_editor,
    require_editor_of_a_library,
)
from src.server.api.downloads import sends
from src.server.api.errors import ApiError, ConflictError
from src.server.api.library_access import edited, names, seen
from src.server.api.limits import MAX_IDS
from src.server.models.request_model import RequestModel
from src.server.repository.faces import current_face_model

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/people", tags=["people"])


# ---------- Request / response models ----------

class PersonItem(BaseModel):
    person_id: str
    display_name: str
    face_count: int
    representative_face_id: str | None = None
    representative_asset_id: str | None = None
    confirmation_count: int = 0
    # Whether the caller may rename, merge or delete them, or restore a dismissed one (_edits_every_face).
    can_edit: bool


class PersonListResponse(BaseModel):
    items: list[PersonItem]
    next_cursor: str | None = None


class ChangedPersonItem(PersonItem):
    # The change that was made, to undo it by (POST /v1/people/changes/{change_id}/undo).
    change_id: str | None = None


class ChangeResult(BaseModel):
    change_id: str | None = None


class PeopleChangeItem(BaseModel):
    """Something done to people that can be undone."""
    change_id: str
    action: Literal["merge", "delete", "assign", "name", "dismiss"]
    # Who went (merge, delete); dismissed: a dismissed group, which had no name.
    person_id: str | None = None
    name: str | None = None
    dismissed: bool = False
    # Who the faces went to (every action but delete), as they were called.
    into_person_id: str | None = None
    into_name: str | None = None
    faces: int
    made_at: datetime


class PeopleChangesResponse(BaseModel):
    items: list[PeopleChangeItem]
    next_cursor: str | None = None


class UndoneResult(PeopleChangeItem):
    returned: int  # faces back as they were
    stayed: int  # faces left as someone has set them since


class PersonCreateRequest(RequestModel):
    display_name: str = Field(..., min_length=1, max_length=255)
    face_ids: list[str] | None = Field(default=None, max_length=MAX_IDS)


class PersonUpdateRequest(RequestModel):
    display_name: str = Field(..., min_length=1, max_length=255)


class FaceAssignRequest(RequestModel):
    person_id: str | None = None
    new_person_name: str | None = Field(default=None, max_length=255)


class MergeRequest(RequestModel):
    source_person_id: str


class FaceAssigned(BaseModel):
    person_id: str
    display_name: str


class PersonFaceItem(BaseModel):
    face_id: str
    asset_id: str
    bounding_box: FaceBox | None = None
    detection_confidence: float | None = None
    rel_path: str | None = None
    taken_at: str | None = None  # ISO 8601, used by client-side date grouping
    media_type: str | None = None
    # A video's face (one a person seen): the time of the frame its box and
    # crop are from, and every time they were seen at. None for a photo's.
    frame_ms: int | None = None
    seen_ms: list[int] | None = None


class PersonFacesResponse(BaseModel):
    items: list[PersonFaceItem]
    next_cursor: str | None = None


class ClusterFace(BaseModel):
    face_id: str
    asset_id: str
    bounding_box: FaceBox | None = None
    detection_confidence: float | None = None
    rel_path: str | None = None
    media_type: str | None = None
    frame_ms: int | None = None  # a video's face: where in it (null: a photo's)


class ClusterItem(BaseModel):
    # Names the cluster by its faces (cluster_id_of): the same faces, the same
    # id, whenever it was computed. A route given one that no longer matches a
    # cluster answers 409 cluster_changed.
    cluster_id: str
    size: int
    # How many of them are in libraries the caller edits: those naming or dismissing the cluster takes.
    editable: int
    faces: list[ClusterFace]  # a few of them
    # Its latest photo: taken, else the file's time (None: no photo says).
    newest: datetime | None = None


class ClustersResponse(BaseModel):
    clusters: list[ClusterItem]
    truncated: bool = False
    max_cluster_size: int = 0
    # When these were computed (None: never yet), and whether faces changed
    # since, so upkeep will compute them again (every 5 minutes).
    computed_at: datetime | None = None
    pending: bool = False


# ---------- What the caller sees (ADR-018 decision 8, roles per library) ----------


def _people(request: Request, session: Session, library_id: str | None = None):
    """The people repository as the caller sees it: people with a face in a
    library they can see, and only those faces. library_id: in that one,
    which the route has checked they see (names)."""
    from src.server.repository.people import PersonRepository

    within = seen(request, session) if library_id is None else [library_id]
    return PersonRepository(session, within=within, by=get_current_user_id(request))


def _person_or_404(repo, person_id: str | None, detail: str = "Person not found"):
    """The person, when the caller sees them; 404 otherwise, as for one that isn't there."""
    person = repo.get_by_id(person_id) if person_id else None
    if person is None or not repo.shows(person):
        raise HTTPException(status_code=404, detail=detail)
    return person


def _edits_every_face(request: Request, session: Session, repo, person_ids: list[str], doing: str) -> None:
    """Renaming, deleting, merging and undismissing act on the person as a
    whole, every face they have in every library (a name is how they're
    labelled wherever they're seen): they're an account admin's, or someone's
    who edits every library those faces are in (library_access.edited).
    Anyone else is refused rather than acting on part of them: 403
    faces_in_other_libraries, saying how many. Naming a group of faces is the
    way to name the ones they edit (it takes only those)."""
    libraries = edited(request, session)
    if libraries is None:
        return
    outside = sum(repo.faces_outside(person_ids, libraries).values())
    if outside:
        whose = "this person's" if len(person_ids) == 1 else "these people's"
        raise ApiError(403, "faces_in_other_libraries",
                       f"{outside} of {whose} faces {'is' if outside == 1 else 'are'} in libraries you don't edit. "
                       f"Ask an account admin to {doing}.", {"faces_elsewhere": outside})


# ---------- Endpoints ----------

@router.get("", response_model=PersonListResponse)
@names(sees=("query.library_id",))
def list_people(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    after: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    q: str | None = None,
    library_id: str | None = None,
    order: Literal["count", "match"] = "count",
) -> PersonListResponse:
    """List people sorted by face count descending (those the caller sees,
    by the faces they see). Optional q param for name search. library_id:
    only the people in that library, by their faces there.

    order=match, with q: for a name box. The people whose names are nearest
    q, nearest first: the name itself, names that start with it, names a
    word of which starts with it, names it's in, then near misses (a slip
    or two of the keyboard); without case or accents, and among the equally
    near those in more photos first. One page of `limit`: no next_cursor,
    and `after` is a 400."""
    repo = _people(request, session, library_id)
    by_match = order == "match" and q is not None and q.strip() != ""
    if by_match and after:
        raise HTTPException(status_code=400, detail="order=match is one page: it takes no after")
    if by_match:
        assert q is not None
        rows = repo.named_like(q, limit=limit, with_faces=library_id is not None)
    else:
        rows = repo.list_with_face_counts(after=after, limit=limit, q=q, with_faces=library_id is not None)

    for person, face_count in rows:
        # Backfill representative face if missing. This heals people
        # whose previous representative was orphaned by face
        # re-detection (submit_faces deletes all old face rows for an
        # asset and inserts new ones with new ULIDs). The eager fix in
        # FaceRepository.submit_faces re-picks a representative going
        # forward; this lazy path covers people who were orphaned
        # before that fix shipped, so the user doesn't see a grid full
        # of blank tiles. Mirrors list_dismissed_people.
        if face_count > 0:
            repo.ensure_representative(person)
    items = _person_items(request, session, repo, rows)

    next_cursor: str | None = None
    if items and len(items) == limit and not by_match:
        last = rows[-1]
        cursor_data = {"count": last[1], "id": last[0].person_id}
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(cursor_data).encode()
        ).decode().rstrip("=")

    return PersonListResponse(items=items, next_cursor=next_cursor)


@router.post("", response_model=PersonItem, status_code=201, dependencies=[Depends(require_editor)])
@names("body.face_ids")
def create_person(
    body: PersonCreateRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> PersonItem:
    """Create a new named person. Optionally assign face_ids."""
    if not body.display_name.strip():
        raise HTTPException(status_code=400, detail="display_name must not be empty")

    repo = _people(request, session)

    # Check if any face_ids are already assigned
    if body.face_ids:
        from src.server.repository.faces import FaceRepository

        if already := FaceRepository(session).assigned_among(body.face_ids):
            conflicts = [{"face_id": face_id, "person_id": person_id} for face_id, person_id in already.items()]
            raise ConflictError("faces_assigned", "Faces already assigned", {"conflicts": conflicts})

    person = repo.create(body.display_name.strip(), face_ids=body.face_ids)
    return _person_item(request, session, repo, person)


@router.get("/dismissed", response_model=PersonListResponse)
def list_dismissed_people(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    after: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> PersonListResponse:
    """List dismissed people sorted by face count descending (those the caller sees)."""
    repo = _people(request, session)
    rows = repo.list_dismissed(after=after, limit=limit)

    for person, face_count in rows:
        # Backfill representative face if missing (for dismissed people created before the fix)
        if face_count > 0:
            repo.ensure_representative(person)
    items = _person_items(request, session, repo, rows)

    next_cursor: str | None = None
    if items and len(items) == limit:
        last = rows[-1]
        cursor_data = {"count": last[1], "id": last[0].person_id}
        next_cursor = base64.urlsafe_b64encode(
            json.dumps(cursor_data).encode()
        ).decode().rstrip("=")

    return PersonListResponse(items=items, next_cursor=next_cursor)


class NearestPersonItem(BaseModel):
    person_id: str
    display_name: str
    face_count: int
    distance: float


def _person_items(request: Request, session: Session, repo, rows: list) -> list[PersonItem]:
    """People (each with how many faces they have) as the API shows them, with
    their representative face's clip (their thumbnail) and whether the caller
    may change them."""
    libraries = edited(request, session)
    outside = repo.faces_outside([person.person_id for person, _ in rows], libraries) if libraries else {}
    return [PersonItem(
        person_id=person.person_id,
        display_name=person.display_name,
        face_count=face_count,
        representative_face_id=repo.representative_face_id(person),
        representative_asset_id=repo.representative_asset_id(person),
        confirmation_count=person.confirmation_count,
        can_edit=libraries != [] and person.person_id not in outside,
    ) for person, face_count in rows]


def _person_item(request: Request, session: Session, repo, person) -> PersonItem:
    return _person_items(request, session, repo, [(person, repo.get_face_count(person.person_id))])[0]


def _nearest(repo, vector, limit: int, *, exclude_id: str | None = None) -> list[NearestPersonItem]:
    """Named people by cosine distance (1 − similarity) from `vector` to their
    centroids in the account's face model, nearest first: those the caller
    sees (repo's)."""
    import numpy as np

    src = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(src))
    if norm > 0:
        src = src / norm
    results = []
    for person_id, display_name, centroid, face_count in repo.named_centroids(
            current_face_model(repo._session), exclude_id=exclude_id):
        pvec = np.array(centroid, dtype=np.float32)
        pnorm = float(np.linalg.norm(pvec))
        if pnorm > 0:
            pvec = pvec / pnorm
        results.append(NearestPersonItem(person_id=person_id, display_name=display_name, face_count=face_count,
                                         distance=round(float(1.0 - np.dot(src, pvec)), 4)))
    results.sort(key=lambda x: x.distance)
    return results[:limit]


@router.get("/{person_id}/nearest", response_model=list[NearestPersonItem])
def nearest_people_for_person(
    person_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    limit: int = Query(default=5, ge=1, le=20),
) -> list[NearestPersonItem]:
    """Return named people sorted by cosine distance to this person's centroid."""
    repo = _people(request, session)
    person = repo.get_by_id(person_id)
    if person is None or not repo.shows(person) or person.centroid_vector is None \
            or person.centroid_model != current_face_model(session):
        return []
    return _nearest(repo, person.centroid_vector, limit, exclude_id=person_id)


class UndismissRequest(RequestModel):
    display_name: str = Field(..., min_length=1, max_length=255)


@router.post("/{person_id}/undismiss", response_model=PersonItem, dependencies=[Depends(require_editor_of_a_library)])
def undismiss_person(
    person_id: str,
    body: UndismissRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> PersonItem:
    """Restore a dismissed person and give them a name. 403
    faces_in_other_libraries when some of their faces are in libraries the
    caller doesn't edit."""
    repo = _people(request, session)
    person = _person_or_404(repo, person_id, "Dismissed person not found")
    if not person.dismissed:
        raise HTTPException(status_code=404, detail="Dismissed person not found")
    _edits_every_face(request, session, repo, [person_id], "name them")

    repo.undismiss(person, body.display_name.strip())
    return _person_item(request, session, repo, person)


# ---------- Undoing (people_changes.py) ----------


def _change_item(change) -> dict:
    return {"change_id": change.change_id, "action": change.action, "person_id": change.person_id,
            "name": None if change.person_dismissed else change.person_name, "dismissed": change.person_dismissed,
            "into_person_id": change.into_id, "into_name": change.into_name, "faces": change.faces,
            "made_at": change.made_at}


@router.get("/changes", response_model=PeopleChangesResponse, dependencies=[Depends(require_editor_of_a_library)])
def list_people_changes(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    after: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> PeopleChangesResponse:
    """What was done to people and can be undone, the latest first: merging,
    deleting, and naming, adding to someone or dismissing a group. An account
    admin's: all of it, whoever did it; anyone else's: what's all in
    libraries they edit. Kept as long as the trash."""
    from src.server.repository.people_changes import PeopleChangeRepository

    changes = PeopleChangeRepository(session, edited(request, session)).undoable(after=after, limit=limit)
    return PeopleChangesResponse(items=[PeopleChangeItem(**_change_item(c)) for c in changes],
                                 next_cursor=changes[-1].change_id if len(changes) == limit else None)


@router.post("/changes/{change_id}/undo", response_model=UndoneResult, dependencies=[Depends(require_editor_of_a_library)])
def undo_people_change(
    change_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> UndoneResult:
    """Undo a change: each face goes back as it was, but for those someone has
    named, or taken a name off, since. 404 unless it's one the list shows
    them; 409 already_undone, or undo_later_first while the person the faces
    went to has since been merged or deleted (details.change_id: that change,
    when they can undo it)."""
    from src.server.repository.people_changes import AlreadyUndoneError, LaterChangeError, PeopleChangeRepository

    try:
        undone = PeopleChangeRepository(session, edited(request, session)).undo(change_id)
    except AlreadyUndoneError:
        raise ConflictError("already_undone", "This was undone already.") from None
    except LaterChangeError as e:
        if e.later is None:
            raise ConflictError("undo_later_first", f"{e.change.into_name} has since been merged or deleted, with "
                                "faces in libraries you don't edit: ask an account admin to undo that first.") from None
        raise ConflictError("undo_later_first", f"Undo the later change first: {e.later}.",
                            {"change_id": e.later.change_id}) from None
    if undone is None:
        raise HTTPException(status_code=404, detail="Change not found")
    return UndoneResult(**_change_item(undone.change), returned=undone.returned, stayed=undone.stayed)


@router.get("/{person_id}", response_model=PersonItem)
def get_person(
    person_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> PersonItem:
    """Get a person by ID."""
    repo = _people(request, session)
    person = _person_or_404(repo, person_id)

    return _person_item(request, session, repo, person)


@router.patch("/{person_id}", response_model=PersonItem, dependencies=[Depends(require_editor_of_a_library)])
def update_person(
    person_id: str,
    body: PersonUpdateRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> PersonItem:
    """Rename a person: their name in every library their faces are in. 403
    faces_in_other_libraries when some of their faces are in libraries the
    caller doesn't edit."""
    if not body.display_name.strip():
        raise HTTPException(status_code=400, detail="display_name must not be empty")

    repo = _people(request, session)
    _person_or_404(repo, person_id)
    _edits_every_face(request, session, repo, [person_id], "rename them")
    person = repo.update_name(person_id, body.display_name.strip())
    if person is None:
        raise HTTPException(status_code=404, detail="Person not found")

    return _person_item(request, session, repo, person)


@router.delete("/{person_id}", response_model=ChangeResult, dependencies=[Depends(require_editor_of_a_library)])
def delete_person(
    person_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ChangeResult:
    """Delete a person and all their face matches; it can be undone
    (change_id; none for a dismissed one, whose deleting undoes the
    dismissal). 403 faces_in_other_libraries when some of their faces are in
    libraries the caller doesn't edit."""
    repo = _people(request, session)
    _person_or_404(repo, person_id)
    _edits_every_face(request, session, repo, [person_id], "delete them")
    if not repo.delete(person_id):
        raise HTTPException(status_code=404, detail="Person not found")
    return ChangeResult(change_id=repo.change_id)


@router.get("/{person_id}/faces", response_model=PersonFacesResponse)
def list_person_faces(
    person_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    after: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> PersonFacesResponse:
    """List faces matched to a person (those the caller sees), cursor-paginated."""
    repo = _people(request, session)
    _person_or_404(repo, person_id)

    items = _face_items(session, repo.get_faces(person_id, after=after, limit=limit))

    next_cursor: str | None = None
    if items and len(items) == limit:
        next_cursor = items[-1].face_id

    return PersonFacesResponse(items=items, next_cursor=next_cursor)


def _face_items(session: Session, faces: list) -> list[PersonFaceItem]:
    """Faces as a person's or a cluster's list shows them, with their clips' path, date and media."""
    from src.server.repository.assets import AssetRepository

    clips = AssetRepository(session).path_date_media(list({f.asset_id for f in faces}))
    items = []
    for f in faces:
        rel, taken, media = clips.get(f.asset_id) or (None, None, None)
        items.append(PersonFaceItem(
            face_id=f.face_id,
            asset_id=f.asset_id,
            bounding_box=f.bounding_box_json,
            detection_confidence=f.detection_confidence,
            rel_path=rel,
            taken_at=taken.isoformat() if taken is not None else None,
            media_type=media,
            frame_ms=f.frame_ms,
            seen_ms=list(f.seen_ms) if f.seen_ms is not None else None,
        ))
    return items


@router.post("/{person_id}/merge", response_model=ChangedPersonItem, dependencies=[Depends(require_editor_of_a_library)])
def merge_person(
    person_id: str,
    body: MergeRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ChangedPersonItem:
    """Merge source person into target (person_id). Source is deleted; it can
    be undone (change_id). 403
    faces_in_other_libraries when some of either's faces are in libraries
    the caller doesn't edit."""
    if body.source_person_id == person_id:
        raise HTTPException(status_code=400, detail="Cannot merge a person into themselves")

    repo = _people(request, session)
    if _person_or_404(repo, person_id).dismissed:
        raise HTTPException(status_code=400, detail="Name the dismissed group first: nobody is merged into one")
    _person_or_404(repo, body.source_person_id)
    _edits_every_face(request, session, repo, [person_id, body.source_person_id], "merge them")
    target = repo.merge(person_id, body.source_person_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Person not found")

    return _changed(request, session, repo, target)


def _changed(request: Request, session: Session, repo, person) -> ChangedPersonItem:
    """The person as they are now, and the change that made them so."""
    return ChangedPersonItem(**_person_item(request, session, repo, person).model_dump(), change_id=repo.change_id)


# ---------- Clusters endpoint (on /v1/faces prefix) ----------

faces_router = APIRouter(prefix="/v1/faces", tags=["faces"])


class ClusterNameRequest(RequestModel):
    # Either display_name (create new person) or person_id (merge into
    # existing). The handler validates exactly one is provided. Both
    # are optional at the schema level so Pydantic doesn't reject
    # merge-only requests before the handler can run.
    display_name: str | None = None
    person_id: str | None = None  # assign to existing person instead of creating new


@faces_router.post("/clusters/{cluster_id}/name", response_model=ChangedPersonItem, status_code=201, dependencies=[Depends(require_editor_of_a_library)])
def name_cluster(
    cluster_id: str,
    body: ClusterNameRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> ChangedPersonItem:
    """Name all faces in a cluster (those in libraries the caller edits).
    Creates a new person or assigns to existing. It can be undone (change_id).

    409 cluster_changed when no cluster has this id any more, or some of its
    faces were named or dismissed since: load the clusters again.
    """
    has_name = body.display_name is not None and body.display_name.strip() != ""
    if not has_name and not body.person_id:
        raise HTTPException(status_code=400, detail="Provide display_name or person_id")

    face_ids = _unassigned_cluster_faces(session, cluster_id, request)
    person_repo = _people(request, session)

    if body.person_id:
        # Assign to existing person
        person = _person_or_404(person_repo, body.person_id)
        # Assign each face (skip already-assigned)
        from src.server.repository.faces import FaceRepository

        already = FaceRepository(session).assigned_among(face_ids)
        if new_face_ids := [fid for fid in face_ids if fid not in already]:
            person_repo.assign_to(body.person_id, new_face_ids)
    else:
        # Create new person with all cluster faces. has_name guarantees
        # display_name is non-None and non-empty here.
        assert body.display_name is not None
        person = person_repo.create(body.display_name.strip(), face_ids=face_ids)

    return _changed(request, session, person_repo, person)


class DismissResult(BaseModel):
    person_id: str
    change_id: str | None = None  # to undo it by


@faces_router.post("/clusters/{cluster_id}/dismiss", response_model=DismissResult, dependencies=[Depends(require_editor_of_a_library)])
def dismiss_cluster(
    cluster_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> DismissResult:
    """Dismiss a cluster by creating a dismissed person.

    All faces are assigned to the dismissed person. Future similar faces
    will be auto-absorbed by the upkeep propagation job, preventing the
    cluster from reforming. It can be undone (change_id).
    409 cluster_changed as for naming.
    """
    from src.server.repository.faces import _mark_clusters_dirty

    face_ids = _unassigned_cluster_faces(session, cluster_id, request)
    person_repo = _people(request, session)
    person = person_repo.create_dismissed(face_ids=face_ids)
    _mark_clusters_dirty(session)
    session.commit()
    return DismissResult(person_id=person.person_id, change_id=person_repo.change_id)


@faces_router.get("/clusters/{cluster_id}/nearest-people", response_model=list[NearestPersonItem])
def nearest_people_for_cluster(
    cluster_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    limit: int = Query(default=5, ge=1, le=20),
) -> list[NearestPersonItem]:
    """Return named people sorted by cosine distance to the cluster centroid.

    Computes the cluster centroid from its face embeddings, then ranks all
    non-dismissed people by distance to that centroid.
    """
    import numpy as np

    from src.server.repository.faces import FaceRepository

    face_ids = find_cluster(session, cluster_id, request).get("face_ids", [])
    if not face_ids:
        return []

    # --- Compute cluster centroid ---
    # Sample up to 100 faces for centroid computation
    vectors = FaceRepository(session).embeddings(face_ids[:100], current_face_model(session))
    if not vectors:
        return []
    return _nearest(_people(request, session), np.array(vectors, dtype=np.float32).mean(axis=0), limit)


@faces_router.get("/{face_id}/nearest-people", response_model=list[NearestPersonItem])
def nearest_people_for_face(
    face_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    limit: int = Query(default=5, ge=1, le=20),
) -> list[NearestPersonItem]:
    """Return named people sorted by cosine distance to a single face's embedding.

    Used by the lightbox face-assignment popover so the dropdown of
    candidate people is ordered by who actually looks most like the
    clicked face — instead of by overall face count, which has no
    bearing on whether they're the right person. The clicked face's
    own embedding is the source vector; people are ranked the same
    way ``nearest_people_for_cluster`` ranks against a cluster
    centroid (1 − cosine similarity, ascending).

    Returns an empty list — not 404 — when the face exists but has no
    embedding, or one from another face model than the account's (mid
    switch: another space than the people's centroids), so the popover
    can still show the alphabetical fallback list without an error path.
    """
    from src.server.repository.faces import FaceRepository

    face = FaceRepository(session).get(face_id)
    if face is None:
        raise HTTPException(status_code=404, detail="Face not found")
    model = current_face_model(session)
    if face.embedding_vector is None or face.embedding_model != model:
        return []

    # The pgvector adapter returns the column as a numpy array via the ORM.
    return _nearest(_people(request, session), face.embedding_vector, limit)


class ClusterFacesResponse(BaseModel):
    items: list[PersonFaceItem]
    total: int
    next_cursor: str | None = None


@faces_router.get("/clusters/{cluster_id}/faces", response_model=ClusterFacesResponse)
def list_cluster_faces(
    cluster_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    after: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> ClusterFacesResponse:
    """List all faces in a cluster (those the caller sees), cursor-paginated.
    409 cluster_changed when no cluster has this id any more."""
    from src.server.repository.faces import FaceRepository

    all_face_ids = find_cluster(session, cluster_id, request).get("face_ids", [])
    total = len(all_face_ids)

    # Apply cursor pagination over the sorted face ID list
    if after:
        try:
            start = all_face_ids.index(after) + 1
        except ValueError:
            start = 0
    else:
        start = 0

    page_ids = all_face_ids[start:start + limit]
    if not page_ids:
        return ClusterFacesResponse(items=[], total=total, next_cursor=None)

    # Load face + asset data
    faces_by_id = FaceRepository(session).get_many(page_ids)
    items = _face_items(session, [faces_by_id[fid] for fid in page_ids if fid in faces_by_id])

    next_cursor = page_ids[-1] if len(page_ids) == limit and start + limit < total else None

    return ClusterFacesResponse(items=items, total=total, next_cursor=next_cursor)


@faces_router.get("/{face_id}/crop", **sends("image/webp"))
def get_face_crop(
    face_id: str,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
):
    """Serve the 128x128 face crop thumbnail. Generates on demand if missing."""
    from fastapi.responses import Response

    from src.server.repository.faces import FaceRepository
    from src.server.storage.store import NotFound, get_store

    faces = FaceRepository(session)
    face = faces.get(face_id)
    if face is None:
        raise HTTPException(status_code=404, detail="Face not found")
    crop_key = face.crop_key

    store = get_store()

    # Generate crop on demand if missing
    if not crop_key or not store.exists(crop_key):
        if face.frame_ms is not None:  # a video's: cut from its frame when found, never from the poster
            raise HTTPException(status_code=404, detail="No crop for this face")
        if not face.bounding_box_json:
            raise HTTPException(status_code=404, detail="No bounding box for this face")
        tenant_id = getattr(request.state, "tenant_id", None)
        if not tenant_id:
            raise HTTPException(status_code=404, detail="No crop available")
        from src.server.repository.assets import AssetRepository
        asset = AssetRepository(session).get_by_id(face.asset_id)
        if not asset or not asset.proxy_key:
            raise HTTPException(status_code=404, detail="No proxy available to generate crop")
        from src.server.api.routers.assets import _generate_face_crops
        _generate_face_crops(tenant_id, asset, [face_id], [{"bounding_box": face.bounding_box_json}], session)
        crop_key = faces.crop_key_of(face_id)  # as it was saved
        if not crop_key:
            raise HTTPException(status_code=404, detail="Crop generation failed")

    try:
        crop = store.read(crop_key)  # a 128 x 128 WebP: read whole
    except NotFound:
        raise HTTPException(status_code=404, detail="Crop file missing") from None

    # A person's face: kept by the browser that asked, never by a cache between (private).
    return Response(crop, media_type="image/webp", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@faces_router.post("/{face_id}/assign", status_code=200, dependencies=[Depends(require_editor)])
def assign_face(
    face_id: str,
    body: FaceAssignRequest,
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> FaceAssigned:
    """Assign a face to a person (existing or new).

    Provide either person_id (existing) or new_person_name (creates new person).
    Returns 409 if face is already assigned.
    """
    from src.server.repository.faces import FaceRepository

    if not body.person_id and not body.new_person_name:
        raise HTTPException(status_code=400, detail="Provide person_id or new_person_name")
    if body.person_id and body.new_person_name:
        raise HTTPException(status_code=400, detail="Provide person_id or new_person_name, not both")

    # Verify face exists
    faces = FaceRepository(session)
    if faces.get(face_id) is None:
        raise HTTPException(status_code=404, detail="Face not found")

    repo = _people(request, session)

    # Check if already assigned
    if existing := faces.assigned_among([face_id]).get(face_id):
        raise ConflictError("face_assigned", "Face already assigned", {"current_person_id": existing})

    if body.new_person_name:
        person = repo.create(body.new_person_name.strip(), face_ids=[face_id])
        return FaceAssigned(person_id=person.person_id, display_name=person.display_name)
    else:
        person = _person_or_404(repo, body.person_id)
        repo.assign_face(face_id, body.person_id, confirmed=True)  # type: ignore[arg-type]
        return FaceAssigned(person_id=person.person_id, display_name=person.display_name)


@faces_router.delete("/{face_id}/assign", status_code=204, dependencies=[Depends(require_editor)])
def unassign_face(
    face_id: str,
    session: Annotated[Session, Depends(get_tenant_session)],
) -> None:
    """Remove a face from its assigned person."""
    from src.server.repository.people import PersonRepository

    repo = PersonRepository(session)
    if not repo.unassign_face(face_id):
        raise HTTPException(status_code=404, detail="Face assignment not found")


# The orders unnamed clusters come in (GET /v1/faces/clusters?sort=), the first the default.
CLUSTER_SORTS = ("size_desc", "size_asc", "newest")
ClusterSort = Literal["size_desc", "size_asc", "newest"]


def order_clusters(clusters: list[dict], sort: str) -> list[dict]:
    """Cached clusters in the order asked: size_desc, largest first (naming
    them makes the most progress); size_asc, smallest first; newest, the one
    with the latest photo first (undated last). Ties go by the cluster's
    first face id, which stays while its faces do, so the order doesn't
    shuffle between loads."""
    def first_face(c: dict) -> str:
        return min(c.get("face_ids") or [""])

    by_face = sorted(clusters, key=first_face)
    if sort == "size_asc":
        return sorted(by_face, key=lambda c: c["size"])
    if sort == "newest":
        dated = sorted((c for c in by_face if c.get("newest")), key=lambda c: c["newest"], reverse=True)
        return dated + [c for c in by_face if not c.get("newest")]
    return sorted(by_face, key=lambda c: -c["size"])


def cluster_id_of(face_ids: list[str]) -> str:
    """A cluster's id: a fingerprint of its face ids, in any order."""
    import hashlib

    return "fc_" + hashlib.sha256("\n".join(sorted(face_ids)).encode()).hexdigest()[:20]


def store_clusters(session: Session) -> dict:
    """Compute every cluster and keep them as the cluster cache, with the
    version they were computed at. The version is read first: a change
    committed while computing makes the cache old at once, never current.

    Run by upkeep (POST /v1/upkeep when the cache is old, and
    /v1/upkeep/recluster), never by a request that reads them."""
    from src.server.repository.faces import FaceRepository, face_clusters_version
    from src.server.repository.system_metadata import SystemMetadataRepository

    version = face_clusters_version(session)
    data = {**FaceRepository(session).cluster_cache(), "version": version}
    SystemMetadataRepository(session).set_value("face_clusters_cache", json.dumps(data))
    return data


def cached_clusters(session: Session) -> dict | None:
    """The cluster cache as last computed, current or not; None when there's none."""
    from src.server.repository.system_metadata import SystemMetadataRepository

    cached = SystemMetadataRepository(session).get_value("face_clusters_cache")
    if not cached:
        return None
    try:
        data = json.loads(cached)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def clusters_current(session: Session, data: dict | None) -> bool:
    """Nothing changed which faces are clustered since the cache was computed."""
    from src.server.repository.faces import face_clusters_version

    return data is not None and data.get("version") == face_clusters_version(session)


def find_cluster(session: Session, cluster_id: str, request: Request | None = None) -> dict:
    """The cached cluster with this id, of the faces the caller sees (when a
    request is given); 409 cluster_changed when there's none, as when none
    of its faces is in a library they can see."""
    for c in (cached_clusters(session) or {}).get("clusters", []):
        if cluster_id_of(c.get("face_ids") or []) == cluster_id:
            if request is None:
                return c
            for shown in in_sight_clusters(session, [c], request):
                return shown
            break
    raise ConflictError("cluster_changed", "This group changed. Reload the groups.", {"cluster_id": cluster_id})


def in_sight_clusters(session: Session, clusters: list[dict], request: Request) -> list[dict]:
    """The clusters as the caller sees them: of their faces in libraries they
    can see, its size, sample and newest photo, and how many are in ones they
    edit (editable); one with none in sight isn't there. The id stays the
    cluster's own (cluster_id_of its every face)."""
    within, editing = seen(request, session), edited(request, session)
    if within is None:
        return [{**c, "editable": c["size"] if editing is None else 0} for c in clusters]
    from src.server.repository.faces import FaceRepository

    ids = [fid for c in clusters for fid in (c.get("face_ids") or [])]
    where = FaceRepository(session).libraries_and_times(ids)
    libraries = set(within)
    out = []
    for c in clusters:
        mine = [fid for fid in c.get("face_ids") or [] if where.get(fid, (None, None))[0] in libraries]
        if not mine:
            continue
        kept = set(mine)
        dates = [where[fid][1] for fid in mine if where[fid][1] is not None]
        out.append({**c, "id": cluster_id_of(c.get("face_ids") or []), "face_ids": mine, "size": len(mine),
                    "editable": sum(where[fid][0] in editing for fid in mine),
                    "faces": [f for f in c.get("faces", []) if f.get("face_id") in kept],
                    "newest": max(dates).isoformat() if dates else None})
    return out


def _unassigned_cluster_faces(session: Session, cluster_id: str, request: Request | None = None) -> list[str]:
    """The cluster's face ids, none named or dismissed since it was computed;
    409 cluster_changed otherwise. The faces are locked first, so of two
    requests for one cluster the second waits and then gets the 409. With a
    request, the faces the caller edits (403 when they see some, edit none)."""
    from src.server.repository.faces import FaceRepository

    face_ids = find_cluster(session, cluster_id, request).get("face_ids") or []
    if request is not None and face_ids and (libraries := edited(request, session)) is not None:
        where = FaceRepository(session).libraries_and_times(face_ids)
        face_ids = [fid for fid in face_ids if where.get(fid, (None, None))[0] in set(libraries)]
        if not face_ids:
            raise HTTPException(status_code=403, detail="Editor access required")
    taken = FaceRepository(session).lock_counting_assigned(face_ids)
    if not face_ids or taken:
        raise ConflictError("cluster_changed", "This group changed. Reload the groups.", {"cluster_id": cluster_id})
    return face_ids


def _without_assigned(session: Session, clusters: list[dict]) -> list[dict]:
    """The clusters none of whose faces were named, dismissed or removed
    since they were computed: a cluster just named doesn't show before upkeep
    computes them again, one whose dismissal was undone shows again, and one
    with a face that's gone (its clip deleted for good, Find faces turned off
    in its library) doesn't show with faces that aren't there."""
    from src.server.repository.faces import FaceRepository

    ids = [fid for c in clusters for fid in (c.get("face_ids") or [])]
    if not ids:
        return clusters
    faces = FaceRepository(session)
    taken = set(faces.assigned_among(ids)) | faces.gone_among(ids)
    if not taken:
        return clusters
    return [c for c in clusters if not taken.intersection(c.get("face_ids") or [])]


@faces_router.get("/clusters", response_model=ClustersResponse)
def get_clusters(
    request: Request,
    session: Annotated[Session, Depends(get_tenant_session)],
    limit: int = Query(default=20, ge=1, le=50),
    faces_per_cluster: int = Query(default=6, ge=1, le=20),
    min_cluster_size: int = Query(default=2, ge=1),
    sort: ClusterSort = "size_desc",
) -> ClustersResponse:
    """Clusters of unassigned faces in the order asked (largest first unless
    asked otherwise; see order_clusters), as upkeep last computed them.
    Reading them computes nothing: computed_at says when, and pending that
    faces changed since (upkeep computes them again within 5 minutes)."""
    data = cached_clusters(session)
    all_clusters = in_sight_clusters(session, _without_assigned(session, (data or {}).get("clusters", [])), request)
    max_size = max((c["size"] for c in all_clusters), default=0)
    shown = order_clusters([c for c in all_clusters if c["size"] >= min_cluster_size], sort)[:limit]
    return ClustersResponse(
        clusters=[
            ClusterItem(cluster_id=c.get("id") or cluster_id_of(c.get("face_ids") or []), size=c["size"],
                        editable=c["editable"], faces=c.get("faces", [])[:faces_per_cluster], newest=c.get("newest"))
            for c in shown
        ],
        truncated=(data or {}).get("truncated", False),
        max_cluster_size=max_size,
        computed_at=(data or {}).get("computed_at"),
        pending=not clusters_current(session, data),
    )
