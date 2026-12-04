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

## Day 2 academic search, 2026-12-03

Branch `day/02-academic-search` starts at
`689068c52f2dcfe010a0d6efe393ff18c2cce57f`. The local baseline matched remote
`main` and passed 30 tests before any edits. Cloud ran Python 3.12.14 and the
existing HTTPX 0.28.1 lock. The OpenAlex network rule was enforced and the
configured credential binding was ready. The authenticated quota endpoint and
initial one-result search returned HTTP 200. Quota reported a $1 daily
allowance, $1 initially remaining, and $0 prepaid balance. No credits were
purchased and no LLM was called.

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
uv run --locked --offline python -m researchpilot.cli
uv run --locked --offline python -m researchpilot.cli --academic-search "information retrieval" --limit 1 --cache-path .cache/day02-demo.sqlite3
uv run --locked --offline python -m researchpilot.cli --academic-search "information retrieval" --limit 1 --cache-path .cache/day02-demo.sqlite3
```

Locked sync exited 0. Ruff exited 0 with `All checks passed!`. Pytest exited
0 with 78 passing tests (30 original and 48 additional). The offline CLI
exited 0 with two synthetic retrieval fixtures, two fake model calls and one
tool call. The live academic CLI exited 0 with a cache miss and one record.
Repeating the academic command exited 0 with a cache hit and the same original
retrieval timestamp. A separate direct live call to
`OpenAlexProvider.get_paper("W1660390307")` also exited 0.

| Mode | Verified record or trace |
|---|---|
| OpenAlex HTTP search | [Modern Information Retrieval](https://openalex.org/W1660390307), 1999, `openalex:W1660390307`. No DOI provided. OpenAlex OA flag false and retraction flag false. Abstract available. |
| Cached OpenAlex | Same record, original retrieval time `2026-12-04T04:54:44.485570+00:00` (UTC). |
| Offline fixture demo | Synthetic benchmark for sparse retrieval and Synthetic benchmark for dense retrieval. |

### Scope and proposed PR

**Day 2 — OpenAlex academic search with provenance and SQLite caching**
targets `main` from local branch `day/02-academic-search`. Review
`academic.py`, `openalex.py`, `cache.py`, registry integration, CLI and settings
changes, the deterministic test suite, and the
[Day 2 learning guide](learning/day-02.md).

Search returns at most 20 works and scans at most three pages, so duplicates
or missing IDs can reduce the result count. OpenAlex metadata and indexing
can change. The local cache refreshes expired entries on reuse and has no
eviction sweep or concurrent request coalescing. The free-tier check is a
point-in-time observation. A shared account can change allowance while a
request is running. Use the owner's configured free account for the demo.
The hosted model smoke remains fixture-only. Academic tool routing was
verified with an offline fake model and with the actual Chat Completions
adapter on MockTransport. The next planned work requires
owner approval.


### PR #3 independent review follow-up

`OpenAIProvider` reads tool specifications from its `tool_registry`, which
the agent also uses for dispatch. Use `ToolRegistry.for_academic(academic)`
with the adapter's `tool_registry` argument to enable only `search_papers`
and `get_paper`. This configuration defaults to automatic tool selection.
The fixture smoke retains the forced fixture search on its initial turn.
The academic CLI remains a direct OpenAlex client.

`get_paper` requires the returned canonical work ID to match the requested ID
before caching. Redirects and merged-work aliases are rejected. The cache
schema version changed to 2, so entries created before this validation are
bypassed and refreshed on demand.

Locked offline sync, Ruff and the complete offline suite each exited 0.
Pytest reported 83 passing tests, including the original 78 tests. The new
MockTransport tests verify the academic-only model payload, correlated
search and lookup tool turns, rejection of fixture calls and invalid
arguments, and successful completion. Singleton tests verify matching IDs,
rejected redirects and `miss, miss, hit` following a mismatch and then a
matching response. No live OpenAI or OpenAlex calls were made for the fixes.
