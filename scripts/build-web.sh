#!/usr/bin/env bash
# Build the web UI beside the one being served, then switch to it in one step.
#
# Run as the service user (update-web.sh and deploy-web.sh do):
#   sudo -u lumiverb bash /opt/lumiverb/scripts/build-web.sh
#
# nginx serves src/ui/web/dist, a link to builds/a or builds/b. The new build goes
# into the other one, then a rename moves the link, so a visitor gets the old build
# or the new one, never an empty folder. (A build inside the folder nginx serves
# answered 403 while Vite emptied it: 67 ms on the test machine.) A failed build
# leaves the site as it was. The build before stays in its slot until the next one.
#
# The app is one bundle today. A part loaded later (React.lazy, import()) would need
# the build before's files served beside the new ones, for pages opened before a switch.
set -euo pipefail

fail() { echo "build-web.sh: $1" >&2; exit 1; }
[[ "$(id -u)" -ne 0 ]] || fail "run it as the service user (sudo -u lumiverb bash $0), not as root"

cd "$(dirname "$0")/../src/ui/web"

# One build at a time: two would both pick the slot not served, and the second would empty it once it was.
mkdir -p builds
exec 9>builds/.lock
flock -n 9 || fail "another web build is running (it holds src/ui/web/builds/.lock)"

live=""
if [[ -L dist ]]; then
  live="$(basename "$(readlink dist)")"
fi
next=a
[[ "$live" == a ]] && next=b
if [[ -e dist && "$(realpath dist)" == "$(realpath -m "builds/$next")" ]]; then
  fail "dist already points at builds/$next: not building into the folder being served"
fi

npm ci --no-audit --no-fund
# package.json's build is `tsc -b && vite build`, so these words reach vite build.
npm run build -- --outDir "builds/$next" --emptyOutDir
[[ -f "builds/$next/index.html" ]] || fail "the build made no builds/$next/index.html"

rm -rf dist.next
ln -s "builds/$next" dist.next
if [[ -d dist && ! -L dist ]]; then
  # Once, on an install from before the slots: its build goes in the other slot.
  old=b
  [[ "$next" == b ]] && old=a
  rm -rf "builds/$old"
  mv -T dist "builds/$old"
fi
mv -T dist.next dist
echo "Serving builds/$next"
