"""Lumiverb's own Node for Linux installs (scripts/node_pin.py): the pin and
its two sha256 agree, the weekly check fails on a security release, an end of
support within six months or a sum that isn't nodejs.org's, and a bump writes
nothing unless Node's release keys signed the sums. Nothing here goes online:
nodejs.org, Node's schedule and gpgv are stand-ins."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("node_pin", REPO / "scripts" / "node_pin.py")
node_pin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = node_pin
spec.loader.exec_module(node_pin)

PIN = "26.15.1"
TODAY = dt.date(2026, 12, 23)


def _shasums(version: str = PIN) -> str:
    return (f"{'1' * 64}  node-v{version}-darwin-arm64.tar.gz\n"
            f"{'2' * 64}  node-v{version}-linux-arm64.tar.gz\n"
            f"{'3' * 64}  node-v{version}-linux-x64.tar.gz\n"
            f"{'4' * 64}  node-v{version}-linux-x64.tar.xz\n")


SUMS = f"{'3' * 64}  node-v{PIN}-linux-x64.tar.gz\n{'2' * 64}  node-v{PIN}-linux-arm64.tar.gz\n"


def _site(releases=(("26.15.1", False), ("26.15.0", True), ("24.12.0", True)), end="2029-04-30",
          shasums: str | None = None, signature=b"signed"):
    """nodejs.org and Node's schedule, as fetch() would get them; asked records each url."""
    asked: list[str] = []
    pages = {
        f"{node_pin.DIST}/index.json": json.dumps(
            [{"version": f"v{v}", "security": s, "lts": "Lithium"} for v, s in releases]).encode(),
        node_pin.SCHEDULE: json.dumps({"v26": {"end": end}} if end else {}).encode(),
        node_pin.KEYRING: b"keys",
    }

    def fetch(url: str) -> bytes:
        asked.append(url)
        if url in pages:
            return pages[url]
        match = re.fullmatch(re.escape(node_pin.DIST) + r"/v([0-9.]+)/SHASUMS256\.txt(\.sig)?", url)
        if not match:
            raise OSError(f"no such page: {url}")
        return signature if match[2] else (shasums if shasums is not None else _shasums(match[1])).encode()

    return fetch, asked


def _repo(tmp_path: Path, pin: str = PIN + "\n", sums: str = SUMS) -> tuple[Path, Path]:
    pin_file, sums_file = tmp_path / ".node-version", tmp_path / "node-sha256.txt"
    pin_file.write_text(pin)
    sums_file.write_text(sums)
    return pin_file, sums_file


def _check(tmp_path: Path, **site) -> tuple[list[str], list[str]]:
    fetch, _ = _site(**site)
    pin_file, sums_file = _repo(tmp_path)
    return node_pin.check(fetch, TODAY, pin_file, sums_file)


def test_the_committed_pin_and_its_sums_go_together():
    pin = node_pin.read_pin()
    lines = node_pin.SUMS_FILE.read_text().splitlines()
    assert [line.split("  ")[1] for line in lines] == [f"node-v{pin}-linux-{a}.tar.gz" for a in ("x64", "arm64")]
    assert all(re.fullmatch(r"[0-9a-f]{64}", line.split("  ")[0]) for line in lines)


def test_the_scripts_read_the_pin_the_same_way():
    # install-node.sh reads it as root, build-web.sh as the service user: neither may take what the other refuses.
    for script in ("install-node.sh", "build-web.sh"):
        text = (REPO / "scripts" / script).read_text()
        assert f'=~ ^{node_pin.VERSION.pattern}$ ]]' in text, script
        assert "/usr/local/lib/lumiverb/node" in text, script


@pytest.mark.parametrize("text", ["26", "26.15", "026.15.1", "26.15.01", "v26.15.1", "26.15.1 ", "26.15.1\nx",
                                  "1.1." + "1" * 70, ""])
def test_a_pin_that_isnt_a_version_alone_is_refused(text):
    with pytest.raises(node_pin.PinError):
        node_pin.parse_version(text)


def test_a_current_pin_passes(tmp_path):
    good, bad = _check(tmp_path)
    assert bad == []
    assert good == ["scripts/node-sha256.txt is what nodejs.org lists for 26.15.1",
                    "No newer 26.x release fixes a security issue", "Node 26.x is supported until 2029-04-30"]


def test_a_newer_security_release_fails_and_says_what_to_bump_to(tmp_path):
    _, bad = _check(tmp_path, releases=(("26.17.0", False), ("26.16.0", True), ("26.15.1", False)))
    assert bad == ["Node 26.16.0 fixes security issues that 26.15.1 has: scripts/node_pin.py bump 26.17.0"]


def test_a_newer_release_without_security_fixes_passes(tmp_path):
    good, bad = _check(tmp_path, releases=(("26.16.0", False), ("26.15.1", False), ("28.0.0", True)))
    assert bad == [] and "No newer 26.x release fixes a security issue (the newest is 26.16.0)" in good


@pytest.mark.parametrize(("end", "fails"), [("2027-06-20", True), ("2027-06-25", False), ("2026-01-01", True)])
def test_six_months_before_support_ends_it_fails(tmp_path, end, fails):
    _, bad = _check(tmp_path, end=end)
    assert (bad == [f"Node 26.x is supported until {end}: move the pin to a newer line"]) == fails


def test_a_line_the_schedule_doesnt_list_fails(tmp_path):
    _, bad = _check(tmp_path, end=None)
    assert bad == ["Node's schedule gives no end of support for 26.x"]


def test_a_sum_that_isnt_nodejs_orgs_fails(tmp_path):
    # A typo in one would pass every other check, until an install's download stopped at it.
    fetch, _ = _site()
    pin_file, sums_file = _repo(tmp_path, sums=SUMS.replace("3" * 64, "3" * 63 + "4"))
    _, bad = node_pin.check(fetch, TODAY, pin_file, sums_file)
    assert bad == ["scripts/node-sha256.txt isn't what nodejs.org lists for 26.15.1: "
                   "scripts/node_pin.py bump 26.15.1 writes it"]


def _gpgv(tmp_path: Path, answer: int) -> str:
    gpgv = tmp_path / "gpgv"
    gpgv.write_text(f'#!/bin/bash\necho "$*" > "{tmp_path}/gpgv-args"\necho "BAD signature" >&2\nexit {answer}\n')
    gpgv.chmod(0o755)
    return str(gpgv)


def test_a_bump_signed_by_nodes_keys_writes_the_pin_and_its_sums(tmp_path):
    fetch, asked = _site()
    pin_file, sums_file = _repo(tmp_path)
    assert node_pin.bump("26.16.0", fetch, _gpgv(tmp_path, 0), pin_file, sums_file) == PIN
    assert pin_file.read_text() == "26.16.0\n"
    assert sums_file.read_text() == (f"{'3' * 64}  node-v26.16.0-linux-x64.tar.gz\n"
                                     f"{'2' * 64}  node-v26.16.0-linux-arm64.tar.gz\n")
    args = (tmp_path / "gpgv-args").read_text().split()
    assert args[0] == "--keyring" and args[1].endswith("pubring.kbx")
    assert [Path(a).name for a in args[2:]] == ["SHASUMS256.txt.sig", "SHASUMS256.txt"]
    assert asked == [f"{node_pin.DIST}/v26.16.0/SHASUMS256.txt", f"{node_pin.DIST}/v26.16.0/SHASUMS256.txt.sig",
                     node_pin.KEYRING]


def test_a_bump_without_a_good_signature_writes_nothing(tmp_path):
    fetch, _ = _site()
    pin_file, sums_file = _repo(tmp_path)
    with pytest.raises(node_pin.PinError, match="isn't signed by Node's release keys:\nBAD signature"):
        node_pin.bump("26.16.0", fetch, _gpgv(tmp_path, 1), pin_file, sums_file)
    assert (pin_file.read_text(), sums_file.read_text()) == (PIN + "\n", SUMS)


def test_a_bump_to_a_version_without_both_downloads_writes_nothing(tmp_path):
    fetch, _ = _site(shasums=f"{'3' * 64}  node-v26.16.0-linux-x64.tar.gz\n")
    pin_file, sums_file = _repo(tmp_path)
    with pytest.raises(node_pin.PinError, match="no sha256 for node-v26.16.0-linux-arm64.tar.gz"):
        node_pin.bump("26.16.0", fetch, _gpgv(tmp_path, 0), pin_file, sums_file)
    assert (pin_file.read_text(), sums_file.read_text()) == (PIN + "\n", SUMS)


def test_a_bump_needs_gpgv_and_a_version(tmp_path):
    fetch, asked = _site()
    pin_file, sums_file = _repo(tmp_path)
    with pytest.raises(node_pin.PinError, match="isn't installed"):
        node_pin.bump("26.16.0", fetch, str(tmp_path / "no-gpgv"), pin_file, sums_file)
    asked.clear()
    with pytest.raises(node_pin.PinError, match="Not a Node version"):
        node_pin.bump("latest", fetch, _gpgv(tmp_path, 0), pin_file, sums_file)
    assert asked == [], "nothing is fetched for what isn't a version"


def test_the_command_says_what_failed_and_how_its_used(capsys):
    fetch, _ = _site(releases=(("26.16.0", True), ("26.15.1", False)))
    assert node_pin.main(["check"], fetch, TODAY) == 1
    assert "✗ Node 26.16.0 fixes security issues" in capsys.readouterr().err
    assert node_pin.main([], fetch, TODAY) == 2
    assert node_pin.main(["bump"], fetch, TODAY) == 2
    assert "node_pin.py check | node_pin.py bump VERSION" in capsys.readouterr().err


def test_a_check_that_cant_reach_nodejs_org_fails(capsys):
    def offline(url: str) -> bytes:
        raise OSError("no network")
    assert node_pin.main(["check"], offline, TODAY) == 1
    assert "✗ no network" in capsys.readouterr().err
