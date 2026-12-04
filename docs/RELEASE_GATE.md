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
| OpenAlex | One quota check and at most three search pages per search dispatch. Allow at most 48 API requests per run, 96 total and $0.072 in free daily quota for up to 72 search pages. Lookups and quota checks are free under the verified policy. |
| Credentials and settings | `OPENAI_API_KEY`, `OPENALEX_API_KEY`, `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-5.4-mini-2026-03-17`; operator-provided immutable question set, dated price, run/attempt limits and cache directory |
| Network | Runtime egress only to `api.openai.com` and `api.openalex.org`. The current environment lacks the OpenAI API domain and its key binding. |
| Local cache | `sentence-transformers/all-MiniLM-L6-v2` at `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. Provide through an approved cache before running. The snapshot was not found in the workspace or checked default cache locations. |

OpenAlex policy was checked on 2026-12-04 Pacific time. Require an active free
key with $1 daily budget, zero prepaid balance and at least $0.072 quota
remaining before the pair. Keep the runs serial and respect the reported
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
