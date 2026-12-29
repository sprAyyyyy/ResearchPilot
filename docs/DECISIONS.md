# Decision log (proposed until owner approval)

- D001: 14 calendar days; one week MVP; second week reliability/evaluation; no multi-agent requirement.
- D002: General research interface, initial demo topics AI/IR and computational life science; not clinical recommendations.
- D003: OpenAlex primary; Europe PMC optional second provider; no scraping paywalls. OpenAlex API key/free budget varies; use caching and inspect current limits. Abstract-first; licensed full-text only as optional extension.
- D004: Explicit LangGraph state graph with bounded tool-calling investigator; one agent initially. Deterministic provenance checks separate from probabilistic support judgments.
- D005: Hosted model via configurable model adapter by default, Ollama optional if tool-calling/structured output pass. No model hardcode; no private text to hosted model without opt-in. Live provider costs capped by owner; suggested total experiment budget $20, not an estimate or automatic spend.
- D006: Chroma dense retrieval; BM25 + RRF and optional cross-encoder in week 2; keep corpus small. SQLite for run state/cache. Streamlit + FastAPI, Docker at release.
- D007: MCP SDK official v2 stable as of checked documentation; choose tested compatible locked version with LangChain; use official client wrapper if adapter incompatibility arises. Keep direct provider and MCP paths distinct in traces; do not falsely label direct calls MCP.
- D008: No reuse of proprietary training source. Repository private until review was originally proposed; owner explicitly superseded this visibility proposal on 2026-12-03: keep ResearchPilot public and upload Phase 0 documents. MIT for original code only if owner agrees; separate data/source licenses. Continue license, privacy and secrets checks before every commit.
- D009: Freeze dev/test cases and baselines prospectively; public metadata and licensed evidence only; raw test content not used in prompt tuning.
- D010: Use Python 3.12 for the Phase 0 package and CI, verified with Python 3.12.14 and uv 0.13.9. The `src/` layout makes tests exercise the installed package. Use `uv_build` 0.13.9 (MIT OR Apache-2.0) to build it and `uv.lock` to resolve reproducible development installs. Python 3.11 is outside this initial support range.
- D011: Phase 0 has no third-party runtime dependencies. Use pytest 8.4.2 and Ruff 0.13.3 (MIT) as development tools. Locked pytest dependencies are iniconfig and pluggy (MIT), packaging (Apache-2.0 OR BSD-2-Clause), Pygments (BSD-2-Clause), and Windows-only colorama (BSD). Evaluate providers, orchestration, retrieval, and web dependencies when their first integration is approved. The bootstrap does not establish compatibility across the planned full stack.
- D012: Read exported settings on demand with a frozen standard-library dataclass. Keep provider and model unset by default, require explicit opt-in for private cloud inputs, and reject malformed boolean and budget settings. Omit key fields from the settings representation. `.env.example` documents names and defaults without loading a file or requiring credentials for offline checks.
- D013: Day 1 uses an explicit asynchronous loop and standard-library dataclasses before graph orchestration. Local enforcement covers model and tool attempt caps, one absolute deadline, a single-function allowlist, and validation of structured arguments. Count rejected tool attempts toward the budget. Research retry policy and claims verification are deferred.
- D014: Use an original synthetic fixture corpus and a scripted provider for the default demo. Add HTTPX 0.28.1 (BSD-3-Clause) for a cancellable, explicitly launched OpenAI Chat Completions smoke at a fixed HTTPS endpoint. Locked additions are httpcore and idna (BSD-3-Clause), h11 and anyio (MIT), certifi (MPL-2.0), and typing-extensions (PSF-2.0). The smoke sends a fixed public demo question and synthetic observations, with no automatic retries, no provider text in CLI output, and no default model or paid execution.
- D015: Use the existing HTTPX installation and an injectable read-only OpenAlex provider. Accept only OpenAlex work IDs for lookup, basic paging bounded to three pages for search, and retain the first ranked match across repeated normalized DOIs or work IDs. Use fixed error codes and no redirects. Free-tier authenticated searches check the documented quota endpoint before spending from the daily allowance. Use the optional environment binding without logging credential-bearing URLs.
- D016: Cache successful normalized responses, including valid empty results, in local SQLite. Use a provider/schema/request key, atomic upsert, and a default TTL of 24 hours. Preserve the original retrieval timestamp on a hit. The cache contains no credential material and ignored local database files are excluded from version control. Keep metadata and abstract availability independent of the provider's open-access flag. OpenAlex data is CC0 according to its pricing documentation.
- D017: Add locked optional extras `rag` (ChromaDB 1.5.9, Apache-2.0) and
  `semantic` (Sentence Transformers 5.2.3 and Transformers 4.57.6,
  Apache-2.0, with Torch 2.10.0, BSD-3-Clause). uv resolves CPU wheels from
  the explicit PyTorch CPU index on Linux and Windows. Day 3 verified Linux
  on Python 3.12.14 and Torch 2.10.0+cpu.
- D018: Pin the Apache-2.0 MiniLM snapshot at
  `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. Use CPU, safetensors, normalized
  384-dimensional embeddings, local-only cache loading, and disabled remote
  code. Its 256-token input includes two special tokens. Begin with 180
  content tokens and 30 tokens of overlap. Record fake token-hash runs
  independently of real embeddings.
- D019: Preserve original source slices with half-open Unicode offsets and
  separate source and excerpt hashes. Publish one active abstract revision
  per paper and collection in the SQLite manifest after vector upsert.
  Chroma cosine queries filter against that manifest. Model/revision,
  dimension, tokenizer capacity, chunk configuration and corpus partition
  vector collections. Abstract-specific rights remain unknown unless
  provided explicitly. Fixture labels are maintained end to end.
- D020: Carry publication year and retraction status into source and evidence
  provenance. Apply inclusive request year bounds before ranking and omit
  undated papers when a bound is present. Confirmed retractions are always
  excluded. Preserve unknown retraction status. Rebuild legacy source
  manifests in a new index directory and preserve text-derived IDs.
- D021: Bound evidence tool JSON at 22,000 serialized characters to cover
  escaped non-BMP queries and fully escaped canonical IDs. The decoded
  limits and strict object validation still apply. Other tool parsers keep
  the original 2,048-character limit.
- D022. Pin the official MIT-licensed MCP Python SDK `mcp==2.3.0` and its
  matching `mcp-types==2.3.0` via the optional `mcp` extra. This implements
  the Day 4 portion of D007 with the existing agent and no new orchestration
  framework. Python 3.12.14 resolved the new `httpx2` dependency alongside
  the existing HTTPX 0.28.1. The SDK supports legacy revisions
  `2024-11-05`, `2025-03-26`, `2025-06-18`, and `2025-11-25`, plus modern
  `2026-07-28`. The tests cover the latest revision in both protocol eras.
  [Release](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.3.0) ·
  [License](https://github.com/modelcontextprotocol/python-sdk/blob/v2.3.0/LICENSE)
- D023. Use the SDK's stdio client and low-level server with exact local schema
  comparison and separate validation of structured records. Version 2.3.0
  includes the 2.2.0 fixes for remote schema reference resolution, HTTP session
  reclamation, cross-origin redirects, bearer-token audience validation and
  OAuth server selection, plus the 2.1.0 HTTP request-size fix. Version 2.3.0
  also validates explicitly null structured content against the output schema.
  No HTTP MCP transport or OAuth flow is enabled by ResearchPilot.
  [SDK advisories](https://github.com/modelcontextprotocol/python-sdk/security/advisories) ·
  [Schema reference advisory](https://github.com/modelcontextprotocol/python-sdk/security/advisories/GHSA-rwrf-2pqf-9j8j)
- D024. Keep Day 4 MCP metadata and abstract-only. Use a dedicated cache and
  authenticated free-tier checks in academic mode. Use synthetic records with
  synthetic identifiers and labels by default. Keep the Day 3 index out of
  the subprocess boundary. Canonical OpenAlex entity links avoid forwarding
  arbitrary provider landing links over MCP.

- D025. Pre-submission lock comparison found 14 new package names, no
  removals, no version changes for existing names and no new registries.
  New entries are the SDK pair and its HTTPX2, ASGI, auth, cryptography,
  trust-store and platform dependencies from PyPI. The existing PyTorch CPU
  registry and editable application source are unchanged. Both SDK package
  distributions include MIT license text and declare Python 3.10 or later.
  [mcp on PyPI](https://pypi.org/project/mcp/2.3.0/) ·
  [mcp-types on PyPI](https://pypi.org/project/mcp-types/2.3.0/)

- D026. Compose MCP paper tools and an optional local evidence backend with
  `registry_for(provider, provider.mode, evidence=store)`. Require matching
  corpora. Keep discovery and execution of evidence retrieval in the host.
  The academic adapter canonicalizes existing provider ID aliases before
  the wire call. The server still accepts only canonical IDs.
- D027. Use a 3,300-character serialized JSON cap for search. It covers up
  to 250 surrogate-pair escapes, escaped property names, filters and JSON
  framing. Keep the decoded size, UTF-8, duplicate field, year and paper
  count checks. The default raw cap for other tools is unchanged.

- D028. Pin official LangGraph 1.2.25 (MIT) in the optional `graph` extra.
  The locked Python 3.12.14 full install uses LangChain Core 1.9.0 and
  transitive LangSmith 0.16.8. The full LangChain package and new model
  provider SDKs are absent. Lock comparison found 16 added versioned
  packages and no removed or changed baseline versions. Local execution
  explicitly disables LangSmith tracing and CI disables both tracing flags.
  [Package metadata](https://pypi.org/project/langgraph/1.2.25/)
- D029. Use sequential StateGraph updates, one shared attempt ledger,
  explicit typed conditional edges, and runtime context for live services.
  Recoverable tool failures become observations. Hard graph stops omit
  unverified ledger entries and report the reason.
- D030. Keep the source-span integrity and semantic assessment paths
  independent. The report records assessment provenance and retains
  unsupported or contradictory claims for review. Original synthetic
  MCP abstracts exercise this path without external providers.
- D031. Charge candidate and selection slots cumulatively through the
  shared run budget. Reserve a selection before an index write and
  retain the reservation after invalidation or a failed write.
  All 16 new package-version entries come from the existing PyPI source.
  The installed LangGraph distribution declares Python 3.10 or newer and
  includes the MIT license.
  [LangGraph 1.2.25 metadata](https://pypi.org/project/langgraph/1.2.25/)
- D032. Represent a confirmed retraction as a content-free MCP singleton status
  bound to the canonical work ID and corpus. Explicit production academic MCP
  lookups bypass cached singleton records. A failed explicit lookup of a
  selected source records freshness as unverified. Both outcomes quarantine
  that source through the end of the run. Keep its reserved source slot and
  the current local index snapshot. The report reconciles claims and references
  against the filtered ledger.
- D033. Keep JSON structured and extend the deterministic text renderer with
  assessment source, claim and evidence associations, reference access levels,
  missing objectives, source issues, limitations and actual budget counters.

- D034 (Day 6): Add optional `app` packages FastAPI 0.165.1 (MIT),
  Uvicorn 0.55.0 (BSD-3-Clause), Streamlit 1.68.0 (Apache-2.0), and
  swagger-ui-py 25.7.1 (Apache-2.0). Serve Swagger UI assets from the
  wheel on loopback with the external validator disabled. The pinned
  application profile runs with Python 3.12.14, HTTPX 0.28.1, Pydantic
  2.14.4, MCP 2.3.0, LangGraph 1.2.25 and ChromaDB 1.5.9. The package
  lock preserves previous versions.
- D035 (Day 6): Verify a single research ledger while its per-run
  source manifest is still available. Keep graph downgrades visible
  and reject inconsistent final ledger publication. The stable claim
  identifier hashes the objective ID and exact claim text. Store a
  snapshot and serialize it directly in API, Markdown and UI. Scope
  integrity checks to provenance and label scripted semantic assessment.
- D036 (Day 6): Bind both processes to loopback for the local fixture
  demo. Admit one concurrent execution and retain the last 16 finished
  results in process memory. Release the MCP child, native store and
  temporary files before publication. The graph budget governs graph
  execution. Admission remains held through resource cleanup. Streamlit
  submits via a form and fetches both report downloads through HTTP.

- D037 (Day 6 review): Bind reference titles to the same source snapshot as
  quoted evidence. Keep titles out of content hashes and identity keys.
  Preserve a small verified browser capture set and the matching synthetic
  downloads under `docs/demo/day-06/`.

- D038 (Day 6 independent review): Keep one index worker per run. Join it
  off the event loop and shield the join from repeated cancellation, then
  close Chroma and delete the temp directory before releasing admission.
  Check final usage, reserved source counts and monotonic elapsed metrics
  against the existing graph caps and server settings before publication.

- D039 (Day 7A): Reuse Chat Completions for structured planning/assessment
  and automatic function calling. Keep endpoint and authorization outside
  request data. Share graph model limits and meter actual HTTP attempts
  independently. Enforce a byte cap and reserve an uncached token estimate.
- D040 (Day 7A): Use an explicit owner grant with an exact
  public question allowlist, pinned model, dated rates, confirmed quota
  policy and finite run/attempt limits. Reject failed prerequisites and
  reserve the complete worst-case estimate per accepted submission.
- D041 (Day 7A): Keep the verified ledger as the publication boundary.
  Freeze the development inventory, label unverified science provisional,
  and report synthetic replay separately from scientific evaluation.

- D042 (Day 7A review): Persist a grant fingerprint, full-run reservations,
  serial admission and suspension in an explicitly initialized SQLite journal.
  A restarted process opens the same journal in read-write mode and fails
  closed if it is missing. Require separate approval for run two and
  provider-specific attestation for the input token bound.
- D043 (Day 7A review): Request the default OpenAI processing tier and reject
  unexpected snapshot or tier telemetry. Check OpenAlex free quota before
  the child accepts work, and retain the established per-search preflight.

- D044 (Day 7A independent review): Stop paid execution on allowlisted
  academic authentication, quota or paid-usage failures. Report composition
  preserves only evidence that still passes the established ledger checks.
- D045 (Day 7A independent review): Treat attempt audit persistence as a
  prerequisite to sending requests. Keep unresolved journal entries after
  interruption or audit failure. Do not refund reservations automatically.
- D046 (Day 7A independent review): Never treat an imported bundle's ledger
  assertion as attestation. Score internal consistency, trusted runtime
  attestation and independent source-snapshot verification separately.

## Day 7B live preparation

Keep Chat Completions and the exact model snapshot. The public 400,000-token
context window supports planning the proposed $5 grant. Require a reviewed
billing-gate change backed by authoritative billed-input evidence. Preserve
dated attestations, owner approval and immutable SQLite accounting.

Academic HTTPS clients explicitly use the trusted operator's HTTPS proxy
and CA settings with HTTPX automatic environment handling disabled. Keep
fixed provider destinations and pass only the relevant transport settings
and OpenAlex binding to the academic MCP child. Live substitution and
connectivity remain subject to authorized checks.

The authorized preflight established authenticated proxy/TLS connectivity
for the two read-only routes and exact model metadata visibility. Keep
these results separate from generation permissions, project billing and
the billed-input limit. The verified MiniLM cache is local operational
evidence. Keep pretrained weights and live preflight out of ordinary CI.

### Controlled estimate decision

The owner accepts estimate risk for the fixed Day 7B experiment and confirms
available credit and an active USD 5 monthly key limit. Keep the independently
verified path and default denial. Allow the experimental path only through
the operator workflow and a separate per-ordinal execution authorization.
Persist the accepted estimate, published price provenance and both estimated
ceilings with the immutable grant. Missing usage and other model failures
suspend the experimental grant without releasing reservations. The provider's
billed-input bound and actual charges remain unverified.

### Day 7C retrieval contract

Advertise canonical paper IDs and the current selection bound, and derive
eligible indexed IDs from the host's run state. Keep deterministic field
and membership validation active. Retain optional search semantics and
leave provider function strict mode unchanged. Preserve controlled stop
behavior. Export bounded error classifications and count academic HTTP
attempts at the provider boundary. Retain the original run and suspended
grant for independent review.

### Day 7D reconciliation and recovery

Record the owner-supplied usage screenshot as
`dashboard_aggregate_consistent`. It shows four requests, 8,081 tokens,
USD 0.0051 displayed expenditure and a 34.24% cache-read ratio for
2026-11-29 through 2026-12-05. Those requests and tokens match Run 1.
Using approximately 2,688 cached and 5,163 uncached input tokens gives an
estimated USD 0.00510885 at the published rates. The dashboard was not
filtered to a single key and supplies neither exact cached token counts
nor unrounded per-request charges. The original actual-billing field
remains null. [Published model rates](https://developers.openai.com/api/docs/models/gpt-5.4-mini).

Keep the original USD 2.473728 estimated reservation. Permit one Run 1B
only after separate approval. Under a SQLite write lock, verify the exact
incident history and fingerprinted artifacts, archive the original
database read-only, and append a unique recovery admission. Keep the
historical grant, status and billing records unchanged. Recovery uses the
existing attempt audit and model meter under a new run ID. The aggregate
estimate is USD 4.947456, leaving USD 0.052544 under the original USD 5.00
ceiling. The admission remains consumed after interruption or failure.

### Day 7E evidence-first decision

Move new academic workflows to bounded candidate discovery and
host-controlled dense retrieval before synthesis. Reserve two model
opportunities for synthesis and verification. Preserve the original
incident recovery implementation, cumulative financial controls and frozen
synthetic evaluation. Independent review determines scientific correctness.

### Day 7F-A prospective authorization

Keep the two historical reservations and an additive versioned grant in the
same journal. Adopt a USD 50 application estimated ceiling, three fixed slots
and a USD 4 per-slot ceiling. Separate immutable grant terms, a write-once blind
binding and fresh execution attestations. A single SQLite write transaction
consumes a slot and reserves its estimate. Reuse the strict model meter and
Day 7E graph. Unresolved and fatal outcomes require independent review.

### Day 7H discovery development policy

Use a bounded intent, reserve cumulative index slots for later windows and
deduplicate host retrieval by query and material eligible corpus identity.
Maintain a conservative evidence gate for origin claims and preserve
placeholder uncertainty on source types. Compare title and title-plus-abstract
OpenAlex filters through mock transport before considering paid or live use.

## Day 7J offline provider-rank preservation

Reserve one existing selection opportunity per original-publication window
for a topical and otherwise eligible high-position normalized search result.
Track positions before candidate admission and keep the best position per
canonical ID. Keep local ranking for the remaining opportunities and retain
all existing evidence and slot limits.
[Policy and comparative replay](demo/day-07j/RANK_PRESERVATION.md)

## Day 7K-A local PDF evidence

Use locally available Poppler under explicit resource bounds. An offline
manifest v3 attaches page documents to an eligible abstract in a separate
index. Publish whole PDF revisions by logical slot and validate evidence
against the exact current source. Defer mixed-access graph and report
integration to a separate review. See the
[design and measured comparison](demo/day-07k/FULL_TEXT_EVIDENCE_DESIGN.md).

## Day 7M-1 historical closure and prospective epoch

End historical recovery at the owner's direction. Preserve the recorded
outcomes and the USD 8.658048 carry-forward in the proposed v2 epoch terms.
Keep original journal integrity requirements for legacy operation and require
separate production provisioning and per-slot generation decisions.
[Decision and controls](demo/day-07m/PROSPECTIVE_EPOCH.md)

## Day 7M-2 controlled academic mixed evidence

Bind scientific discovery, rank protection and abstract-first bounded local
imports to the explicit v2 academic mixed workflow. Preserve the default
execution policies and require independent review of PDF isolation and actual
document rights before real use.
[Workflow and boundaries](demo/day-07m/ACADEMIC_MIXED_EVIDENCE.md)

### Day 7M-3B parser and audit boundaries

The mixed-evidence fixture service checks the constructed provider's fixed
fictional stdio transport and its binding to the authorized accounting and
journal paths before admission. Epoch reservation constructs shareable
preflight metadata and stores private audit extensions only in the
authoritative preflight row.

The Linux candidate uses a transient user-systemd cgroup with a private
util-linux namespace launch. The trusted host owns the input identity,
wire validation and final page ledger. The transient unit and PID namespace
jointly reclaim descendants. The existing controlled fixture path stays
available, and production PDF admission remains gated separately.
[Architecture and evidence](demo/day-07m/PDF_WORKER_READINESS.md)

### Day 7M-3D launch ownership and host acquisition

One durable per-user lease fences dispatch for acquisition and parsing.
The unresolved record survives application restart. Clearing it requires
the owning task to verify terminal disposition, or a verified change of
kernel boot identity when the owner is gone. A pending launcher remains
owned after ordinary caller deadline expiry. Late-start and manager
failures reject the extraction and stop evidence publication.

The input acquisition service uses one bounded trusted process and the
same deadline as the parser. It returns hash-bound bytes and sends no
pathname to the parser. Target-host acceptance uses explicit collected
and executed inventories and retains the existing production blocker.

### Day 7M-5A shared CLI integrity and execution scope

Use the existing epoch integrity gate to determine whether a scientific
report can be returned as a verified CLI outcome. Keep independent review
as a separate continuation condition. Carry the abstract-only route
forward for independent review under the existing one-shot v2 terms.
Production mixed-evidence publication remains paused pending an explicit
owner decision.

### Day 8A retrieval eligibility and recovery

Keep authoritative membership checks at dispatch. Permit a single
host-generated correction for canonical known-candidate membership errors
only in the explicit offline experiment, within existing budgets.

### Day 8B exact run-local retrieval reuse

Treat reuse as an optimization below the existing logical tool charge. Bind it to the validated request, eligible set and authoritative revision, and revalidate every cached record. Preserve host retrieval skips, strict correction behavior and evidence acceptance. Keep the trace and cache opt-in for fictional abstract execution with MockTransport.

## Day 9 · Bounded personal workbench

Use a loopback workbench for a single user. Preserve citations by assigning
document identities, section names, page numbers, hashes and offsets in the
host. Use only approved public discovery services and licensed PMC text.
Authorised uploads are parsed with pypdf 7.4.2 in a resource-limited worker
and selected text is processed online. This preview does not change production
document-admission policy. Keep original files and raw run exports outside Git.
