"""scripts/system-patches.sh: the warnings an install and an update end with when the machine misses what keeps the
software under Lumiverb patched (docs/linux-server.md, "The software under Lumiverb"). pro, dpkg-query, apt-cache and
timeout are stubbed, so these run anywhere."""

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
FFMPEG, LIBVIPS, LIBDE265 = "ffmpeg (videos)", "libvips (photos)", "libde265 (iPhone photos)"
TAIL = ("come through Ubuntu Pro's ESM Apps, which isn't on here (Ubuntu Pro is free for personal use, up to 5 "
        "machines): docs/linux-server.md, \"The software under Lumiverb\"")
REBOOT_LINE = ("This machine is waiting to restart: fixes to its kernel or system libraries take effect only after one "
               "(sudo reboot, when Lumiverb can be away a few minutes)")
IS_ATTACHED, ENABLED = "u.pro.status.is_attached.v1", "u.pro.status.enabled_services.v1"
LTS = 'NAME="Ubuntu"\nVERSION_ID="24.04"\nVERSION="24.04.5 LTS (Noble Numbat)"\nID=ubuntu\n'


def _pro_line(*named: str) -> str:
    if len(named) == 1:
        return f"{named[0]} is from Ubuntu's universe: Ubuntu's security fixes for it {TAIL}"
    listed = f"{', '.join(named[:-1])} and {named[-1]}"
    return f"{listed} are from Ubuntu's universe: Ubuntu's security fixes for them {TAIL}"


def _answer(kind: str, attributes: dict) -> str:
    """pro api's answer, as ubuntu-pro-client 38 gives it (checked in ubuntu:24.04 and 26.04 containers)."""
    return json.dumps({"_schema_version": "v1", "data": {"attributes": attributes, "meta": {"environment_vars": []},
                                                         "type": kind},
                       "errors": [], "result": "success", "version": "38ubuntu0~24.04", "warnings": []})


def _is_attached(attached: bool, valid: bool | None = None) -> str:
    valid = attached if valid is None else valid
    return _answer("IsAttached", {"contract_remaining_days": 30 if valid else 0,
                                  "contract_status": ("active" if valid else "expired") if attached else None,
                                  "is_attached": attached, "is_attached_and_contract_valid": valid})


def _enabled(*names: str) -> str:
    return _answer("EnabledServices", {"enabled_services": [
        {"name": n, "variant_enabled": False, "variant_name": None} for n in names]})


UNATTACHED = {IS_ATTACHED: (_is_attached(False), 0)}  # services aren't asked of a machine not attached


def _attached(*enabled: str) -> dict[str, tuple[str, int]]:
    return {IS_ATTACHED: (_is_attached(True), 0), ENABLED: (_enabled(*enabled), 0)}


def _run(tmp_path: Path, *, pro: dict[str, tuple[str, int]] | None = None, installed: tuple[str, ...] = (),
         states: dict[str, str] | None = None, sections: dict[str, str | None] | None = None, apt: bool = True,
         records: dict[str, str] | None = None, os_release: str | None = LTS,
         reboot: bool = False) -> subprocess.CompletedProcess:
    """Run the script with `pro api QUESTION` giving `pro`'s (answer, rc) (None: no pro on the machine), dpkg-query
    knowing `installed` ("ii 1.0-1"), or `states`' own lines (one per architecture), apt-cache giving each version
    1.0-1 its archive's section (universe's, or `sections`' own; None: no record; apt False: no apt-cache), and
    `records`' (PKG=VERSION: its section) too, an /etc/os-release (None: none) and a reboot waiting or not. Like
    dpkg-query, the stand-in writes one line per architecture only when its format ends a line."""
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    calls = tmp_path / "calls"
    calls.write_text("")
    dpkg = {**{p: "ii 1.0-1\n" for p in installed}, **(states or {})}
    for name, lines in dpkg.items():
        (tmp_path / f"dpkg-{name}").write_text(lines)
    stubs = {
        "timeout": f'echo "timeout $*" >> "{calls}"; while [[ "$1" == -* ]]; do shift 2; done; shift; exec "$@"',
        "dpkg-query": (f'echo "dpkg-query $*" >> "{calls}"; pkg="${{@: -1}}"; case "$pkg" in '
                       + "".join(f'{name}) out="$(< "{tmp_path / f"dpkg-{name}"}")" ;; ' for name in dpkg)
                       + '*) echo "dpkg-query: no packages found matching $pkg" >&2; exit 1 ;; esac; '
                       + 'if [[ "$2" == *"\\n" ]]; then printf "%s\\n" "$out"; else printf "%s" "${out//$\'\\n\'/}"; fi'),
    }
    if apt:  # apt-cache show PKG=VERSION: its record, as the archive's lists hold it; PKG alone: all of them
        known = {f"{name}=1.0-1": (sections or {}).get(name, "universe/libs") for name in dpkg}
        known = {**{k: v for k, v in known.items() if v is not None}, **(records or {})}
        record = {asked: (f'Package: {asked.split("=")[0]}\\nVersion: {asked.split("=")[1]}\\nSection: {section}'
                          '\\nPriority: optional\\n') for asked, section in known.items()}
        every: dict[str, str] = {}
        for asked, text in record.items():
            name = asked.split("=")[0]
            every[name] = f"{every[name]}\\n{text}" if name in every else text
        stubs["apt-cache"] = (f'echo "apt-cache $*" >> "{calls}"; case "$2" in '
                              + "".join(f'{asked}) printf "{text}" ;; ' for asked, text in record.items())
                              + "".join(f'{name}) printf "{texts}" ;; ' for name, texts in every.items())
                              + '*) echo "E: No packages found" >&2; exit 100 ;; esac')
    if pro is not None:
        cases = ""
        for question, (answer, rc) in pro.items():
            (tmp_path / f"pro-{question}").write_text(answer)
            cases += f'{question}) printf "%s" "$(< "{tmp_path / f"pro-{question}"}")"; exit {rc} ;; '
        stubs["pro"] = f'echo "pro $*" >> "{calls}"; [ "$1" = api ] || exit 2; case "$2" in {cases}*) exit 1 ;; esac'
    for name, body in stubs.items():
        (bin_ / name).write_text(f"#!{BASH}\n{body}\n")  # env would look for bash on PATH, which has only these
        (bin_ / name).chmod(0o755)
    flag = tmp_path / "reboot-required"
    if reboot:
        flag.write_text("*** System restart required ***\n")
    release = tmp_path / "os-release"
    if os_release is not None:
        release.write_text(os_release)
    # The stubs and python3 alone: the script needs nothing else, and no real pro or dpkg-query is ever asked (a
    # GitHub runner has both in /usr/bin).
    (bin_ / "python3").unlink(missing_ok=True)
    (bin_ / "python3").symlink_to(os.path.realpath(sys.executable))
    env = {"PATH": str(bin_), "LUMIVERB_REBOOT_REQUIRED": str(flag), "LUMIVERB_OS_RELEASE": str(release),
           "HOME": str(tmp_path)}
    return subprocess.run([BASH, str(SCRIPT)], capture_output=True, text=True, timeout=30, env=env)


def _warnings(out: subprocess.CompletedProcess) -> list[str]:
    assert out.returncode == 0 and out.stderr == "", out.stdout + out.stderr
    plain = re.sub(r"\x1b\[[0-9;]*m", "", out.stdout)  # warn()'s colours, as deploy-api.sh's
    assert all(line.startswith("  ⚠ ") for line in plain.splitlines()), plain
    return [line[4:] for line in plain.splitlines()]


LAPSED = {IS_ATTACHED: (_is_attached(True, valid=False), 0), ENABLED: (_enabled("esm-apps"), 0)}


@pytest.mark.parametrize("pro", [UNATTACHED, _attached("esm-infra", "livepatch"), _attached(), LAPSED],
                         ids=["unattached", "attached-without-it", "attached-nothing-on", "contract-ended"])
def test_esm_apps_off_with_the_media_packages_names_them(tmp_path, pro):
    # A contract that ended still lists ESM Apps as enabled, and apt gets no more fixes from it (Claude, round 2).
    assert _warnings(_run(tmp_path, pro=pro, installed=ALL)) == [_pro_line(FFMPEG, LIBVIPS, LIBDE265)]
    calls = (tmp_path / "calls").read_text()
    # pro's local answers, each with a time limit; never `pro status`, which asks Canonical (Claude, round 1).
    assert f"timeout -k 1 10 pro api {IS_ATTACHED}" in calls and "status " not in calls
    # Its services only of a machine attached, with a contract that holds (Gemini, round 2).
    assert (f"timeout -k 1 10 pro api {ENABLED}" in calls) == (pro not in (UNATTACHED, LAPSED))
    assert "apt-cache show ffmpeg=1.0-1" in calls  # the installed version's own record


@pytest.mark.parametrize(("installed", "named"), [
    (("ffmpeg",), [FFMPEG]),
    (("libvips42",), [LIBVIPS]),  # its name before Ubuntu 24.04
    (("libvips42t64", "libde265-0"), [LIBVIPS, LIBDE265]),
])
def test_it_names_only_what_is_installed(tmp_path, installed, named):
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=installed)) == [_pro_line(*named)]


@pytest.mark.parametrize("lines", [
    "ii 1.0-1\nii 1.0-1\n",  # two architectures (Gemini, round 1)
    "rc 1.0-1\nii 1.0-1\n", "ii 1.0-1\nrc 1.0-1\n",  # one of them removed
    "hi 1.0-1\n",  # held (apt-mark hold): still installed, and no fixes either way (Gemini)
], ids=["both", "removed-first", "removed-second", "held"])
def test_an_installed_copy_is_named_whatever_else_dpkg_lists(tmp_path, lines):
    out = _run(tmp_path, pro=UNATTACHED, states={"libde265-0": lines})
    assert _warnings(out) == [_pro_line(LIBDE265)]


@pytest.mark.parametrize("first", [None, "main/libs"], ids=["no-record", "from-main"])
def test_every_architectures_copy_is_looked_at(tmp_path, first):
    # dpkg lets two architectures of a library differ only mid-upgrade; each line is looked at all the same.
    records = {} if first is None else {"libde265-0=0.9-1": first}
    out = _run(tmp_path, pro=UNATTACHED, states={"libde265-0": "ii 0.9-1\nii 1.0-1\n"}, records=records)
    assert _warnings(out) == [_pro_line(LIBDE265)]


@pytest.mark.parametrize("section", ["libs", "main/libs", "multiverse/libs", "universe-libs", ""])
def test_a_package_from_main_isnt_named(tmp_path, section):
    # libde265 is in main on Ubuntu 24.04 (noble/main, with its ordinary fixes) and in universe on 26.04.
    out = _run(tmp_path, pro=UNATTACHED, installed=ALL, sections={"libde265-0": section})
    assert _warnings(out) == [_pro_line(FFMPEG, LIBVIPS)]


def test_without_apts_record_nothing_is_named(tmp_path):
    # Its lists cleaned away, or no apt-cache: where a package is from can't be told, so it isn't said.
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=ALL, apt=False)) == []
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=ALL, sections={p: "" for p in ALL})) == []
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=ALL, sections={p: None for p in ALL})) == []


@pytest.mark.parametrize("pro", [_attached("esm-apps"), _attached("esm-infra", "esm-apps")], ids=["alone", "with"])
def test_esm_apps_on_says_nothing(tmp_path, pro):
    assert _warnings(_run(tmp_path, pro=pro, installed=ALL)) == []


@pytest.mark.parametrize("os_release", [
    'ID=ubuntu\nVERSION="25.10 (Questing Quokka)"\n',  # Ubuntu Pro covers LTS releases only
    'ID=debian\nVERSION="12 (bookworm)"\n', "", None,
    'ID=pop\nVERSION="24.04 LTS"\n',  # a derivative's LTS isn't Ubuntu's (Gemini, round 2)
    'VERSION="24.04.5 LTS (Noble Numbat)"\n',  # no ID
], ids=["interim", "debian", "empty", "none", "derivative", "no-id"])
def test_unattached_off_an_lts_release_says_nothing(tmp_path, os_release):
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=ALL, os_release=os_release)) == []


@pytest.mark.parametrize("pro", [_attached(), LAPSED], ids=["attached-without-it", "contract-ended"])
def test_esm_apps_isnt_asked_about_off_an_lts_release(tmp_path, pro):
    # ESM Apps covers Ubuntu's LTS releases only, so pro is asked nothing on another (Gemini, round 3).
    interim = 'ID=ubuntu\nVERSION="25.10 (Questing Quokka)"\n'
    assert _warnings(_run(tmp_path, pro=pro, installed=ALL, os_release=interim)) == []
    assert "pro " not in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("version", ["1.0-1+esm1", "1.0-1ubuntu0.1~esm2"], ids=["plus", "tilde"])
@pytest.mark.parametrize("pro", [UNATTACHED, LAPSED], ids=["detached", "contract-ended"])
def test_an_esm_build_left_after_ubuntu_pro_goes_by_the_packages_other_records(tmp_path, version, pro):
    # Detached, or its contract ended: apt's lists no longer have the ESM build, and apt-cache gives dpkg's own
    # record of it, without "universe/" (Gemini, round 3). Its other records say where it's from.
    out = _run(tmp_path, pro=pro, states={"ffmpeg": f"ii {version}\n"}, records={f"ffmpeg={version}": "video"})
    assert _warnings(out) == [_pro_line(FFMPEG)]
    assert "apt-cache show ffmpeg\n" in (tmp_path / "calls").read_text()


def test_an_esm_build_of_a_package_from_main_isnt_named(tmp_path):
    # libde265 on 24.04 is in main: an ESM Infra build of it isn't what ESM Apps would fix.
    version = "1.0-1ubuntu0.1~esm1"
    out = _run(tmp_path, pro=UNATTACHED, states={"libde265-0": f"ii {version}\n"}, sections={"libde265-0": "libs"},
               records={f"libde265-0={version}": "libs"})
    assert _warnings(out) == []


@pytest.mark.parametrize("version", ["0.9-1", "1.0-1esm1", "1.0-1+esmx"], ids=["older", "no-mark", "no-number"])
def test_another_build_apt_no_longer_has_isnt_named(tmp_path, version):
    # Only an ESM build is looked up by the package's other records; any other is said nothing of, as the docs say.
    out = _run(tmp_path, pro=UNATTACHED, states={"ffmpeg": f"ii {version}\n"}, records={f"ffmpeg={version}": "video"})
    assert _warnings(out) == []
    assert "apt-cache show ffmpeg\n" not in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("os_release", ['ID=ubuntu\nVERSION="26.04.1 LTS (Resolute Raccoon)"\n',
                                        "ID='ubuntu'\nVERSION='24.04 LTS'\n",
                                        'NAME="Ubuntu"\nVERSION="24.04.5 LTS (Noble Numbat)"\nID="ubuntu"'],
                         ids=["26.04", "single-quoted", "no-newline"])
def test_unattached_on_an_lts_release_is_off(tmp_path, os_release):
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=("ffmpeg",), os_release=os_release)) == [
        _pro_line(FFMPEG)]


ODD = [
    ("", 1), ("not json", 0), ("[]", 0), (_is_attached(False), 1),  # its answer, then a failure: not trusted
    (_is_attached(False), 124),  # timeout's own: pro took over 10 s
    (_is_attached(False).replace('"success"', '"failure"'), 0),
    (_is_attached(False).replace("false", '"no"', 1), 0),  # not a yes or no
    (_is_attached(True).replace('"is_attached_and_contract_valid": true', '"is_attached_and_contract_valid": 1'), 0),
    (_is_attached(False, valid=True), 0),  # not attached with a contract: not one of pro's answers
    (json.dumps({"result": "success", "data": {}}), 0),
]


@pytest.mark.parametrize(("answer", "rc"), ODD, ids=["fails", "not-json", "list", "then-fails", "timed-out",
                                                     "failure", "not-a-bool", "valid-not-a-bool", "unattached-valid",
                                                     "no-attributes"])
def test_a_pro_that_fails_or_says_nothing_readable_says_nothing(tmp_path, answer, rc):
    # The services enabled answer as an attached machine's without ESM Apps: only a sure yes or no is read.
    assert _warnings(_run(tmp_path, pro={IS_ATTACHED: (answer, rc), ENABLED: (_enabled(), 0)}, installed=ALL)) == []


@pytest.mark.parametrize(("answer", "rc"), [
    ("", 1), ("not json", 0), (_enabled(), 1), (_enabled(), 124),
    (_enabled().replace('"success"', '"failure"'), 0),
    (_enabled().replace("[]", "null"), 0),
], ids=["fails", "not-json", "then-fails", "timed-out", "failure", "no-list"])
def test_an_attached_pro_whose_services_cant_be_read_says_nothing(tmp_path, answer, rc):
    pro = {IS_ATTACHED: (_is_attached(True), 0), ENABLED: (answer, rc)}
    assert _warnings(_run(tmp_path, pro=pro, installed=ALL)) == []


def test_no_media_packages_no_pro_warning(tmp_path):
    # A server that doesn't process: pgvector is in universe too, but has ordinary updates, so it isn't named.
    out = _run(tmp_path, pro=UNATTACHED, installed=("postgresql-18-pgvector", "nginx"))
    assert _warnings(out) == []
    assert "pro " not in (tmp_path / "calls").read_text(), "pro isn't asked when nothing it covers is installed"


def test_a_package_dpkg_doesnt_hold_installed_isnt_named(tmp_path):
    # Removed with its settings left, never installed, half unpacked or configured, an error dpkg holds (R: it must
    # be installed again), no version.
    states = {"ffmpeg": "rc 1.0-1\n", "libvips42t64": "un \n", "libde265-0": "iU 1.0-1\niF 1.0-1\niiR1.0-1\nii \n"}
    assert _warnings(_run(tmp_path, pro=UNATTACHED, states=states)) == []


def test_without_pro_nothing_is_said_of_it(tmp_path):
    # Another distribution, or an Ubuntu without the client: the docs cover it.
    assert _warnings(_run(tmp_path, installed=ALL)) == []
    assert _warnings(_run(tmp_path, installed=ALL, reboot=True)) == [REBOOT_LINE]


def test_a_waiting_restart_is_said_and_both_can_show(tmp_path):
    assert _warnings(_run(tmp_path, pro=_attached("esm-apps"), installed=ALL, reboot=True)) == [REBOOT_LINE]
    assert _warnings(_run(tmp_path, pro=UNATTACHED, installed=("ffmpeg",), reboot=True)) == [
        _pro_line(FFMPEG), REBOOT_LINE]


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
    # Read-only: it runs as root at the end of an install. Its code (not its comments) names no command that writes,
    # and sends nothing anywhere but the terminal and /dev/null (Gemini, round 1).
    code = "\n".join(line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert "set -uo pipefail" in code and "set -e" not in code and code.rstrip().endswith("exit 0")
    words = code.replace("sudo reboot, when", "")
    for writer in ("apt", "apt-get", "dpkg", "rm", "mv", "cp", "ln", "tee", "sed", "install", "touch", "mkdir",
                   "chmod", "chown", "systemctl", "curl", "wget"):
        assert not re.search(rf"(?<![\w.-]){re.escape(writer)}(?![\w-])", words), writer
    assert set(re.findall(r"\bpro (\w+)", code)) == {"api"}  # pro is only asked its local questions: no attach
    assert ">" not in re.sub(r"2?>/dev/null|2>&1", "", code), "a redirect to a file"
    assert re.findall(r"open\(([^)]*)\)", code) == ['os.environ["OS_RELEASE"], encoding="utf-8"']  # read only
