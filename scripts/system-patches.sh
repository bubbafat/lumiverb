#!/usr/bin/env bash
# Says, as warnings, what this machine is missing to keep the software under Lumiverb patched, and nothing when it
# misses nothing. Read-only, and never a failure. docs/linux-server.md, "The software under Lumiverb", says why.
#
#   - ffmpeg, libvips and libde265 (iPhone photos) are in Ubuntu's universe (libde265 from 26.04 on: in main before),
#     where most security fixes come only with Ubuntu Pro's ESM Apps (free for personal use, up to 5 machines). Said
#     when `pro` is here, ESM Apps could be on and isn't, and one of them is installed from universe (a server that
#     doesn't process has none).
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

# What ESM Apps is here, from pro's own JSON: on, off (it could be: attached and not enabled, or not attached on a
# release Ubuntu Pro covers), or anything else (not available, unreadable): only "off" is said.
esm_apps() {
  timeout 30 pro status --format json 2>/dev/null | python3 -I -c 'import json, sys
try:
    services = json.load(sys.stdin).get("services") or []
except ValueError:
    services = []
esm = next((s for s in services if isinstance(s, dict) and s.get("name") == "esm-apps"), None)
if esm is None:
    print("unknown")
elif esm.get("status") == "enabled":
    print("on")
elif esm.get("status") == "disabled" or ("status" not in esm and esm.get("available") == "yes"):
    print("off")
else:
    print("unknown")' 2>/dev/null || echo unknown
}

# Installed here, and this copy is from Ubuntu's universe, as the archive's record of its version says (dpkg's own
# record drops the "universe/"). Read from apt's lists, without the network; without them, nothing is said.
from_universe() {
  local state record
  state="$(dpkg-query -W -f='${db:Status-Abbrev}${Version}' "$1" 2>/dev/null)" || return 1
  [[ "$state" == "ii "?* ]] || return 1
  record="$(apt-cache show "$1=${state:3}" 2>/dev/null)" || return 1  # dpkg's status is its first 3 characters
  [[ $'\n'"$record" == *$'\nSection: universe/'* ]]
}

if command -v pro >/dev/null 2>&1 && command -v dpkg-query >/dev/null 2>&1 && command -v apt-cache >/dev/null 2>&1
then
  names=()
  from_universe ffmpeg && names+=("ffmpeg (videos)")
  { from_universe libvips42t64 || from_universe libvips42; } && names+=("libvips (photos)")
  from_universe libde265-0 && names+=("libde265 (iPhone photos)")
  if (( ${#names[@]} )) && [[ "$(esm_apps)" == off ]]; then
    case ${#names[@]} in
      1) list="${names[0]}" ;;
      2) list="${names[0]} and ${names[1]}" ;;
      *) list="${names[0]}, ${names[1]} and ${names[2]}" ;;
    esac
    warn "From Ubuntu's universe: ${list}. Most security fixes there come only with Ubuntu Pro's ESM Apps, which isn't on here (Ubuntu Pro is free for personal use, up to 5 machines): docs/linux-server.md, \"The software under Lumiverb\""
  fi
fi

if [[ -e "$REBOOT_REQUIRED" ]]; then
  warn "This machine is waiting to restart: fixes to its kernel or system libraries take effect only after one (sudo reboot, when Lumiverb can be away a few minutes)"
fi
exit 0
