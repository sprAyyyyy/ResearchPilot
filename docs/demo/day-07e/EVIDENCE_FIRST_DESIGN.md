# Day 7E evidence-first research

## Observed engineering limitations

Run 1 failed with `provider_error` after four model attempts, two searches
and an invalid `retrieve_evidence` call. The original rejected arguments
were not retained. Run 1B was partial with `model_limit`. It used eight
model attempts, four searches and one singleton lookup, enrolled 17
candidates and consumed five selection slots. The model never invoked
`retrieve_evidence`. Its incorrect original-paper identification was
marked insufficient. Both runs had zero accepted evidence and zero
supported conclusions. Neither establishes scientific correctness or
successful live RAG. See the [Run 1 postmortem](../day-07b/RUN1_POSTMORTEM.md).

The former graph indexed candidates during each search and depended on the
investigator to initiate retrieval. Its planner, investigator and
assessment/follow-up loop shared a budget without reserving final calls.
The observed Run 1B path could therefore return a draft without evidence,
even after indexing papers, and spend its last attempt on another search.

## Phase graph

Planning → discovery window → candidate selection → host evidence
acquisition → evidence-gap assessment. The gap stage either opens a
bounded follow-up window or advances to synthesis and final verification.
The report composer validates current source spans again. Fatal model,
academic or argument failures take the stop path without more model or
academic requests.

Discovery enrolls bounded, deduplicated candidates under the existing date
and source rules. Previously indexed candidates can still refresh or be
quarantined. New candidates compete at the end of a discovery window.
Selection prefers query overlap in the title and abstract and gives a
secondary signal to unresolved objective overlap. Canonical ID breaks
ties. It excludes sources without usable abstracts and sources outside
scope or in quarantine. It uses no popularity, expected authors, titles,
dates or identifiers. Bibliographic context and abstract suitability
permit source review. They supply no reliable automatic indicator that
a paper is the original publication. That judgment requires direct
evidence and independent primary-source review.

Selection keeps the existing cumulative source slots. A failed write
consumes its slot and cannot make a source eligible. If follow-up is
configured and the initial budget has multiple slots, one slot is
retained for a later window. Candidate traces carry canonical IDs,
ranking scores and fixed selection or exclusion reasons.

The host derives up to two queries per window from the public question
and unresolved objectives. It clips them to the tool and embedding
tokenizer limits, then calls the existing retrieval registry against current
eligible IDs. MiniLM and Chroma rank excerpts by dense similarity in the
academic service. Each internal retrieval uses the shared tool allowance
and graph deadline. The call is local and creates no assistant proposal or
tool-response message in provider history. Evidence is deduplicated,
validated against the current indexed source version and traced separately
from model tool calls. A structured gap check may guide another discovery
window. When no current evidence is available, the graph can search within
its allowance or abstain without a synthesis generation.

Synthesis receives only bounded current excerpts, source bibliography,
question, objectives, missing support and possible conflicts. It does not
receive raw search history. Separate model verification checks relevance,
sufficiency, citation association, bibliographic consistency and conflicting
evidence. The main findings include supported claims only. Diagnostics
retain assessment labels and claim/evidence IDs for unsupported or
conflicting proposals. The final report explicitly marks unresolved
objectives and retains the abstract-only limitation. Structural citation
validity, model assessment and independent scientific correctness are
distinct checks.

## Budgets and compatibility

A policy can bound the discovery window, investigation calls, gap calls
and host queries. The default window is two discovery attempts. Discovery
and gaps cannot spend the last two model opportunities, reserved for
synthesis and final verification. Discovery also leaves a tool slot for
host retrieval. The global RunBudget and deadline remain authoritative.
The optional 12-call offline policy demonstrates an allocation of
1 planner, 7 investigations, 2 gap checks and 2 final calls. The 8-call
test demonstrates 1 planner, 4 investigations, 1 gap check and 2 final
calls. These tests demonstrate boundaries and do not prescribe exact
spending. No production grant was raised. The consumed incident recovery
entry point retains its original workflow and prompt identity. The
academic service defaults to the new workflow for other authorized grants.
The legacy scripted synthetic workflow remains the frozen replay target.

No hosted model or academic endpoint was contacted for development or
tests. Mocked HTTP and stdio exercise production protocol boundaries.
The pinned pretrained MiniLM cache can also be selected for the mocked
integration through `RESEARCHPILOT_TEST_MINILM_CACHE`.

## Verification

Both locked profiles and Ruff passed. Lightweight had 189 passing tests
and 56 skips. The full profile had 384 passing tests with no skips. The
CI XML integration gate preserved all 375 existing full-profile cases
and verified nine additions. Historical transcript tests select the
historical graph explicitly. The new mocked academic test uses the
default evidence-first service. Constructed cases cover late relevant
papers, repeated search, speculative drafts, metadata-only results,
contradictions, missing support, model limits and fatal errors.

### Independent review remediation

Gap assessment and synthesis now select up to eight excerpts from the
complete current validated ledger. Greedy selection rewards improved
objective coverage, with extra weight on unresolved or potentially
conflicting objectives. It then considers topical relevance, source
diversity, question and objective overlap, the retrieval rank ordinal as
a weak tie-breaker, and stable evidence IDs. It does not compare raw
similarity scores across queries, use recency, or remove sources for
disagreeing. The ledger retains all currently valid accepted evidence.
Trace diagnostics retain selected IDs, ledger size, source counts and
priority objectives. Synthesis freezes its exact ordered evidence snapshot.
Verification revalidates that snapshot, cannot cite its omitted IDs, and
stops before a model call if the snapshot has changed.

Host retrieval differentiates nonempty success, empty success, argument
and internal contract failures, ordinary backend failures and fatal
academic failures. Invalid host arguments, an unknown or malformed
tool contract and fatal academic codes stop before another generation
or external tool request. An ordinary backend failure ends the current
host retrieval batch, retains previously validated evidence and surfaces
an error. The existing bounded gap policy may open a later discovery
window. No automatic retries or argument repair are added.

The constructed multi-window regression returns eight distinct excerpts
from the first window and a ninth relevant excerpt after follow-up. The
reviewed revision fails this regression because the late source falls
outside the first eight. The remediation passes with the late evidence
and earlier disagreeing sources present in the same bounded synthesis
and verification snapshot. All nine remain in the audit ledger. The
focused graph fixtures use FakeEmbedding and Chroma. A separate
mocked-upstream stdio/MCP integration uses the pinned pretrained MiniLM
CPU cache when explicitly configured. Hosted CI runs that integration with
FakeEmbedding and retains the existing Sentence Transformers test with
generated local weights.
