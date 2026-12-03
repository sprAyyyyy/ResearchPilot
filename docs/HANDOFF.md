# Handoff

## Phase 0 repository bootstrap, 2026-12-03

Baseline `fb1896a7a092f9e8837166e67b8cfd4e73b7ba14`, verified against GitHub `main`. Review branch `phase/0-bootstrap`.

- Packaging and tooling: `.python-version`, `pyproject.toml`, and `uv.lock`.
- Runtime and tests: `src/researchpilot/__init__.py`, `src/researchpilot/config.py`, and `tests/test_bootstrap.py`.
- Automation: `.github/workflows/ci.yml`.
- Documentation: `README.md`, `PROGRESS.md`, `docs/HANDOFF.md`, and `docs/DECISIONS.md`.

## Reproduce from the checkout

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
```

On Linux with Python 3.12.14 and uv 0.13.9, the locked sync exited 0, Ruff exited 0, and pytest exited 0 with 9 passed. The suite checks installed-package metadata and imports, settings defaults and overrides, on-demand environment reads, invalid values, key omission from settings repr, and an in-memory SQLite round trip. A fresh non-editable install also passed both checks, and the installed package imported in isolated Python outside the checkout. The GitHub Actions workflow runs the same lint and test commands after sync. Hosted CI runs on GitHub after push and pull request creation.

## Owner review and next task

Run the commands above and explain the tradeoff of using exported environment variables for Phase 0 configuration. The owner approved the Phase 0 pull request. Day 1 implementation requires a separate approval. Day 1 needs a provider and model decision before a live test, and a verified spend limit if using a paid endpoint.

The hosted option is a configured OpenAI model with tool calling. Its cost depends on the chosen model and actual input and output tokens. The local option is Ollama with a tool-capable model. Its feasibility depends on hardware, model availability, and tool-call behavior. Current cloud policy blocked direct pricing and Ollama documentation requests during this task. No provider calls or spend measurements were made. The existing $20 proposal is an experiment cap for owner review. Confirm rates before any paid smoke test. Project license selection remains with the owner.
