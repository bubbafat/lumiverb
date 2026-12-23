#!/usr/bin/env python3
"""Lumiverb's own Node, which Linux installs build the web UI with
(scripts/install-node.sh): the version in src/ui/web/.node-version and the
sha256 of its two downloads in scripts/node-sha256.txt.

    node_pin.py check          # what the weekly check runs (.github/workflows/node-pin.yml)
    node_pin.py bump 26.16.0   # move the pin (needs gpgv: brew install gnupg, apt install gpgv)

`check` fails when a newer release of the pinned line fixes a security issue,
when the line's support ends within six months (Node's own schedule), or when
a sha256 isn't the one nodejs.org lists. `bump` fetches that version's
SHASUMS256.txt and its signature, checks the signature with gpgv against
the keys of Node's active releasers (github.com/nodejs/release-keys), says
whose key signed it, and writes the version and its two sha256. The Homebrew
formula's Node line follows the pin at the next release (scripts/release.sh).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PIN_FILE = REPO / "src" / "ui" / "web" / ".node-version"
SUMS_FILE = REPO / "scripts" / "node-sha256.txt"
DIST = "https://nodejs.org/dist"
SCHEDULE = "https://raw.githubusercontent.com/nodejs/Release/main/schedule.json"
# Only the keys of Node's active releasers: gpg/ also holds every retired one, there to check old releases.
KEYRING = "https://github.com/nodejs/release-keys/raw/HEAD/gpg-only-active-keys/pubring.kbx"
ARCHES = ("x64", "arm64")  # install-node.sh's, for x86_64 and aarch64 machines
# install-node.sh's and build-web.sh's: no leading zeros, nothing else in the file.
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
WARN_BEFORE_END = dt.timedelta(days=183)

Fetch = Callable[[str], bytes]


class PinError(ValueError):
    pass


def parse_version(text: str) -> tuple[int, int, int]:
    match = VERSION.fullmatch(text)
    if not match:
        raise PinError(f"Not a Node version like 26.15.1: {text!r}")
    major, minor, patch = (int(g) for g in match.groups())
    return major, minor, patch


def read_pin(path: Path = PIN_FILE) -> str:
    text = path.read_text()
    pin = text[:-1] if text.endswith("\n") else text
    parse_version(pin)
    return pin


def sums_for(version: str, shasums: str) -> str:
    """node-sha256.txt for `version`: the lines of its SHASUMS256.txt for the two downloads, in ARCHES' order."""
    listed = {}
    for line in shasums.splitlines():
        parts = line.split()
        if len(parts) == 2 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            listed[parts[1]] = parts[0]
    lines = []
    for arch in ARCHES:
        name = f"node-v{version}-linux-{arch}.tar.gz"
        if name not in listed:
            raise PinError(f"SHASUMS256.txt lists no sha256 for {name}")
        lines.append(f"{listed[name]}  {name}\n")
    return "".join(lines)


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another https:// address, as install-node.sh's curl does."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise urllib.error.HTTPError(newurl, code, f"refused a redirect away from https: {newurl}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(HttpsOnly)  # in place of the redirect handler that follows any address


def fetch_url(url: str, tries: int = 2, wait: float = 10.0) -> bytes:
    """`url`'s body. A network failure or a server's error is tried once more, so a moment's trouble at a site
    doesn't turn the weekly check red; a page that isn't there isn't. Two tries of each of check's three pages
    fit the workflow's five minutes."""
    request = urllib.request.Request(url, headers={"User-Agent": "lumiverb-node-pin"})
    for attempt in range(1, tries + 1):
        try:
            with OPENER.open(request, timeout=30) as response:  # https only: the constants above, and HttpsOnly
                return response.read()
        except urllib.error.HTTPError as exc:
            if attempt == tries or (exc.code < 500 and exc.code != 429):
                raise
        except OSError:  # no answer, a reset, a timeout
            if attempt == tries:
                raise
        time.sleep(wait)
    raise AssertionError("unreachable")


def check(fetch: Fetch, today: dt.date, pin_file: Path = PIN_FILE,
          sums_file: Path = SUMS_FILE) -> tuple[list[str], list[str]]:
    """What holds and what doesn't, for the pinned version."""
    pin = read_pin(pin_file)
    version = parse_version(pin)
    good, bad = [], []

    listed = sums_for(pin, fetch(f"{DIST}/v{pin}/SHASUMS256.txt").decode())
    if sums_file.read_text() == listed:
        good.append(f"scripts/node-sha256.txt is what nodejs.org lists for {pin}")
    else:
        bad.append(f"scripts/node-sha256.txt isn't what nodejs.org lists for {pin}: "
                   f"scripts/node_pin.py bump {pin} writes it")

    line, listed_pin = [], False
    for release in json.loads(fetch(f"{DIST}/index.json")):
        try:
            v = parse_version(str(release.get("version", "")).removeprefix("v"))
        except PinError:
            continue
        listed_pin = listed_pin or v == version
        if v[0] == version[0]:
            line.append((v, bool(release.get("security"))))
    newest = max((v for v, _ in line), default=version)
    fixes = sorted(v for v, security in line if security and v > version)
    newest_text = ".".join(map(str, newest))
    if not listed_pin:
        # An empty list, or one whose form changed, would otherwise read as "nothing newer fixes anything".
        bad.append(f"nodejs.org's list of releases doesn't have {pin}: nothing could be said of its security fixes")
    elif fixes:
        bad.append(f"Node {'.'.join(map(str, fixes[-1]))} fixes security issues that {pin} has: "
                   f"scripts/node_pin.py bump {newest_text}")
    else:
        good.append(f"No newer {version[0]}.x release fixes a security issue"
                    + (f" (the newest is {newest_text})" if newest > version else ""))

    end = json.loads(fetch(SCHEDULE)).get(f"v{version[0]}", {}).get("end")
    if not end:
        bad.append(f"Node's schedule gives no end of support for {version[0]}.x")
    elif dt.date.fromisoformat(end) - today < WARN_BEFORE_END:
        bad.append(f"Node {version[0]}.x is supported until {end}: move the pin to a newer line")
    else:
        good.append(f"Node {version[0]}.x is supported until {end}")
    return good, bad


def signer(status: str) -> str:
    """Whose key made the signature gpgv checked, from its --status-fd lines: "NAME, key FINGERPRINT"."""
    names = re.findall(r"^\[GNUPG:\] GOODSIG [0-9A-F]+ (.+)$", status, re.MULTILINE)
    keys = re.findall(r"^\[GNUPG:\] VALIDSIG ([0-9A-F]{40}) ", status, re.MULTILINE)
    if len(names) != 1 or len(keys) != 1:
        raise PinError("gpgv didn't say whose key signed SHASUMS256.txt: nothing was changed")
    return f"{names[0]}, key {keys[0]}"


def bump(version: str, fetch: Fetch, gpgv: str = "gpgv", pin_file: Path = PIN_FILE,
         sums_file: Path = SUMS_FILE) -> tuple[str, str]:
    """Moves the pin to `version` once its SHASUMS256.txt is signed by an active releaser's key; returns the old
    pin and who signed."""
    parse_version(version)
    old = read_pin(pin_file)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        shasums, signature, keyring = work / "SHASUMS256.txt", work / "SHASUMS256.txt.sig", work / "pubring.kbx"
        shasums.write_bytes(fetch(f"{DIST}/v{version}/SHASUMS256.txt"))
        signature.write_bytes(fetch(f"{DIST}/v{version}/SHASUMS256.txt.sig"))
        keyring.write_bytes(fetch(KEYRING))
        try:
            verified = subprocess.run([gpgv, "--status-fd", "1", "--keyring", str(keyring), str(signature),
                                       str(shasums)], capture_output=True, text=True, timeout=60, check=False)
        except FileNotFoundError:
            raise PinError(f"{gpgv} isn't installed (brew install gnupg, or apt install gpgv)") from None
        if verified.returncode != 0:
            raise PinError(f"{version}'s SHASUMS256.txt isn't signed by an active releaser of Node:\n"
                           + verified.stderr.strip())
        signed_by = signer(verified.stdout)
        sums = sums_for(version, shasums.read_text())
    sums_file.write_text(sums)
    pin_file.write_text(version + "\n")
    return old, signed_by


def main(argv: list[str], fetch: Fetch = fetch_url, today: dt.date | None = None) -> int:
    usage = "node_pin.py check | node_pin.py bump VERSION"
    try:
        if argv == ["check"]:
            good, bad = check(fetch, today or dt.date.today())
            for line in good:
                print(f"✓ {line}")
            for line in bad:
                print(f"✗ {line}", file=sys.stderr)
            return 1 if bad else 0
        if len(argv) == 2 and argv[0] == "bump":
            old, signed_by = bump(argv[1], fetch)
            print(f"✓ Node {old} → {argv[1]}: src/ui/web/.node-version and scripts/node-sha256.txt")
            print(f"  SHASUMS256.txt signed by {signed_by}")
            if parse_version(old)[0] != parse_version(argv[1])[0]:
                print(f"  The Mac's formula moves to node@{parse_version(argv[1])[0]} at the next release.")
            return 0
    except (OSError, PinError, ValueError) as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1
    print(usage, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
