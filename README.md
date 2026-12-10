# copier_template

<p align="center"><b>Stepping stone for new projects — the house agentic setup, dev flow, and README standards in one copy</b></p>

<p align="center">
  <a href="https://github.com/masoudghanbarii/copier-template/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/masoudghanbarii/copier-template/ci.yml?branch=master&style=flat-square&label=ci" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green?style=flat-square" alt="License: MIT"></a>
  <a href="https://www.python.org"><img src="https://img.shields.io/badge/python-3.12-blue?style=flat-square" alt="Python 3.12"></a>
  <a href="https://copier.readthedocs.io"><img src="https://img.shields.io/badge/made%20with-copier-blueviolet?style=flat-square" alt="Made with Copier"></a>
</p>

A [copier](https://copier.readthedocs.io) template: scaffold a new project
that is born with the agentic issue-handling daemon wired in, the `/fix-ship`
dev flow (seven-gate definition of done, worktree-per-ship, CI-wait
discipline), and the README standards adopted from `masoudghanbarii/spiral`.

## Usage

```bash
uvx copier copy gh:masoudghanbarii/copier-template my-new-project
cd my-new-project
git init -b master && git add -A && git commit -m "scaffold: new project from copier template"
git remote add origin gh:masoudghanbarii/my-new-project && git push -u origin master
```

Answer the questionnaire (`project_name`, `project_slug`,
`project_description`, `github_user`, `python_version`, `ci_runner`,
`area_labels`, `enable_issue_agent`, `enable_dev_flow`) and the render drops in:

- `AGENTS.md` + `.opencode/commands/fix-ship.md` — the dev flow and its conventions
- `issue-agent/` — the launchd daemon (`agent_daemon.py`, `setup.py`,
  `agent-report.sh`, secrets-free `config.example.json`) — smee relay + GitHub
  webhook, one daemon per machine, many repos served
- `scripts/` — `ship_init.sh` (worktree-per-ship isolation) and `release.sh`
  (green-CI-gated CalVer tag + GitHub Release)
- `labels.yml` + `scripts/sync_labels.py` (`just labels`) — the standard GitHub label set (type / status / priority / source / resolution / area) as code; see `docs/labels.md`
- `docs/README-standards.md` — the README house style, codified from
  `masoudghanbarii/spiral`
- `.github/workflows/ci.yml` — CI gate on the runner set you picked

## Layout

- `copier.yml` — the questionnaire; rendered content lives under `template/`
- `template/` — everything the new project receives (`_subdirectory: template`): WoW workflows (`ci.yml`, serialized `test-suites.yml`, conditional `deploy.yml` + `deploy_gate.sh`), `justfile` (`release`/`pending`), issue forms + schema drift-guard, `.githooks/`, the four `.opencode/commands/`, `issue-agent/`
- `docs/README-standards.md` — the README standards (required order + hard rules), also shipped into rendered projects
- `.github/workflows/ci.yml` — this repo's own CI: renders the template with
  copier and verifies expected files, interpolation, and compile/parse gates

This template repo is itself developed with the flow it ships — see
`docs/handoffs/README.md` for the handoff conventions and `.opencode` usage.

## Status

v1 implemented and CI-gated (render smoke on the self-hosted runner with
`uvx copier`): questionnaire, dev-flow command, issue-agent daemon (with the
2026-12-09 `runs_in_last_hour` type fix), generalized ship/release scripts,
README standards. Release = this repo's CalVer tag + GitHub Release; no CD
target.
