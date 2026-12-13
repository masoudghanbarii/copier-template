#!/usr/bin/env bash
# digest.sh - write docs/digest/<YYYY-MM-DD>.md from the feature records.
#
#   scripts/digest.sh              # today, records from the last 7 days
#   scripts/digest.sh 2026-12-13   # a specific date
#   scripts/digest.sh 2026-12-13 14  # a 14-day window
#
# Standard library only; every project value comes from docs/features/config.yml.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATE="${1:-$(date +%Y-%m-%d)}"
DAYS="${2:-7}"
OUT="$ROOT/docs/digest/$DATE.md"

mkdir -p "$ROOT/docs/digest"
python3 - "$ROOT" "$DATE" "$DAYS" "$OUT" <<'PY'
import datetime
import os
import sys

root, date, days, out = sys.argv[1:5]
sys.path.insert(0, os.path.join(root, "scripts"))
import feature_records as fr

try:
    end = datetime.date.fromisoformat(date)
except ValueError:
    print("digest.sh: %r is not YYYY-MM-DD" % date, file=sys.stderr)
    raise SystemExit(2)
start = end - datetime.timedelta(days=int(days) - 1)

config = fr.load_config(root)
records = [r for r in fr.iter_records(root) if r["valid"]]
invalid = [r for r in fr.iter_records(root) if not r["valid"]]


def in_window(r):
    try:
        day = datetime.date.fromisoformat(r["meta"].get("date", ""))
    except ValueError:
        return False
    return start <= day <= end


window = sorted((r for r in records if in_window(r)),
                key=lambda r: (r["meta"].get("date", ""),
                               int(r["meta"].get("issue", 0) or 0)))
# Newest first, but keep each area's rows together for reading.
order = list(config.get("areas", []))
by_area = {}
for r in window:
    by_area.setdefault(r["meta"].get("area", ""), []).append(r)

counts = {"shipped": 0, "partial": 0, "reverted": 0}
for r in records:
    status = r["meta"].get("status", "")
    counts[status] = counts.get(status, 0) + 1

lines = [
    "# Digest — %s" % date,
    "",
    "Window: %s → %s · **%d** feature(s) landed · %d total records"
    % (start.isoformat(), end.isoformat(), len(window), len(records)),
    "",
]
if not window:
    lines.append("_No feature records in this window._")
    lines.append("")
for area in order + [a for a in by_area if a not in order]:
    rows = by_area.get(area)
    if not rows:
        continue
    lines.append("## %s (%d)" % (area, len(rows)))
    lines.append("")
    for r in sorted(rows, key=lambda r: r["meta"].get("date", ""), reverse=True):
        meta = r["meta"]
        marker = "" if meta.get("status") == "shipped" else " _(%s)_" % meta["status"]
        lines.append("- **%s** — #%s%s" % (r["title"] or "(untitled)",
                                           meta.get("issue", "?"), marker))
    lines.append("")
lines.append("## Health")
lines.append("")
lines.append("- Records: %d valid, %d invalid" % (len(records), len(invalid)))
lines.append("- Status: shipped %d · partial %d · reverted %d"
             % (counts.get("shipped", 0), counts.get("partial", 0),
                counts.get("reverted", 0)))
lines.append("- Full index: [`docs/capabilities.md`](../capabilities.md)")
lines.append("")

with open(out, "w", encoding="utf-8") as fh:
    fh.write("\n".join(lines))
if invalid:
    print("WARNING: %d invalid record(s); run scripts/feature_records.py stats"
          % len(invalid), file=sys.stderr)
print("wrote %s (%d feature(s))" % (os.path.relpath(out, root), len(window)))
PY
