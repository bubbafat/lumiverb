"""The account's AI machines, and each job's model (ADR-016 phase 3).

One list of GPU machines (Robert's call, Oct 8): each is an
OpenAI-compatible endpoint with an optional key, the jobs it does, and how
many requests it takes at once. Each job has one model for the account, and
a machine does a job only if it offers that model, so an artifact is the
same model's whatever machine made it (which machine isn't tracked, like
the encoder). An admin adds a machine by URL and presses Connect, which
lists its models. The worker checks each machine before sending it work and
reports what it found here; Settings shows it. Keys are never shown back:
only an admin (the scheduler's key is one) reads them, to send machines
work. A machine's address is an account admin's too (it can name a host
on the server's own network): anyone else reads its name, jobs and status,
with the address said as its name. Changing a job's model makes its
artifacts stale. An https machine may be added with its certificate's
fingerprint (Lumiverb's AI worker makes its own certificate): every request
to it, Connect's too, takes that certificate and no other
(src/shared/ai_requests.py).

Every tenant has one built-in machine: the worker's own computer, with no
URL or key, doing what the worker does itself (Whisper: transcripts). It
can be renamed, given more at once or turned off, not removed. The server
can't reach it: it offers the models faster-whisper knows, and only the
worker says whether it's online. A faster-whisper model is known by one
name, whatever a server lists it as (src/shared/whisper_models.py).

A model Lumiverb fetches but doesn't own (faces') has a license a server
admin accepts first, once for the server (src/shared/model_licenses.py):
until then no machine is asked for it, the built-in one or any other, so
it's downloaded nowhere.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from src.server.api.dependencies import (
    get_current_user_id,
    get_tenant_session,
    require_editor,
    require_server_admin,
    require_signed_in,
    require_tenant_admin,
    signed_in_only,
)
from src.server.api.errors import (
    ConflictError,
    DecisionRequiredError,
    InvalidChoiceError,
    UpstreamError,
)
from src.server.api.routers.auth import person_confirms
from src.server.models.control_plane import AiMachine, Tenant
from src.server.models.request_model import RequestModel
from src.server.repository.ai_machines import (
    address_for,
    first_vision_machine,
    job_model,
    keeps_key,
    key_for,
    key_of,
    machines,
    set_key,
    unaddressed,
    why_license_waits,
)
from src.server.repository.ai_machines import set_job_model as _store_model
from src.shared.ai_jobs import AI_JOBS, BUILT_IN_JOBS, JOBS
from src.shared.ai_requests import fingerprint_typed
from src.shared.utils import utcnow
from src.shared.vision_endpoint import VisionEndpointError, allowed, check_url, list_models
from src.shared.whisper_models import canonical, canonical_models

router = APIRouter(prefix="/v1/ai", tags=["ai"])


class MachineStatus(BaseModel):
    online: bool
    error: str = ""
    models: list[str] = []
    checked_at: datetime | None = None


class MachineOut(BaseModel):
    machine_id: str
    name: str
    # Its address, for an account admin; None for anyone else (ai_machines.address_for).
    api_url: str | None
    has_key: bool
    # False for a key this install can't read (sealed by another install's: a backup restored elsewhere): it's
    # entered again (src/server/sealing.py).
    key_readable: bool = True
    # The certificate an https machine was added with, its SHA-256 (AB:CD:…): the only one taken from it. "": none.
    fingerprint: str = ""
    jobs: list[str]
    at_once: int
    enabled: bool
    # The worker's own computer: no URL or key; can't be removed.
    built_in: bool = False
    # It shares the GPU the scheduler decodes video on: it gets fewer requests
    # while video is decoded there (the built-in one always does).
    shares_gpu: bool = False
    # The latest check (the worker's, or Connect's when saved); None until there is one.
    status: MachineStatus | None = None


class LicenseLink(BaseModel):
    label: str
    url: str


class LicenseOut(BaseModel):
    """The license of a job's model, when Lumiverb doesn't own it (src/shared/model_licenses.py): shown in full, and
    accepted by a server admin (PUT /v1/ai/jobs/{job}/license) before the model is downloaded or used."""

    model: str
    version: str
    title: str
    text: str
    links: list[LicenseLink] = []
    accepted: bool = False
    accepted_at: datetime | None = None
    # Who accepted it, by email, for a server admin (None for anyone else, or once they're gone).
    accepted_by: str | None = None


class JobOut(BaseModel):
    job: str
    label: str
    model: str
    # Enabled machines doing the job, and how many offered its model when last checked.
    machines: int
    offering: int
    # The models those machines offer, to pick the job's from.
    choices: list[str] = []
    # The built-in machine (the worker's own computer) can do it.
    built_in: bool = False
    # Why its model can't be changed (CLIP's: one model for a library's vectors); None when it can.
    fixed: str | None = None
    # Its model's license, which a server admin accepts first; None for a model without one.
    license: LicenseOut | None = None


class AiSettings(BaseModel):
    machines: list[MachineOut]
    jobs: list[JobOut]


def _clean_jobs(jobs: list[str]) -> list[str]:
    unknown = [j for j in jobs if j not in JOBS]
    if unknown:
        raise ValueError(f"unknown jobs: {', '.join(unknown)} (known: {', '.join(JOBS)})")
    return list(dict.fromkeys(jobs))


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("a machine needs a name")
    return name


class MachineIn(RequestModel):
    name: str = Field(max_length=100)
    api_url: str = Field(min_length=1, max_length=500)
    api_key: str = Field(default="", max_length=500)
    # Its certificate's SHA-256, typed any way (with or without colons, either case); "": none. An https one's only.
    fingerprint: str = Field(default="", max_length=200)
    jobs: list[str] = Field(default_factory=list)
    at_once: int = Field(default=2, ge=1, le=32)
    enabled: bool = True
    shares_gpu: bool = False
    current_password: str | None = None  # the asker's own (auth.py person_confirms)

    _jobs = field_validator("jobs")(_clean_jobs)
    _name = field_validator("name")(_clean_name)


class MachinePatch(RequestModel):
    name: str | None = Field(default=None, max_length=100)
    api_url: str | None = Field(default=None, min_length=1, max_length=500)
    # None: keep the saved key; "": none.
    api_key: str | None = Field(default=None, max_length=500)
    # None: keep the saved one (dropped when the URL is http now); "": none.
    fingerprint: str | None = Field(default=None, max_length=200)
    jobs: list[str] | None = None
    at_once: int | None = Field(default=None, ge=1, le=32)
    enabled: bool | None = None
    shares_gpu: bool | None = None
    current_password: str | None = None  # the asker's own, asked for when its address or certificate changes

    @field_validator("jobs")
    @classmethod
    def _jobs(cls, jobs: list[str] | None) -> list[str] | None:
        return None if jobs is None else _clean_jobs(jobs)

    @field_validator("name")
    @classmethod
    def _name(cls, name: str | None) -> str | None:
        return None if name is None else _clean_name(name)


class ConnectIn(RequestModel):
    api_url: str = Field(min_length=1, max_length=500)
    # None: a saved machine's key (machine_id), when it's that machine's URL (or it over HTTPS); "": none.
    api_key: str | None = Field(default=None, max_length=500)
    # None: a saved machine's certificate (machine_id), for an https URL; "": none.
    fingerprint: str | None = Field(default=None, max_length=200)
    machine_id: str | None = None


class Models(BaseModel):
    models: list[str]


class JobModelIn(RequestModel):
    # "": the job is off.
    model: str = Field(default="", max_length=200)
    # Answers 409 redo_on_change (ADR-018 decision 6): true, what the old model made is remade too, after
    # everything else; false, new files only (it stays as it is until someone remakes it). Left out: asked.
    redo: bool | None = None


class TryIn(RequestModel):
    # The model to try; "": the job's.
    model: str = Field(default="", max_length=200)


class Tried(BaseModel):
    """One request of a Test, as a job's work would make it: what it stands for, what came back."""

    # The producers whose settings it was made with (theirs alike: one request).
    titles: list[str]
    # The reply as it came (its first 4000 characters).
    answer: str = ""
    # What the work would save from it: the description and tags, or the text read; None when nothing could be.
    result: dict | str | None = None
    # Why it wouldn't do, in a sentence: it ran out of room, its answer isn't what was asked for, it failed.
    problem: str = ""
    # Why it ended, as the machine said ("stop", "length"); None when it didn't say.
    finish: str | None = None
    # The tokens it says it used, {"prompt", "answer"}; None when it doesn't say.
    tokens: dict[str, int] | None = None
    # The tokens its answer may use (the producer's max_tokens).
    limit: int = 0
    seconds: float = 0.0


class TryOut(BaseModel):
    machine: str
    model: str
    # What was sent, in words: the same every time, nobody's photo (src/server/ai_sample.py).
    sent: str
    tries: list[Tried]


class StatusIn(RequestModel):
    online: StrictBool
    error: str = Field(default="", max_length=2000)
    models: list[str] = Field(default_factory=list, max_length=1000)


class WorkerMachine(BaseModel):
    machine_id: str
    name: str
    # Its address, for an account admin (the scheduler's key is one); None for an editor.
    api_url: str | None
    # Its key for the scheduler's own key alone; "" for anyone else (write-only).
    api_key: str
    # The certificate an https machine was added with: the only one its requests take ("": any trusted one).
    fingerprint: str = ""
    at_once: int
    # The worker's own computer: it does the job itself.
    built_in: bool
    # It shares the GPU the scheduler decodes video on (the built-in one always does).
    shares_gpu: bool = False


class WorkerJob(BaseModel):
    job: str
    model: str
    machines: list[WorkerMachine]
    # Why no machine may be asked for the model yet: its license isn't accepted on this server. "" when they may.
    waits: str = ""


class LicenseIn(RequestModel):
    # The version of the license accepted, as it was shown.
    accepted: str | None = Field(default=None, max_length=64)


def _url(api_url: str) -> str:
    """The URL, trimmed; 422 invalid_url when it isn't a plain http(s) URL."""
    try:
        return check_url(api_url)
    except VisionEndpointError as e:
        raise InvalidChoiceError("invalid_url", str(e), {"api_url": api_url}) from None


def _pin(api_url: str, fingerprint: str) -> str:
    """A certificate fingerprint as it's kept ("" for none); 422 invalid_fingerprint for one that isn't a SHA-256,
    or one for an address that isn't https (a fingerprint is a certificate's)."""
    if not fingerprint.strip():
        return ""
    try:
        kept = fingerprint_typed(fingerprint)
    except ValueError as e:
        raise InvalidChoiceError("invalid_fingerprint", str(e), {"fingerprint": fingerprint}) from None
    if not api_url.startswith("https://"):
        raise InvalidChoiceError("invalid_fingerprint", "A certificate fingerprint is for an https:// address.",
                                 {"api_url": api_url})
    return kept


def _job_model(tenant: Tenant | None, job: str) -> str:
    return job_model(tenant, job)


def _offers(machine: AiMachine, job: str) -> list[str]:
    """The models a machine offers for a job, by their one names: the built-in
    one, what the scheduler itself runs for it (faster-whisper's sizes, CLIP's);
    any other, what it listed when last checked."""
    return list(AI_JOBS[job].built_in_models) if machine.built_in else list(machine.models)


def _built_in_error(message: str) -> ConflictError:
    return ConflictError("built_in_machine", message, {})


def _machines(ctrl: Session, tenant_id: str) -> list[AiMachine]:
    return machines(ctrl, tenant_id)


def _machine(ctrl: Session, request: Request, machine_id: str) -> AiMachine:
    machine = ctrl.get(AiMachine, machine_id)
    if machine is None or machine.tenant_id != request.state.tenant_id:
        raise HTTPException(status_code=404, detail="Machine not found")
    return machine


def _status(machine: AiMachine, admin: bool) -> MachineStatus | None:
    """Its latest check; why it's offline with its address said as its name for anyone but an account admin."""
    if machine.online is None:
        return None
    error = machine.status_error if admin else unaddressed(machine.status_error, machine.name)
    return MachineStatus(online=machine.online, error=error, models=list(machine.models),
                         checked_at=machine.checked_at)


def _admin(request: Request) -> bool:
    return getattr(request.state, "role", None) == "admin"


def _license(ctrl: Session, model: str, server_admin: bool) -> LicenseOut | None:
    from src.server.repository.control_plane import UserRepository
    from src.server.repository.model_licenses import accepted
    from src.shared.model_licenses import MODEL_LICENSES

    ack = MODEL_LICENSES.get(model)
    if ack is None:
        return None
    yes = accepted(ctrl, model)
    by = UserRepository(ctrl).get_by_id(yes.by) if yes and server_admin else None
    return LicenseOut(model=model, version=ack.version, title=ack.title, text=ack.text,
                      links=[LicenseLink(label=link.label, url=link.url) for link in ack.links],
                      accepted=yes is not None, accepted_at=yes.at if yes else None, accepted_by=by.email if by else None)


def _settings(ctrl: Session, request: Request) -> AiSettings:
    """Settings › AI as the caller may read it: each machine's address an account admin's."""
    tenant_id, admin = request.state.tenant_id, _admin(request)
    tenant = ctrl.get(Tenant, tenant_id)
    machines = _machines(ctrl, tenant_id)
    jobs = []
    for job, label in JOBS.items():
        model = _job_model(tenant, job)
        doing = [m for m in machines if m.enabled and job in m.jobs]
        offering = sum(1 for m in doing if m.online and model and model in _offers(m, job))
        choices = sorted({x for m in doing for x in _offers(m, job)})
        jobs.append(JobOut(job=job, label=label, model=model, machines=len(doing), offering=offering,
                           choices=choices, built_in=job in BUILT_IN_JOBS, fixed=AI_JOBS[job].fixed or None,
                           license=_license(ctrl, model, getattr(request.state, "server_admin", False) is True)))
    return AiSettings(
        machines=[MachineOut(machine_id=m.machine_id, name=m.name, api_url=address_for(m, admin),
                             has_key=bool(m.api_key), key_readable=key_of(m) is not None,
                             fingerprint=m.fingerprint,
                             jobs=list(m.jobs), at_once=m.at_once, enabled=m.enabled, built_in=m.built_in,
                             shares_gpu=m.shares_gpu or m.built_in, status=_status(m, admin))
                  for m in machines],
        jobs=jobs,
    )


def _ask(api_url: str, api_key: str | None, *, fingerprint: str = "",
         said_in_full: bool = False) -> tuple[list[str], str]:
    """(models by their one names, "") when the machine answers; ([], why not) when it can't. fingerprint: the
    certificate it was added with. said_in_full: what went wrong there too (its address, what it answered), which is
    the log's."""
    try:
        return canonical_models(list_models(api_url, api_key or None, fingerprint=fingerprint)), ""
    except VisionEndpointError as e:
        return [], f"{e} {e.detail}" if said_in_full and e.detail else str(e)


def _record(machine: AiMachine, models: list[str], error: str) -> None:
    machine.online = not error
    machine.status_error = error
    machine.models = canonical_models(models)
    machine.checked_at = utcnow()


def _models_or_502(api_url: str, api_key: str | None, request: Request, *, fingerprint: str = "") -> list[str]:
    """The machine's models, or 502 machine_unreachable. Why, in full, only to a server admin: it's the log's,
    which is theirs (Admin › Logs), and said to anyone else it would map the network around the server."""
    models, error = _ask(api_url, api_key, fingerprint=fingerprint,
                         said_in_full=getattr(request.state, "server_admin", False) is True)
    if error:
        raise UpstreamError("machine_unreachable", error, {"api_url": api_url})
    return models


def _check_jobs(tenant: Tenant, jobs: list[str], models: list[str]) -> None:
    """409 model_not_offered when the machine doesn't offer a job's model."""
    for job in jobs:
        model = _job_model(tenant, job)
        if model and model not in models:
            raise ConflictError("model_not_offered",
                                f"It doesn't offer {model}, the model for {JOBS[job].lower()}.",
                                {"job": job, "model": model, "models": models})


def _name_free(ctrl: Session, tenant_id: str, name: str, machine_id: str | None = None) -> None:
    if any(m.name == name and m.machine_id != machine_id for m in _machines(ctrl, tenant_id)):
        raise ConflictError("name_taken", f"There's already a machine called {name}.", {"name": name})


def _control():
    from src.server.database import get_control_session

    return get_control_session()


@router.get("", response_model=AiSettings, dependencies=[Depends(require_signed_in)])
def get_ai(request: Request) -> AiSettings:
    """The machines (never their keys; their addresses an account admin's), what each was last found doing, and
    each job's model."""
    with _control() as ctrl:
        return _settings(ctrl, request)


@router.post("/connect", response_model=Models, dependencies=[Depends(require_tenant_admin)])
def connect(body: ConnectIn, request: Request) -> Models:
    """Ask a machine which models it offers. 502 machine_unreachable when it
    can't say (why is logged, and said to a server admin); 422 invalid_url for
    a URL that isn't plain http(s), invalid_fingerprint for a fingerprint that
    isn't one, or isn't an https URL's."""
    api_url = _url(body.api_url)
    key, fingerprint = body.api_key, body.fingerprint
    if body.machine_id and (key is None or fingerprint is None):
        with _control() as ctrl:
            machine = _machine(ctrl, request, body.machine_id)
            if key is None:
                key = key_of(machine) if keeps_key(machine.api_url, api_url) else None
            if fingerprint is None:
                fingerprint = machine.fingerprint if api_url.startswith("https://") else ""
    return Models(models=_models_or_502(api_url, key, request, fingerprint=_pin(api_url, fingerprint or "")))


@router.post("/machines", response_model=AiSettings, status_code=201, dependencies=[
    Depends(signed_in_only("Adding an AI machine is done signed in, not with an API key: in the web app, Settings › AI.")),
    Depends(require_tenant_admin)])
def add_machine(body: MachineIn, request: Request) -> AiSettings:
    """Add a machine. It's asked for its models: 502 machine_unreachable when
    it can't say, 409 model_not_offered when it lacks a job's model, 409
    name_taken when another machine has the name. It's sent the account's
    pictures from then on, so the asker's own password is asked for first
    (person_confirms), before the machine is."""
    from ulid import ULID

    tenant_id = request.state.tenant_id
    api_url = _url(body.api_url)
    fingerprint = _pin(api_url, body.fingerprint)
    with _control() as ctrl:
        _name_free(ctrl, tenant_id, body.name)
        person_confirms(request, body.current_password)
        models = _models_or_502(api_url, body.api_key, request, fingerprint=fingerprint)
        _check_jobs(ctrl.get(Tenant, tenant_id), body.jobs, models)
        machine = AiMachine(machine_id=f"aim_{ULID()}", tenant_id=tenant_id, name=body.name, api_url=api_url,
                            fingerprint=fingerprint, jobs=body.jobs, at_once=body.at_once, enabled=body.enabled,
                            shares_gpu=body.shares_gpu)
        set_key(machine, body.api_key)
        _record(machine, models, "")
        ctrl.add(machine)
        _commit_named(ctrl, body.name)
        return _settings(ctrl, request)


def _commit_named(ctrl: Session, name: str | None) -> None:
    """Commit; two saves taking one name at once: 409 name_taken, not a 500."""
    try:
        ctrl.commit()
    except IntegrityError:
        ctrl.rollback()
        raise ConflictError("name_taken", f"There's already a machine called {name}.", {"name": name}) from None


@router.patch("/machines/{machine_id}", response_model=AiSettings, dependencies=[Depends(require_tenant_admin)])
def update_machine(machine_id: str, body: MachinePatch, request: Request) -> AiSettings:
    """Change a machine: only the fields sent. When where it is, its key,
    certificate or jobs change, or it's turned back on, it's asked again (502,
    409 as when added). Turning off the last machine doing a job, or taking the
    job from it, just does it (Robert, Oct 9: never ask): the job's work waits,
    and Settings → Processing says why. Another address or certificate sends
    the account's pictures somewhere else: the asker's own password is asked
    for first (person_confirms)."""
    tenant_id = request.state.tenant_id
    with _control() as ctrl:
        machine = _machine(ctrl, request, machine_id)
        if machine.built_in:
            if body.api_url is not None or body.api_key is not None or body.fingerprint is not None:
                raise _built_in_error("The built-in machine is the worker's own computer: it has no URL or key.")
            if body.jobs is not None and set(body.jobs) - BUILT_IN_JOBS:
                can = " and ".join(JOBS[j].lower() for j in JOBS if j in BUILT_IN_JOBS)
                raise _built_in_error(f"The built-in machine only does {can}: the rest need a server.")
        was = (machine.api_url, key_of(machine), machine.fingerprint, set(machine.jobs), machine.enabled)
        if body.name is not None:
            _name_free(ctrl, tenant_id, body.name, machine_id)
            machine.name = body.name
        if body.api_url is not None and _url(body.api_url) != machine.api_url:
            url = _url(body.api_url)
            if not keeps_key(machine.api_url, url):
                machine.api_key = ""  # a key never goes along to another host unless given again
            machine.api_url = url
        if body.fingerprint is not None:
            machine.fingerprint = _pin(machine.api_url, body.fingerprint)
        elif not machine.api_url.startswith("https://"):
            machine.fingerprint = ""  # at an http address now: a certificate is only ever an https machine's
        if body.api_key is not None:
            set_key(machine, body.api_key)
        if body.jobs is not None:
            machine.jobs = body.jobs
        if body.at_once is not None:
            machine.at_once = body.at_once
        if body.enabled is not None:
            machine.enabled = body.enabled
        if body.shares_gpu is not None and not machine.built_in:
            machine.shares_gpu = body.shares_gpu
        # Asked again only for what needs it: where it is, its key or its
        # certificate changed, a job it hadn't, or turned back on. A rename or
        # a new limit doesn't.
        moved = (machine.api_url, key_of(machine), machine.fingerprint) != was[:3]
        if (machine.api_url, machine.fingerprint) != (was[0], was[2]):
            person_confirms(request, body.current_password,
                            "Changing an AI machine's address or certificate is done signed in, not with an API key: "
                            "in the web app, Settings › AI.")
        if machine.built_in:
            # Nothing to ask: the worker checks it. A new job's model must be one it knows.
            for added in sorted(set(machine.jobs) - was[3]):
                _check_jobs(ctrl.get(Tenant, tenant_id), [added], list(AI_JOBS[added].built_in_models))
        elif machine.enabled and (moved or set(machine.jobs) - was[3] or not was[4]):
            models = _models_or_502(machine.api_url, key_of(machine), request, fingerprint=machine.fingerprint)
            _check_jobs(ctrl.get(Tenant, tenant_id), machine.jobs, models)
            _record(machine, models, "")
        ctrl.add(machine)
        _commit_named(ctrl, body.name)
        return _settings(ctrl, request)


@router.delete("/machines/{machine_id}", response_model=AiSettings, dependencies=[Depends(require_tenant_admin)])
def remove_machine(machine_id: str, request: Request) -> AiSettings:
    """Remove a machine (the last doing a job too: its work waits). The
    built-in one can't be removed (409 built_in_machine): it can be turned off."""
    with _control() as ctrl:
        machine = _machine(ctrl, request, machine_id)
        if machine.built_in:
            raise _built_in_error("The built-in machine can't be removed: turn it off instead.")
        ctrl.delete(machine)
        ctrl.commit()
        return _settings(ctrl, request)


# How long a Test waits for each answer: its requests go out at once.
TRY_WAIT_SEC = 45.0
SAID_UP_TO = 4000


def _try_one(machine: AiMachine, model: str, artifacts: list[str], settings: dict, *, said_in_full: bool) -> Tried:
    """One request to the machine with these producers' settings, the sample picture or scenes, as their work would
    make it (OpenAICompatibleCaptionProvider.tried)."""
    import time

    import requests

    from src.processing.workers.captions.openai_caption import OpenAICompatibleCaptionProvider
    from src.producers.names import TEXT
    from src.server import ai_sample
    from src.shared import ai_requests
    from src.shared.producers import PRODUCERS
    from src.shared.vision_endpoint import (
        NOT_ITS_CERTIFICATE,
        UNTRUSTED,
        answer_said,
        failed,
        untrusted,
    )

    titles = [PRODUCERS[a].title for a in artifacts]
    what = "read" if TEXT in artifacts else "describe" if "max_edge" in settings else "describe_text"
    provider = OpenAICompatibleCaptionProvider(machine.api_url, model, key_of(machine) or None, settings=settings,
                                               ocr_settings=settings, fingerprint=machine.fingerprint)
    started = time.monotonic()
    try:
        got = provider.tried(what, image=ai_sample.picture(), text=ai_sample.SCENES, timeout=TRY_WAIT_SEC)
    except requests.Timeout:
        return Tried(titles=titles, problem=f"No answer within {TRY_WAIT_SEC:.0f} seconds.",
                     limit=int(settings["max_tokens"]), seconds=round(time.monotonic() - started, 1))
    except (ai_requests.Redirected, ai_requests.AddressRefused, ai_requests.NotItsCertificate) as e:
        # Followed nowhere, as the work's requests aren't (where it pointed is the log's); nothing sent to an address
        # that isn't allowed, or a certificate that isn't the machine's.
        problem = ("It answered with a redirect, which Lumiverb doesn't follow."
                   if isinstance(e, ai_requests.Redirected)
                   else f"{NOT_ITS_CERTIFICATE} Nothing was sent to it."
                   if isinstance(e, ai_requests.NotItsCertificate) else "That address isn't allowed.")
        return Tried(titles=titles, problem=problem, limit=int(settings["max_tokens"]),
                     seconds=round(time.monotonic() - started, 1))
    except requests.exceptions.SSLError as e:
        # An https machine without its fingerprint whose certificate no trusted authority signed: said as Connect says
        # it; any other TLS failure, as any request's that got no answer.
        return Tried(titles=titles, problem=UNTRUSTED if untrusted(e) else "Couldn't get an answer" + (
                         f": {failed(e)}." if said_in_full else "."),
                     limit=int(settings["max_tokens"]), seconds=round(time.monotonic() - started, 1))
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else 0
        why = answer_said(e.response) if said_in_full and e.response is not None else ""
        return Tried(titles=titles, problem=f"It answered HTTP {status}" + (f": {why}" if why else "."),
                     limit=int(settings["max_tokens"]), seconds=round(time.monotonic() - started, 1))
    except (requests.RequestException, ValueError, KeyError) as e:  # unreachable, or an answer that isn't JSON
        return Tried(titles=titles, problem="Couldn't get an answer" + (f": {failed(e)}." if said_in_full and
                                                                        isinstance(e, requests.RequestException)
                                                                        else "."),
                     limit=int(settings["max_tokens"]), seconds=round(time.monotonic() - started, 1))
    return Tried(titles=titles, answer=got["reply"][:SAID_UP_TO], result=got["result"], problem=got["problem"],
                 finish=got["finish"], tokens=got["tokens"], limit=got["limit"],
                 seconds=round(time.monotonic() - started, 1))


@router.post("/machines/{machine_id}/try", response_model=TryOut, dependencies=[Depends(require_tenant_admin)])
def try_machine(machine_id: str, body: TryIn, request: Request,
                session: Annotated[Session, Depends(get_tenant_session)]) -> TryOut:
    """Try a machine before it gets the work (the demo server, 10-21: a thinking model spent the 500 tokens of
    scene descriptions before answering, and a temperature refused showed only once the batch ran). It's sent what
    descriptions & text's work sends, with this account's settings and the job's model (or the one given): a
    picture Lumiverb draws, nobody's photo, and a video's scenes; one request for each producer's settings,
    all at once. Each comes back with its answer, what the work would save from it, the tokens it used of its
    room, how long it took, and why it wouldn't do. 409 no_model when there's no model to try; 409
    built_in_machine for the built-in one, which does transcripts. A failed request's own words are said to a
    server admin, as Connect's are."""
    import json
    from concurrent.futures import ThreadPoolExecutor

    from src.server.repository import lineage

    with _control() as ctrl:
        machine = _machine(ctrl, request, machine_id)
        tenant = ctrl.get(Tenant, request.state.tenant_id)
        ctrl.expunge(machine)
    if machine.built_in:
        raise _built_in_error("The built-in machine does transcripts: there's nothing to try on it here.")
    model = body.model.strip() or _job_model(tenant, "vision")
    if not model:
        raise ConflictError("no_model", "Choose a model for descriptions & text first, under Models.",
                            {"job": "vision"})
    try:
        allowed(machine.api_url)
    except VisionEndpointError as e:
        raise UpstreamError("machine_unreachable", str(e), {"api_url": machine.api_url}) from None
    # One request for each producer's settings: those alike share it.
    alike: dict[str, tuple[list[str], dict]] = {}
    for artifact in lineage.JOB_ARTIFACTS.get("vision", ()):
        settings = lineage.desired(session, artifact, {"vision": model})["settings"]
        alike.setdefault(json.dumps(settings, sort_keys=True), ([], settings))[0].append(artifact)
    full = getattr(request.state, "server_admin", False) is True
    with ThreadPoolExecutor(max_workers=max(1, len(alike))) as pool:
        tries = list(pool.map(lambda group: _try_one(machine, model, *group, said_in_full=full), alike.values()))
    from src.server import ai_sample

    return TryOut(machine=machine.name, model=model, tries=tries,
                  sent=f"a picture Lumiverb draws (a red house on a hill, and a sign reading {ai_sample.SIGN}), "
                       "and a video's three scenes")


def _ask_before_redoing(session: Session, tenant: Tenant | None, job: str, model: str,
                        redo: bool | None) -> list[str]:
    """What a new model leaves made another way than now, which the change
    asks about (ADR-018 decision 6): 409 redo_on_change, with how many clips
    of each kind (question "remake"), until the request says (redo). Returns
    the producers that have some. Turning a job off remakes nothing."""
    from src.server.repository import lineage
    from src.server.repository.ai_machines import job_models
    from src.shared.producers import PRODUCERS

    if not model:
        return []
    now = job_models(tenant)
    then = {**now, job: model}
    changed = [a for a in lineage.JOB_ARTIFACTS.get(job, ())
               if lineage.redoable(a)
               and lineage.desired(session, a, then)["settings_hash"] != lineage.desired(session, a, now)["settings_hash"]]
    made = {a: n for a in changed if (n := lineage.would_redo(session, a, lineage.desired(session, a, then)))}
    if not made or redo is not None:
        return list(made)
    clips = sum(made.values())
    held = lineage.pauses(session).work
    kinds = [{"artifact": a, "title": PRODUCERS[a].title, "clips": n, "paused": a in held} for a, n in made.items()]
    what = ", ".join(f"{k['title'].lower()} ({k['clips']:,})" for k in kinds)
    paused = [k["title"] for k in kinds if k["paused"]]
    raise DecisionRequiredError(
        "redo_on_change",
        f"{clips:,} clip{'' if clips == 1 else 's'} {'was' if clips == 1 else 'were'} made with the old model: "
        f"{what}. New files only with {model}, and they stay as they are until you remake them; or remake them "
        "too, after everything else: until that's done, results mix the old model and the new."
        + (f" Paused, so not made until it's resumed: {', '.join(paused)}." if paused else ""),
        {"job": job, "model": model, "clips": clips, "question": "remake", "artifacts": kinds},
    )


@router.put("/jobs/{job}", response_model=AiSettings, dependencies=[Depends(require_tenant_admin)])
def set_job_model(job: str, body: JobModelIn, request: Request,
                  session: Annotated[Session, Depends(get_tenant_session)],
                  user_id: Annotated[str, Depends(get_current_user_id)]) -> AiSettings:
    """Set a job's model; "" turns the job off. Every enabled machine doing
    the job is asked (what it says is its status): 409 model_not_offered,
    with each machine's models or why it couldn't say, when none offers it.
    The built-in machine isn't asked: it offers what faster-whisper knows.
    A faster-whisper model is kept by its one name ("small", not its repo).
    A new model asks what becomes of what the old one made (ADR-018
    decision 6): 409 redo_on_change with the count, unless redo says. true
    remakes it too, after everything else (the producers' redo resumed if an
    admin had stopped it); false is new files only, their redo stopped by
    this person (lineage.keep_made) until someone remakes them."""
    if job not in JOBS:
        raise HTTPException(status_code=404, detail="Unknown job")
    tenant_id = request.state.tenant_id
    model = canonical(body.model.strip())
    with _control() as ctrl:
        tenant = ctrl.get(Tenant, tenant_id)
        if AI_JOBS[job].fixed and model != _job_model(tenant, job):
            raise ConflictError("model_fixed", f"{JOBS[job]}: {AI_JOBS[job].fixed}",
                                {"job": job, "model": _job_model(tenant, job)})
        if model:
            asked = []
            for machine in _machines(ctrl, tenant_id):
                if machine.enabled and job in machine.jobs:
                    if machine.built_in:
                        models, error = list(AI_JOBS[job].built_in_models), ""
                    else:
                        models, error = _ask(machine.api_url, key_of(machine), fingerprint=machine.fingerprint)
                        _record(machine, models, error)
                        ctrl.add(machine)
                    asked.append({"machine_id": machine.machine_id, "name": machine.name, "models": models,
                                  "error": error})
            ctrl.commit()
            if not any(model in a["models"] for a in asked):
                raise ConflictError("model_not_offered",
                                    f"No machine doing {JOBS[job].lower()} offers {model}.",
                                    {"job": job, "model": model, "machines": asked})
        changing = model != _job_model(tenant, job)
        made = _ask_before_redoing(session, tenant, job, model, body.redo) if changing else []
        _store_model(tenant, job, model)
        ctrl.add(tenant)
        ctrl.commit()
        if changing:
            from src.server.repository import lineage

            if made and body.redo is False:  # new files only: what the old model made stays
                lineage.keep_made(session, made, by=user_id)
            else:  # the newest ask wins: a stopped redo goes on with the new model
                lineage.resume(session, lineage.JOB_ARTIFACTS.get(job, ()), lineage.REDO)
            session.commit()
        return _settings(ctrl, request)


@router.put("/jobs/{job}/license", response_model=AiSettings, dependencies=[Depends(require_server_admin)])
def accept_license(job: str, body: LicenseIn, request: Request,
                   user_id: Annotated[str, Depends(get_current_user_id)]) -> AiSettings:
    """Accept the license of the job's model for this whole server: every account, and every machine doing the job.
    409 acknowledgment_required with its text and version (details) unless accepted is that version. Kept for good,
    with who and when; accepted already, nothing changes. The job's work starts at the scheduler's next check of its
    machines (within a minute), and the model is downloaded then. 404 for a job whose model has none to accept."""
    from src.server.repository.model_licenses import accept
    from src.shared.model_licenses import MODEL_LICENSES

    with _control() as ctrl:
        model = _job_model(ctrl.get(Tenant, request.state.tenant_id), job)
        ack = MODEL_LICENSES.get(model)
        if ack is None:
            raise HTTPException(status_code=404, detail="That job has no license to accept")
        if body.accepted != ack.version:
            raise DecisionRequiredError(
                "acknowledgment_required",
                f"{JOBS[job]} ask you to read and accept {ack.title} first; then send accepted: \"{ack.version}\".",
                {"job": job, "model": model, "version": ack.version, "title": ack.title, "text": ack.text,
                 "links": [{"label": link.label, "url": link.url} for link in ack.links]})
        accept(ctrl, model, version=ack.version, by=user_id, now=utcnow())
        ctrl.commit()
        return _settings(ctrl, request)


@router.get("/jobs/{job}", response_model=WorkerJob, dependencies=[Depends(require_editor)])
def job_machines(job: str, request: Request) -> WorkerJob:
    """For the scheduler: a job's model and the enabled machines doing it, in
    order (built_in: it does it itself), with their keys for the scheduler's
    own key alone (write-only otherwise) and their addresses for an account
    admin's (the scheduler's is one). It checks each before sending it work, and
    sends none while waits says why not (the model's license isn't accepted)."""
    if job not in JOBS:
        raise HTTPException(status_code=404, detail="Unknown job")
    tenant_id = request.state.tenant_id
    scheduler, admin = getattr(request.state, "scheduler", False), _admin(request)
    with _control() as ctrl:
        model = _job_model(ctrl.get(Tenant, tenant_id), job)
        return WorkerJob(job=job, model=model, waits=why_license_waits(ctrl, job, model), machines=[
            WorkerMachine(machine_id=m.machine_id, name=m.name, api_url=address_for(m, admin),
                          api_key=key_for(m, scheduler), fingerprint=m.fingerprint,
                          at_once=m.at_once, built_in=m.built_in, shares_gpu=m.shares_gpu or m.built_in)
            for m in _machines(ctrl, tenant_id) if m.enabled and job in m.jobs])


@router.post("/machines/{machine_id}/status", status_code=204, dependencies=[Depends(require_tenant_admin)])
def report_status(machine_id: str, body: StatusIn, request: Request) -> Response:
    """The worker's check of a machine: online with its models, or why not.
    Not a failure of any clip."""
    with _control() as ctrl:
        machine = _machine(ctrl, request, machine_id)
        _record(machine, body.models, "" if body.online else (body.error or "Offline."))
        ctrl.add(machine)
        ctrl.commit()
    return Response(status_code=204)


__all__ = ["router", "first_vision_machine"]
