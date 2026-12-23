#!/usr/bin/env bash
# Install the uv that Linux installs run: Lumiverb's own, the version scripts/uv-version names, from uv's releases
# on GitHub, checked against the sha256 scripts/uv-sha256.txt holds for it. A uv of any other version is replaced.
# The pin decides Python too: an install runs the newest patch release of .python-version's 3.N that this uv offers
# (python_patch in deploy-api.sh and update-api.sh).
#
#   sudo bash /opt/lumiverb/scripts/install-uv.sh   # nothing to do if it's there
#
# It goes in /usr/local/bin (uv and uvx), root's. deploy-api.sh and update-api.sh run it once the code is in place.
# To move to another version: scripts/uv_pin.py bump.
set -euo pipefail

GREEN='\033[0;32m'
RED='\033[0;31m'
NC='\033[0m'
ok()   { echo -e "${GREEN}  ✓${NC} $1"; }
fail() { echo -e "${RED}  ✗ $1${NC}" >&2; exit 1; }
# set -e stops at the first failed command; say which, so a stop is never silent.
trap 'echo -e "${RED}  ✗ Stopped at line ${LINENO}: ${BASH_COMMAND}${NC}" >&2' ERR

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SVC_USER="lumiverb"
UV_DIR="${LUMIVERB_UV_DIR:-/usr/local/bin}"
LOCK="${LUMIVERB_UV_LOCK:-/usr/local/lib/lumiverb/uv.lock}"  # beside Lumiverb's Node, root's
RELEASES="https://github.com/astral-sh/uv/releases/download"

[[ $# -eq 0 ]] || fail "Not an option: $1 (install-uv.sh takes none)"
[[ "$(id -u)" -eq 0 ]] || fail "Run as root (sudo bash $0)"

# The checkout is the service user's: what it says is read as that user, so root follows no link of its into a
# file of root's (or a pipe that never ends), and only so much of it.
as_svc() { sudo -u "$SVC_USER" env GIT_CONFIG_GLOBAL=/dev/null npm_config_userconfig=/dev/null UV_NO_CONFIG=1 "$@"; }
read_svc() { as_svc timeout 10 head -c "$2" -- "$1" 2>/dev/null || true; }

PIN="$(read_svc "$APP_DIR/scripts/uv-version" 64)"
# scripts/uv_pin.py checks it the same way (tests/test_uv_pin.py holds them to it).
[[ "$PIN" =~ ^(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})$ ]] \
  || fail "${APP_DIR}/scripts/uv-version should hold a uv version alone, like 0.13.17"

case "$(uname -m)" in
  x86_64) TARGET=x86_64-unknown-linux-gnu ;;
  aarch64) TARGET=aarch64-unknown-linux-gnu ;;
  *) fail "Lumiverb's uv is for x86_64 and aarch64 machines; this one is $(uname -m)" ;;
esac
FILE="uv-${TARGET}.tar.gz"
# Each line names its file under the releases' address, version first: a pin moved by hand finds no sha256.
SHA256=""
while read -r sum name || [[ -n "${sum:-}" ]]; do
  [[ "${name:-}" == "${PIN}/${FILE}" ]] && SHA256="$sum"
done < <(read_svc "$APP_DIR/scripts/uv-sha256.txt" 4096)
[[ "$SHA256" =~ ^[0-9a-f]{64}$ ]] \
  || fail "scripts/uv-sha256.txt has no sha256 for ${PIN}/${FILE}: the pin is moved with scripts/uv_pin.py bump"

# What the uv at $1 says it is, run by the service user (who runs it: one only root can run is no use to it) from /
# (no project of anyone's around it), or nothing: a uv that fails, or hangs, says nothing, and so does one that
# isn't root's (in a /usr/local/bin a group may write to, one of the group's own could say anything).
says() {
  local said
  [[ -f "$1" && ! -L "$1" && -x "$1" && -O "$1" ]] && said="$(cd / && as_svc timeout 30 "$1" --version 2>/dev/null)" \
    && echo "${said%%$'\n'*}"
  return 0
}
pinned() { local said; said="$(says "$1")"; [[ "$said" == "uv ${PIN}" || "$said" == "uv ${PIN} "* ]]; }

# One at a time (an update's, and one run by hand): the second waits, then finds the first one's uv.
[[ -d "$(dirname "$LOCK")" ]] || install -d -m 0755 "$(dirname "$LOCK")"
exec 9>"$LOCK"
flock -w 1200 9 || fail "Another install of Lumiverb's uv is still running (it holds ${LOCK})"  # past its download
# uvx too: nothing of Lumiverb's runs it, but a group's own (a /usr/local/bin it may write to) mustn't stay.
if pinned "${UV_DIR}/uv" && [[ -f "${UV_DIR}/uvx" && ! -L "${UV_DIR}/uvx" && -O "${UV_DIR}/uvx" ]]; then
  ok "uv ${PIN} (${UV_DIR}/uv)"
  exit 0
fi
WAS="$(says "${UV_DIR}/uv" | cut -d" " -f2)"  # the version it replaces, if any

[[ -d "$UV_DIR" ]] || install -d -m 0755 "$UV_DIR"  # an existing one keeps its owner and mode
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP" "${UV_DIR}/.uv.new" "${UV_DIR}/.uvx.new"' EXIT
# A redirect is followed, to https only (GitHub's downloads are on another host). Retries stop starting after 15
# minutes: an update waiting on this holds its lock.
curl --fail --silent --show-error --proto '=https' --proto-redir '=https' --location --max-redirs 5 --tlsv1.2 \
  --connect-timeout 30 --max-time 900 --retry 3 --retry-delay 5 --retry-max-time 900 \
  -o "${TMP}/${FILE}" "${RELEASES}/${PIN}/${FILE}" \
  || fail "Couldn't download ${RELEASES}/${PIN}/${FILE}"
[[ "$(sha256sum "${TMP}/${FILE}" | cut -d' ' -f1)" == "$SHA256" ]] \
  || fail "${FILE} isn't the one scripts/uv-sha256.txt names for ${PIN}: nothing was installed"
tar -xzf "${TMP}/${FILE}" -C "$TMP" --no-same-owner --no-same-permissions
[[ -d "${TMP}/uv-${TARGET}" && ! -L "${TMP}/uv-${TARGET}" ]] \
  || fail "${FILE} held no uv-${TARGET} folder: nothing was installed"
for name in uv uvx; do
  [[ -f "${TMP}/uv-${TARGET}/${name}" && ! -L "${TMP}/uv-${TARGET}/${name}" ]] \
    || fail "${FILE} held no uv-${TARGET}/${name}: nothing was installed"
done
# Beside where they go, so they run from there (a /tmp mounted noexec couldn't), then each renamed into place: a uv
# that's running keeps the file it started from, and none is ever half there.
install -m 0755 "${TMP}/uv-${TARGET}/uv" "${UV_DIR}/.uv.new"
install -m 0755 "${TMP}/uv-${TARGET}/uvx" "${UV_DIR}/.uvx.new"
pinned "${UV_DIR}/.uv.new" \
  || fail "uv ${PIN} doesn't run here: $(cd / && as_svc timeout 30 "${UV_DIR}/.uv.new" --version 2>&1 | head -1 || true)"
mv -f "${UV_DIR}/.uvx.new" "${UV_DIR}/uvx"
mv -f "${UV_DIR}/.uv.new" "${UV_DIR}/uv"
ok "uv ${PIN} installed (${UV_DIR}/uv), Lumiverb's own$([[ -z "$WAS" ]] || echo ", in place of ${WAS}")"
