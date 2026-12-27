#!/usr/bin/env python3
"""Would today's API break an app that's out? (ADR-026 decision 8.)

    python scripts/api_check.py                       # the check: before a push, and on GitHub
    python scripts/api_check.py keep                  # the API gained something: keep it for the next app
    python scripts/api_check.py keep --because "why"  # a break on purpose: written down, then kept
    python scripts/api_check.py keep --out 2027-02-01 # an app goes out: what it relies on can't change now

docs/api/N.json is the API as an app written for number N relies on it (src/server/api/versions.py): one for each app
that's out and still promised, never changed again, and one for the number now, kept up with every change so the next
app is covered too. The comparing is oasdiff's (github.com/oasdiff/oasdiff), an open-source tool that knows what
breaks a program using an API: this script fetches the one version it names, for this computer, checks its sha256,
and keeps it in ~/.cache/lumiverb-dev (LUMIVERB_OASDIFF names another copy).

It compares with main's N.json as well as this checkout's, so a change can't pass by changing what it's compared with.
A break on purpose is a line in docs/api/breaks.md, with why. Exit: 0 fits, 1 doesn't, 2 couldn't check.

What it can't see is in ADR-026: a number that means something else, a route that needs more rights.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import platform
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

REPO = Path(__file__).resolve().parents[1]
KEPT = "docs/api"
BREAKS = f"{KEPT}/breaks.md"

OASDIFF = "1.46.0"
DOWNLOAD = "https://github.com/oasdiff/oasdiff/releases/download"
# The computers Lumiverb runs on: the file for each, and its sha256.
_MAC = ("darwin_all", "a3e21a4d715f4b53ab2cef7cc5c8ec3da5916eefb60c318bf34a829ec0ab05ec")
FILES = {
    ("Darwin", "arm64"): _MAC,
    ("Darwin", "x86_64"): _MAC,
    ("Linux", "x86_64"): ("linux_amd64", "f426537c8798109d096d2b72e63b02bfcc1de03f3b732c215032b872f76b39c9"),
    ("Linux", "aarch64"): ("linux_arm64", "10b4eaab5e1f43021a9963b9087710b0603c430cb14b24c5897568cffce275a9"),
}


class CheckError(Exception):
    """The check couldn't be made: never the same as passing it."""


class Break(NamedTuple):
    where: str  # "GET /v1/people", or "apps"
    what: str

    def __str__(self) -> str:
        return f"`{self.where}`: {self.what}"


# ---------------------------------------------------------------------------
# Today's API, as an app relies on it
# ---------------------------------------------------------------------------

# Said to people, not to an app. "deprecated" goes too: oasdiff lets what's marked so be taken away, and an app that's
# out still uses it.
_PROSE = {"title", "description", "summary", "example", "examples", "deprecated", "operationId", "tags"}
_NAMED = {"properties", "patternProperties", "$defs"}  # name → schema: a field may be called "title"
_LISTS = {"anyOf", "oneOf", "allOf", "prefixItems"}


def describe() -> dict[str, Any]:
    """Every route under /v1 that isn't retired: its parameters, what it takes and what it answers. JSON as it's kept."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from src.server.api import versions
    from src.server.api.main import app
    from src.server.api.routers.query import SORT_COLUMNS
    from src.server.models.filter_registry import capabilities

    return trimmed(app.openapi(), versions.API, {
        # What the description doesn't say, and an app names all the same (names_gone).
        "out": None,
        "filters": {f["prefix"]: sorted(f["enum_values"]) if f.get("enum_values") else None for f in capabilities()},
        "sorts": sorted(SORT_COLUMNS),
    })


def trimmed(whole: dict[str, Any], api: int, names: dict[str, Any]) -> dict[str, Any]:
    paths = {path: kept for path, item in whole["paths"].items() if path.startswith("/v1/")
             if (kept := {m: o for m, op in item.items() if (o := _operation(op)) is not None})}
    return {"openapi": whole["openapi"], "info": {"title": "Lumiverb", "version": str(api)}, "x-lumiverb": names,
            "paths": paths, "components": {"schemas": _used(paths, whole["components"]["schemas"])}}


def _operation(op: dict[str, Any]) -> dict[str, Any] | None:
    answers = {code: {"description": code, **({"content": _content(r["content"])} if r.get("content") else {})}
               for code, r in op["responses"].items() if code.startswith("2")}
    if not answers:  # retired: 410, with what replaced it
        return None
    out: dict[str, Any] = {"responses": answers}
    if op.get("parameters"):
        out["parameters"] = [{"name": p["name"], "in": p["in"], "required": p.get("required", False),
                              "schema": _schema(p["schema"])} for p in op["parameters"]]
    if body := op.get("requestBody"):
        out["requestBody"] = {"required": body.get("required", False), "content": _content(body["content"])}
    return out


def _content(content: dict[str, Any]) -> dict[str, Any]:
    return {kind: {"schema": _schema(c.get("schema", {}))} for kind, c in content.items()}


def _schema(s: Any) -> Any:
    if not isinstance(s, dict):
        return s
    out: dict[str, Any] = {}
    for key, value in s.items():
        if key in _PROSE:
            continue
        if key in _NAMED:
            out[key] = {name: _schema(v) for name, v in value.items()}
        elif key in _LISTS:
            out[key] = [_schema(v) for v in value]
        elif key in ("items", "additionalProperties"):
            out[key] = _schema(value)
        else:
            out[key] = value
    return out


def _refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                yield value.rpartition("/")[2]
            else:
                yield from _refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _refs(value)


def _used(paths: dict[str, Any], schemas: dict[str, Any]) -> dict[str, Any]:
    used: dict[str, Any] = {}
    todo = list(_refs(paths))
    while todo:
        name = todo.pop()
        if name not in used:
            used[name] = _schema(schemas[name])
            todo += _refs(used[name])
    return used


# ---------------------------------------------------------------------------
# What breaks
# ---------------------------------------------------------------------------

# oasdiff's own judgment, but for these.
LEVELS = {
    # An app puts up with a value it doesn't know (ADR-026 decision 7).
    "response-property-enum-value-added": "none",
    "response-mediatype-enum-value-added": "none",
    # A field with a default is described as one that may be missing, and is always sent.
    "response-optional-property-removed": "err",
    # Left out, it means something else than it did (decision 1).
    **{f"request-{what}-default-value-{did}": "err"
       for what in ("parameter", "property", "body") for did in ("added", "changed", "removed")},
}


def broken(kept: dict[str, Any], now: dict[str, Any], tool: Path) -> list[Break]:
    """What an app that relies on `kept` would lose."""
    return [*names_gone(kept, now), *_compared(kept, now, tool)]


def names_gone(kept: dict[str, Any], now: dict[str, Any]) -> list[Break]:
    """Filters, their values and the sorts: words an app sends, which the server refuses when it doesn't know them."""
    had, has = kept["x-lumiverb"], now["x-lumiverb"]
    out = [Break("filters", f"the filter {name} was removed") for name in had["filters"] if name not in has["filters"]]
    for name, values in had["filters"].items():
        if values and name in has["filters"] and (left := has["filters"][name]) is not None:
            out += [Break("filters", f"the filter {name} no longer takes {v}") for v in values if v not in left]
    return out + [Break("sorts", f"sorting by {s} was removed") for s in had["sorts"] if s not in has["sorts"]]


def _named_no_more(api: dict[str, Any]) -> dict[str, Any]:
    """With each part of an anyOf written out: oasdiff tells those apart by their names, which are our classes'. An
    app never sees one, so renaming a class isn't a break. One inside itself stays a name."""
    schemas = api["components"]["schemas"]

    def written(node: Any, inside: frozenset[str], choice: bool = False) -> Any:
        if isinstance(node, list):
            return [written(v, inside) for v in node]
        if not isinstance(node, dict):
            return node
        name = node.get("$ref", "").rpartition("/")[2] if choice else ""
        if name and name not in inside:
            return written(schemas[name], inside | {name})
        return {key: [written(v, inside, choice=True) for v in value] if key in _LISTS and isinstance(value, list)
                else written(value, inside) for key, value in node.items()}

    return written(api, frozenset())


def _compared(kept: dict[str, Any], now: dict[str, Any], tool: Path) -> list[Break]:
    with tempfile.TemporaryDirectory() as folder:
        files = {name: Path(folder, name) for name in ("kept.json", "now.json", "levels.txt")}
        files["kept.json"].write_text(json.dumps(_named_no_more(kept)))
        files["now.json"].write_text(json.dumps(_named_no_more(now)))
        files["levels.txt"].write_text("".join(f"{check} {level}\n" for check, level in LEVELS.items()))
        done = subprocess.run(
            [str(tool), "breaking", "kept.json", "now.json", "--format", "json", "--severity-levels", "levels.txt",
             "--allow-external-refs=false"], cwd=folder, capture_output=True, text=True, check=False)
    if done.returncode:
        raise CheckError(f"oasdiff couldn't compare them: {done.stderr.strip() or done.stdout.strip()}")
    # A warning counts: oasdiff's word for what may break some apps.
    found = json.loads(done.stdout or "[]") or []
    # Its "removed without deprecation": here it couldn't have been removed with it either (_PROSE).
    return sorted({Break(f"{f.get('operation', '')} {f.get('path', '')}".strip() or "the API",
                         f["text"].replace("removed without deprecation", "removed")) for f in found})


# ---------------------------------------------------------------------------
# The tool
# ---------------------------------------------------------------------------

def kept_tool() -> Path:
    """Where oasdiff is, or will be."""
    if own := os.environ.get("LUMIVERB_OASDIFF"):
        return Path(own)
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return cache / "lumiverb-dev" / f"oasdiff-{OASDIFF}" / "oasdiff"


def the_tool() -> Path:
    tool = kept_tool()
    if not tool.exists() and not os.environ.get("LUMIVERB_OASDIFF"):
        _fetch(tool.parent)
    return tool


def _fetch(into: Path) -> None:
    here = (platform.system(), platform.machine())
    if here not in FILES:
        raise CheckError(f"No oasdiff is named here for {' '.join(here)}: get one and name it in LUMIVERB_OASDIFF.")
    kind, sha256 = FILES[here]
    url = f"{DOWNLOAD}/v{OASDIFF}/oasdiff_{OASDIFF}_{kind}.tar.gz"
    print(f"Getting oasdiff {OASDIFF} ({url})", file=sys.stderr)
    try:
        with urllib.request.urlopen(url, timeout=60) as answer:  # noqa: S310 — the address above
            packed = answer.read()
    except OSError as e:
        raise CheckError(f"Couldn't get {url}: {e}") from e
    unpack(packed, sha256, into)


def unpack(packed: bytes, sha256: str, into: Path) -> None:
    if (got := hashlib.sha256(packed).hexdigest()) != sha256:
        raise CheckError(f"What was downloaded isn't oasdiff {OASDIFF}: its sha256 is {got}, not {sha256}.")
    with tarfile.open(fileobj=io.BytesIO(packed), mode="r:gz") as tar:
        program = tar.extractfile("oasdiff")
        assert program is not None
        into.mkdir(parents=True, exist_ok=True)
        part = into / f"oasdiff.{os.getpid()}"
        part.write_bytes(program.read())
    part.chmod(0o755)
    part.replace(into / "oasdiff")


# ---------------------------------------------------------------------------
# What's kept, here and on main
# ---------------------------------------------------------------------------

def _git(*args: str) -> str:
    done = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=False)
    if done.returncode:
        raise CheckError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def kept_here() -> dict[int, dict[str, Any]]:
    return {int(f.stem): json.loads(f.read_text()) for f in sorted((REPO / KEPT).glob("*.json"))}


def kept_at(commit: str) -> dict[int, dict[str, Any]]:
    names = _git("ls-tree", "--name-only", commit, f"{KEPT}/").split()
    return {int(Path(n).stem): json.loads(_git("show", f"{commit}:{n}")) for n in names if n.endswith(".json")}


def mains_commit(against: str | None) -> str:
    """Main, as it was when this branch left it."""
    return _git("rev-parse", "--verify", f"{against}^{{commit}}").strip() if against else \
        _git("merge-base", "HEAD", "origin/main").strip()


def written_down(what: Break, breaks: str) -> bool:
    return any(str(what) in line for line in breaks.splitlines())


class Found(NamedTuple):
    breaks: list[Break]  # not written down
    known: list[Break]  # on purpose: in breaks.md
    wrong: list[str]  # what's kept isn't what it should be


def _out(kept: dict[str, Any] | None) -> str | None:
    """The day an app that relies on it went out; None while nobody has one."""
    return kept["x-lumiverb"]["out"] if kept else None


def check(now: dict[str, Any], here: dict[int, dict[str, Any]], main: dict[int, dict[str, Any]], breaks: str,
          oldest: int, tool: Path) -> Found:
    api = int(now["info"]["version"])
    found, wrong = [], []
    for n, kept in main.items():
        if _out(kept) and n < oldest:
            found.append(Break("apps", f"an app written for {n} is turned away"))
        elif _out(kept) and here.get(n) != kept:
            wrong.append(f"{KEPT}/{n}.json was changed, and that app is out: put it back as it is on main")
    for kept in (*main.values(), *here.values()):
        if int(kept["info"]["version"]) >= oldest:
            found += broken(kept, now, tool)
    found = sorted(set(found))
    left = [b for b in found if not written_down(b, breaks)]
    if not left and not wrong and _bare(here.get(api)) != _bare(now):  # a break is said first: keeping it is its answer
        wrong.append(f"{KEPT}/{api}.json isn't the API as it is now: " + (
            f"the app written for {api} is out, so raise API in src/server/api/versions.py, then run keep"
            if _out(here.get(api)) else "run keep"))
    return Found(left, [b for b in found if b not in left], wrong)


def _bare(kept: dict[str, Any] | None) -> dict[str, Any] | None:
    return kept and {**kept, "x-lumiverb": {**kept["x-lumiverb"], "out": None}}


# ---------------------------------------------------------------------------

def _say(level: str, lines: Iterable[object]) -> None:
    """Each line, and on GitHub as a note on the pull request."""
    for line in lines:
        print(f"  {line}")
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::{level} title=API::{line}")


def _found(against: str | None) -> tuple[Found, dict[str, Any], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    now, here, main = describe(), kept_here(), kept_at(mains_commit(against))
    from src.server.api.versions import OLDEST_API

    return check(now, here, main, (REPO / BREAKS).read_text(), OLDEST_API, the_tool()), now, here, main


def run_check(against: str | None) -> int:
    found, *_ = _found(against)
    if found.known:
        print(f"Breaks an app that relies on the API as it was, on purpose ({BREAKS}):")
        _say("warning", found.known)
    if found.breaks:
        print("This breaks an app that relies on the API as it was:")
        _say("error", found.breaks)
        print('\nAdd beside the old instead of changing it. If it has to break, that\'s for the owner to decide first:\n'
              '  python scripts/api_check.py keep --because "why"')
    _say("error", found.wrong)
    if found.wrong or found.breaks:
        return 1
    print("Nothing else breaks." if found.known else "The API still fits.")
    return 0


def run_keep(because: str | None, out: str | None, today: dt.date) -> int:
    found, now, here, main = _found(None)
    api = int(now["info"]["version"])
    if found.breaks and not because:
        print("This breaks an app that relies on the API as it was:")
        _say("error", found.breaks)
        print('\nSay why, once the owner has decided: keep --because "why"')
        return 1
    if _out(main.get(api)) and _bare(main[api]) != _bare(now):
        print(f"The app written for {api} is out: raise API in src/server/api/versions.py first.")
        return 1
    if found.breaks:
        with (REPO / BREAKS).open("a") as f:
            f.writelines(f"- {today.isoformat()} {b} — {' '.join(because.split())}\n" for b in found.breaks)
        print(f"Written in {BREAKS}: {len(found.breaks)}")
    now["x-lumiverb"]["out"] = out or _out(here.get(api))
    for n, kept in here.items():
        if n != api and not _out(kept):  # nobody has that app: this number's is what's next
            (REPO / KEPT / f"{n}.json").unlink()
    (REPO / KEPT / f"{api}.json").write_text(json.dumps(now, indent=1, sort_keys=True) + "\n")
    print(f"Kept: {KEPT}/{api}.json. If the API gained something an app could want, API goes up by one with it.")
    return 0


def _date(text: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise argparse.ArgumentTypeError("a date like 2027-02-01")
    return dt.date.fromisoformat(text).isoformat()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Would today's API break an app that's out?")
    parser.add_argument("--against", metavar="COMMIT", help="main's commit to compare with (as this branch left it)")
    commands = parser.add_subparsers(dest="command")
    keep = commands.add_parser("keep", help="keep today's API as what the current app relies on")
    keep.add_argument("--because", help="why it breaks an app, written down in breaks.md")
    keep.add_argument("--out", type=_date, metavar="DATE", help="the day an app written for it goes to the App Store")
    args = parser.parse_args(argv)
    try:
        if args.command == "keep":
            return run_keep(args.because, args.out, dt.date.today())
        return run_check(args.against)
    except CheckError as e:
        print(f"Couldn't check: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
