# Labels

The label set lives in `labels.yml` (single source of truth). Apply it with
`just labels`; preview with `just labels --dry-run`. The sync only creates and
updates labels — it never deletes. Put at most **one label per group** on an issue.

| Group | Labels | Meaning |
|---|---|---|
| Type | `bug` `enhancement` `documentation` `question` `security` `chore` | What kind of work it is |
| Status | `needs-triage` `ready-for-agent` `blocked` `agent-run` | Pipeline state. `agent-run` is set only by the issue-agent runner |
| Priority | `P0-critical` `P1-high` `P2-normal` `P3-low` | Order of work. P0 = data loss, security, system down |
| Source | `upstream` | Mined from other software factories |
| Resolution | `duplicate` `wontfix` `invalid` `not-affected` | How it was closed |
| Contributor | `good first issue` `help wanted` `accessibility` | GitHub defaults |
| Area | `area:<name>` | Which part of the project it touches; set in `labels.yml` via the `area_labels` answer |

Color families: red = urgent/security, yellow = needs attention, green = go/low
risk, blue = area/info, grey = resolution, purple = source/question.

Rules for agents and humans:
- Only use labels defined in `labels.yml`; add a new one there first (PR), then run `just labels`.
- `scripts/validate_issue_templates.py` fails if an issue form uses a label that `labels.yml` does not define.
