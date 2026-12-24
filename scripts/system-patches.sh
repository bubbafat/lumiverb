#!/usr/bin/env bash
# Says, as warnings, what this machine is missing to keep the software under Lumiverb patched, and nothing when it
# misses nothing. Read-only, and never a failure. docs/linux-server.md, "The software under Lumiverb", says why.
#
#   - ffmpeg, libvips and libde265 (iPhone photos) are in Ubuntu's universe (libde265 from 26.04 on: in main before),
#     and their security fixes come through Ubuntu Pro's ESM Apps (free for personal use, up to 5 machines). Said
#     when `pro` is here, ESM Apps could be on and isn't, and one of them is installed from universe (a server that
#     doesn't process has none). Nothing here asks Canonical anything: `pro status` would (it fetches the services
#     available), so pro's local answers are read instead.
#   - A restart is waiting (/var/run/reboot-required): fixes to the kernel and the C library take effect only after
#     one.
#
# deploy-api.sh runs it at its end, beside the low-memory warning; update.sh in its summary, and update-api.sh at
# its end when it isn't run by update.sh.
set -uo pipefail

YELLOW='\033[1;33m'
NC='\033[0m'
warn() { echo -e "${YELLOW}  ⚠${NC} $1"; }

REBOOT_REQUIRED="${LUMIVERB_REBOOT_REQUIRED:-/var/run/reboot-required}"
OS_RELEASE="${LUMIVERB_OS_RELEASE:-/etc/os-release}"

# pro's answer to one of its local questions (no network: checked with strace on 24.04 and 26.04, not attached),
# or a failure.
pro_api() { timeout -k 1 10 pro api "$1" 2>/dev/null; }

# What one of those answers says (PRO_ANSWER), or this machine's release: attached (with a contract that holds),
# lapsed (attached, the contract ended), unattached; on or off (ESM Apps among the services enabled); lts or other
# (Ubuntu's, and an LTS: what Ubuntu Pro covers). Anything else, or what can't be read, is unknown.
PRO_READ='import json, os, sys
def attributes():
    answer = json.loads(os.environ["PRO_ANSWER"])
    return answer["data"]["attributes"] if answer["result"] == "success" else {}
def release():
    with open(os.environ["OS_RELEASE"], encoding="utf-8") as text:
        pairs = (line.rstrip("\n").split("=", 1) for line in text if "=" in line)
        return {key: value.strip().strip("\x27\"") for key, value in pairs}
try:
    if sys.argv[1] == "attached":
        attached, valid = attributes().get("is_attached"), attributes().get("is_attached_and_contract_valid")
        said = {(False, False): "unattached", (True, True): "attached", (True, False): "lapsed"}.get(
            (attached, valid) if isinstance(attached, bool) and isinstance(valid, bool) else None, "unknown")
    elif sys.argv[1] == "enabled":
        said = "on" if "esm-apps" in {s["name"] for s in attributes()["enabled_services"]} else "off"
    else:
        os_release = release()
        said = "lts" if os_release.get("ID") == "ubuntu" and "LTS" in os_release.get("VERSION", "") else "other"
except Exception:
    said = "unknown"
print(said)'
pro_read() { OS_RELEASE="$OS_RELEASE" python3 -I -c "$PRO_READ" "$1" 2>/dev/null; }

# ESM Apps here, on an Ubuntu LTS (the only releases it covers): on (attached, and among the services enabled), off
# (attached without it or with a contract that ended, or not attached), or anything else: only "off" is said.
# Services are asked only of a machine attached, and pro nothing on another release.
esm_apps() {
  local answer
  [[ "$(pro_read release)" == lts ]] || { echo unknown; return 0; }
  answer="$(pro_api u.pro.status.is_attached.v1)" || { echo unknown; return 0; }
  case "$(PRO_ANSWER="$answer" pro_read attached)" in
    attached)
      answer="$(pro_api u.pro.status.enabled_services.v1)" || { echo unknown; return 0; }
      PRO_ANSWER="$answer" pro_read enabled ;;
    lapsed | unattached) echo off ;;
    *) echo unknown ;;
  esac
}

# Installed here (held or not), and that copy is from Ubuntu's universe, as the archive's record of its version says
# (dpkg's own record drops the "universe/"). An ESM build (its version has "+esm" or "~esm") that apt's lists no
# longer have, after Ubuntu Pro was detached or its contract ended, goes by the package's other records. Read from
# apt's lists, without the network; without them, nothing is said. One line for each architecture dpkg knows the
# package in.
from_universe() {
  local line record
  while IFS= read -r line; do
    # dpkg's status is its first 3 characters: wanted (i, h for held, ...), installed ("i"), no error (" ").
    [[ "${line:1:2}" == "i " ]] || continue
    record="$(apt-cache show "$1=${line:3}" 2>/dev/null)" || continue
    [[ $'\n'"$record" == *$'\nSection: universe/'* ]] && return 0
    if [[ "${line:3}" =~ [+~]esm[0-9] ]]; then
      record="$(apt-cache show "$1" 2>/dev/null)" || continue
      [[ $'\n'"$record" == *$'\nSection: universe/'* ]] && return 0
    fi
  done < <(dpkg-query -W -f='${db:Status-Abbrev}${Version}\n' "$1" 2>/dev/null)
  return 1
}

if command -v pro >/dev/null 2>&1 && command -v dpkg-query >/dev/null 2>&1 && command -v apt-cache >/dev/null 2>&1
then
  names=()
  from_universe ffmpeg && names+=("ffmpeg (videos)")
  { from_universe libvips42t64 || from_universe libvips42; } && names+=("libvips (photos)")
  from_universe libde265-0 && names+=("libde265 (iPhone photos)")
  if (( ${#names[@]} )) && [[ "$(esm_apps)" == off ]]; then
    case ${#names[@]} in
      1) said="${names[0]} is from Ubuntu's universe: Ubuntu's security fixes for it" ;;
      2) said="${names[0]} and ${names[1]} are from Ubuntu's universe: Ubuntu's security fixes for them" ;;
      *) said="${names[0]}, ${names[1]} and ${names[2]} are from Ubuntu's universe: Ubuntu's security fixes for them" ;;
    esac
    warn "${said} come through Ubuntu Pro's ESM Apps, which isn't on here (Ubuntu Pro is free for personal use, up to 5 machines): docs/linux-server.md, \"The software under Lumiverb\""
  fi
fi

if [[ -e "$REBOOT_REQUIRED" ]]; then
  warn "This machine is waiting to restart: fixes to its kernel or system libraries take effect only after one (sudo reboot, when Lumiverb can be away a few minutes)"
fi
exit 0
