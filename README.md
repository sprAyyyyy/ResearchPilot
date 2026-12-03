# ResearchPilot
Autonomous Evidence-Grounded Scientific Research Agent

Planning baseline, 2026-12-03. Independent portfolio project with a Phase 0 package and offline checks. Owner approval is required for scope changes. Recommended schedule: Dec 4–17, 2026 (4–6 hours/day). MVP Dec 10; V1.0 target Dec 17.

## Start here
1. This repository is public by explicit owner decision. Review licenses, secrets and data before every commit.
2. Read `AGENTS.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `eval/PROTOCOL.md` and `docs/ROADMAP.md`.
3. Use Codex with `prompts/00_BOOTSTRAP.md`, then one daily prompt at a time. Do not run future days automatically.
4. Verify the daily evidence yourself, then approve the next task. Update `PROGRESS.md` and `docs/HANDOFF.md`.

## Product goal
A research question becomes a bounded, evidence-grounded literature investigation with reproducible search provenance, source-linked claims, limitations and a downloadable Markdown report. This is an exploratory literature assistant, not a systematic-review or clinical-advice system.

## Planned stack
Python 3.11 or 3.12; uv; LangChain/LangGraph; configurable LLM; httpx; Pydantic; SQLite; ChromaDB; MCP Python SDK; FastAPI; Streamlit; pytest; Ruff; Docker. Phase 0 uses Python 3.12 and locks only its development tools. Evaluate integration dependencies as their milestones begin. No real keys in repository. See architecture and evaluation protocol for explicit constraints.

## Run the Phase 0 checks

Use Python 3.12 and uv (verified with uv 0.13.9) from the repository root.

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
```

The initial sync may fetch packages from PyPI. The checks run after that sync and require no API keys or provider calls. [`.env.example`](.env.example) lists the supported environment variables. `researchpilot.config.load_settings()` reads exported variables when called. Configure them through your shell or environment settings.

## Status
Phase 0 includes an installable package, settings loader, and offline checks. Application development starts on Day 1 after owner approval. See [the handoff](docs/HANDOFF.md) for verification results and remaining decisions.
