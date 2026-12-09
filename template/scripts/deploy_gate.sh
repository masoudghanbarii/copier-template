# NOTE: adapted from NyxProtocol (2026-12-09) — the >=4 suite jobs became
# ${MIN_FULL_SUITE_JOBS:-1} so a fresh project certifies from its first suite;
# raise it to match test-suites.yml as the project grows.
#!/usr/bin/env bash
# Release gate: (MIN_FULL_SUITE_JOBS env, default 1 — grow it as suites grow)
# Release gate: every commit being shipped (deployed..SHA) must have been proven by the
# FULL test suites.
#   * Directly: the exact shipped commit has a green `Full Test Suites` run (manual
#     dispatch). A commit is content-addressed, so this proves the landed tree bit for bit;
#     it is the fallback when a PR head was behind master at merge time (the up-to-date
#     proof below cannot apply) and the only proof for a direct push. Such a run may
#     necessarily happen after the merge — it still certifies the bytes that ship.
#   * Or via a merged PR whose final head commit has a green `ci` pull_request run with all
#     full-suite jobs successful, AND that PR head already contained master's tip at merge
#     time (was up to date), so the tested tree is the tree that landed.
#   * A commit with neither proof fails the gate.
#   * for TRUE MERGE commits, the PR's branch-internal commits are certified by the same
#     proof the merge tip gets (they are listed in the PR's commits[], so the up-to-date
#     approved head run covers them too — no per-commit manual run needed). #30
# Usage: deploy_gate.sh <sha> <owner/repo>      (needs `gh`, GH_TOKEN)
set -euo pipefail
sha=$1; repo=$2
fail=0
say() { echo "$*"; }

base=$(gh api "repos/$repo/commits/deployed" -q .sha 2>/dev/null || true)
commits=$sha
if [ -n "$base" ] && [ "$base" != "$sha" ]; then
  st=$(gh api "repos/$repo/compare/$base...$sha" -q .status)
  if [ "$st" = ahead ]; then
    commits=$(gh api --paginate "repos/$repo/compare/$base...$sha" -q '.commits[].sha')
  fi
fi

# Transition: commits older than the one that introduced this gate pre-date the rule and are
# covered only by the green-ci-on-tip check in deploy.yml.
since=$(git log --diff-filter=A --format=%H -- scripts/deploy_gate.sh 2>/dev/null | tail -1 || true)

# Per-PR info cache, one line per PR number: "<n> <head_sha> <merge_tip> <tip_parent>".
# The up-to-date proof is anchored on the MERGE TIP's first parent (master at merge time),
# so the exact same check serves the merge tip and its branch-internal commits.
prinfo=""
pr_get() { # $1 = pr number -> sets head, tip, parent (cached)
  local line
  line=$(printf '%s\n' "$prinfo" | grep "^$1 " || true)
  if [ -n "$line" ]; then
    head=$(printf '%s' "$line" | cut -d' ' -f2)
    tip=$(printf '%s' "$line" | cut -d' ' -f3)
    parent=$(printf '%s' "$line" | cut -d' ' -f4)
    return 0
  fi
  head=$(gh api "repos/$repo/pulls/$1" -q .head.sha)
  tip=$(gh api "repos/$repo/pulls/$1" -q .merge_commit_sha)
  parent=$(gh api "repos/$repo/commits/$tip" -q '.parents[0].sha')
  prinfo="${prinfo:+$prinfo
}$1 $head $tip $parent"
}

# certify_pr <c> <n> <label>: prove shipped commit c via merged PR n's head run.
certify_pr() {
  local c=$1 n=$2 label=$3 behind run good
  pr_get "$n"
  behind=$(gh api "repos/$repo/compare/$parent...$head" -q .behind_by)
  if [ "$behind" != 0 ]; then say "FAIL ${c:0:7} $label was $behind commit(s) behind master when merged (not tested on the landed tree)"; fail=1; return 0; fi
  run=$(gh api "repos/$repo/actions/workflows/ci.yml/runs?head_sha=$head&event=pull_request&per_page=50" -q '[.workflow_runs[]|select(.conclusion=="success")][0].id // empty')
  if [ -z "$run" ]; then say "FAIL ${c:0:7} $label has no green ci run on its final commit ${head:0:7}"; fail=1; return 0; fi
  good=$(gh api "repos/$repo/actions/runs/$run/jobs" --paginate -q '[.jobs[]|select(.name|startswith("full test suites"))|select(.conclusion=="success")]|length' | paste -sd+ - | bc)
  if [ "${good:-0}" -ge "${MIN_FULL_SUITE_JOBS:-1}" ]; then say "ok   ${c:0:7} $label full suites green on ${head:0:7} (up to date)"; else say "FAIL ${c:0:7} $label ci run $run did not run all full suites (green: ${good:-0}/4)"; fail=1; fi
  return 0
}

# First match in a newline-separated "sha n" map, or empty. Usage: n=$(map_get "$map" "$sha")
map_get() {
  local line
  line=$(printf '%s\n' "$1" | grep "^$2 " | head -1 || true)
  [ -n "$line" ] && printf '%s' "${line#* }"
  return 0
}

# Pre-pass: resolve merged-PR associations once for the whole ship range.
#   tip_pr: "sha n" for commits that ARE a PR's merge commit (squash or true-merge tip).
#   inside: "sha n" for the branch-internal commits of true-merge PRs (their commits[]).
tip_pr=""; inside=""
for c in $commits; do
  n=$(gh api "repos/$repo/commits/$c/pulls" -q ".[]|select(.merged_at!=null and .merge_commit_sha==\"$c\")|.number" | head -1)
  [ -z "$n" ] && continue
  tip_pr="${tip_pr:+$tip_pr
}$c $n"
  # A branch-internal commit c2 of that PR still resolves via commits/c2/pulls (with a
  # different merge_commit_sha), but fetching the PR's full commit list once is cheaper.
  while read -r sc; do
    [ -n "$sc" ] && inside="${inside:+$inside
}$sc $n"
  done < <(gh api --paginate "repos/$repo/pulls/$n/commits" -q '.[].sha')
done

for c in $commits; do
  if [ -n "$since" ] && ! git merge-base --is-ancestor "$since" "$c" 2>/dev/null; then
    say "skip ${c:0:7} predates the gate"; continue
  fi
  # Direct proof first: a green full-suites run on the EXACT shipped commit certifies the
  # landed tree regardless of PR-head freshness (see the header). Reaching the PR checks
  # below means this commit has no such run.
  ok=$(gh api "repos/$repo/actions/workflows/test-suites.yml/runs?head_sha=$c&per_page=50" -q '[.workflow_runs[]|select(.conclusion=="success")]|length')
  if [ "$ok" -ge 1 ]; then say "ok   ${c:0:7} full suites green on the landed commit (manual run)"; continue; fi
  n=$(map_get "$tip_pr" "$c")
  if [ -n "$n" ]; then certify_pr "$c" "$n" "PR #$n"; continue; fi
  n=$(map_get "$inside" "$c")
  if [ -n "$n" ]; then certify_pr "$c" "$n" "PR #$n (branch-internal of merge)"; continue; fi
  say "FAIL ${c:0:7} no merged PR and no manual full-suites run on the commit"; fail=1
done
exit $fail
