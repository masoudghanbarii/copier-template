#!/usr/bin/env bash
# Cut a GitHub Release off the green master tip (house dev flow, Stage 3,
# from masoudghanbarii/copier-template v1). No deploy step — this template
# has no CD target; release = tagged artifact. Add a release-triggered
# deploy workflow if the project gains one.
#
#   1. refuse if master has unpushed commits
#   2. wait for a green `ci` run on the origin/master tip (≤30 min)
#   3. cut CalVer tag vYYYY.MM.DD.N + `gh release create --generate-notes`
#
# Usage: release.sh [--yes] [vTAG]     (--yes skips the confirm prompt)
set -euo pipefail
REPO="$(git rev-parse --show-toplevel | xargs basename)"; REPO="$(git -C "$(git rev-parse --show-toplevel)" remote get-url origin | sed -E 's#.*[:/]([^/]+/[^/.]+)(\.git)?$#\1#')"
YES=0; TAG=""
for a in "$@"; do case "$a" in --yes|-y) YES=1;; v*) TAG="$a";; *) echo "unknown arg: $a" >&2; exit 2;; esac; done
cd "$(git rev-parse --show-toplevel)"
git fetch -q origin master --tags

SHA="$(git rev-parse origin/master)"
BR="$(git branch --show-current)"
if [[ $BR == master ]]; then
  ahead="$(git rev-list --count origin/master..HEAD)"
  [[ $ahead -eq 0 ]] || { echo "master has $ahead unpushed commit(s): git push first" >&2; exit 1; }
fi

GREEN=""
if GREEN="$(gh run list -R "$REPO" --workflow ci.yml --commit "$SHA" --limit 1 --json status,conclusion -q '.[0] | "\(.status) \(.conclusion)"' 2>/dev/null)"; then
  [[ ${GREEN%% *} == completed && ${GREEN#* } == success ]] || GREEN=""
fi
if [[ -z $GREEN ]]; then
  echo "waiting for green ci on ${SHA:0:8} (dispatching one if needed) ..."
  gh workflow run ci.yml -R "$REPO" --ref master >/dev/null 2>&1 || true
  waited=0
  while :; do
    read -r st concl <<<"$(gh run list -R "$REPO" --workflow ci.yml --commit "$SHA" --limit 1 --json status,conclusion -q '.[0] | "\(.status) \(.conclusion // \"\")"' 2>/dev/null || echo "x -")"
    if [[ $st == completed ]]; then
      [[ $concl == success ]] && { break; } || { echo "ci finished: $concl — not releasing" >&2; exit 1; }
    fi
    (( waited += 20 < 1800 )) || { echo "timed out waiting for ci (30 min)" >&2; exit 1; }
    sleep 20
  done
fi

if [[ -z $TAG ]]; then
  day="v$(date -u +%Y.%m.%d)"; n=1
  while git rev-parse -q --verify "refs/tags/$day.$n" >/dev/null || gh release view "$day.$n" -R "$REPO" >/dev/null 2>&1; do n=$((n+1)); done
  TAG="$day.$n"
fi

if [[ $YES != 1 ]]; then
  echo "Release $TAG at ${SHA:0:8}. Continue? [y/N]"
  read -r ans; [[ ${ans,,} == y* ]] || { echo "aborted"; exit 1; }
fi

gh release create "$TAG" -R "$REPO" --target "$SHA" --generate-notes >/dev/null
echo "published $TAG (target ${SHA:0:8}): https://github.com/$REPO/releases/tag/$TAG"
