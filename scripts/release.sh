#!/usr/bin/env bash
# Release Lumiverb: tag main, make the GitHub release, move the release branch
# to it (what Linux installs and updates take), and open the Homebrew tap's PR
# moving the formula to it (merge that PR to ship it to Macs: `brew upgrade
# lumiverb` then finds the new version).
#
#   scripts/release.sh v0.1.1 [--dry-run] [--accept-advisories]
#
# Tags origin/main as it is now, whatever is checked out here. --dry-run
# says what it would do and changes nothing. Before tagging, it audits what
# the release ships (scripts/audit_release.py: the Python packages the
# formula installs and the npm packages its build does) and stops at any
# advisory, unless --accept-advisories says each listed one was judged. One
# that stays, with no fix yet, goes in that script's ACCEPTED instead.
# Needs git, gh (signed in), uv and npm.
# Run again after a failure: a version already tagged and released goes
# straight to the release branch and the tap's PR, unless the tap has it
# already. While that PR is
# open, a run stops at the push (its branch exists): merge or close it first.
set -euo pipefail

GREEN='\033[0;32m'; RED='\033[0;31m'; BOLD='\033[1m'; NC='\033[0m'
step() { echo -e "\n${BOLD}=== $1 ===${NC}"; }
ok()   { echo -e "${GREEN}  ✓${NC} $1"; }
fail() { echo -e "${RED}  ✗ $1${NC}" >&2; exit 1; }

REPO="bubbafat/lumiverb"
TAP="bubbafat/homebrew-lumiverb"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

VERSION="${1:-}"
DRY_RUN=false
ACCEPT_ADVISORIES=false
for flag in "${@:2}"; do
  case "$flag" in
    --dry-run) DRY_RUN=true ;;
    --accept-advisories) ACCEPT_ADVISORIES=true ;;
    *) fail "Not an option: ${flag} (--dry-run, --accept-advisories)" ;;
  esac
done
[[ "$VERSION" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Say the version: scripts/release.sh vX.Y.Z [--dry-run] [--accept-advisories]"
for tool in gh uv npm; do command -v "$tool" >/dev/null || fail "${tool} isn't installed"; done
[[ "$(git remote get-url origin 2>/dev/null)" == *"${REPO}"* ]] || fail "Run it in a Lumiverb checkout (origin: ${REPO})"

step "What it releases"
git fetch -q origin main
COMMIT="$(git rev-parse origin/main)"
ARCHIVE="https://github.com/${REPO}/archive/refs/tags/${VERSION}.tar.gz"
TAGGED=false
if git ls-remote --exit-code --tags origin "refs/tags/${VERSION}" >/dev/null; then
  TAGGED=true
  if gh api "repos/${TAP}/contents/Formula/lumiverb.rb" --jq .content | base64 --decode | grep -qF "$ARCHIVE"; then
    fail "${VERSION} is released already, and the tap has it"
  fi
  gh release view "$VERSION" --repo "$REPO" >/dev/null 2>&1 || fail "${VERSION} is tagged but has no GitHub release: make it by hand, then run this again"
  # The tag's commit: main may have moved on since.
  git fetch -q origin "refs/tags/${VERSION}"
  COMMIT="$(git rev-parse 'FETCH_HEAD^{commit}')"
  ok "${VERSION} is tagged and released; the release branch and the tap's PR are still to do"
else
  ok "${VERSION} = main at $(git log -1 --format='%h %s' "$COMMIT")"
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
if ! $TAGGED; then
  # The tap's formula takes its Node line from this file (below, from the archive): one that isn't a version
  # would stop this after the tag and the release, so it's read here first. As install-node.sh reads it.
  PIN_HERE="$(git show "${COMMIT}:src/ui/web/.node-version" 2>/dev/null | head -c 64 || true)"
  [[ "$PIN_HERE" =~ ^(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})$ ]] \
    || fail "src/ui/web/.node-version isn't a Node version on main: the tap's formula takes its Node line from it"
  ok "Node ${PIN_HERE}: the tap's formula builds with node@${PIN_HERE%%.*}"

  step "Advisories in what it ships"
  gh api "repos/${TAP}/contents/Formula/lumiverb.rb" --jq .content | base64 --decode > "${WORK}/formula.rb"
  set +e
  python3 "${HERE}/audit_release.py" "$COMMIT" "${WORK}/formula.rb"
  AUDIT=$?
  set -e
  if [[ $AUDIT -eq 0 ]]; then
    ok "None left to judge"
  elif [[ $AUDIT -eq 3 ]] && $ACCEPT_ADVISORIES; then
    ok "Released with the advisories above (--accept-advisories)"
  elif [[ $AUDIT -eq 3 ]] && $DRY_RUN; then
    ok "Would stop here: upgrade them, or judge each and run again with --accept-advisories"
  elif [[ $AUDIT -eq 3 ]]; then
    fail "Advisories in what it ships (above): upgrade them, or judge each and run again with --accept-advisories"
  else
    fail "The audit couldn't run (above)"
  fi
fi
if $DRY_RUN; then
  $TAGGED || ok "Would tag it and make the GitHub release"
  ok "Would move the release branch to it: Linux installs and updates take it from there"
  ok "Would open a tap PR with ${ARCHIVE}, its sha256 and the Node line its src/ui/web/.node-version pins"
  exit 0
fi

if ! $TAGGED; then
  step "Tag and release"
  git tag -a "$VERSION" "$COMMIT" -m "Lumiverb ${VERSION}"
  git push -q origin "refs/tags/${VERSION}"
  gh release create "$VERSION" --repo "$REPO" --title "Lumiverb ${VERSION}" --generate-notes >/dev/null
  ok "Released ${VERSION}"
fi

step "The release branch"
# What Linux installs and updates take (deploy-*.sh, update.sh). Before the tap's PR, so that a run that got as far as
# the tap has moved it. Never forced: git refuses to take it back to an older release.
git push -q origin "${COMMIT}:refs/heads/release"
ok "release = ${VERSION}: Linux installs and updates take it from now on"

step "The tap's PR"
# GitHub makes the archive on first request: the sha256 is of what Homebrew will download.
curl -fsSL "$ARCHIVE" -o "${WORK}/release.tar.gz"
if command -v sha256sum >/dev/null; then HASH=(sha256sum); else HASH=(shasum -a 256); fi
SHA256="$("${HASH[@]}" "${WORK}/release.tar.gz" | cut -d' ' -f1)"
[[ "$SHA256" =~ ^[0-9a-f]{64}$ ]] || fail "Couldn't hash the release archive"
# The Mac builds with the Node line Linux installs do: the one the release pins (GitHub's folder drops the v).
NODE_PIN="$(tar -xzOf "${WORK}/release.tar.gz" "lumiverb-${VERSION#v}/src/ui/web/.node-version" 2>/dev/null \
  | head -c 64 || true)"
[[ -n "$NODE_PIN" ]] || fail "The release has no src/ui/web/.node-version: give the tap's formula its Node by hand"
gh repo clone "$TAP" "${WORK}/tap" -- -q
python3 "${HERE}/bump_formula.py" "${WORK}/tap/Formula/lumiverb.rb" "$ARCHIVE" "$SHA256" "$NODE_PIN"
git -C "${WORK}/tap" switch -q -c "lumiverb-${VERSION}"
git -C "${WORK}/tap" commit -q -am "lumiverb ${VERSION}"
git -C "${WORK}/tap" push -q origin "lumiverb-${VERSION}"
URL="$(gh pr create --repo "$TAP" --base main --head "lumiverb-${VERSION}" --title "lumiverb ${VERSION}" \
  --body "The formula moves to Lumiverb ${VERSION} (${ARCHIVE}, sha256 ${SHA256}), built with node@${NODE_PIN%%.*}. Merge it to ship: \`brew upgrade lumiverb\` then finds it, and the service restarts into it by itself.")"
ok "Tap PR: ${URL}"
