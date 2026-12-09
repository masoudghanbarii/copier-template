# Handoff conventions (house style — from masoudghanbarii/copier-template v1)

A handoff is a self-contained contract for a unit of work, written into
`docs/handoffs/` before implementation starts. `/fix-ship` treats every
`Required` / `Fix spec` item as a mandatory acceptance criterion — not a menu.

## File naming

`YYYY-MM-DD_<topic>_handoff.md` (e.g. `2026-12-09_value_scan_backfill_handoff.md`).

## Required header

```markdown
Status: PENDING                      # flips to SHIPPED — <sha> (<date>) on delivery
```

`PARTIAL — <sha>` lists exactly what remains; `SUPERSEDED by <doc>` when
superseded. `BLOCKED`/`QA_NOT_RUN` keep it `PENDING` with a one-line note of
what is missing.

## Required body

- **Symptom / goal** — what is broken or missing, with evidence.
- **Required items** — the mandatory acceptance list (item → evidence table:
  code seam, CI test, runtime assertion). Coverage matrix is the gate.
- **Fix spec** — the implementation contract, seam by seam.
- **Runtime verification** — how to prove it live (probes, not procedures).
- Flag any `UNVERIFIED` fact you could not confirm (do not assume).

## Ledger

`docs/INDEX.md` carries one newest-first line per handoff: what it drives +
the ship commit when it flips. A shipped handoff without an INDEX line is a
delivery gap.
