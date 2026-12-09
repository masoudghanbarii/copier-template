# README standards (house style, adopted from masoudghanbarii/spiral)

Every README in a new project follows this shape. Terse, factual, no marketing.

## Required order

1. **H1** — the project slug, lowercase (`# software_factory` style: `# {{ project_slug }}`).
2. **Centered tagline** — `<p align="center"><b>Name — one-line what-it-is</b></p>`. Logo if one exists, width ~160, same block.
3. **What it is** — one short paragraph. Who/what it serves, no roadmap, no adjectives.
4. **Provenance / decisions** (when non-obvious) — dated, first-person quote of the verbatim user decision when work was re-scoped ("Re-scoped out of X by explicit user decision (2026-12-09): *"..."*"").
5. **Run** — the exact command(s) with flags documented inline ("Flags: `--port 8321`, `--bind 127.0.0.1` — any other value refuses with exit 2"). Default-safe posture spelled out (loopback only, no login, etc.).
6. **Contract / API** — the machine-facing contract as a fenced block (json/yaml), field-by-field.
7. **Layout** — one line per file/dir with its purpose ("`scripts/agent_dashboard.py` — thin stdlib HTTP server (binds 127.0.0.1 only)").
8. **Status** — what is implemented and CI-gated, the driving handoff pointer (`docs/handoffs/...`), and the release posture ("Release = this repo's tagged artifact (no CD target; run locally per the section above)").

## Hard rules

- Terse and factual. No "🚀 Getting started with your exciting journey!".
- Commands are copy-pasteable and runnable as written.
- Every claim in Status must be provable from the repo (tests, CI runs, docs).
- Handoffs under `docs/handoffs/` carry `Status:` headers that flip to `SHIPPED — <sha> (<date>)` on delivery (guard against drift).
- The README never promises what CI does not verify.
