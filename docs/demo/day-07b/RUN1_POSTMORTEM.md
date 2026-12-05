# Run 1 postmortem and offline hardening

## Observed incident

The authorized Day 7B run at `23058c01a4113f10590e7385da7de91284db0fec`
ended with `failed` / `provider_error`. The planner and investigator made
four model attempts. Two OpenAlex search dispatches succeeded, with ten
candidate slots and five selected slots recorded. The next
`retrieve_evidence` attempt returned `invalid_arguments`. No verifier call,
further generation, accepted evidence or scientific finding followed.

The journal retains ordinal 1, active and suspended, with no unresolved
attempts and a USD 2.473728 reservation. Reported token counts were 7,851
input and 230 completion, an estimated USD 0.00692325 at the agreed rates.
Actual provider charges remain pending independent reconciliation.

The original report, trace, handoff, journal and local search cache were
read without modifying them. The files do not preserve the rejected
arguments. The exact original trigger is unknown. The old trace also
recorded logical searches without an exact HTTP page count.

## Confirmed contract deficiencies

Search observations exposed paper records independently of successful
index ingestion and the cumulative selection budget. The investigator had
no explicit current eligibility list. The advertised static array limit
was 20 despite a five-paper default request and a graph selection cap of 8.
Those mismatches make out-of-budget or unindexed paper IDs plausible.
Malformed JSON, field shape, noncanonical or duplicate IDs, and invalid
query or k also fit the generic original error. No explanation for the
exact original call can be confirmed.

## Corrective changes

The Chat Completions retrieval tool now advertises canonical ID forms and
the effective graph/request limit. The latest host-generated eligibility
view distinguishes observed records, candidates, successfully indexed and
currently eligible IDs, unavailable IDs and quarantined IDs. Eligibility
changes when ingestion or refresh changes the indexed snapshot. A failed
refresh cannot leave the paper eligible. Selection and candidate slots
remain cumulative. Historical observations can contain earlier snapshots.
The investigator is instructed to consult only the latest view.

The provider supports function calling. Strict function schemas require
all properties to be declared required and represent optional values
through a nullable type. The existing search tools use omission for
optional fields. This change leaves provider strict mode disabled and
uses host checks for canonical IDs, unique IDs, selected-set membership,
query and k. No live provider schema probe was performed.
[Function calling guide](https://developers.openai.com/api/docs/guides/function-calling)
and [model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini).

Rejected retrieval calls record a stable code, known field, expected
bound, requested and eligible counts when available, canonical validation
and eligible-set membership. Diagnostics contain no rejected strings.
The trace distinguishes model transport, response contract, tool validation
and evidence backend failures. The controlled experiment still stops on
invalid tool arguments. It makes no repair or retry request.

The production MCP child records a bounded event immediately before each
HTTP attempt and records its outcome separately. It keeps quota,
search-page and singleton counts separate from cache hits. Dispatch 0
is startup preflight. Later dispatch ordinals correlate events with
successive tools/call operations. The host reads the private accounting
file after stdio teardown and deletes the temporary spill. A start without
a terminal event stays unresolved. These events measure client attempts
and cannot establish provider receipt. The production child enforces
49 attempts including its startup quota check. Separate operator preflight
is outside that count.

## Constructed offline reproduction

A scripted workflow runs two successful searches for four fictional
records under a two-paper selection budget. One record lacks an abstract.
Two records are observed by the second search while only one of them is
eligible. A synthetic retrieval call targeting the other record is
rejected with `unindexed_or_unselected_id`, and no subsequent model call
occurs. The companion case uses an eligible ID and validates the retrieved
evidence. This is a structural reproduction, and its inputs were created
for the test.

The mocked academic end-to-end case checks the model-visible host state,
the request-specific tool schema, stdio MCP, real LangGraph and Chroma,
the final evidence ledger, and accounting for startup quota, search
quota and the search page. A separate regression checks actual provider
boundary events for pagination, cache hits, HTTP failure and cancellation.

## Remaining limitations

Run 1 did not validate the revised contract against a live model. The
original call and exact original HTTP page count remain unavailable.
No live retry, grant renewal, or journal change occurred. Preserve the
suspended grant and keep the v0.1.0 release gate blocked pending independent
engineering review, billing reconciliation, and any separately authorized
future execution.

## Offline verification

The locked lightweight profile passed 179 tests with 54 skips. The locked
full profile passed 363 tests with zero skips. Both Ruff checks and the
unchanged CI XML integration gate passed. The full-profile XML preserved
all 350 original cases and added 13 passing cases. The focused command
passed 17 tests, including both constructed reproduction outcomes and the
mocked academic integration. SHA-256 comparison confirmed the original
journal, reports, traces and handoff files remained unchanged.
