<!-- Pull request template. Keep it short: the checks read the body. -->

## What changed

<!-- One short paragraph: the outcome for the user. -->

## Checklist

- [ ] Tests cover the new behavior (CI runs the full suites on this PR).
- [ ] `scripts/ci.sh fast` passes locally.
- [ ] Feature record: added `docs/features/<issue>-<slug>.md` and ran
      `scripts/gen_capabilities.py` — **or** this change has no user-visible
      effect, stated below.
- [ ] `no-feature-record: <reason>` (delete this line when a record is added)

## Issue

Closes #
