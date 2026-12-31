"""Phone backup (ADR-027): the server admin's settings and phones, and what a phone's key calls. The work is in
src/server/phone_backup/.

A server admin, signed in:
- GET/PUT /v1/phone-backup/settings: which library phones back up into, and how long a half-sent file is kept;
- GET/POST /v1/phone-backup/phones, DELETE /v1/phone-backup/phones/{phone_id}.

A phone, with its key (phones_only):
- GET /v1/phone-backup/me: is it on, and where iOS can send by itself;
- POST /v1/phone-backup/known: how these photos' files are doing;
- POST /v1/phone-backup/files: a file it wants to send, or go on with;
- PATCH /v1/phone-backup/files/{file_id}: the file's next bytes, at Upload-Offset;
- POST /v1/phone-backup/agreed: the hashes of files iOS sent by itself, to be compared.

iOS sending by itself (its background upload; docs: "Uploading asset resources in the background") makes a request of
its own, PUT /v1/phone-backup/file, with the file as its body and what it is in Lumiverb-… headers. When the answer is
104 with an address, it hangs up, asks there how much has arrived (HEAD) and sends the rest (PATCH):
draft-ietf-httpbis-resumable-upload, interop version 6. So the address is a file's, the same as above. That needs
HTTP/1.1 all the way (iOS gives up over HTTP/2), hence a port of its own: lifecycle/network.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import unquote

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime, BaseModel, Field, TypeAdapter, ValidationError, field_validator
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from src.server.api.answers import takes
from src.server.api.client_address import addressed_here
from src.server.api.dependencies import (
    get_tenant_session,
    require_server_admin,
    require_tenant_admin,
    signed_in_only,
)
from src.server.api.devices import phones_only
from src.server.api.errors import ApiError, ConflictError, InvalidChoiceError
from src.server.api.routers.auth import check_password
from src.server.database import get_control_session
from src.server.lifecycle.network import GOES_ON
from src.server.models.request_model import RequestModel
from src.server.phone_backup import finishing, names, own_port, phones, record, settings
from src.server.phone_backup.arriving import Arriving, GapError, TakenOverError, TooBigError
from src.server.phone_backup.landing import AwayError, FullError, Landing
from src.server.repository.control_plane import ApiKeyRepository
from src.shared.path_filter import has_control_character
from src.shared.readers import read_by_server
from src.shared.utils import utcnow

router = APIRouter(prefix="/v1/phone-backup", tags=["phone_backup"])

MOST_AT_ONCE = 500
BIGGEST = 1024**4  # 1 TB: about a day of ProRes 4K
# Read from the network before it's handed to a thread to write.
PIECE = 1024 * 1024
# iOS is given an address to go on from (104) for a file from this size: below it, sending it whole again costs less
# than the round trips.
WORTH_AN_ADDRESS = 16 * 1024 * 1024
DRAFT = "6"
_Session = Annotated[Session, Depends(get_tenant_session)]


def private(request: Request) -> None:
    """A phone's photos and its key never cross a network in the clear: 403 https_needed over plain HTTP, unless
    it's this machine talking to itself. nginx says how a request came."""
    if request.headers.get("x-forwarded-proto") == "http" and not addressed_here(request):
        raise ApiError(403, "https_needed", "Phone backup needs HTTPS: a server admin turns it on in Settings › "
                                            "Network, and the phone then uses the https address.")


# -- The server admin's ------------------------------------------------------------------------------------------------

_ADMINS = [Depends(require_server_admin), Depends(require_tenant_admin)]


class PhoneBackupChange(RequestModel):
    library_id: str | None = Field(default=None, max_length=100)  # None: off
    keep_days: int = Field(default=settings.KEEP_DAYS, ge=1, le=settings.MOST_DAYS)


class PhoneBackup(BaseModel):
    # The library phones back up into; None: phone backup is off.
    library_id: str | None = None
    library_name: str | None = None
    # A file that never all arrived goes this many days after its last byte.
    keep_days: int
    # Why nothing can arrive now (its drive isn't connected, the library is gone), in words; None: it can.
    problem: str | None = None
    # Where this server's own nginx says who can reach it (a Mac's: Settings › Network): False while other devices
    # aren't served HTTPS, which a phone needs. None where it's set up otherwise.
    https: bool | None = None


def _settings(session: Session) -> PhoneBackup:
    chosen = settings.read(session)
    out = PhoneBackup(library_id=chosen.library_id, keep_days=chosen.keep_days, https=own_port.https())
    if chosen.library_id is None:
        return out
    library = settings.library(session, chosen.library_id)
    if library is None:
        out.problem = "The library phones backed up into is gone. Choose another."
        return out
    out.library_name = library["name"]
    try:
        landing = Landing.of(library)
        landing.there()
        landing.room(0)
    except (AwayError, FullError) as exc:
        out.problem = str(exc)
    return out


@router.get("/settings", response_model=PhoneBackup, dependencies=_ADMINS)
def phone_backup_settings(session: _Session) -> PhoneBackup:
    """Which library phones back up into, and how long a half-sent file is kept."""
    return _settings(session)


@router.put("/settings", response_model=PhoneBackup, dependencies=_ADMINS)
def set_phone_backup(body: PhoneBackupChange, session: _Session) -> PhoneBackup:
    """Turn phone backup on, into that library, or off (library_id null). It must be one this server reads and nobody
    sees signed out (422 library_not_for_phones), whose folder Lumiverb can write to (422 cannot_write_there): it makes
    a hidden folder in it, where files arrive. Turning it off, or choosing another library, moves and deletes nothing."""
    if body.library_id is not None:
        library = settings.library(session, body.library_id)
        if library is None or library["status"] != "active":
            raise HTTPException(status_code=404, detail="Library not found")
        if not read_by_server(library):
            raise InvalidChoiceError("library_not_for_phones", "Another computer reads that library's files, so this "
                                                               "server can't add any.")
        if library["is_public"]:
            raise InvalidChoiceError("library_not_for_phones", "That library is public: everything a phone takes "
                                                               "would be too.")
        try:
            Landing.of(library).prepare()
        except AwayError as exc:
            raise InvalidChoiceError("cannot_write_there", str(exc)) from exc
    settings.write(session, settings.Settings(body.library_id, body.keep_days))
    if body.library_id is not None:  # off is upkeep's: another account's phones may back up here
        own_port.want(True)
    return _settings(session)


class NewPhone(RequestModel):
    name: str = Field(min_length=1, max_length=100)
    current_password: str | None = None  # the caller's own: 400 password_needed without it

    @field_validator("name")
    @classmethod
    def _plain(cls, name: str) -> str:
        name = name.strip()
        if not name or has_control_character(name):
            raise ValueError("a name, with no control characters")
        return name


class Phone(BaseModel):
    phone_id: str
    name: str
    registered_at: datetime
    # None once its key is ended (a new password of whoever set it up ends it): it backs up nothing until it's set up again.
    has_key: bool
    last_seen_at: datetime | None = None
    last_sent_at: datetime | None = None
    # Photos and videos: all their files here and the same as the phone's; and those begun that aren't yet.
    safe: int
    unfinished: int
    bytes: int


class PhoneList(BaseModel):
    phones: list[Phone]


class PhoneWithKey(Phone):
    key: str  # shown this once: the phone keeps it


def _phones(session: Session, tenant_id: str) -> dict[str, Phone]:
    with get_control_session() as ctrl:
        keys = ApiKeyRepository(ctrl).device_keys(tenant_id)
    sent = record.counts(session)
    out = {}
    for phone in phones.every(session):
        id_ = phone["phone_id"]
        key, counts = keys.get(id_), sent.get(id_, {})
        out[id_] = Phone(**phone, has_key=key is not None, last_seen_at=key.last_used_at if key else None,
                         last_sent_at=counts.get("last_at"), safe=counts.get("safe", 0),
                         unfinished=counts.get("unfinished", 0), bytes=counts.get("bytes", 0))
    return out


@router.get("/phones", response_model=PhoneList, dependencies=_ADMINS)
def list_phones(request: Request, session: _Session) -> PhoneList:
    """The phones that back up here, by name, and how each is doing."""
    return PhoneList(phones=list(_phones(session, request.state.tenant_id).values()))


@router.post("/phones", response_model=PhoneWithKey, dependencies=[
    *_ADMINS, Depends(signed_in_only("A phone is set up signed in on it, in the Lumiverb app: Settings › Backup.")),
    Depends(private)])
def add_phone(body: NewPhone, request: Request, session: _Session) -> PhoneWithKey:
    """Set up a phone, with the caller's password again (check_password): its key comes back this once. 409
    phone_backup_off until a server admin has chosen a library."""
    if settings.read(session).library_id is None:
        raise _off()
    with get_control_session() as ctrl:
        maker = check_password(request, ctrl, body.current_password, allow_remembered=True).user_id
        phone_id = phones.add(session, body.name, maker, utcnow())
        session.commit()
        _, key = ApiKeyRepository(ctrl).new_device_key(request.state.tenant_id, phone_id, maker, "phone_backup")
    return PhoneWithKey(**_phones(session, request.state.tenant_id)[phone_id].model_dump(), key=key)


@router.delete("/phones/{phone_id}", status_code=204, dependencies=_ADMINS)
def remove_phone(phone_id: str, request: Request, session: _Session) -> None:
    """End the phone's key and forget the phone. What it backed up stays. 404 when there's none."""
    if phones.get(session, phone_id) is None:
        raise HTTPException(status_code=404, detail="Phone not found")
    with get_control_session() as ctrl:  # its key first: without one it does nothing
        ApiKeyRepository(ctrl).end_device_key(request.state.tenant_id, phone_id)
    phones.remove(session, phone_id)
    session.commit()


# -- A phone's -----------------------------------------------------------------------------------------------------------

def _off() -> ApiError:
    return ConflictError("phone_backup_off", "Phone backup is off on this server. A server admin turns it on in "
                                             "Settings › Phone backup.")


def _away(exc: AwayError) -> ApiError:
    return ApiError(503, "library_away", str(exc), headers={"Retry-After": "300"})


def _full(exc: FullError) -> ApiError:
    return ApiError(507, "drive_full", str(exc), headers={"Retry-After": "3600"})


def _library(session: Session) -> dict:
    """The library phones back up into now; 409 phone_backup_off without one."""
    library = settings.library(session, settings.read(session).library_id)
    if library is None:
        raise _off()
    return library


class PhoneBackupHere(BaseModel):
    phone_id: str
    name: str
    # Whether phone backup is on; the library's name.
    on: bool
    library_name: str | None = None
    # The port iOS can send to by itself, over HTTPS on this same host; None: only the open app sends.
    background_port: int | None = None


class PhoneFileSent(RequestModel):
    # The photo's own id on the phone, and which of its files this is.
    photo: str = Field(min_length=1, max_length=200)
    file: Literal["photo", "raw", "video", "audio", "live_video", "adjustments"]
    name: str = Field(min_length=1, max_length=500)  # its name on the phone, with its extension
    size: int = Field(gt=0, le=BIGGEST)
    # When it was taken, with the phone's offset from UTC: the month it's filed under.
    taken_at: AwareDatetime | None = None
    # The file's hash (src/server/phone_backup/hashes.py), once the phone has it.
    sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")

    @field_validator("photo")
    @classmethod
    def _plain(cls, photo: str) -> str:
        if has_control_character(photo):
            raise ValueError("no control characters")
        return photo


class PhoneFile(BaseModel):
    file_id: str
    photo: str
    file: str
    size: int
    # Bytes the server has: send from here.
    received: int
    # sending: it wants the rest. checking: every byte is here, being read back from the disk. kept: at its name.
    state: Literal["sending", "checking", "kept"]
    # The hash of what's on the disk, once kept.
    sha: str | None = None
    # Kept, and the phone has said the same hash. A photo is safe once each of its files is.
    safe: bool


class PhoneFiles(BaseModel):
    files: list[PhoneFile]


def _shown(row: record.Row) -> PhoneFile:
    kept = row["state"] == "kept"
    return PhoneFile(file_id=row["file_id"], photo=row["photo"], file=row["file"], size=row["size"],
                received=row["size"] if row["state"] in record.CHECKING else row["received"],
                state="kept" if kept else "sending" if row["state"] == "arriving" else "checking",
                sha=row["sha"] if kept else None, safe=kept and row["agreed_at"] is not None)


class PhonePhotos(RequestModel):
    photos: list[Annotated[str, Field(max_length=200)]] = Field(max_length=MOST_AT_ONCE)


class PhoneFileHash(RequestModel):
    file_id: str = Field(max_length=40)
    sha: str = Field(pattern=r"^[0-9a-f]{64}$")


class PhoneFileHashes(RequestModel):
    files: list[PhoneFileHash] = Field(max_length=MOST_AT_ONCE)


@router.get("/me", response_model=PhoneBackupHere, dependencies=[Depends(private)])
@phones_only
def me(request: Request, session: _Session) -> PhoneBackupHere:
    """Whether phone backup is on here, and how iOS can send by itself."""
    phone = phones.get(session, request.state.device_id)
    if phone is None:
        raise HTTPException(status_code=404, detail="Phone not found")
    finishing.wake(session, request.state.connection_string)
    library = settings.library(session, settings.read(session).library_id)
    return PhoneBackupHere(phone_id=phone["phone_id"], name=phone["name"], on=library is not None,
              library_name=library["name"] if library else None, background_port=own_port.port())


@router.post("/known", response_model=PhoneFiles, dependencies=[Depends(private)])
@phones_only
def known(body: PhonePhotos, request: Request, session: _Session) -> PhoneFiles:
    """What the server has of these photos' files. One it says nothing of has never been sent."""
    finishing.wake(session, request.state.connection_string)
    return PhoneFiles(files=[_shown(r) for r in record.known(session, request.state.device_id, body.photos)])


@router.post("/files", response_model=PhoneFile, dependencies=[Depends(private)])
@phones_only
def start(body: PhoneFileSent, request: Request, session: _Session) -> PhoneFile:
    """A file the phone wants to send, or go on with: its file_id, and `received`, where to go on from. With its hash
    said, one the library has already isn't sent again ("checking" while that's made sure of). A kept file said to
    have another size or hash is another file: it's sent under a name of its own, and what was kept stays.
    422 kind_not_kept for a kind of file phone backup doesn't take; 409 phone_backup_off; 503 library_away; 507
    drive_full."""
    row = _start(session, request, body)
    if row["state"] in record.CHECKING:
        row = _finish(session, request, row)
    return _shown(row)


def _start(session: Session, request: Request, which: PhoneFileSent) -> record.Row:
    library = _library(session)
    now = utcnow()
    try:
        names.cleaned(which.name)
    except names.NotKeptError:
        raise InvalidChoiceError("kind_not_kept", "Phone backup takes photos and videos, and not this kind of file.") \
            from None
    try:
        landing = Landing.of(library)
        landing.there()
        row, replaced = record.start(
            session, phone_id=request.state.device_id, library_id=library["library_id"], photo=which.photo,
            file=which.file, name=which.name, folder=names.folder(which.taken_at, now), taken_at=which.taken_at,
            size=which.size, sha=which.sha, now=now)
        if row["state"] == "arriving":
            landing.room(row["size"] - row["received"])
    except AwayError as exc:
        raise _away(exc) from exc
    except FullError as exc:
        raise _full(exc) from exc
    session.commit()
    if replaced is not None:
        old = settings.library(session, replaced[0])
        with suppress(AwayError, OSError):  # upkeep's otherwise
            if old is not None:
                Landing.of(old).drop_part(replaced[1])
    return row


def _finish(session: Session, request: Request, row: record.Row) -> record.Row:
    """Checked and named now when it's small, else by itself."""
    if row["size"] <= finishing.WHILE_IT_WAITS:
        finishing.finish(session, row["file_id"])
    else:
        finishing.soon(request.state.connection_string, row["file_id"])
    return _row(session, request, row["file_id"], or_photo=row)


def _row(session: Session, request: Request, file_id: str, *, or_photo: record.Row | None = None) -> record.Row:
    """The phone's file; 404 when it has none by that id. One found damaged starts over under another id: `or_photo`
    finds it by what it is."""
    row = record.get(session, request.state.device_id, file_id)
    if row is None and or_photo is not None:
        found = record.known(session, request.state.device_id, [or_photo["photo"]])
        row = next((r for r in found if r["file"] == or_photo["file"]), None)
    session.rollback()  # no transaction left open while bytes arrive
    if row is None:
        raise HTTPException(status_code=404, detail="File not found")
    return row


@router.post("/agreed", response_model=PhoneFiles, dependencies=[Depends(private)])
@phones_only
def agreed(body: PhoneFileHashes, request: Request, session: _Session) -> PhoneFiles:
    """The phone's own hashes of files iOS sent by itself. The same as what's on the disk: safe. Another: it comes back
    not safe, with the hash that's here; the phone sends the file again (POST files with its hash), and what was kept
    stays."""
    now = utcnow()
    rows = []
    for said in body.files:
        row = record.get(session, request.state.device_id, said.file_id)
        if row is not None:
            record.agree(session, row, said.sha, now)
            rows.append(row)
    session.commit()
    return PhoneFiles(files=[_shown(r) for r in rows])


# -- Bytes ---------------------------------------------------------------------------------------------------------------

def _resumable(row: record.Row, *, complete: bool) -> dict[str, str]:
    at = row["received"] if row["state"] == "arriving" else row["size"]
    return {"Upload-Draft-Interop-Version": DRAFT, "Upload-Offset": str(at),
            "Upload-Complete": "?1" if complete else "?0"}


async def _pieces(request: Request) -> AsyncIterator[bytes]:
    """The body, a piece worth a thread's while at a time."""
    held = bytearray()
    async for data in request.stream():
        held += data
        if len(held) >= PIECE:
            yield bytes(held)
            held.clear()
    if held:
        yield bytes(held)


async def _receive(request: Request, session: Session, row: record.Row, offset: int) -> record.Row:
    """The body into the file, from `offset`; the file as it is then. What came before a cut is counted. The answers
    a sender can do something about: 409 upload_gap (details.received; Upload-Offset), 409 sent_elsewhere, 413."""
    try:
        landing = Landing.of(_library_of(session, row))
        arriving = await run_in_threadpool(Arriving, session, landing, row["file_id"], offset)
    except (GapError, TakenOverError, AwayError, FullError, OSError) as exc:
        raise _refused(session, request, row, exc) from exc
    try:
        try:
            async for piece in _pieces(request):
                await run_in_threadpool(arriving.write, piece)
        except ClientDisconnect:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(arriving.close)
            raise
        whole = await run_in_threadpool(arriving.close)
    except (TooBigError, TakenOverError, AwayError, FullError, OSError) as exc:
        raise _refused(session, request, row, exc) from exc
    finally:
        arriving.drop()
    if whole:
        return await run_in_threadpool(_finish, session, request, row)
    return await run_in_threadpool(_row, session, request, row["file_id"])


def _library_of(session: Session, row: record.Row) -> dict:
    library = settings.library(session, row["library_id"])
    session.rollback()
    if library is None:
        raise HTTPException(status_code=404, detail="File not found")
    return library


def _refused(session: Session, request: Request, row: record.Row, exc: Exception) -> ApiError:
    session.rollback()
    if isinstance(exc, GapError):
        error = ConflictError("upload_gap", str(exc), {"received": exc.received})
        error.headers = {"Upload-Draft-Interop-Version": DRAFT, "Upload-Offset": str(exc.received),
                         "Upload-Complete": "?0"}
        return error
    if isinstance(exc, TakenOverError):
        return ConflictError("sent_elsewhere", "Another request sends this file now, or it has all arrived.")
    if isinstance(exc, TooBigError):
        return ApiError(413, "too_large", f"The file was said to have {row['size']} bytes.")
    if isinstance(exc, FullError):
        return _full(exc)
    return _away(exc if isinstance(exc, AwayError) else AwayError("The library's drive stopped answering."))


_BYTES = takes("application/octet-stream", {"type": "string", "format": "binary"})


@router.patch("/files/{file_id}", response_model=PhoneFile, dependencies=[Depends(private)], **_BYTES)
@phones_only
async def send(file_id: str, request: Request, session: _Session) -> Response:
    """The file's next bytes, the request's body, beginning at the Upload-Offset header. What has arrived when a
    request is cut stays. 409 upload_gap (details.received) when that isn't where the server is. The last ones answer
    201, the file "kept", or "checking" when it's big: `known` says when that's done."""
    offset = request.headers.get("upload-offset", "")
    if not offset.isdecimal():
        raise HTTPException(status_code=400, detail="Upload-Offset says where these bytes begin")
    row = await run_in_threadpool(_row, session, request, file_id)
    if row["state"] == "arriving":
        row = await _receive(request, session, row, int(offset))
    elif int(offset) != row["size"]:
        raise _refused(session, request, row, GapError(row["size"]))
    return _sent(row)


def _sent(row: record.Row) -> Response:
    whole = row["state"] != "arriving"
    return JSONResponse(_shown(row).model_dump(mode="json"), status_code=201 if whole else 200,
                        headers=_resumable(row, complete=whole))


@router.head("/files/{file_id}", dependencies=[Depends(private)])
@phones_only
def how_far(file_id: str, request: Request, session: _Session) -> Response:
    """How much of the file has arrived (Upload-Offset), as iOS asks it. One that has all arrived isn't called
    complete: iOS then sends an empty last piece, and gets the answer that says so."""
    row = _row(session, request, file_id)
    return Response(status_code=204, headers={**_resumable(row, complete=False), "Upload-Length": str(row["size"]),
                                              "Upload-Limit": "min-size=0", "Cache-Control": "no-store"})


class _Address(Response):
    """104 and the address to go on at, for iOS sending by itself. Its request is still pouring in: what's on its way
    is read until it's quiet, since closing on unread bytes loses the answer (nginx: 502), and then this hangs up,
    which is what makes iOS ask at the address. Through nginx a 104 is passed on as the answer. The API's server must
    be httptools (uvicorn's choice when it's there): h11 refuses to send a 104."""

    QUIET_SEC = 0.25
    MOST = 256 * 1024 * 1024

    def __init__(self, where: str) -> None:
        super().__init__(status_code=104, headers={"Location": where, "Upload-Draft-Interop-Version": DRAFT,
                                                   "Content-Length": "0", "Connection": "close"})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
        await send({"type": "http.response.body", "body": b"", "more_body": True})
        got = 0
        with suppress(asyncio.TimeoutError):
            while got < self.MOST:
                message = await asyncio.wait_for(receive(), self.QUIET_SEC)
                if message["type"] != "http.request" or not message.get("more_body"):
                    break
                got += len(message.get("body", b""))
        await send({"type": "http.response.body", "body": b""})


_TAKEN = TypeAdapter(AwareDatetime)


def _said_in_headers(request: Request) -> PhoneFileSent:
    said = {k: request.headers.get(f"lumiverb-{k}") for k in ("photo", "file", "name", "taken", "sha")}
    size = request.headers.get("content-length", "")
    try:
        return PhoneFileSent(photo=unquote(said["photo"] or ""), file=said["file"], name=unquote(said["name"] or ""),
                         size=int(size) if size.isdecimal() else 0, sha=said["sha"],
                         taken_at=_TAKEN.validate_python(said["taken"]) if said["taken"] else None)
    except ValidationError as exc:
        raise ApiError(422, "invalid_request", "What the file is, in Lumiverb-Photo, -File, -Name and -Taken.",
                       {"errors": [str(e["loc"]) for e in exc.errors()]}) from exc


@router.put("/file", response_model=PhoneFile, dependencies=[Depends(private)], **_BYTES)
@phones_only
async def send_whole(request: Request, session: _Session) -> Response:
    """A whole file in one request, as iOS sends one by itself: the body is the file, and headers say what it is
    (Lumiverb-Photo, Lumiverb-File, Lumiverb-Name, both of them percent-encoded, Lumiverb-Taken, and Lumiverb-Sha when
    the phone has it). A big one, on the phones' port and to a client that can go on from an address
    (Upload-Draft-Interop-Version), is answered 104 with one, and arrives there."""
    which = _said_in_headers(request)
    row = await run_in_threadpool(_start, session, request, which)
    goes_on = request.headers.get(GOES_ON) and request.headers.get("upload-draft-interop-version") == DRAFT
    if goes_on and which.size >= WORTH_AN_ADDRESS:
        return _Address(f"/v1/phone-backup/files/{row['file_id']}")
    if row["state"] != "arriving":  # here already: what's sent again is let go
        async for _ in request.stream():
            pass
        return _sent(row)
    # Whole, whatever had arrived: these are the same bytes in the same places.
    await run_in_threadpool(record.rewind, session, row["file_id"])
    return _sent(await _receive(request, session, row, 0))


@router.options("/file", dependencies=[Depends(private)])
@phones_only
def resumable() -> Response:
    """What iOS asks before it sends something big: can this be resumed? Yes, whatever its size."""
    return Response(status_code=200, headers={"Upload-Draft-Interop-Version": DRAFT, "Upload-Limit": "min-size=0",
                                              "Allow": "OPTIONS, PUT"})
