#!/bin/bash
# agent-report.sh — progress reporter for issue-agent runs.
# usage: agent-report.sh <issue-number> <phase> [message]
#   phases: start | progress | warn | summary | done | fail
# Posts a formatted, marker-bearing comment on the triggering issue.

set -u
ISSUE="${1:-0}"
PHASE="${2:-progress}"
MSG="${3:-}"
RUN="${ISSUE_AGENT_RUN_ID:-0}"
MODEL="${ISSUE_AGENT_MODEL:-auto}"
MARKER="${ISSUE_AGENT_MARKER:-<!-- issue-agent:autonomous-run -->}"

case "$PHASE" in
  start)    ICON="🚀" ;;
  queued)   ICON="⏭" ;;
  progress) ICON="▶️" ;;
  warn)     ICON="⚠️" ;;
  summary)  ICON="✅" ;;
  done)     ICON="🏁" ;;
  fail)     ICON="❌" ;;
  *)        ICON="•" ;;
esac

BODY="${ICON} **Issue agent · run ${RUN} · ${PHASE}** · \`${MODEL}\`
${MSG:+
${MSG}}
${MARKER}"

if gh issue comment "$ISSUE" --body "$BODY" >/dev/null 2>&1; then
  exit 0
fi

# gh failed (offline / rate limit) — keep the text locally so nothing is lost
printf '%s\n' "$BODY" >> "${HOME}/.issue-agent-fallback.log"
exit 2
