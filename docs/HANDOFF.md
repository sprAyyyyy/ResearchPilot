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

## Day 1 agent foundation, 2026-12-03

The owner authorized Day 1 after reporting that post-merge Phase 0 CI passed. Branch `day/01-foundation` started at `8ff76db53346b7dff39c8b46cd2eb8567fd93012`, which matched the observed remote `main`. The local verification used Python 3.12.14 and uv 0.13.9.

```sh
export UV_CACHE_DIR="$PWD/.cache/uv"
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
uv run --locked --offline python -m researchpilot.cli
MAX_MODEL_CALLS=1 uv run --locked --offline python -m researchpilot.cli
```

Ruff exited 0 with `All checks passed!`. Pytest exited 0 with 30 passed, including all 9 Phase 0 checks. The offline CLI exited 0 with this trace:

```text
Offline fake model | search data: synthetic offline fixtures
model 1: requested
tool 1: search_fixture_papers requested
tool 1: ok (2 fixtures)
model 2: requested
stop: complete
Synthetic fixture matches: Synthetic benchmark for sparse retrieval, Synthetic benchmark for dense retrieval.
Calls: model=2, tool=1
```

The capped CLI exited 1 with `stop: model_limit` and `Calls: model=1, tool=1`. The live configuration preflight exited 2 with blank provider, model, and API key settings. Mock HTTP tests verified role serialization, tool ID correlation, and sanitized failures without hitting the provider.

### Optional real-model smoke

Obtain separate owner authorization for billable calls, confirm the spending limit and model, and provision access to `api.openai.com` if the environment restricts it. Configure `LLM_PROVIDER=openai`, `LLM_MODEL` with the approved tool-capable Chat Completions model, and `OPENAI_API_KEY` securely via the environment. From the checkout, run:

```sh
uv run --locked --offline python -m researchpilot.cli --live-smoke
```

The uv offline option applies to dependency resolution. The CLI flag explicitly enables HTTPS requests. The smoke sends a fixed public fixture question, with at most two model requests, one tool attempt, up to 256 completion tokens per request, and a run deadline of at most 30 seconds. A passing run observes the two synthetic fixtures and receives a final model response. The real smoke was unrun and live model compatibility and cost remain unverified.

### Scope and proposed PR

The proposed PR title is **Day 1 — bounded agent foundation and fixture tool calling**. Base `main`, head `day/01-foundation`. Review the typed contracts, fixture tool, explicit loop, offline CLI, optional OpenAI adapter, test evidence above, and [learning guide](learning/day-01.md).

The CLI uses a fixed demonstration question. Its lexical fixture search has no academic backend or evidence verification. The deadline cancels cooperative async operations, and the smoke has no retries. Day 2 academic provider work requires separate owner approval.
