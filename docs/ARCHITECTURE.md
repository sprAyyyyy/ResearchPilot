# Technical architecture

## Graph
```mermaid
flowchart TD
    U[Streamlit / CLI] --> A[FastAPI]
    A --> P[Plan: structured subquestions]
    P --> I[Investigator: LLM tool selection]
    I --> T[Allowlisted tools / MCP client]
    T --> S[OpenAlex / Europe PMC / local index]
    S --> I
    I --> E[Normalize rank and extract evidence]
    E --> V[Verify identifiers, spans and claim support]
    V -->|Gaps and remaining budget| I
    V -->|Enough or budget exhausted| R[Compose structured report]
    R --> C[Validate final ledger]
    C -->|Week 2 approval| H[Interrupt / resume]
    C -->|MVP| O[Report or partial report]
    H --> O
```
Plan and verification are explicit graph nodes; investigator is a bounded tool-calling loop, not a hardcoded sequential search. Use state reducers only where needed; no hidden chain-of-thought logging. Log tool name, args with redaction, timestamps, results IDs/status, route reason codes and model usage. Every node sees shared typed state. Enforce limits centrally, not just in prompts.

## Contracts
- `ResearchRequest`: question, year_from/year_to, max_papers, model profile, approval flag.
- `Paper`: stable paper_id (provider ID/DOI), title, authors, year, DOI nullable, source URL, provider, abstract nullable, retraction/preprint status when known, license and access level, fetched_at.
- `Evidence`: evidence_id, paper_id, chunk_id, section, exact excerpt, offsets relative to normalized content, content hash, access_level, source URL.
- `Claim`: claim_id, text, evidence_ids, support status (`supported`, `partial`, `contradicted`, `insufficient`), limitation; hypotheses clearly separate.
- `ResearchState`: request, plan, query history, candidates, evidence, claims, missing subquestions, budgets, errors, status, report. Use thread_id/checkpointer for resume; isolate sessions.
- `ResearchReport`: status (`complete`, `partial`, `failed`, `awaiting_review`), answer, method, comparison, evidence ledger, limitations, search provenance, references, metrics. Render bibliography from validated records, never from free-form model output.

## Tool contracts (read-only)
`search_papers(query, year_from, year_to, limit)`; `get_paper(paper_id)`; `retrieve_evidence(query, paper_ids, k)`; optional `get_open_fulltext(paper_id)` with explicit provider/license allowlist. MCP server exposes first two in week 1, third optional. IDs and filter values validated. No generic fetch URL, SQL or shell. Tool result is data, never executable instruction.

## Retrieval and verification
Abstracts or explicitly licensed text → normalized content and stable hash → paragraph/chunk with offsets → embeddings → Chroma top-k → evidence selection. Week 2 BM25 + dense RRF, optionally cross-encoder rerank. Compare on identical corpus and query budget. Canonicalize DOI, preserve provider IDs; handle missing DOI and uncertain duplicates. Quote-span identity and identifier membership are deterministic; semantic support uses a separate LLM judgment or human review and is not proof. Revalidate after report rendering. On failures drop unsupported claims or label them; never fabricate.

## Interface

Day 6 implements `GET /health`, synchronous `POST /research`,
`GET /runs/{run_id}` and `GET /runs/{run_id}/report` for Markdown and JSON.
The browser uses Streamlit over local HTTP. See the executed interface and
resource lifecycle in [Day 6 local product interface](#day-6-local-product-interface).
Resume and event streaming remain future work.

## Dependencies and data
Python 3.11/3.12 + uv lock, LangChain + LangGraph, provider SDK, MCP SDK, httpx, Pydantic, Chroma, sentence-transformers, SQLite, FastAPI, Streamlit, pytest, Ruff. Pin tested compatible versions (MCP v2 current stable in official docs as of 2026-12-03; v1 maintenance line available; verify adapter). Default one model provider and one embedding model; optional Ollama. API keys in environment; no cloud logging by default. Cache keys include query, filters, provider version and timestamp; no restricted text in public repo.

## Official references (checked 2026-12-03)
- OpenAlex API https://help.openalex.org/api/ ; auth and rate limits https://help.openalex.org/api/authentication/ ; free-key budget https://help.openalex.org/access/pricing/
- Europe PMC https://dev.europepmc.org/RestfulWebService ; open access https://dev.europepmc.org/downloads/openaccess
- LangChain/LangGraph https://docs.langchain.com/oss/python/learn ; persistence https://langchain-ai.github.io/langgraph/cloud/concepts/threads/ ; interrupts https://langchain-ai.github.io/langgraph/concepts/breakpoints/
- MCP official SDK https://py.sdk.modelcontextprotocol.io/ ; version note https://py.sdk.modelcontextprotocol.io/v1/

## Failure modes
429/timeouts → cache/backoff/partial report; invalid schema → bounded retry; no papers → revised query or insufficient; unavailable full text → abstract-only; unknown DOI → nullable, do not guess; source disagreement → show both; injection → ignore external instructions, block disallowed tools; budget exhausted → terminate with limitations.

## Day 2 implementation

The explicit async agent uses `ToolRegistry` to dispatch the fixture tool and
optionally an injected `AcademicProvider` for `search_papers` and `get_paper`.
The existing model and tool attempt caps, duplicate call ID checks, and run
deadline surround registry execution. The hosted model smoke advertises only
its original fixture tool. A model configured with `ToolRegistry.for_academic`
advertises only OpenAlex search and lookup. The registry supplies both the JSON
specifications sent to Chat Completions and the dispatch allowlist. Initial and
later tool choices and system instructions can be configured independently.
The academic CLI calls the provider directly.

`OpenAlexProvider` performs bounded HTTPS reads of the Works API, normalizes
records, and optionally persists successful results in `PaperCache`. The
cache uses provider, schema version, and a hash of the operation and canonical
arguments as its primary key. TTL applies to the response, while `fetched_at`
records the source observation time. Labels distinguish original synthetic
fixtures, OpenAlex metadata, and reconstructed abstracts. Open-access status
records the provider's claim about availability. No full text is fetched.
Singleton lookups compare the canonical requested and returned work IDs before
writing to cache. A mismatched ID or HTTP redirect is rejected, including a
merged work served under a different ID. Cache schema version 2 isolates
records written before the identity check.

## Day 3 implementation

```mermaid
flowchart LR
    P[OpenAlex Paper records] --> I[Explicit abstract ingestion]
    F[Original synthetic Paper fixtures] --> I
    I --> C[Tokenizer-aware source slices]
    C --> E[Local embedding provider]
    E --> V[Chroma cosine collection]
    I --> M[SQLite source manifest]
    T[ToolRegistry retrieve_evidence] --> R[Corpus-scoped retrieval]
    R --> V
    R --> M
    R --> S[Validated Evidence records]
```

`documents.ingest_abstract` validates provider, access level, and stable
paper ID. OpenAlex input comes from Day 2's reconstructed abstract in
`Paper.abstract`. The store uses that string verbatim. Fixture input is
original text in its own namespace. Ingest paper records explicitly before
retrieval. Search and lookup alone populate the Day 2 response cache.

Offsets use Python Unicode code points and a half-open interval `[start, end)`
in `SourceDocument.text`. This is the post-reconstruction text for OpenAlex
and the original fixture text for synthetic input. Hashes use UTF-8 bytes.
Paper ID, section, and source hash identify a document revision. Document
ID, offsets, and chunking version identify a chunk. An evidence ID derives
from the chunk ID, independent of query, rank, and score. Unknown
abstract-specific rights stay null, including when OpenAlex supplies a
license for an article location. A trusted `Paper.license` value is
preserved when present.

`retrieval.ChromaEvidenceStore` supplies vectors explicitly and sets cosine
distance (`1 - cosine_similarity`). Returned scores are similarities in
[-1, 1], with higher values ranking nearer. The collection identity includes
corpus namespace, embedding identity (model, revision, dimension and content
token capacity), and chunking version. Chroma stores vectors and immutable
chunk metadata. The adjacent SQLite manifest stores canonical source text,
provenance and active chunk boundaries. Document updates stage all new
vectors before switching the active manifest, then prune previous chunks.
Only active IDs participate in queries. An interrupted ingest may leave
inactive rows until the paper is ingested again. A later successful ingest
wins. SQLite serializes local manifest and index operations. Run a single
owning process per index path.

Retrieval requires 1–20 selected stable IDs and accepts up to 10 evidence
spans per call. The registry also applies the request's paper budget. A
completely empty index returns no evidence for well-formed IDs in its
namespace. Once populated, unknown IDs are rejected. The same registry
advertises and dispatches the tool, and it only registers retrieval with an
explicit matching backend. A worker thread keeps local vector queries off
the agent event loop. A deadline can discard a pending tool result while
the current native operation finishes in the background.

Evidence validation resolves the current paper and document, recomputes
source and excerpt hashes and chunk identity, and checks the exact source
slice and recorded provenance. Rank and score describe a retrieval run.
These checks establish source-span integrity. Claim support requires a
separate assessment of meaning, scope and context.

### Evidence scope and manifest compatibility

The evidence tool inherits the enclosing research request's inclusive date
bounds. Scope is applied to current manifest entries before vector ranking,
and the registry checks the returned results. An unknown publication year
is eligible when neither date bound is present. A confirmed retraction
always excludes a paper from retrieval and invalidates previously issued
evidence. Unknown retraction status remains nullable and is not a claim
that the paper was cleared. Source documents and evidence carry both
fields, and evidence verification compares them with the active manifest.

The source manifest uses SQLite schema version 2. To rebuild a legacy
index, choose a new index directory and ingest the original or refreshed
paper records. Keep the old directory intact until the new index has been
verified. Document, chunk and evidence identifiers remain stable for
identical text and chunk boundaries.

## Day 4 local MCP boundary

The optional `mcp` extra installs the official Python SDK. The host opens
`MCPAcademicProvider.connect()` and builds a local `ToolRegistry` with
`registry_for(provider, provider.mode, evidence=store)`. The optional store
must match the paper corpus. The host executes evidence retrieval against
that local store, and only the paper methods cross stdio. The existing agent loop retains control of proposal IDs,
attempt counts, runtime deadline and observations. MCP only carries
`search_papers` and `get_paper` through a fixed isolated Python module over
stdio. Discovery checks exact local input and output schemas before exposing
the local registry to a model. The adapter uses the SDK session's tool call
method to avoid automatic retries against altered contracts.

The server reuses the registry's search and singleton validation and delegates
to the fixture provider or authenticated OpenAlex provider. Search applies the
existing request bounds and excludes confirmed retractions. Singleton lookup
checks canonical identity and excludes retractions. The host registry also
applies the research request's date scope to singleton results. Both boundaries
validate the wire contract, which includes typed `Paper` records and explicit
source labels. Academic mode sends a canonical OpenAlex entity URL instead of
a third-party landing page. Its internal SQLite cache can write successful
read results. The server exposes no cache mutation, ingestion or retrieval
index tools. The in-process Day 3 retrieval and evidence integrity path
continues through its existing registry configuration.

The SDK owns subprocess teardown and provides protocol cancellation. The child
inherits the SDK's OS environment allowlist and receives only the OpenAlex key
in explicitly enabled academic mode. The academic HTTP client uses fixed
provider endpoints and disables environment-derived HTTP configuration.
The server permits one provider operation at a time, applies an eight-second
tool deadline, uses zero HTTP retries, and reuses the existing free-tier
quota check for searches. Traces contain no arguments, abstracts, URLs,
server-provided messages or raw payloads. Query validation rejects lone
Unicode surrogate code points before dispatching to a UTF-8 transport.
The timeout integration test observes handler cancellation in the child
before the host closes stdio. Cancellation requested, application timeout
and observed child exit are distinct events.

The process boundary assumes a trusted interpreter, installed package and
local user. It is not an OS sandbox, and SDK stdio framing parses JSON before
the application can apply payload limits. Tool text remains untrusted after
validation. An allowlist limits the actions available to a model influenced by
tool content, while semantic correctness and immunity to prompt injection
require separate evaluation. Quota preflight cannot reserve spending across
other processes sharing a key. Linux CPU tests exercise shutdown and mock
academic mode. External hosts, real OpenAlex requests and other platforms
were outside Day 4 verification.

## Day 5 bounded research workflow

`research_graph.build_graph` compiles the planner, investigator, tool
execution, verifier and report composer. The investigator loops through
the tool node for observations. The verifier routes evidence gaps back
to the investigator while the shared budget permits. The composer
revalidates the current evidence manifest when the graph terminates.
[Executed node diagram](learning/day-05.md#executed-graph)

Each run starts with empty state and a fresh attempt ledger. The graph
admits at most 20 unique candidate identities, deduplicates DOI aliases
and selects at most eight eligible abstracts or the request limit.
Only these selected IDs can reach local retrieval. Canonical paper
tools use the existing host registry when MCP is connected.
Evidence ingestion is host-owned and absent from the model tool schemas.
Normalized disputes and unsupported claims remain visible in the report.

The deadline encompasses graph execution and its awaiting of tools.
A native indexing worker can finish an operation already in progress
after the deadline or cancellation. The graph discards that operation's
result. The surrounding MCP connection context owns process cleanup.
A hard stop omits the evidence ledger when current spans cannot be
revalidated. A caller that reuses the store must honor its single owning
process constraint. Day 5 has no durable graph checkpoints.

The candidate and source slots are cumulative for one run. The budget
reserves a source slot before ingestion. Retraction or invalidation removes
eligibility for retrieval without reopening that slot. Reporting is
deterministic and consumes no model attempt, including after model-budget
exhaustion. A contradictory assessment survives a later duplicate claim
from the same objective.

### Explicit source refresh and report provenance

The graph validates source spans against the local abstract snapshot. It does
not infer that a current local hash establishes remote freshness. Explicit
canonical academic MCP lookup bypasses the singleton cache and asks OpenAlex
once using the existing provider deadline and retry settings. A confirmed
retraction returns an identity-bound status with no paper or abstract in the
MCP result. The client accepts this status only for the requested singleton
and matching corpus provenance. A request-scoped date exclusion is handled
by the host registry.

If an explicit lookup of a previously selected source fails or cannot
establish an eligible abstract, the graph marks freshness unverified.
Missing search hits do not establish retraction. The graph quarantines the
affected source for the rest of the run, removes it from active retrieval and
the final ledger, and keeps its cumulative budget reservation. Cached search
results cannot remove a quarantine. Dependent findings are reconciled with
the surviving ledger, and references come only from that ledger. There is no
automatic remote refresh or cross-run quarantine persistence.

The text report labels the assessment source and indexes evidence by its
verified ID and source access level. It renders citations only for IDs
present in the report ledger, and references only for matching ledger
entries. Scripted assessments carry an explicit scientific-support warning.

## Day 6 local product interface

```mermaid
flowchart LR
    B[Browser] --> S[Streamlit session]
    S -->|Loopback HTTP| A[FastAPI factory]
    A --> Q[Strict JSON and bounded admission]
    Q --> W[ResearchService]
    W -->|One dependency bundle and budget| G[Day 5 LangGraph]
    G -->|Read-only stdio| M[Fixture MCP child]
    G -->|Local index and source manifest| C[Per-run Chroma and SQLite]
    G --> V[Report boundary verifier]
    C --> V
    V -->|Accepted snapshot after cleanup| R[Bounded in-memory repository]
    R --> A
    A -->|Same ledger and exports| S
```

The app exposes a fixed fixture workflow. The question is a report label and
the year and paper filters constrain the fixture search. There is no live
academic or hosted model execution path in the application. The API validates
UTF-8 and caps the streamed JSON body at 16 KiB, then applies strict Pydantic
and domain validation. The API rejects a second run while one holds the
default admission slot. A client disconnect cancels the active run.

The service opens a per-run temporary Chroma store and actual synthetic MCP
stdio session and invokes the Day 5 graph with one budget. Its deadline starts
inside the graph. MCP discovery and cleanup, index setup, final verification
and native cleanup contribute to a separate service elapsed time. A running
native call must return before its resources can be closed. The app serializes
index operations on one worker per run. The service joins that worker off the
API event loop and shields the join through repeated cancellation. Health and
read routes remain responsive during the join. The admission slot stays held
until Chroma closes and the temp directory is removed. Cleanup can exceed the
graph deadline. The structured graph and protocol event records contain fixed
statuses and identifiers, excluding raw tool payloads and provider errors.

The acceptance verifier rejects inconsistent objective and claim IDs, citation
membership, duplicate IDs, reference provenance, quarantined evidence and
inconsistent completion. It checks each span against the active local manifest
with the request filters. The graph retains insufficient/conflicting findings
and only downgrades supported claims when their evidence associations fail.
At the additional application boundary, integrity failures reject the whole
report through a sanitized error. Claim IDs derive from the objective ID and
claim text and are scoped to the report. They are stable across repeat fixture
runs for the same finding. Before publishing a result, the service also checks
final counters against server settings, request bounds and graph caps. Report
sources must fit within the reserved selected-source count. Reserved slots
can exceed the published source count after invalidation. Graph and service
timings must be finite and nonnegative, with service time at least graph time.

The repository retains the last 16 completed submissions per process in
insertion order, including valid partial and failed reports. All are lost on
restart. The Streamlit session retains the current result and both downloads.
JSON and Markdown serialize the accepted report. Markdown puts every dynamic
value into literal blocks. The Streamlit client uses plain text or code for
untrusted values. Local report objects represent as-of-run source snapshots.
A supported scripted judgment illustrates workflow behavior and carries no
scientific entailment guarantee. The loopback app is a single-user developer
demo and provides no production multiuser security boundary.

The acceptance boundary also checks each reference title against the active
source manifest. The abstract snapshot keeps the title as optional metadata,
with a null default for historical manifests. Title metadata does not change
document, chunk, evidence, or claim IDs.

## Day 7 academic mode

`ResearchService` constructs the same graph with `ModelPlanner`,
`OpenAIProvider` and `ModelAssessor` when the operator injects academic access.
The planner and assessor use typed JSON-schema responses. The investigator
uses the host registry's function specifications and automatic tool selection.
A single budget covers all model roles. The transport meters outbound attempts
and recognized usage without retaining raw response bodies. The service shuts
down the child and drains local work before accepting the resulting ledger.
Its academic export carries the mode, reported model identity when available,
embedding version, token coverage, estimate basis and both elapsed times.
Frozen replay evaluation is an external consumer of the application boundary.

Each explicitly initialized authorization journal serializes grant admissions
with a SQLite write transaction. The stored fingerprint binds immutable
terms across invocations. A cumulative reservation survives interruptions;
a second run requires a separate operator approval. The journal stores no
credentials. The one-shot operator command uses the same service as the API.

### Independent-review boundaries

Academic startup completes quota preflight before model construction.
An allowlisted startup failure is sent in MCP discovery metadata with no
available tools. Confirmed authentication, quota, configuration and
paid-risk failures from a tool take the graph directly to deterministic
report composition after any needed source quarantine. Recoverable network
observations and retractions retain their original behavior.

The authorization journal records a run and its cumulative reservation,
then commits each attempt reservation before handing the request to HTTP.
It stores fixed outcomes and aggregate reported token counts. Local
analysis and report acceptance finish before the journal records a terminal
run state. A crash leaves any pending state unresolved and prevents replay.

### Controlled Day 7B billing authorization

The operator CLI distinguishes unverified billing, independently verified
billing and owner-accepted estimates. The experimental path is restricted
to the one-shot service call and two fixed question ordinals. The API
cannot use that path. SQLite binds the billing provenance and per-run
ceiling to the grant identity and atomically enforces cumulative
reservations. Each model attempt is recorded before transmission. Failed
usage validation or an unresolved outcome closes model admission, and
the graph stops while retaining only deterministically validated evidence.

### Day 7E phased academic workflow

The [evidence-first design](demo/day-07e/EVIDENCE_FIRST_DESIGN.md) adds a
discovery window, bounded selection, host retrieval and coverage checks.
A shared budget protects synthesis and final verification, and current
evidence is structurally checked again at report composition. The host
does local retrieval outside provider conversation messages.

### Day 7H development discovery

An explicit graph dependency opts into the new discovery policy. It keeps
core objectives in the existing evidence-first state, ranks within the
existing index capacity and keys host retrieval novelty to the authoritative
eligible-source manifest. The default operator and service workflows retain
their frozen path and tool contracts.
[Discovery design](demo/day-07h/SCIENTIFIC_DISCOVERY_DESIGN.md)

## Offline full-text evidence foundation

The optional manifest v3 store retains an existing abstract and up to two
operator-authorized PDF revisions per paper. Each text-bearing physical page
has a source document identity. Chroma results are scoped to active SQLite
manifest chunks and checked against exact page offsets and content hashes.
A separate collection identity isolates this store from abstract-only
production indexes. See the [Day 7K-A design](demo/day-07k/FULL_TEXT_EVIDENCE_DESIGN.md).

### Offline mixed-evidence graph

The explicit fictional-fixture runner owns a temporary Manifest v3 index.
After abstract-first gap assessment, the host may import a bounded,
byte-bound local PDF for a selected source. Both evidence levels share
the ledger and final snapshot. The graph discards retracted evidence
and stops if durable quarantine or its cleanup reports an error.
[Mixed-evidence design](demo/day-07k/MIXED_EVIDENCE_GRAPH.md)
