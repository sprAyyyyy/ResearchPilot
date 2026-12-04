# Day 6 — Verified reports and a local application

## Architecture

```mermaid
flowchart LR
    UI[Streamlit form and Session State] -->|POST /research| API[FastAPI and strict Pydantic input]
    API --> S[ResearchService admission and run ownership]
    S --> G[LangGraph with fresh state and RunBudget]
    G -->|Read-only stdio| P[Synthetic MCP child]
    G -->|Local embeddings and source spans| C[Temporary Chroma and SQLite manifest]
    G --> V[Report acceptance verifier]
    C --> V
    V --> R[Bounded repository of accepted reports]
    R -->|Run data and Markdown / JSON| API
    API --> UI
```

FastAPI maps an HTTP method and route to a Python function. `GET` reads
health, a run or a report. `POST /research` creates a run and waits for it.
A `200` response can contain a complete, partial or failed research
outcome. `400` covers malformed JSON or invalid UTF-8 bytes. `413`
covers oversized bodies, `415` covers unsupported media types, `422`
covers invalid parameters, `429` covers the admission limit, and `404`
covers missing or evicted runs. A verifier failure yields a sanitized
`500` and the run does not enter the repository.

Pydantic enforces strict types and rejects unknown fields. For example, the
JSON string `"2022"` cannot substitute for an integer year. The API also
reuses the domain `ResearchRequest` rules. An app factory constructs the
routes and accepts an injected service, which lets tests substitute a
provider, runner, or result limit while using the same HTTP boundary.

The async endpoint allows health and run reads while a graph awaits stdio
or local worker work. The service owns the MCP connection, graph run, index
and result publication. A single default admission slot encloses startup,
execution, verification, and cleanup. The graph's 180-second deadline starts
after preparation. An HTTP disconnect cancels the service task. The service
joins its native worker off the API event loop, preserving the join through
repeated cancellation. Native work can finish after the graph deadline.
Health stays available during the join while a second submission receives
429. Chroma and temporary storage remain available until the worker exits.
Before publication, the service checks counters against server and request
limits and verifies that the two elapsed times are consistent.

Streamlit runs the Python script again on widget events. A form gathers
inputs and launches HTTP only when submitted. The session holds the current
result and downloaded bytes. A rerun can render existing data without a
second submission. The browser frontend receives sanitized trace records
after the synchronous result is ready. The backend owns the agent, limits,
evidence and export format.

## Reproduce the example

From the repository root, install and start two loopback processes.

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
uv sync --locked --extra rag --extra semantic --extra mcp --extra graph --extra app

# Terminal 1
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  uvicorn researchpilot.application.api:create_app --factory --host 127.0.0.1 --port 8000

# Terminal 2
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  streamlit run src/researchpilot/application/ui.py --server.address 127.0.0.1 --server.port 8501
```

Open `http://127.0.0.1:8501` for the UI or `http://127.0.0.1:8000/docs`
for local Swagger. On the managed development host, the Cloud runtime
reserves port 8000. Use backend port 18000 and set
`RESEARCHPILOT_API_PORT=18000` for the Streamlit process on that host.

```sh
curl --fail http://127.0.0.1:8000/health
curl --fail http://127.0.0.1:8000/research -H 'Content-Type: application/json' \
  --data '{"question":"What ranks do the fictional sparse and dense setups report?","max_papers":2,"mode":"normal"}'
```

One observed response had `report.status = "complete"`,
`report.termination = "sufficient"`, two candidates, two selected sources,
three scripted model-adapter invocations, two tool calls, and zero additional
searches. The graph took 50.68 ms and the service took 772.01 ms for that
submission. Copy its returned `run_id` into the read and download routes of
your own running instance.

```sh
curl --fail "http://127.0.0.1:8000/runs/$run_id"
curl --fail "http://127.0.0.1:8000/runs/$run_id/report?format=markdown"
curl --fail "http://127.0.0.1:8000/runs/$run_id/report?format=json"
```

Repeat the same request with `"mode":"partial"`. The response is a
valid partial result with `q2` missing and termination `search_limit`.
A bogus live mode returns HTTP `422`. Only the fixed sparse and dense
fixture objectives are studied even if the question label changes.

## Follow one finding to its source

In the complete report, `q1` links claim
`claim:062b21784ca0d49528dc25c848f8bf04208595d95c35515054b7d14a724a2731`
to evidence
`evidence:ae98957cafa4b64259d538c8f948d3452294dc61c6af9008c8b176bb7cd90ec3`.
That evidence comes from `fixture-1`, *Synthetic benchmark for sparse
retrieval* (2022), provider `fixture`, access `synthetic`, section
`abstract`, and half-open character offsets `[0, 71)`.

> In this fictional trial, the sparse setup ranked the target item first.

The excerpt and source SHA-256 are both
`4eacb248ae109aa722daa78afeda6f3e61c2c955198f17c488c4402000e43421`
because the chunk spans the complete fixture abstract. The DOI and URL
are null. Report membership proves that the claim points to a known span.
The offsets and hashes prove integrity against that run's local source
snapshot. Entailment asks whether the passage supports the *meaning* of
the claim with the stated scope. The `supported` label here comes from a
scripted assessor. A trusted semantic assessment requires a separate
scientific review.

## Code walkthrough

| File | Entry point | Responsibility |
|---|---|---|
| `application/api.py` | `create_app`, `ResearchInput`, `_on_connection` | Cap and decode the body, validate fields, dispatch to the service and cancel on disconnect. |
| `application/service.py` | `ResearchService.research` | Admit, generate a run ID, build isolated dependencies, run, validate, close and publish. |
| `research_graph.py` | `run_research`, `verifier`, `report_composer` | Track usage, re-search gaps under one budget and compose the current report. |
| `application/ledger.py` | `verify_report` | Check the report relationships and resolve spans against the active source manifest. |
| `research_report.py` | `Claim.claim_id`, `ResearchReport.to_json` | Derive stable claim IDs and serialize the same accepted domain objects deterministically. |
| `application/export.py` | `markdown` | Emit static section headings and indented literal blocks from the accepted report. |
| `application/ui.py` | `main`, `request_run`, `show_result` | Submit through HTTP, cache the session result and display evidence and downloads. |

JSON sorts keys and encodes UTF-8. Markdown orders fields from the report
contract and renders content as literal code blocks. The UI consumes that
same ledger and treats source text and URLs as plain text. Whole run
responses include timing and generated IDs. Re-exporting one stored report
produces deterministic bytes.

## Actual debugging example

The first locally hosted Swagger assets returned HTTP 200 but their bundled
UI supported OpenAPI 3.0 only. Chromium showed “Unable to render this
definition” for FastAPI's 3.1 schema. Replacing the asset wheel with
`swagger-ui-py==25.7.1` allowed the local browser to display all routes
while keeping validation and assets on loopback. This is an example of a
route returning successfully while its supported client fails.

## Independent exercise

Use only the running UI and the exported files. Submit the `normal`
scenario with `From year = 2023`. In the JSON export, identify the
missing objective, explain why the year filter excluded the other fixture
and check the surviving excerpt's SHA-256 using a short Python script.
Then explain the tradeoff behind storing the run snapshot after closing
the source store.

## Interview questions

1. **Why can HTTP 200 contain a failed run?** The HTTP request was valid and
   returned a run outcome. The failure describes research execution.
2. **What does dependency injection buy here?** A test can force startup
   failure or a graph deadline through the normal API without live calls or
   changes to the route code.
3. **How is duplicate execution prevented during reruns?** Only a submitted
   form invokes HTTP. Ordinary reruns and download actions use Session State.
4. **What does a correct evidence hash establish?** Exact byte integrity
   against the verified source slice. Assessing what the slice supports is
   a separate step.
5. **What would a production interface need?** Authentication, per-user
   authorization and data isolation, durable storage, privacy controls and
   lifecycle management across workers. The loopback MVP provides a local
   one-user workflow with bounded in-memory retention and no remote refresh.

## Captured example

[The actual browser captures and sample exports](../demo/day-06/) show the
fixture report in Streamlit and both download formats. Change one title in a
copy of the sample report and trace how `verify_report` compares its reference
with the stored source title. Changing title metadata leaves content hashes
and evidence IDs untouched.
