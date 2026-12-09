# Git hooks (core.hooksPath=.githooks)

## pre-push — affected-tests-only gate (W1, pre_push_hook_wedge_handoff.md)

Maps the pushed range's changed files to the test files that own them
(hand table in the hook: `map_tests_for_file`), runs those suites SERIALLY
(`-n0`, `--timeout=60 --timeout-method=signal`), never mixes agent-root and
broker-dir tests into one pytest invocation (the broker conftest re-shadows
`src` on purpose), and falls back to a small smoke subset for unmapped files.
Frontend changes typecheck + vitest. Docs-only pushes skip the gate.

- **Full suite is CI-only**: `.github/workflows/test-suites.yml`
  (broker job: 60-min cap + the conftest faulthandler watchdog arbitrates).
- **Why the old full-suite hook was replaced**: the `-n4` full broker suite
  wedged >20 min repeatedly (xdist SSE-tail worker churn, bisect pending
  under W2) and serial full runs (15-30 min) went stale before finishing in
  the shared checkout.
- **Concurrent-session mixed tree**: WARNED, not blocked (OQ3) — pass
  `--no-verify` to skip the gate entirely.
- Map maintenance: extend `map_tests_for_file` when a new source dir or test
  file pair appears. The smoke default keeps unmapped pushes gated, cheaply.
