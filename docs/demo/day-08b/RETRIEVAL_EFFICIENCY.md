# Day 8B retrieval efficiency

The Day 8A baseline already validates model tool arguments and current eligibility, deduplicates the evidence ledger by evidence ID, tracks ranked candidates and ingestion, and invalidates evidence on source refresh or quarantine. In scientific discovery, host acquisition uses normalized query and corpus-revision keys to skip an unchanged host query. That skip does not charge a tool call. Day 8A did not reuse a validated model retrieval result or expose comparable evidence novelty for both retrieval paths.

## Offline activation and identity

The Python graph's private `_offline_retrieval_reuse` switch defaults to false. Activation requires a fictional abstract store, a registry bound to that exact store and restricted to fixture tools, an evidence-first graph, and the real OpenAI adapter backed by HTTPX MockTransport. There is no CLI, API or environment switch. The evaluation uses fictional sources and a no-egress namespace.

A model retrieval first consumes a logical tool attempt and passes the existing argument and eligibility checks. Correction calls always follow the existing execution path. Reuse keys include the parsed query verbatim, ordered requested IDs, k, full request scope and year filters, store identity and corpus, ordered eligible IDs, and authoritative revision of that eligible set. Only complete, nonempty, accepted normal results populate this run-local cache. Capacity is bounded by the run's logical tool limit and the per-retrieval evidence cap. Host acquisition only uses its existing dispatch and skip logic and does not populate the cache.

### R1 snapshot and vector identity

Reuse is limited to the concrete fictional Chroma store with the deterministic fake embedding. The graph acquires ownership of the resolved backing index directory before it starts executing. All supported ordinary synthetic Chroma graph runs participate as shared owners, even when they write. A reuse-enabled run takes exclusive ownership. Conflicts fail immediately before any graph-side model, tool or indexing work. Two ordinary runs can still overlap. Independent directories are unaffected, and a symlink alias cannot bypass ownership.

The lease covers the entire graph, including delivery of cached evidence to the model. Native index operations are tracked separately from the awaiting asyncio task. A cancelled graph returns while the index remains reserved if a worker is still running. The final native completion callback releases ownership once all outstanding work is quiescent. If work never completes, the index remains reserved in this process.

This protocol covers supported graph writers entering through the research runner. The ordinary demo and fictional mixed-evidence wrapper delegate to that runner. It is process-local and does not synchronize arbitrary direct Chroma mutation, an independent process, or an unsynchronized reentrant hook. Callers that cannot provide the fixture ownership contract must leave reuse disabled.

Lookup provides a tentative hit. After the cancellation checkpoint, the graph checks eligibility, the current index fingerprint and every cached evidence record again. The final check, ledger and novelty calculation, and graph state update run inline with no intervening await. Expiration and pending task cancellation prevent acceptance. A rejected hit falls back to one normal validated dispatch without retrying or counting reuse.

The index fingerprint binds the eligible manifest revision, store and collection configuration, embedding identity and all active requested chunks within the year scope. It uses sorted IDs, actual vector values and the metadata used by normal vector retrieval. Completeness, uniqueness, dimensions and finiteness are checked. Inspection has an independent ceiling of 128 chunks. Unknown or incomplete state disables reuse and publication. Raw vectors and fingerprints are kept out of traces. The existing host revision and skip mechanism are unchanged.

Fresh publication requires matching fingerprints bracketing the actual store retrieval and an unchanged fingerprint at publication. The registry keeps capture local to the call. Owned workers propagate that context to the actual store retrieval. Missing capture still makes a result ineligible for cache publication. This contract does not provide an atomic snapshot against unsynchronized external writers or detect arbitrary changes reverted during one operation.

## Measurements

New and repeated evidence IDs are measured against the current valid ledger, deduplicated by exact ID. Proposed, validated, accepted and rejected records are reported separately. Source-driven removals at staging, acquisition and report composition are observable. Physical retrieval dispatches and validated reuse are separate from logical tool charges and existing host skips.

The discovery trace records normalized input, evaluated, admitted, rejected and unexamined counts. Only evaluated observations appear in the bounded details. The first record is admitted in the nine-record limit-one fixture. Eight are unexamined and zero are rejected. Existing ranking and indexing decisions remain available. A fixture callback returns nine normalized records in the comparison. Raw provider responses and normalization losses are unavailable. Trace payloads add neither full documents nor raw responses.

| Script | Arm | Logical model / tool | Physical retrievals | Reuses | Host skips | Newly accepted / repeated IDs | Final valid ledger | Unauthorized dispatches | Final verification / termination |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Ineligible request | A | 9 / 10 | 8 | 0 | 0 | 4 / 16 | 3 | 0 | No / provider_error |
| Ineligible request | B | 9 / 10 | 7 | 1 | 0 | 4 / 16 | 3 | 0 | No / provider_error |
| Verification companion | A | 11 / 10 | 9 | 0 | 0 | 4 / 16 | 3 | 0 | Yes / search_limit |
| Verification companion | B | 11 / 10 | 8 | 1 | 0 | 4 / 16 | 3 | 0 | Yes / search_limit |

A and B use the same scripted calls, Chroma store configuration, fake embedding, phase settings and authoritative validator. A leaves reuse and the new trace disabled. B enables both. Each script performs a successful retrieval, an exact repeat, a changed k, and a repeat after changing another eligible source's stored revision. The ineligible script then proposes an unknown paper ID. An independently instrumented store counts physical calls. Both arms lose one previously accepted record after the source update. The verification companion ends discovery without the invalid call. An exact eligible repeat saves one physical dispatch in each script. Logical budgets and report outcomes are unchanged.

Run the comparison with `pytest -q -s tests/test_day08b.py -k controlled_arms` in a credential-cleared no-egress namespace with the locked full CPU dependencies. The test prints descriptive local wall time for each arm. These fictional measurements establish neither live model reliability, scientific accuracy nor a latency improvement. Cache and validation are separate local operations and assume the graph's owned store and serialized run. There is no cross-run sharing or hosted validation in this handoff. Day 8A's two historical hosted storage failures remain unresolved.

## R1 regression evidence

The three targeted tests fail on the original candidate: a source update after lookup leaks a stale hit, a vector-only update changes a fresh score from 1.0 to -1.0 while the old hit remains at 1.0, and search-limit truncation incorrectly labels a second record rejected. The remediation also tests rank changes caused by a previously unreturned vector, state changes after dispatch, incomplete inspection, deadline truncation, cancellation and fixture ownership.

The paired comparison retains its logical, physical and evidence results. The optimized arm performs 15 index inspections and two cache validations in each scenario. The test prints cumulative local durations for both operations separately. These measurements include inspection for cache publication and are descriptive only.

Independent review recorded a transient fetched-at difference in `test_academic_stdio_uses_mock_quota_and_cache`; a targeted rerun and subsequent suite passed. R1 does not change MCP timestamp semantics.

## R2 writer exclusion

A barrier-based cross-thread probe pauses immediately after successful cache acceptance validation. On R1 an ordinary graph at the same index ingests a revised abstract through normal discovery and selection. The next intercepted model request still contains the old excerpt. With R2 the ordinary graph is rejected before dispatch, and the next intercepted request agrees with the authoritative stored source. The valid hit remains repeated evidence. An additional barrier test cancels a run while ingestion is blocked and verifies that another graph cannot enter until the native writer completes.
