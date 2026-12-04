# v0.1.0 release candidate gates

Overall gate is **blocked** pending Day 7B validation and owner review.

| Requirement | Status | Evidence |
|---|---|---|
| Merged Day 6 reference and post-merge CI | Passed | Main at `a802c432135de5cd550b52122b3b0a1cf273c593`, [Offline checks](https://github.com/sprAyyyyy/ResearchPilot/actions/runs/47433846736) |
| Academic adapter, stdio MCP, LangGraph, Chroma and exports | Passed offline | Mocked model and OpenAlex HTTP with local fixture embeddings; pinned offline MiniLM loading covered independently |
| Default synthetic mode and report lifecycle | Passed offline | Both locked regressions, seven offline demos, and focused API and Streamlit smokes passed |
| Development case inventory and replay | Passed offline | Frozen 20-case inventory and five synthetic replay cases; see the development report |
| Independently verified scientific gold and frozen academic corpus | Blocked | Source and license verification is pending for 15 provisional cases |
| Real-model tool-selection and report validation | Not yet tested | Requires owner-approved Day 7B and network access |
| Project billing and academic quota preflight | Not yet tested | Published capabilities, rates and free-quota policy were inspected; account access still needs approval |
| Owner scientific and release review | Blocked | Run artifacts and independent source verification required |
| Tag, publication and public deployment | Not authorized | Local release-candidate preparation only |

## Day 7B proposal for owner approval

Use `gpt-5.4-mini-2026-03-17` through OpenAI Chat Completions. On
2026-12-04 Pacific time the official model page listed the snapshot, Chat
Completions, function calling and Structured Outputs. Published standard
uncached text rates were $0.75 per million input tokens and $4.50 per million
output tokens. Project-specific availability remains unverified.
[Official model and pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
and [endpoint reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).

| Approval field | Proposed value |
|---|---|
| Public question 1 | Which original paper introduced reciprocal rank fusion? |
| Public question 2 | How do ColBERT and a single-vector dense retriever score document relevance? |
| Runs and attempts | Two serial runs, one per exact question, at most eight model attempts per run |
| Per-attempt input and output | 60,000 serialized UTF-8 bytes including messages and schemas, 65,536 estimated input tokens including framing allowance, at most 2,048 completion tokens |
| Model estimate and approval | $0.933888 at 16 attempts, standard rates, no caching discount. Propose USD $0.94 authorization. This is an application estimate; reconcile it with provider billing. |
| Other limits | 12 tool attempts, two additional search rounds, 180 s graph deadline, 20 s model request timeout, and no automatic model or OpenAlex retries |
| OpenAlex | One quota check and at most three search pages per search dispatch. Allow at most 49 API requests per run, 98 total and $0.072 in free daily quota for up to 72 search pages. Lookups and quota checks are free under the verified policy. |
| Credentials and settings | `OPENAI_API_KEY`, `OPENALEX_API_KEY`, `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-5.4-mini-2026-03-17`; operator-provided immutable question set, dated price, run/attempt limits and cache directory |
| Network | Runtime egress only to `api.openai.com` and `api.openalex.org`. The current environment lacks the OpenAI API domain and its key binding. |
| Local cache | `sentence-transformers/all-MiniLM-L6-v2` at `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. Provide through an approved cache before running. The snapshot was not found in the workspace or checked default cache locations. |

OpenAlex policy was checked on 2026-12-04 Pacific time. Require an active free
key with $1 daily budget, zero prepaid balance and at least $0.072 quota
remaining before the pair. The MCP child checks room for all 36 potential search pages before each run. Keep the runs serial and respect the reported
per-second quota and pacing. The first account dollar may be paced at $0.10 per
five minutes. Search costs $0.001 per page.
[Authentication](https://help.openalex.org/api/authentication/),
[free plan](https://help.openalex.org/access/pricing/) and
[operation pricing](https://help.openalex.org/access/example-costs/).

### Verification order

1. Owner approves the exact question set, model, quote, limits and local
   cache. Recheck deprecation, project access, pricing and free-quota policy.
   Verify the local model without downloads. Any billable compatibility probe
   must count toward the eight attempts or receive a separate approval.
2. Launch a single loopback process with an injected `AcademicAccess` grant.
   Record the clean revision, settings, cache conditions and the quota
   preflight without credentials. Keep a separate folder for live exploration.
3. After the first run, review the plan, model-selected tools, actual
   observations, candidate/selected counts, token coverage, estimates,
   citations, flags and timings. Independently check every material claim
   or related abstention against the original publication. Distinguish abstract
   evidence from independently reviewed full text.
4. Record both validated exports, sanitized graph and MCP traces, quota
   and token summaries and a human adjudication rubric. If a run is partial
   or fails, retain it with the stopping reason. Stop for authentication or
   quota errors, unknown price, breached assumptions, malformed or incomplete
   outputs, invalid citations, plausible injection results or unexplained
   billing. Run the second question only if the first clears review.
5. Review findings with the owner before any change to the release gate.
   These exploratory questions overlap development and provide no held-out score.

### Operator workflow after approval

The estimate assumes the default processing tier, standard global endpoint,
uncached input pricing and the approved project. The API reference says
`service_tier=default` requests standard processing and that the reported
tier can differ. The adapter checks the returned tier and model snapshot.
`max_completion_tokens` includes reasoning tokens. The hard 60,000-byte
limit covers the serialized messages, tool definitions and output schemas.
It does not establish a bound on provider-added framing or tokenization.
Treat 65,536 input tokens as an unverified proposal until an authoritative
provider-specific bound covers the exact request format. Account-specific
rates and the input bound remain unresolved at review time. The workflow
requires the operator's verification dates before connecting. If verification
is unavailable or the rates differ, stop and seek a revised authorization.
The application estimate is not a provider-side billing guarantee.

After owner authorization, inject `OPENAI_API_KEY` and `OPENALEX_API_KEY`
through a trusted operator environment. Configure `LLM_PROVIDER=openai`,
`LLM_MODEL=gpt-5.4-mini-2026-03-17`, `MAX_MODEL_CALLS=8`, `MAX_TOOL_CALLS=12`,
`MAX_RESEARCH_RETRIES=2` and `RUN_TIMEOUT_SECONDS=180`. Set
`RESEARCHPILOT_MINILM_CACHE` to the HF cache root containing the approved
snapshot, and `RESEARCHPILOT_LIVE_JOURNAL` to one absolute SQLite path in a
private durable directory outside the checkout. Use the same journal
for both runs. Set `RESEARCHPILOT_PRICE_VERIFIED_ON`,
`RESEARCHPILOT_QUOTA_VERIFIED_ON` and
`RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON` to the actual ISO dates of the
operator checks. Preserve those dates and the grant terms between runs.
Set `RESEARCHPILOT_LIVE_APPROVED=true` only after authorization.

From the repository root, after installing the locked full profile:

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --initialize-journal
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --run 1 --output /private/operator-results/run-1
```

After reviewing run one and obtaining separate owner approval:

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --run 2 --second-run-approved --output /private/operator-results/run-2
```

Replace the output paths with new directories under an existing private
parent. The one-shot operator command starts no web listener. The environment
needs only `api.openai.com` and `api.openalex.org` for execution. The academic
child verifies the free quota and zero-cost singleton lookups before any
model use. It checks each uncached search again before sending search pages.
A process interruption may leave the paid-run slot reserved and active.
Stop and reconcile the journal and provider records before further work.

### Provider token-count verification

OpenAI's [token-counting guide](https://developers.openai.com/api/docs/guides/token-counting)
documents exact input counts for the Responses request format, including
formatting tokens, tool definitions and output schemas. That count endpoint
does not establish equivalence with Chat Completions framing. The
[Chat Completions counting example](https://developers.openai.com/cookbook/examples/how_to_count_tokens_with_tiktoken)
calls local framing calculations estimates. No authoritative bound for
these Chat Completions payloads and this snapshot was established.

Owner options are to seek provider confirmation of an upper bound for the
exact Chat Completions format, or separately approve a design change to
Responses with an exact count for each unchanged generation payload.
Before using the latter approach, verify counting endpoint access, pricing
and whether counting calls fit the approved request allowance. A planning
comparison using the advertised 400,000-token context and 2,048 output
tokens at standard rates gives $0.309216 per request, $4.947456 for sixteen,
or $0.927648 for three. This context-based comparison still needs billing
confirmation and three requests are insufficient for the current two-run
proposal. The current USD 0.94 proposal remains in force. No counting or
compatibility requests were sent.

A fatal academic outcome stops the workflow and suspends the journal.
The private SQLite journal is the evidence of record for unresolved
attempts. Inspect run and attempt state before any manual reconciliation.
The CLI writes a sanitized failure artifact on a best-effort basis after it
has created an output directory. Report rejection and interruption never
refund the reserved estimate.
