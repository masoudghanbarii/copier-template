# Change digests

`scripts/digest.sh [YYYY-MM-DD] [days]` writes `YYYY-MM-DD.md` here: the
feature records merged in the window (default: today, last 7 days), grouped
by capability area, plus record-health counts.

```bash
just digest                    # today
bash scripts/digest.sh 2026-01-15 14
```

Digests are written by hand at a release or at the end of a working session;
they are prose snapshots, not generated on every push. The canonical,
always-current list is [`docs/capabilities.md`](../capabilities.md).
