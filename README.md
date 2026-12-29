# ResearchPilot

**Full-text Deep Review** · Windows preview 0.5 · 中文 / English

Ask a research question, review what the agent actually read and follow a citation
back to the page or section that supports it. The workbench combines live academic
search with papers you provide. It keeps missing evidence visible.

[Read the live case study](docs/demo/full-text-review/README.md) · [Run the workbench](live_review/README.md) · [Inspect the implementation](live_review/deep.py)

> **Example**
>
> When adults run or cycle, does listening to music they like lower perceived effort
> or improve performance? Separate fixed workloads, incremental tests and time trials.

| From a single live run | What the agent processed |
| --- | --- |
| 307 records after deduplication | 89 passed screening, including 17 marked directly relevant |
| 36 papers selected for synthesis | 3 open articles, 1 uploaded PDF and 32 abstracts |
| 151,000 extracted characters | The model received the available body text in three batches |
| 16 physical PDF pages | A matching title and DOI linked the upload to its database record |

The agent recorded failed requests and rejected a mismatched article identifier.
These are observations from one bounded run. They do not establish total literature
coverage, scientific validity or performance on unseen questions.

## Try your own topic

Use Python 3.12, uv and an installed Codex CLI signed into your own account.

```sh
uv sync --locked
uv run --locked python -m live_review.server --port 0
```

1. Enter any public research question in Chinese or English. Use automatic routing
   or select one of 14 directions and add an optional focus.
2. Leave **全文深度综述** selected. Add a trusted, authorised PDF if useful.
   Check **同时生成英文综述** for both editions.
3. Inspect the screening decisions and reading coverage. Click a reference to see
   its exact excerpt and location. Download HTML, Markdown, CSV, RIS or JSON.

**Privacy** · The app runs on loopback. The original PDF stays local, while the
online model processes the question and extracted text. External databases receive
search terms and public identifiers. Use non-confidential material only. The
[operating guide](live_review/README.md) explains limits, permissions and costs.

## How the evidence moves

```mermaid
flowchart LR
    Q[Question and scope] --> S[Live search]
    S --> D[Deduplicate and screen]
    P[Local PDF] --> D
    D --> O[Licensed open text]
    D --> A[Abstracts]
    D --> U[PDF pages]
    O --> B[Select evidence blocks]
    U --> B
    B --> W[Write with numbered evidence]
    A --> W
    W --> C[Check citations and locations]
    C --> R[Chinese and English reviews]
```

## Project background

This branch adds the interactive preview to the existing research prototype.
The original offline evaluation below is separate from the live case study.

## Start here
1. This repository is public by explicit owner decision. Review licenses, secrets and data before every commit.
2. Read `AGENTS.md`, `docs/PRD.md`, `docs/ARCHITECTURE.md`, `eval/PROTOCOL.md` and `docs/ROADMAP.md`.
3. Use Codex with `prompts/00_BOOTSTRAP.md`, then one daily prompt at a time. Do not run future days automatically.
4. Verify the daily evidence yourself, then approve the next task. Update `PROGRESS.md` and `docs/HANDOFF.md`.

## Product goal
A research question becomes a bounded, evidence-grounded literature investigation with reproducible search provenance, source-linked claims, limitations and a downloadable Markdown report. This is an exploratory literature assistant, not a systematic-review or clinical-advice system.

## Stack
Python 3.12, uv, LangGraph, httpx, SQLite, ChromaDB, the MCP Python SDK, FastAPI, Streamlit, pytest and Ruff. See the [architecture](docs/ARCHITECTURE.md) for the graph and application boundary.

## Run the lightweight offline checks

Use Python 3.12 and uv (verified with uv 0.13.9) from the repository root.

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
```

The initial sync may fetch packages from PyPI. The checks run after that sync and require no API keys or provider calls. [`.env.example`](.env.example) lists the supported environment variables. `researchpilot.config.load_settings()` reads exported variables when called. Configure them through your shell or environment settings.

## Status
The repository includes the bounded research workflow and Day 6 local application. See [the handoff](docs/HANDOFF.md) for verification results and remaining decisions.

## Local ResearchPilot demo

The Day 6 app demonstrates verified claim-to-evidence reports over original
synthetic fixtures. The submitted question labels a fixed sparse/dense ranking
workflow. Choose `normal` for a complete demo, `research` for a bounded follow-up
search, or `partial` for a missing dense objective. The app uses scripted
judgments and requires no academic credentials, hosted models, or pretrained
weights.

From the repository root, install the Python 3.12 application profile once.

```sh
uv sync --locked --extra rag --extra semantic --extra mcp --extra graph --extra app
```

Run the backend and frontend in separate terminals.

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  uvicorn researchpilot.application.api:create_app --factory --host 127.0.0.1 --port 8000
```

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  streamlit run src/researchpilot/application/ui.py --server.address 127.0.0.1 --server.port 8501
```

Open `http://127.0.0.1:8501` or Swagger at `http://127.0.0.1:8000/docs`.
If the backend port is already in use, select another loopback port and set
`RESEARCHPILOT_API_PORT` to match when starting Streamlit. Usage statistics
are disabled by the repository's Streamlit configuration.

```sh
curl --fail http://127.0.0.1:8000/health
curl --fail http://127.0.0.1:8000/research -H 'Content-Type: application/json' \
  --data '{"question":"What ranks do the fictional sparse and dense setups report?","max_papers":2,"mode":"normal"}'
```

Use the returned `run_id` with `GET /runs/{run_id}`, or download from
`GET /runs/{run_id}/report?format=markdown` or `?format=json`. The default
admission limit is one active run. The API retains the most recent 16 results
until restart. Reports describe the verified local snapshot at run time.
This localhost demo does not provide production authentication or user
isolation. See [the Day 6 walkthrough](docs/learning/day-06.md).

[Actual offline demonstration screenshots and reports](docs/demo/day-06/)

## Academic execution preview

The academic path uses a structured model planner, the existing LangGraph
tool loop, a structured model assessor and the deterministic report boundary.
It uses OpenAlex through the read-only stdio MCP child and verifies retrieved
abstract spans against a per-run Chroma index. MiniLM uses the local
`sentence-transformers/all-MiniLM-L6-v2` cache at revision
`c9745ed1d9f207416be6d2e6f8de32d1f16199bf`.

`create_app()` starts in offline synthetic mode. Keys alone do not enable
academic execution. The operator supplies a journal-backed `AcademicAccess`
instance with an approved model, exact public questions, pricing and quotas,
then injects it into `ResearchService` and passes the service to `create_app`.
The UI can submit the academic mode only through the same backend gate.
Academic setup failures return an explicit error. The model, endpoint, keys,
permissions and limits are owned by the backend. Use the local demonstration
above for a credential-free setup.

The application receives public research questions, authorized source
observations and structured findings. Its model client sends no credentials in
request content, limits payload size and duration, disables response storage
with the Chat Completions request flag and discards raw provider error bodies.
The host controls tool execution. Both exports use the accepted evidence
ledger. Model assessment is a proxy and source-span integrity is a separate
check. Abstract evidence does not establish full-paper review. Source
freshness depends on explicit refresh. Provider-reported tokens and estimated
cost are separate from billing records. Keep the local API on loopback.

## Evaluation and release preparation

The development manifest freezes 20 questions. Five are original synthetic
fixtures and 15 are provisional pending independent source and license review.
Run the replay from a clean checkout of the selected revision:

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python eval/run_dev.py --run-id local-replay
```

See the [protocol](eval/PROTOCOL.md), [development report](eval/REPORT.md),
[release gates](docs/RELEASE_GATE.md) and [Day 7 walkthrough](docs/learning/day-07.md).
The mocked academic integration and synthetic replay support offline engineering
verification. Live validation and scientific evaluation remain release gates.
