# GitHub initialization and engineering workflow

Repository: https://github.com/sprAyyyyy/ResearchPilot (public by explicit owner decision, 2026-12-03). Use Codex web with the repository; no local terminal is required for this Phase 0 documentation upload. GitHub Desktop is an optional local alternative. Reconcile any existing README or files rather than deleting them. Never paste tokens into source.

## Layout after implementation
```
ResearchPilot/
  AGENTS.md README.md PROGRESS.md .gitignore .env.example
  pyproject.toml uv.lock
  docs/ (PRD, ARCHITECTURE, ROADMAP, HANDOFF, DECISIONS, GITHUB, learning/)
  prompts/ (bootstrap + daily prompts)
  src/researchpilot/ (config, schemas, providers/, retrieval/, tools/, graph/, verification/, api/, cli.py)
  mcp_server/ (read-only server entrypoint)
  frontend/ (Streamlit)
  eval/ (protocol, cases, manifest, runner, report)
  tests/ (unit, integration, safety, replay)
  scripts/ (bootstrap corpus, demo, run evaluation)
  .github/workflows/ci.yml
  Dockerfile compose.yaml
```
Branches: `day/01-foundation` etc. PR checklist: scope, tests, demo, known failures, secrets/license review, handoff. Main is stable; tags v0.1.0 and v1.0.0 only after owner gate. CI offline by default; live API tests manual opt-in. Public release only after privacy, license, data checks; MIT proposed for original code only, not third-party papers. Add attribution and reproducible data fetching. Avoid posting API logs with keys, abstracts without permission, private research, or copied training code.
