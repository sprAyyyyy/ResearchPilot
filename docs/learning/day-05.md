# Day 5 — Bounded research with LangGraph

LangGraph runs a workflow as a graph. LangChain supplies reusable application
and model abstractions. This workflow uses the official LangGraph package,
its required LangChain Core dependency, and the existing ResearchPilot
`ModelProvider`. The model proposes actions. The registry authorizes them.
The graph decides when to ask, verify, repeat, and finish.

## Executed graph

```mermaid
flowchart TD
    S([START]) --> P[planner]
    P -->|valid plan| I[investigator]
    P -->|plan or provider failure| R[report_composer]
    I -->|tool proposals| T[tool_execution]
    I -->|draft| V[verifier]
    I -->|budget or provider failure| R
    T -->|remaining proposals| T
    T -->|observations| I
    T -->|tool budget exhausted| R
    V -->|evidence gap and budget remains| I
    V -->|sufficient, bounded stop or error| R
    R --> E([END])
```

## Code walkthrough

- `research_graph.ResearchState` is a typed mapping. It carries the request,
  stable plan IDs, proposals, tool observations, scope, verified spans,
  assessment results, usage and trace. Nodes return field updates. The graph
  is sequential and uses no append reducers. Explicit deduplication preserves
  the order in which unique papers and evidence first appear.
- `research_graph._Context` carries the executable dependencies and
  `agent.RunBudget` in LangGraph runtime context. The graph state has no
  clients, connections or credentials. `RunBudget` is shared with the
  earlier agent and admits each model and tool attempt. The graph also
  limits additional search rounds independently of the recursion limit.
- `planner` validates two through four objectives and assigns `q1` onward.
  `investigator` passes the plan and observations through `ModelProvider`.
  `tool_execution` uses `ToolRegistry`, stages eligible abstracts in the
  local Chroma store and admits retrieval for selected paper IDs. Through MCP,
  the subprocess handles paper search and lookup. It has no index handles.
- `_current_evidence` compares the source revision and provenance against the
  selected record, then delegates exact offsets, hashes, document and chunk
  identity, and excerpt validation to `ChromaEvidenceStore.validate_evidence`.
  `verifier` judges coverage using an injected semantic assessor.
  The final `report_composer` checks the current ledger again.
- `research_report.ResearchReport` exposes deterministic JSON and a minimal
  text representation. Complete reports have accepted coverage for every
  objective. Partial reports retain verified material or report an exhausted
  investigation budget. Failed reports record exceptional stops without a
  current ledger. Unsupported and conflicting assessments remain labeled.

## Reproduce and inspect

```sh
uv sync --locked --extra rag --extra mcp --extra graph
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
uv run --locked --offline --extra rag --extra mcp --extra graph python -m researchpilot.research_demo normal
uv run --locked --offline --extra rag --extra mcp --extra graph python -m researchpilot.research_demo research
uv run --locked --offline --extra rag --extra mcp --extra graph python -m researchpilot.research_demo partial
uv run --locked --offline --extra rag --extra mcp --extra graph pytest -q tests/test_day05.py
```

The replay emits node names, approved tool names, status codes, verified
evidence IDs and counters. Elapsed times vary. The report is an original
synthetic example with scripted assessment, so its coverage cannot establish
the accuracy of scientific claim support.

## Debugging exercise

Run the `test_final_ledger_revalidates_after_assessment` case. The test
publishes a new abstract revision during assessment. The report composer
rejects the now-stale evidence IDs, downgrades the affected claims, and
reports missing coverage. Inspect the two source-validation points and
explain why checking only before assessment would accept stale evidence.

## Independent coding exercise

Modify the offline investigator so that it gets a single selected paper
after the first search, then chooses local retrieval only if the returned
paper has an abstract. Predict the tool and model counts before running it.
Reproduce the original demo and explain the tradeoff between fail-closed
ledger handling and preserving partial output on a hard deadline.

## Interview questions

1. **What do conditional edges add?** Routing depends on validated outcomes
   such as a pending proposal or a verified coverage gap.
2. **When would this graph need a reducer?** Parallel branches writing to the
   same state field need an explicit merge policy. Sequential nodes here
   replace the field with a deduplicated value.
3. **Why have both budgets and a recursion limit?** Budgets bound expensive
   actions and re-search. A recursion limit also detects a route that keeps
   stepping without consuming those budgets.
4. **Why keep clients in runtime context?** They are executable dependencies
   with lifecycles. The typed state and report carry domain data suitable for
   serialization.
5. **What does a verified evidence hash establish?** It links the exact span
   and source revision. The assessor supplies a separate judgment about what
   the span supports.

[Official Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api) ·
[StateGraph source](https://github.com/langchain-ai/langgraph/blob/main/libs/langgraph/langgraph/graph/state.py)

During pre-submission review, the active selection set was found to be
insufficient for the cumulative cap. Invalidating an indexed abstract
could free a slot for a different paper. The budget now remembers every
reserved source ID, while active selections alone authorize retrieval.
The regression invalidates a source and verifies that neither it nor
a replacement can be retrieved.

## Local integrity and remote freshness

The Chroma manifest can prove that a quotation matches the indexed snapshot
after the upstream work has been retracted. An explicit canonical MCP lookup
requests fresh metadata. A confirmed retraction returns a content-free
status bound to the requested ID. Ordinary lookup failure records unverified
freshness. Both cases quarantine the source for the run and reconcile prior
claims with the remaining ledger. An empty search result carries no such
signal. Try the stdio regressions in `tests/test_day04.py` and compare the
source statuses shown by `ResearchReport.render()`.
