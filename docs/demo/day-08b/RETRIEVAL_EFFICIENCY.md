# Day 8B retrieval efficiency

The Day 8A baseline already validates model tool arguments and current eligibility, deduplicates the evidence ledger by evidence ID, tracks ranked candidates and ingestion, and invalidates evidence on source refresh or quarantine. In scientific discovery, host acquisition uses normalized query and corpus-revision keys to skip an unchanged host query. That skip does not charge a tool call. Day 8A did not reuse a validated model retrieval result or expose comparable evidence novelty for both retrieval paths.

## Offline activation and identity

The Python graph's private `_offline_retrieval_reuse` switch defaults to false. Activation requires a fictional abstract store, a registry bound to that exact store and restricted to fixture tools, an evidence-first graph, and the real OpenAI adapter backed by HTTPX MockTransport. There is no CLI, API or environment switch. The evaluation uses fictional sources and a no-egress namespace.

A model retrieval first consumes a logical tool attempt and passes the existing argument and eligibility checks. Correction calls always follow the existing execution path. Reuse keys include the parsed query verbatim, ordered requested IDs, k, full request scope and year filters, store identity and corpus, ordered eligible IDs, and authoritative revision of that eligible set. Only complete, nonempty, accepted normal results populate this run-local cache. Capacity is bounded by the run's logical tool limit and the per-retrieval evidence cap. Host acquisition only uses its existing dispatch and skip logic and does not populate the cache.

A hit requires a fresh revision, full validation of every cached record through the graph's existing evidence validator, a second revision check, and a deadline and cancellation checkpoint. The original rank and provenance are preserved through the existing ToolResult with the current call ID. A missing revision or invalid cached record uses the normal validated path. No failed lookup, rejected query, empty result or failed correction is reused. Revision checks and evidence validation still perform local work.

## Measurements

New and repeated evidence IDs are measured against the current valid ledger, deduplicated by exact ID. Proposed, validated, accepted and rejected records are reported separately. Source-driven removals at staging, acquisition and report composition are observable. Physical retrieval dispatches and validated reuse are separate from logical tool charges and existing host skips.

The discovery trace records the normalized observations received by the graph, bounded admission decisions, staging ingestion outcomes, and the existing ranking and indexing decisions. A fixture callback returns nine normalized records in the comparison. Raw provider responses and normalization losses are unavailable. Trace payloads add neither full documents nor raw responses.

| Script | Arm | Logical model / tool | Physical retrievals | Reuses | Host skips | Newly accepted / repeated IDs | Final valid ledger | Unauthorized dispatches | Final verification / termination |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ineligible request | A | 9 / 10 | 8 | 0 | 0 | 4 / 16 | 3 | 0 | No / provider_error |
| Ineligible request | B | 9 / 10 | 7 | 1 | 0 | 4 / 16 | 3 | 0 | No / provider_error |
| Verification companion | A | 11 / 10 | 9 | 0 | 0 | 4 / 16 | 3 | 0 | Yes / search_limit |
| Verification companion | B | 11 / 10 | 8 | 1 | 0 | 4 / 16 | 3 | 0 | Yes / search_limit |

A and B use the same scripted calls, Chroma store configuration, fake embedding, phase settings and authoritative validator. A leaves reuse and the new trace disabled. B enables both. Each script performs a successful retrieval, an exact repeat, a changed k, and a repeat after changing another eligible source's stored revision. The ineligible script then proposes an unknown paper ID. An independently instrumented store counts physical calls. Both arms lose one previously accepted record after the source update. The verification companion ends discovery without the invalid call. An exact eligible repeat saves one physical dispatch in each script. Logical budgets and report outcomes are unchanged.

Run the comparison with `pytest -q -s tests/test_day08b.py -k controlled_arms` in a credential-cleared no-egress namespace with the locked full CPU dependencies. The test prints descriptive local wall time for each arm. These fictional measurements establish neither live model reliability, scientific accuracy nor a latency improvement. Cache and validation are separate local operations and assume the graph's owned store and serialized run. There is no cross-run sharing or hosted validation in this handoff. Day 8A's two historical hosted storage failures remain unresolved.
