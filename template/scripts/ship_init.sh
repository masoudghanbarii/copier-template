#!/usr/bin/env bash
# /fix-ship SOP — isolated ship workspace (house convention, from
# masoudghanbarii/copier-template v1).
#
# Why: concurrent sessions share ONE working tree and one checked-out branch.
# A ship committed there lands on the other session's branch, stacked over
# THEIR unpushed commits. This script gives each ship its own branch cut from
# the REMOTE tip plus its own worktree, while the main checkout stays
# untouched.
#
# Usage: scripts/ship_init.sh <topic> [base-ref]
#   topic   -> branch ship/<topic>, worktree /tmp/opencode/ship-<topic>
set -euo pipefail

TOPIC=${1:?usage: scripts/ship_init.sh <topic> [base-ref]}
BASE=${2:-}
REPO_ROOT=$(git rev-parse --show-toplevel)
BR="ship/$TOPIC"
WT="/tmp/opencode/ship-$TOPIC"

git fetch origin --quiet
if [[ -z $BASE ]]; then
  CUR=$(git branch --show-current)
  if [[ -n $CUR ]] && git ls-remote --exit-code --heads origin "$CUR" >/dev/null 2>&1; then
    BASE="origin/$CUR"
  else
    BASE="origin/master"
  fi
fi

if ! git cat-file -e "$BR"^{commit} 2>/dev/null; then
  git branch "$BR" "$BASE"
fi
if ! git worktree list | grep -q " $WT("; then
  git worktree add "$WT" "$BR"
fi

# Deps resolution for typecheck/builds inside the worktree: symlink the MAIN
# checkout's node_modules at the SAME path when one exists there (a real dir
# with installed deps); otherwise skip — the repo may not have web deps.
link_nm() { # $1 = path relative to the worktree root
  local rel=$1
  if [[ -e "$REPO_ROOT/$rel" ]]; then
    ln -sfn "$REPO_ROOT/$rel" "$WT/$rel"
  fi
}
if [[ -e "$REPO_ROOT/node_modules/dashboard/web" ]] || [[ -e "$REPO_ROOT/dashboard/web/package.json" ]]; then
  link_nm node_modules
  link_nm dashboard/node_modules
  link_nm dashboard/web/node_modules
fi
# Symlinks are untracked and must never be staged.

echo "SHIP_BRANCH=$BR"
echo "SHIP_WORKTREE=$WT"
echo "SHIP_BASE=$BASE (=$(git -C "$WT" rev-parse --short HEAD))"
echo "All implement/QA/build work cd's into the worktree; commit + push from there."
