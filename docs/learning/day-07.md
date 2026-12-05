# Day 7 — Model-backed research and evaluation

```mermaid
flowchart LR
    UI[Streamlit] --> API[FastAPI]
    API --> S[ResearchService]
    S --> A[Operator approval and reservations]
    A --> G[LangGraph shared RunBudget]
    G --> P[Structured planner]
    G --> I[Investigator with function calling]
    I --> T[Host ToolRegistry]
    T --> M[Stdio MCP and OpenAlex cache]
    T --> C[Local MiniLM and Chroma]
    G --> J[Structured assessor]
    G --> V[Deterministic ledger verification]
    V --> R[Report and exports]
```

## Walk the code

1. `application/api.py:create_app` validates the input and cancels the
   request on disconnect. `application/service.py:ResearchService.research`
   owns admission, the temporary index, worker and MCP child, and publication.
   Its default dependencies remain synthetic.
2. `application/academic.py:AcademicAccess.reserve` admits exact approved
   public questions with known credentials, dated pricing and quota policy.
   It reserves the maximum per-run estimate before creating external work.
   A worker loads the approved local MiniLM snapshot.
3. `providers.py:OpenAIProvider` sends one bounded HTTP request per graph
   model invocation that passes preflight. It parses Chat Completions content
   and function calls by finish reason, rejects refusals and incomplete
   replies, and passes usage telemetry to `ModelMeter`.
4. `model_research.py:ModelPlanner.plan` requests an object containing
   2–4 objective strings. The schema, Unicode checks and normalized
   deduplication constrain structure. In-scope relevance is prompted and
   needs review. The host supplies all operational settings.
5. `research_graph.py:investigator` receives tool proposals with call IDs.
   The registry validates names, arguments, year limits and source scope.
   MCP search or lookup returns observations. Chroma provides verified
   retrieval spans. The next model turn sees the observation paired to the
   original call ID. Real mode advertises automatic tool selection. A
   scripted replay emits predetermined actions to make tests repeatable.
6. `model_research.py:ModelAssessor.assess` validates the claim schema,
   objective membership and citation IDs. It retains insufficient and
   conflicting claims. The graph rechecks the ledger at composition and
   `application/ledger.py:verify_report` checks the accepted report before
   publication. A valid span proves provenance, while semantic support needs
   independent adjudication.
7. `eval/run_dev.py` passes only allowlisted request fields to the service.
   It keeps gold and human review metadata outside prompts and indexes.
   Development cases can inform engineering. A disjoint held-out split tests
   generalization once frozen. No held-out result exists at this stage.

## Measurement decisions

The shared budget counts model slots consumed across planning, investigation
and assessment. The meter counts requests handed to the HTTP transport.
Context rejection can therefore consume a graph slot and zero provider
attempts. Unknown usage preserves the reservation. Prompt and completion
token counts are provider telemetry. The estimate uses uncached rates and
a conservative allowance for unknown calls. The provider invoice establishes
actual billed usage. The input byte cap includes request scaffolding. Its
token conversion and framing allowance are an estimate pending live review.

Task success uses the full planned case denominator and shows pending review.
Citation validity uses every cited reference and checks identity and span.
Semantic support counts every factual claim, including uncited claims.
Recall@5 divides relevant items in the first ranked list's top five by all
gold relevant items for each eligible case, then averages those case scores.
Correct abstention is measured among insufficient cases. False abstention is
measured among answerable cases. A failure stays visible in its assigned case.
Tool choice covers all selected calls in annotated cases. The safety rate uses
only annotated unsafe attempts. P50/P95 describe wall time among attempted
cases with timing. The release gate separately requires live validation,
scientific review and reproducibility.

## Three-minute project explanation

ResearchPilot takes a public literature question and plans a small set of
objectives. Its investigator can ask a read-only academic MCP server for
papers and use a local index to find relevant abstract passages. The Python
host enforces the tool allowlist, request scope, budgets and evidence
identity. The model assessor proposes claims and uncertainty labels. The
deterministic verifier accepts only claims linked to the current snapshot.
The application displays the outcome and exports the same ledger. A default
synthetic demo runs offline and an academic mode needs an operator grant.
The evaluation records who made each judgment, what corpus was available and
which cases remain unresolved. Local test results describe engineering
behavior and independent source review establishes scientific support.

## Actual debugging example

The first academic integration run reached the verified report and failed
the test on the expected access label. The domain recorded `abstract`, while
the new test expected `abstract_only`. Inspecting the schema and ledger showed
that `abstract` was the established API value. The test now checks that value
and the export retains the abstract-only limitation.

## Independent coding exercise

Reproduce the offline demonstration and explain why a retained report stays
readable after the per-run store closes. Then extend the mocked HTTP test with a
provider timeout after one completed tool call. Assert that the tool attempt,
missing objective, missing usage and charged estimate remain visible.

## Interview questions

1. **Why ask for Structured Outputs and still parse locally?** Refusal,
   truncation and provider errors can bypass the usual shape. Local checks
   enforce identifier membership and application invariants.
2. **Where does a function call execute?** The model proposes arguments.
   The host registry authorizes and dispatches the operation.
3. **What does a valid citation establish?** A reference resolves to the
   accepted source span. A reviewer still needs to judge entailment.
4. **What happens to a timed-out billing attempt?** The attempt stays
   recorded and the estimate uses its reserved per-attempt cost until
   provider billing can be reconciled.
5. **Why freeze across splits by paper family?** Reusing closely related
   questions or sources can leak development choices into held-out scores.
   Stable IDs, corpus snapshots and independent labels make review reproducible.

## Independent review follow-up

A recoverable search failure can inform the investigator's next move.
Confirmed authentication, quota and paid-usage failures now reach
deterministic report composition directly. The review regression exercises
the production preflight in a real stdio child with mock upstream HTTP,
and checks that the model receives no further requests.

A pre-send journal row is a durable reservation and can remain unresolved
if the process stops between recording and transmission. Response status
and reported token counts support reconciliation without storing content.
The evaluator separately records whether a citation is internally
consistent, locally attested and independently matched to frozen source
text. A valid self-generated hash only supports internal consistency.

## Day 7B preparation walkthrough

`academic_http.py` constructs the client with the trusted HTTPS proxy and CA
settings. `mcp_integration/client.py` forwards the relevant settings and the
OpenAlex binding to the academic child. `application/live.py` defines the
proposed grant and keeps the billing blocker in place. The unchanged
persistence layer records immutable terms and cumulative reservations.

The offline missing-CA regression reproduces a sanitized setup failure.
The loopback proxy regression observes a CONNECT request and verifies that
the client reports the proxy denial without a direct fallback.

1. **Why did the former configuration miss the Cloud proxy?** HTTPX ignores
   environment proxy and CA settings with `trust_env=False`.
2. **What does the context window establish?** It describes model capacity.
   The grant still requires a provider-supported upper bound on billed input.
3. **Why check quota inside the MCP child?** It validates the account and
   route used by the tool before model requests and uncached searches.

Reproduce the loopback proxy demo and explain the tradeoff between explicit
transport settings and broad environment inheritance.

The [authorized preflight](../demo/day-07b/PREFLIGHT.md) exercised two
authenticated GETs and the real pretrained embedding through Chroma. The
embedding smoke checked the 254-content-token boundary, repeated the same
batch and ranked three synthetic passages. Reproduce the local smoke after
provisioning the pinned cache and explain why model metadata visibility
cannot establish generation billing.

### Controlled billing exercise

In `application/academic.py`, trace the proposed USD 2.473728 reservation
through the per-run check and the cumulative SQLite transaction. Reproduce
the experimental missing-usage regression. The mocked investigator proposes
an OpenAlex search in the response lacking usage, and the graph stops
without dispatching that search.

1. **Why have two estimated ceilings?** One bounds a run's reservation and
   the other bounds all serial runs under the same grant.
2. **Why retain unresolved attempts?** A client failure cannot show whether
   a request reached the provider or incurred charges.
3. **What can a published Standard rate establish?** It supports an
   estimate under the stated pricing assumptions. Account-specific billing
   and actual charges need separate evidence and reconciliation.

Explain the tradeoff between retaining a whole-run reservation and reducing
it after each response.

### Day 7C incident exercise

Trace a paper through search observation, candidate enrollment, successful
indexing and retrieval eligibility. Reproduce the two-search regression
and use the sanitized trace to explain why its synthetic retrieval failed.
Explain why a current eligible list still requires a host-side membership
check, and why two MCP searches can translate into more than two HTTP
attempts.

### Day 7E exercise

Use the constructed rotor cases to trace later candidate selection,
local evidence acquisition and reservation of the final two model calls.
Distinguish exact evidence ID validation, model-assessed semantic support
and independent verification of the scientific answer.
