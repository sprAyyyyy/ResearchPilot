# Day 7J rank preservation

## Policy frozen before labeled replay

The evidence-first scientific discovery path has an additional offline opt-in,
`Dependencies.preserve_provider_rank`. It applies to original-publication intent.
A search dispatch records the tool ordinal, a SHA-256 of the case-folded and
whitespace-normalized public query, strategy, effective date bounds,
one-based position in the normalized tool response, and canonical paper ID.
The graph cannot recover raw HTTP rank from this sequence. Admission filters
leave gaps in the recorded positions. Singletons contribute no search position.
Keep the best position per admitted ID, with the earlier dispatch winning ties.
This bounds retained provenance by the existing candidate limit.

Each selection window can spend its first available slot on one eligible
candidate from the first three normalized positions. All intent topic terms
must occur across title and abstract, with at least one in the title.
Generated-content and secondary-review signals make a paper ineligible for
protection. Scope, retraction, quarantine, consumed IDs and abstract ingestion
checks run first. Prefer lower position, then earlier dispatch, then canonical
ID when comparing queries. This uses ordinal positions rather than treating
provider scores as comparable. The remaining slots and any window without a
protected candidate use the Day 7H ranking. The existing cumulative and
per-window limits, including follow-up reservations and pre-ingest slot
consumption, still apply. Protection supplies no evidence of scientific priority.

## Diagnostic source and integrity

The policy was committed as `f716cfb8ad1d39440194ed077b6e563a469b2d84`
before labeled replay. The private Day 7I manifest SHA-256 was
`f0fe14c6840dba4267b5fe654e80056952cbcb2bcabd4fbe7313e72a62313ca4`.
All 54 listed artifact hashes matched. The replay read the frozen search inputs
and responses, then applied evaluator labels to completed selection and graph
runs. The evaluator-only DOI lookup was never loaded into a candidate pool.

Day 7I found the target at raw and normalized rank 1 in all six conditions:
103 raw positions, 46 distinct OpenAlex IDs, and 38 distinct nonempty normalized
DOIs. Six searches and seven quota checks succeeded. The independent DOI
request returned HTTP 307. Fourteen academic HTTP attempts were recorded,
with no redirects followed, automatic retries, or OpenAI requests. The
USD 0.006 search equivalent was covered by verified free quota. The original
Experiment A provider responses remain unavailable. These newer observations
cannot recover its historical discovery or selection decisions.

## Offline candidate selection on the complete frozen pages

The legacy formula used the same single core objective and eligible candidate
pool as the scientific policies. Selection was measured with a recording
ingestion stub. The four-source comparison retains the Day 7I diagnostic cap.
The dynamic comparison applies an initial cap of three to each policy for a
five-source cumulative budget with two follow-up windows still possible.
The legacy comparator was capped to the common three; its native graph reserves
one slot in the first window.

| Condition | Eligible pool | Target provider rank | Legacy eligible rank | Day 7H eligible rank | Protected order | Selected under four-slot cap per policy | Selected under three-slot cap per policy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Broad Q1 | 19 | 1 | 11 | 10 | 1 | 4 | 3 |
| Title Q1 | 19 | 1 | 9 | 11 | 1 | 4 | 3 |
| Title+Abstract Q1 | 19 | 1 | 10 | 10 | 1 | 4 | 3 |
| Broad Q2 | 16 | 1 | 3 | 3 | 1 | 4 | 3 |
| Title Q2 | 3 | 1 | 2 | 3 | 1 | 3 | 3 |
| Title+Abstract Q2 | 15 | 1 | 3 | 3 | 1 | 4 | 3 |

The target was eligible in every condition. Under both caps, the two existing
rankings selected it for Q2 only. The new policy protected it for all six
because it had a top normalized position, complete topical overlap across
the title and abstract, and eligible abstract evidence. The six protected
decisions concerned the independently identified and topically relevant
target, with zero irrelevant protections observed. The remaining sources
lack independent relevance labels. All three policies selected zero ineligible
sources.

| Policy, under either shared cap | Target Hit@1 | Hit@3 | Hit@4 | Hit@5 | Mean reciprocal rank | Target-only recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Legacy | 0/6 | 3/6 | 3/6 | 3/6 | 0.1944 | 3/6 |
| Day 7H | 0/6 | 3/6 | 3/6 | 3/6 | 0.1667 | 3/6 |
| Protected | 6/6 | 6/6 | 6/6 | 6/6 | 1.0000 | 6/6 |

These are six search conditions for one exposed development question.
Hit@5 still considers only selected sources when the cap is below five.
General relevance recall and independent scientific accuracy remain unmeasured.

## Graph and dense retrieval replay

The graph replay used the recorded responses through a mock OpenAlex transport,
scripted model adapters, fresh temporary Chroma stores and the existing
`FakeEmbedding`. The pinned pretrained MiniLM cache was unavailable. The
tool limit is coupled to the five-source request, so each repeated dispatch
returns at most the first five records from its recorded condition. This
exercises actual graph constraints on a smaller pool than the complete-page
comparison. The replay repeats the same public query within each condition
and does not simulate new discoveries on subsequent queries. The legacy
graph used the original question and an auxiliary bibliographic objective,
as the graph planner requires two proposed objectives. Scientific discovery
kept the original question as its sole core objective.

| Condition | Target indexing order, legacy / Day 7H / protected | Cumulative slots, all three policies | Unique accepted excerpts, legacy / Day 7H / protected | Logical tool attempts, legacy / Day 7H / protected |
| --- | --- | ---: | --- | --- |
| Broad Q1 | 4 / 2 / 1 | 5 | 4 / 5 / 5 | 12 / 9 / 9 |
| Title Q1 | 4 / 3 / 1 | 5 | 5 / 5 / 5 | 12 / 9 / 9 |
| Title+Abstract Q1 | 4 / 2 / 1 | 5 | 4 / 5 / 5 | 12 / 9 / 9 |
| Broad Q2 | 3 / 3 / 1 | 5 | 4 / 6 / 6 | 12 / 9 / 9 |
| Title Q2 | 2 / 3 / 1 | 3 | 3 / 3 / 3 | 12 / 7 / 7 |
| Title+Abstract Q2 | 3 / 3 / 1 | 5 | 4 / 6 / 6 | 12 / 9 / 9 |

Both scientific configurations consumed three slots initially, then four and
five cumulatively, except Title Q2, where only three were available. The
legacy graph consumed four initially and five cumulatively, or three for
Title Q2. All graph runs indexed the target, with zero ineligible sources
indexed. Legacy graph Hit@1/3/4/5 was 0/3/6/6 of six, Day 7H was 0/6/6/6,
and protected was 6/6/6/6. Their mean reciprocal ranks were 0.3194, 0.3889,
and 1.0000. The target appeared in accepted dense excerpts in two legacy
runs and all six runs for each scientific configuration.

Target excerpts carried bibliographic identity in source metadata and
described the method as combining rankings from multiple systems. They did
not give the precise scoring formula or independently establish priority.
All graph assessments remained partial, with zero supported claims. The
scripted insufficient verdict exercises abstention and evidence handling.
A scientific evaluation still needs independently adjudicated claim support.

## Verification and release boundary

Nine new graph regressions passed. They cover topical downgrading, irrelevant
and metadata-only hits, date and retraction checks, quarantined refreshes,
duplicates, later arrivals, cross-query ties, exhausted capacity, fallback,
and priority abstention. The locked lightweight profile passed 205 tests
with 90 skips. The locked full CPU profile passed 445 tests with zero skips.
The full XML retained all 436 baseline test names.
Both Ruff runs, the CI XML gate and the 20-case frozen synthetic evaluation
exited zero. The frozen evaluation recorded zero provider attempts.

The authoritative journal and its Run 1 archive were both unavailable at the
approved paths. Repository history records USD 4.947456 for Run 1 and Run 1B,
USD 3.710592 for consumed A, USD 8.658048 cumulative and USD 41.341952
remaining against USD 50.00. It records B and C as unadmitted and unauthorized,
with no blind binding. The operational journal state could not be verified.

Future production wiring would need independent review of the offline result
and a separately approved enablement of the scientific discovery and rank
preservation options. A live experiment also requires access to the original
authoritative journal and applicable revision-specific authorization. Evaluate
lawful evidence coverage separately for claims the available abstracts cannot
support. Day 7 scientific acceptance remains incomplete.
