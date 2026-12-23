"""scripts/system-patches.sh: the warnings an install and an update end with when the machine misses what keeps the
software under Lumiverb patched (docs/linux-server.md, "The software under Lumiverb"). pro, dpkg-query and timeout
are stubbed, so these run anywhere."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "system-patches.sh"
DEPLOY_API = REPO / "scripts" / "deploy-api.sh"
UPDATE_API = REPO / "scripts" / "update-api.sh"
UPDATE = REPO / "scripts" / "update.sh"
BASH = shutil.which("bash") or "/bin/bash"

ALL = ("ffmpeg", "libvips42t64", "libde265-0")
PRO_LINE = ("From Ubuntu's universe: {}. Most security fixes there come only with Ubuntu Pro's ESM Apps, which isn't on "
            "here (Ubuntu Pro is free for personal use, up to 5 machines): docs/linux-server.md, \"The software under "
            "Lumiverb\"")
REBOOT_LINE = ("This machine is waiting to restart: fixes to its kernel or system libraries take effect only after one "
               "(sudo reboot, when Lumiverb can be away a few minutes)")

# pro status --format json's esm-apps entry, as ubuntu-pro-client 38 gives it (checked in an ubuntu:24.04 container):
# unattached, it has no status, only whether it's available.
UNATTACHED = {"name": "esm-apps", "available": "yes", "description": "Expanded Security Maintenance for Applications",
              "description_override": None}


def _attached(status: str) -> dict:
    return {"name": "esm-apps", "entitled": "yes", "status": status, "available": "yes"}


def _pro_status(esm: dict | None) -> str:
    services = [{"name": "esm-infra", "available": "yes"}] + ([esm] if esm else [])
    return json.dumps({"attached": "status" in (esm or {}), "services": services})


def _run(tmp_path: Path, *, pro: str | None = None, pro_rc: int = 0, installed: tuple[str, ...] = (),
         states: dict[str, str] | None = None, sections: dict[str, str | None] | None = None, apt: bool = True,
         reboot: bool = False) -> subprocess.CompletedProcess:
    """Run the script with `pro` answering `pro` (None: no pro on the machine), dpkg-query knowing `installed`
    (status "ii ", or `states`' own, each at version 1.0-1), apt-cache giving each its archive's section (universe's,
    or `sections`' own; apt False: no apt-cache), and a reboot waiting or not."""
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    calls = tmp_path / "calls"
    calls.write_text("")
    stubs = {
        "timeout": f'echo "timeout $*" >> "{calls}"; shift; exec "$@"',
        "dpkg-query": (f'echo "dpkg-query $*" >> "{calls}"; pkg="${{@: -1}}"; case "$pkg" in '
                       + "".join(f'{name}) printf "%s" "{state}1.0-1" ;; ' for name, state in
                                 {**{p: "ii " for p in installed}, **(states or {})}.items())
                       + '*) echo "dpkg-query: no packages found matching $pkg" >&2; exit 1 ;; esac'),
    }
    if apt:  # apt-cache show PKG=1.0-1: its record, as the archive's lists hold it
        stubs["apt-cache"] = (f'echo "apt-cache $*" >> "{calls}"; case "$2" in '
                              + "".join(f'{name}=1.0-1) printf "Package: {name}\\nVersion: 1.0-1\\nSection: '
                                        f'{(sections or {}).get(name, "universe/libs")}\\nPriority: optional\\n" ;; '
                                        for name in {*installed, *(states or {})}
                                        if (sections or {}).get(name, "") is not None)
                              + '*) echo "E: No packages found" >&2; exit 100 ;; esac')
    if pro is not None:
        (tmp_path / "pro.json").write_text(pro)
        stubs["pro"] = f'echo "pro $*" >> "{calls}"; printf "%s" "$(< "{tmp_path / "pro.json"}")"; exit {pro_rc}'
    for name, body in stubs.items():
        (bin_ / name).write_text(f"#!{BASH}\n{body}\n")  # env would look for bash on PATH, which has only these
        (bin_ / name).chmod(0o755)
    flag = tmp_path / "reboot-required"
    if reboot:
        flag.write_text("*** System restart required ***\n")
    # The stubs and python3 alone: the script needs nothing else, and no real pro or dpkg-query is ever asked (a
    # GitHub runner has both in /usr/bin).
    (bin_ / "python3").unlink(missing_ok=True)
    (bin_ / "python3").symlink_to(os.path.realpath(sys.executable))
    env = {"PATH": str(bin_), "LUMIVERB_REBOOT_REQUIRED": str(flag), "HOME": str(tmp_path)}
    return subprocess.run([BASH, str(SCRIPT)], capture_output=True, text=True, timeout=30, env=env)


def _warnings(out: subprocess.CompletedProcess) -> list[str]:
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out.stdout)  # warn()'s colours, as deploy-api.sh's
    assert all(line.startswith("  ⚠ ") for line in plain.splitlines()), plain
    return [line[4:] for line in plain.splitlines()]


@pytest.mark.parametrize("esm", [UNATTACHED, _attached("disabled")], ids=["unattached", "attached-off"])
def test_esm_apps_off_with_the_media_packages_names_them(tmp_path, esm):
    assert _warnings(_run(tmp_path, pro=_pro_status(esm), installed=ALL)) == [
        PRO_LINE.format("ffmpeg (videos), libvips (photos) and libde265 (iPhone photos)")]
    calls = (tmp_path / "calls").read_text()
    assert "timeout 30 pro status --format json" in calls  # read-only, and never held up for long
    assert "apt-cache show ffmpeg=1.0-1" in calls  # the installed version's own record


@pytest.mark.parametrize(("installed", "named"), [
    (("ffmpeg",), "ffmpeg (videos)"),
    (("libvips42",), "libvips (photos)"),  # its name before Ubuntu 24.04
    (("libvips42t64", "libde265-0"), "libvips (photos) and libde265 (iPhone photos)"),
])
def test_it_names_only_what_is_installed(tmp_path, installed, named):
    assert _warnings(_run(tmp_path, pro=_pro_status(UNATTACHED), installed=installed)) == [PRO_LINE.format(named)]


@pytest.mark.parametrize("section", ["libs", "main/libs", "multiverse/libs", "universe-libs", ""])
def test_a_package_from_main_isnt_named(tmp_path, section):
    # libde265 is in main on Ubuntu 24.04 (noble/main, with its ordinary fixes) and in universe on 26.04.
    out = _run(tmp_path, pro=_pro_status(UNATTACHED), installed=ALL, sections={"libde265-0": section})
    assert _warnings(out) == [PRO_LINE.format("ffmpeg (videos) and libvips (photos)")]


def test_without_apts_record_nothing_is_named(tmp_path):
    # Its lists cleaned away, or no apt-cache: where a package is from can't be told, so it isn't said.
    assert _warnings(_run(tmp_path, pro=_pro_status(UNATTACHED), installed=ALL, apt=False)) == []
    out = _run(tmp_path, pro=_pro_status(UNATTACHED), installed=ALL, sections={p: "" for p in ALL})
    assert _warnings(out) == []
    out = _run(tmp_path, pro=_pro_status(UNATTACHED), installed=ALL, sections={p: None for p in ALL})  # no record
    assert _warnings(out) == [] and out.returncode == 0


@pytest.mark.parametrize("esm", [
    _attached("enabled"),
    _attached("n/a"), _attached("warning"),  # attached, but ESM Apps can't be on or isn't sure: nothing to tell
    {**UNATTACHED, "available": "no"},  # a release Ubuntu Pro doesn't cover
    None,  # a pro without ESM Apps
], ids=["enabled", "n/a", "warning", "not-available", "absent"])
def test_esm_apps_on_or_out_of_reach_says_nothing(tmp_path, esm):
    assert _warnings(_run(tmp_path, pro=_pro_status(esm), installed=ALL)) == []


@pytest.mark.parametrize(("answer", "rc"), [
    ("", 1), ("not json", 0), ("[]", 0), (json.dumps({"services": None}), 0), (json.dumps({"services": ["x"]}), 0),
    (_pro_status(UNATTACHED), 1),  # its JSON, then a failure: not trusted
    (_pro_status(UNATTACHED), 124),  # timeout's own: pro took over 30 s
], ids=["fails", "not-json", "list", "no-services", "odd-services", "then-fails", "timed-out"])
def test_a_pro_that_fails_or_says_nothing_readable_says_nothing(tmp_path, answer, rc):
    assert _warnings(_run(tmp_path, pro=answer, pro_rc=rc, installed=ALL)) == []


def test_no_media_packages_no_pro_warning(tmp_path):
    # A server that doesn't process: pgvector is in universe too, but has ordinary updates, so it isn't named.
    out = _run(tmp_path, pro=_pro_status(UNATTACHED), installed=("postgresql-18-pgvector", "nginx"))
    assert _warnings(out) == []
    assert "pro " not in (tmp_path / "calls").read_text(), "pro isn't asked when nothing it covers is installed"


def test_a_package_removed_with_its_settings_left_isnt_installed(tmp_path):
    states = {"ffmpeg": "rc ", "libvips42t64": "un ", "libde265-0": "iU "}
    assert _warnings(_run(tmp_path, pro=_pro_status(UNATTACHED), states=states)) == []


def test_without_pro_nothing_is_said_of_it(tmp_path):
    # Another distribution, or an Ubuntu without the client: the docs cover it.
    assert _warnings(_run(tmp_path, installed=ALL)) == []
    assert _warnings(_run(tmp_path, installed=ALL, reboot=True)) == [REBOOT_LINE]


def test_a_waiting_restart_is_said_and_both_can_show(tmp_path):
    assert _warnings(_run(tmp_path, pro=_pro_status(_attached("enabled")), installed=ALL, reboot=True)) == [REBOOT_LINE]
    assert _warnings(_run(tmp_path, pro=_pro_status(UNATTACHED), installed=("ffmpeg",), reboot=True)) == [
        PRO_LINE.format("ffmpeg (videos)"), REBOOT_LINE]


def test_the_restart_file_is_ubuntus_own():
    assert 'REBOOT_REQUIRED="${LUMIVERB_REBOOT_REQUIRED:-/var/run/reboot-required}"' in SCRIPT.read_text()


def test_the_install_ends_with_them_beside_the_low_memory_warning():
    text = DEPLOY_API.read_text()
    done = text.index('[[ -z "$LOW_MEMORY" ]] || { warn "$LOW_MEMORY"; echo ""; }')
    call = text.index('PATCHES="$(bash "$APP_DIR/scripts/system-patches.sh" || true)"')
    assert done < call < text.index('[[ -z "$PATCHES" ]] || { echo "$PATCHES"; echo ""; }')
    assert text.count("system-patches.sh") == 2  # the call, and its guard
    # An older branch's checkout (deploy-api.sh --branch) has no such script: nothing is said, nothing fails.
    assert '[[ ! -f "$APP_DIR/scripts/system-patches.sh" ]] || PATCHES=' in text


def test_an_update_says_them_once():
    # update-api.sh says them only when run alone: under update.sh (LUMIVERB_UPDATE_LOG), its summary does.
    text = UPDATE_API.read_text()
    line = '[[ -n "${LUMIVERB_UPDATE_LOG:-}" ]] || bash "$APP_DIR/scripts/system-patches.sh" || true'
    assert text.count("system-patches.sh") == 1 and line in text
    assert text.index('API update complete.') < text.index(line)
    summary = UPDATE.read_text().split('step "Summary"', 1)[1]
    assert summary.index('ok "API answers on port') < summary.index('bash "$APP_DIR/scripts/system-patches.sh" || true')
    assert UPDATE.read_text().count("system-patches.sh") == 1


def test_it_changes_nothing_and_never_fails():
    # Read-only: it runs as root at the end of an install. Its code (not its comments) names no command that writes.
    code = "\n".join(line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert "set -uo pipefail" in code and "set -e" not in code and code.rstrip().endswith("exit 0")
    for writer in ("apt ", "apt-get", "dpkg ", "attach", "enable ", "rm ", "mv ", "tee", "systemctl", "> ", ">>"):
        assert writer not in code.replace("sudo reboot, when", "").replace("2>/dev/null", ""), writer
