#!/usr/bin/env bash
# Install the Node that Linux installs build the web UI with: Lumiverb's own, the
# version src/ui/web/.node-version names, from nodejs.org, checked against the
# sha256 scripts/node-sha256.txt holds for it. The machine's own Node, if it has
# one, is left as it is, and nothing else uses this one.
#
#   sudo bash /opt/lumiverb/scripts/install-node.sh           # nothing to do if it's there
#   sudo bash /opt/lumiverb/scripts/install-node.sh --prune   # remove the other versions it installed
#
# It goes in /usr/local/lib/lumiverb/node/v<version>, root's, and build-web.sh runs
# it by its full path. deploy-web.sh, update.sh and update-web.sh run this; after a
# build, the web scripts prune. To move to another version: scripts/node_pin.py bump.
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
NODE_ROOT="${LUMIVERB_NODE_ROOT:-/usr/local/lib/lumiverb/node}"
NODE_DIST="https://nodejs.org/dist"

PRUNE=false
case "${1:-}" in
  "") ;;
  --prune) PRUNE=true ;;
  *) fail "Not an option: $1 (--prune)" ;;
esac
[[ "$(id -u)" -eq 0 ]] || fail "Run as root (sudo bash $0)"

# The checkout is the service user's: what it says is read as that user, so root follows no link of its into a
# file of root's (or a pipe that never ends), and only so much of it.
as_svc() { sudo -u "$SVC_USER" env GIT_CONFIG_GLOBAL=/dev/null npm_config_userconfig=/dev/null "$@"; }
read_svc() { as_svc timeout 10 head -c "$2" -- "$1" 2>/dev/null || true; }

PIN="$(read_svc "$APP_DIR/src/ui/web/.node-version" 64)"
# build-web.sh checks it the same way (tests/test_deploy_scripts.py holds them to it).
[[ "$PIN" =~ ^(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})$ ]] \
  || fail "${APP_DIR}/src/ui/web/.node-version should hold a Node version alone, like 26.15.1"

case "$(uname -m)" in
  x86_64) ARCH=x64 ;;
  aarch64) ARCH=arm64 ;;
  *) fail "Lumiverb's Node is for x86_64 and aarch64 machines; this one is $(uname -m)" ;;
esac
FILE="node-v${PIN}-linux-${ARCH}.tar.gz"
SHA256=""
while read -r sum name || [[ -n "${sum:-}" ]]; do
  [[ "${name:-}" == "$FILE" ]] && SHA256="$sum"
done < <(read_svc "$APP_DIR/scripts/node-sha256.txt" 4096)
[[ "$SHA256" =~ ^[0-9a-f]{64}$ ]] \
  || fail "scripts/node-sha256.txt has no sha256 for ${FILE}: the pin is moved with scripts/node_pin.py bump"

install -d -m 0755 "$(dirname "$NODE_ROOT")" "$NODE_ROOT"
exec 9>"${NODE_ROOT}/.lock"
flock -w 600 9 || fail "Another install of Lumiverb's Node is still running (it holds ${NODE_ROOT}/.lock)"
rm -rf "${NODE_ROOT}"/.download.*  # left by a run that was killed; none is running now

DEST="${NODE_ROOT}/v${PIN}"
# The node and npm in $1 run, as the service user (who builds with them) and from /, as the pinned version.
works() {
  [[ ! -L "$1" && -x "$1/bin/node" && -x "$1/bin/npm" ]] || return 1
  [[ "$(cd / && as_svc "$1/bin/node" --version 2>/dev/null)" == "v${PIN}" ]] || return 1
  (cd / && as_svc env PATH="$1/bin:/usr/bin:/bin" "$1/bin/npm" --version >/dev/null 2>&1)
}

if $PRUNE; then
  works "$DEST" || fail "Node ${PIN} isn't installed (${DEST}): nothing removed"
  for dir in "$NODE_ROOT"/v*; do
    name="${dir##*/}"
    [[ "$name" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ && "$name" != "v${PIN}" && ! -L "$dir" ]] || continue
    rm -rf -- "$dir"
    ok "Removed Node ${name#v} (${dir})"
  done
  exit 0
fi

if works "$DEST"; then
  ok "Node ${PIN} (${DEST})"
  exit 0
fi

TMP="$(mktemp -d "${NODE_ROOT}/.download.XXXXXX")"
trap 'rm -rf "$TMP"' EXIT
chmod 0755 "$TMP"  # the service user checks what's unpacked here
# A redirect is followed, to https only, so a move at nodejs.org isn't reported as a bad file. Retries stop
# starting after 15 minutes: an update waiting on this holds its lock, with the scheduler stopped.
curl --fail --silent --show-error --proto '=https' --proto-redir '=https' --location --max-redirs 5 --tlsv1.2 \
  --connect-timeout 30 --max-time 900 --retry 3 --retry-delay 5 --retry-max-time 900 \
  -o "${TMP}/${FILE}" "${NODE_DIST}/v${PIN}/${FILE}" \
  || fail "Couldn't download ${NODE_DIST}/v${PIN}/${FILE}"
[[ "$(sha256sum "${TMP}/${FILE}" | cut -d' ' -f1)" == "$SHA256" ]] \
  || fail "${FILE} isn't the one scripts/node-sha256.txt names: nothing was installed"
tar -xzf "${TMP}/${FILE}" -C "$TMP" --no-same-owner --no-same-permissions
UNPACKED="${TMP}/node-v${PIN}-linux-${ARCH}"
[[ -d "$UNPACKED" && ! -L "$UNPACKED" ]] || fail "${FILE} held no node-v${PIN}-linux-${ARCH} folder"
chmod -R u+rwX,go+rX,go-w "$UNPACKED"
if ! works "$UNPACKED"; then
  # What each says, asked as works() asks: as the service user, from /.
  said="$(cd / && as_svc "$UNPACKED/bin/node" --version 2>&1 | head -1 || true)"
  [[ "$said" == "v${PIN}" ]] || fail "Node ${PIN} doesn't run here: ${said}"
  fail "Node ${PIN}'s npm doesn't run here: $(cd / && as_svc env PATH="$UNPACKED/bin:/usr/bin:/bin" \
    "$UNPACKED/bin/npm" --version 2>&1 | head -1 || true)"
fi
rm -rf "$DEST"  # one that no longer works
mv -T "$UNPACKED" "$DEST"
ok "Node ${PIN} installed (${DEST}): Lumiverb's own, for its web build"
