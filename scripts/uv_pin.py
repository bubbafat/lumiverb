#!/usr/bin/env python3
"""Lumiverb's own uv, which Linux installs run (scripts/install-uv.sh): the version in scripts/uv-version and the
sha256 of its two downloads in scripts/uv-sha256.txt. The pin decides Python too: an install runs the newest patch
release of .python-version's 3.N that this uv offers (python_patch, in deploy-api.sh and update-api.sh), and a new
one rebuilds the venv. So moving the pin is how a Linux install gets Python's fixes.

    uv_pin.py check          # what the monthly check runs (.github/workflows/uv-pin.yml)
    uv_pin.py bump 0.13.17   # move the pin (needs gh, signed in: brew install gh)

`check` fails when a release newer than the pin has been out for more than two weeks, so the pin moves about once a
month, or when a sha256 isn't the one uv's release lists. `bump` downloads that version's two files, checks with
`gh attestation verify` that uv's own release workflow built them on GitHub's machines, from the commit uv's tag for
that version names, and writes the version and their sha256.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PIN_FILE = REPO / "scripts" / "uv-version"
SUMS_FILE = REPO / "scripts" / "uv-sha256.txt"
DOWNLOAD = "https://github.com/astral-sh/uv/releases/download"
RELEASES = "https://api.github.com/repos/astral-sh/uv/releases?per_page=100"
GIT = "https://api.github.com/repos/astral-sh/uv/git"  # its tags: which commit each version is
COMMIT = re.compile(r"[0-9a-f]{40}")
SIGNER = "astral-sh/uv/.github/workflows/release.yml"
# uv's releases are built from main (the workflow is started there, given the tag): not from the tag, nor a branch.
SOURCE_REF = "refs/heads/main"
BUILT_BY = f"https://github.com/{SIGNER}@{SOURCE_REF}"
TARGETS = ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu")  # install-uv.sh's, for x86_64 and aarch64
# install-uv.sh's: no leading zeros, nothing else in the file.
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
DUE_AFTER = dt.timedelta(days=14)  # a newer release out this long is due: with the monthly check, about a month
SETTLED = dt.timedelta(days=7)  # what a bump is pointed at: the newest release out a week, past its first fixes

Fetch = Callable[[str], bytes]
Verify = Callable[[Path, str], str]  # a download, and the commit it must be built from


class PinError(ValueError):
    pass


def parse_version(text: str) -> tuple[int, int, int]:
    match = VERSION.fullmatch(text)
    if not match:
        raise PinError(f"Not a uv version like 0.13.17: {text!r}")
    major, minor, patch = (int(g) for g in match.groups())
    return major, minor, patch


def read_pin(path: Path = PIN_FILE) -> str:
    # As install-uv.sh reads it: $(...) drops each newline at the end, nothing else (read_text would make \r\n one).
    pin = path.read_bytes().decode().rstrip("\n")
    parse_version(pin)
    return pin


def file_name(target: str) -> str:
    return f"uv-{target}.tar.gz"


def sums_text(version: str, sums: dict[str, str]) -> str:
    """uv-sha256.txt: one line per download, its path under the releases' download address (VERSION/FILE), in
    TARGETS' order. The version is in each line, so a pin moved by hand finds no sha256 for its files."""
    return "".join(f"{sums[target]}  {version}/{file_name(target)}\n" for target in TARGETS)


def listed_sha256(version: str, target: str, fetch: Fetch) -> str:
    """The sha256 uv's release lists for one download (its FILE.sha256: "SHA256  FILE")."""
    name = file_name(target)
    parts = fetch(f"{DOWNLOAD}/{version}/{name}.sha256").decode().split()
    if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]) or parts[1].lstrip("*") != name:
        raise PinError(f"uv {version}'s {name}.sha256 isn't a sha256 and that file's name")
    return parts[0]


def github_api(url: str) -> bool:
    """Whether `url` is GitHub's API, the one place the token goes: https, its host, its port."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.hostname == "api.github.com" and parts.port in (None, 443)


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another https:// address, as install-uv.sh's curl does, and never takes the token
    along: GitHub's downloads redirect to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, f"refused a redirect away from https: {newurl}", headers, fp)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not github_api(newurl):
            new.remove_header("Authorization")
        return new


OPENER = urllib.request.build_opener(HttpsOnly)  # in place of the redirect handler that follows any address


def fetch_url(url: str, tries: int = 2, wait: float = 10.0) -> bytes:
    """`url`'s body. A network failure or a server's error is tried once more, so a moment's trouble at GitHub doesn't
    turn the monthly check red; a page that isn't there isn't. The workflow's token (GITHUB_TOKEN), when there is
    one, goes only to GitHub's API, whose limit for a machine without one is low."""
    headers = {"User-Agent": "lumiverb-uv-pin"}
    token = os.environ.get("GITHUB_TOKEN", "")
    if token and github_api(url):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(1, tries + 1):
        try:
            with OPENER.open(request, timeout=60) as response:  # https only: the constants above, and HttpsOnly
                return response.read()
        except urllib.error.HTTPError as exc:
            if attempt == tries or (exc.code < 500 and exc.code != 429):
                raise
        except OSError:  # no answer, a reset, a timeout
            if attempt == tries:
                raise
        time.sleep(wait)
    raise AssertionError("unreachable")


def releases(fetch: Fetch) -> list[tuple[tuple[int, int, int], dt.datetime]]:
    """uv's releases GitHub lists first (the newest 100), as (version, when published); drafts and prereleases
    aren't releases."""
    found = []
    for release in json.loads(fetch(RELEASES)):
        if release.get("draft") or release.get("prerelease"):
            continue
        try:
            version = parse_version(str(release.get("tag_name", "")))
            published = dt.datetime.fromisoformat(str(release.get("published_at", "")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if published.tzinfo is None:  # GitHub's always say UTC: one that doesn't can't be compared with now
            continue
        found.append((version, published))
    return found


def text(version: tuple[int, int, int]) -> str:
    return ".".join(map(str, version))


def check(fetch: Fetch, now: dt.datetime, pin_file: Path = PIN_FILE,
          sums_file: Path = SUMS_FILE) -> tuple[list[str], list[str]]:
    """What holds and what doesn't, for the pinned version."""
    pin = read_pin(pin_file)
    version = parse_version(pin)
    good, bad = [], []

    listed = sums_text(pin, {target: listed_sha256(pin, target, fetch) for target in TARGETS})
    if sums_file.read_bytes() == listed.encode():  # as install-uv.sh reads it: read_text would make \r\n one
        good.append(f"scripts/uv-sha256.txt is what uv's release lists for {pin}")
    else:
        bad.append(f"scripts/uv-sha256.txt isn't what uv's release lists for {pin}: scripts/uv_pin.py bump {pin} "
                   "writes it")

    found = releases(fetch)
    settled = max((v for v, at in found if now - at >= SETTLED), default=None)
    move = f"scripts/uv_pin.py bump {text(settled)}" if settled and settled > version else "move the pin"
    due = [(v, at) for v, at in found if v > version and now - at > DUE_AFTER]
    if version not in {v for v, _ in found}:
        # An empty list, or one whose form changed, would otherwise read as "nothing newer". A pin older than the
        # newest 100 releases is far behind.
        bad.append(f"uv {pin} isn't among the newest releases GitHub lists for uv: {move}")
    elif due:
        newest, at = max(due)
        bad.append(f"uv {text(newest)} has been out since {at.date().isoformat()}, more than two weeks: {move}")
    else:
        newest = max(v for v, _ in found)
        good.append(f"No release newer than {pin} has been out two weeks"
                    + (f" (the newest is {text(newest)})" if newest > version else ""))
    return good, bad


def tag_commit(version: str, fetch: Fetch) -> str:
    """The commit uv's tag `version` names, through an annotated tag if it's one."""
    url = f"{GIT}/ref/tags/{version}"
    for _ in range(3):
        try:
            found = json.loads(fetch(url))["object"]
            kind, sha = found["type"], found["sha"]
        except (ValueError, KeyError, TypeError):
            break
        if not isinstance(sha, str) or not COMMIT.fullmatch(sha):
            break
        if kind == "commit":
            return sha
        if kind != "tag":
            break
        url = f"{GIT}/tags/{sha}"
    raise PinError(f"GitHub didn't say which commit uv's tag {version} is: nothing was changed")


def attested(path: Path, commit: str, gh: str = "gh") -> str:
    """Who built `path`, once `gh attestation verify` has checked that uv's release workflow did, from uv's main
    branch, on GitHub's own machines (a self-hosted one could be anyone's), and the attestation says it was built from
    `commit`: the one the version's tag names, so no other version's file passes as this one. And it names this file
    by its own name: the other machine's file, built from the same commit, can't pass as this one either."""
    try:
        verified = subprocess.run(
            [gh, "attestation", "verify", str(path), "--repo", "astral-sh/uv", "--signer-workflow", SIGNER,
             "--source-ref", SOURCE_REF, "--deny-self-hosted-runners", "--format", "json"],
            capture_output=True, text=True, timeout=120, check=False)
    except FileNotFoundError:
        raise PinError(f"{gh} isn't installed (brew install gh, then gh auth login)") from None
    except subprocess.TimeoutExpired:
        raise PinError(f"gh didn't answer about {path.name} in 2 minutes: nothing was changed") from None
    if verified.returncode != 0:
        raise PinError(f"{path.name} isn't attested as built by {SIGNER}:\n" + verified.stderr.strip())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        results = [r["verificationResult"] for r in json.loads(verified.stdout)]
        signers = {r["signature"]["certificate"]["buildSignerURI"] for r in results}
        sources = {r["signature"]["certificate"]["sourceRepositoryDigest"] for r in results}
        names = {s["name"] for r in results for s in r["statement"]["subject"] if s["digest"]["sha256"] == digest}
    except (ValueError, KeyError, TypeError, AttributeError):
        signers, sources, names = set(), set(), set()
    if signers != {BUILT_BY}:
        raise PinError(f"gh didn't say {BUILT_BY} built {path.name}: nothing was changed")
    if sources != {commit}:
        raise PinError(f"gh didn't say {path.name} was built from {commit}, the commit its version's tag is: "
                       "nothing was changed")
    if names != {path.name}:
        raise PinError(f"gh's attestation doesn't name this file {path.name}: nothing was changed")
    return BUILT_BY


def bump(version: str, fetch: Fetch, verify: Verify = attested, pin_file: Path = PIN_FILE,
         sums_file: Path = SUMS_FILE) -> tuple[str, list[str]]:
    """Moves the pin to `version` once both its downloads are the ones its release lists and are attested as built by
    uv's release workflow; returns the old pin and who built each."""
    parse_version(version)
    old = read_pin(pin_file)
    commit = tag_commit(version, fetch)
    sums, built_by = {}, []
    with tempfile.TemporaryDirectory() as tmp:
        for target in TARGETS:
            path = Path(tmp) / file_name(target)
            path.write_bytes(fetch(f"{DOWNLOAD}/{version}/{path.name}"))
            sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
            if sha256 != listed_sha256(version, target, fetch):
                raise PinError(f"uv {version}'s {path.name} isn't the one its release lists: nothing was changed")
            built_by.append(f"{path.name}: {verify(path, commit)}")
            sums[target] = sha256
    sums_file.write_text(sums_text(version, sums))
    pin_file.write_text(version + "\n")
    return old, built_by


def main(argv: list[str], fetch: Fetch = fetch_url, now: dt.datetime | None = None) -> int:
    usage = "uv_pin.py check | uv_pin.py bump VERSION"
    try:
        if argv == ["check"]:
            good, bad = check(fetch, now or dt.datetime.now(dt.UTC))
            for line in good:
                print(f"✓ {line}")
            for line in bad:
                print(f"✗ {line}", file=sys.stderr)
            return 1 if bad else 0
        if len(argv) == 2 and argv[0] == "bump":
            old, built_by = bump(argv[1], fetch)
            print(f"✓ uv {old} → {argv[1]}: scripts/uv-version and scripts/uv-sha256.txt")
            for line in built_by:
                print(f"  {line}")
            print("  Linux installs replace their uv at the next update, and rebuild the venv if this uv brings a "
                  "newer patch release of Python.")
            return 0
    except (OSError, PinError, ValueError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    print(usage, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
