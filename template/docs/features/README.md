# Feature records

Every user-visible change has a small record here, so anyone can answer
"what can this product do, and where did it come from?" without reading the
git history. [`docs/capabilities.md`](../capabilities.md) is generated from
these records and is the readable index.

## One record per shipped capability

A record is a Markdown file named `<issue>-<slug>.md`:

```markdown
---
issue: 123
pr: 124
area: core
status: shipped
date: 2026-01-01
---
# One-line capability title

What a user can now do, in one to three sentences. Say what changed for the
person using the product, not which functions you edited.
```

Front matter fields (all required):

| Field | Meaning |
| --- | --- |
| `issue` | The GitHub issue number this work belongs to (the pull request number when there is no tracked issue). |
| `pr` | The pull request that shipped it. |
| `area` | One of the areas in [`config.yml`](config.yml). |
| `status` | `shipped`, `partial` (a slice of the capability is live), or `reverted`. |
| `date` | The merge date, `YYYY-MM-DD`. |

The body starts with a `# ` title and stays under 15 non-empty lines. The
record is a product statement, not a changelog: no file list, no test names.

## When a record is required

A pull request that changes a path under `product_paths` in
[`config.yml`](config.yml) (and is not under `exempt_paths`) must add a new
record. `scripts/check_feature_record.py` runs on every pull request and
fails otherwise.

If the change genuinely has no user-visible effect (a refactor, a dependency
bump), put this line in the pull request description with a real reason:

```
no-feature-record: internal refactor, no behavior change
```

An empty reason is rejected. The escape hatch is audited by the description
in the pull request, not by a label.

## After adding a record

Regenerate the index and write a digest entry:

```bash
just capabilities       # or: scripts/gen_capabilities.py
scripts/gen_capabilities.py --check   # what CI runs: exit 1 when stale
just digest             # writes docs/digest/<today>.md
scripts/feature_records.py stats      # record count + validation errors
```

Commit the regenerated `docs/capabilities.md` with the record; CI fails on a
stale index.

## CI

`.github/workflows/ci.yml` runs the gate on every pull request with
`GH_TOKEN` from the workflow (the changed-file list comes from the `gh` CLI,
with a `git diff` fallback). When the changed files cannot be determined the
gate fails closed rather than passing silently. On a push it skips the gate
but still checks the index and the records.

## Template files

- [`_template/record.md`](_template/record.md) — copy this to start a record.
- [`_template/pull_request_section.md`](_template/pull_request_section.md) —
  the section the pull request template carries.
- [`_template/contributing_section.md`](_template/contributing_section.md) —
  the section `CONTRIBUTING.md` carries.

## Portability

The scripts are standard-library Python and read every project value from
`config.yml`; nothing in them names this project. To adopt this system in
another repository, copy `scripts/feature_records.py`,
`scripts/check_feature_record.py`, `scripts/gen_capabilities.py`,
`scripts/digest.sh`, this directory and `.github/PULL_REQUEST_TEMPLATE.md`,
then edit `config.yml`.
