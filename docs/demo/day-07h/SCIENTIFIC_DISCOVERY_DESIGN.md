# Day 7H scientific discovery

## Experiment A observations and historical limits

The frozen revision was `e4dd37a3666e0d5dffa24a9b135c63f9e933b30e`.
The actual result was `partial / search_limit`. The independent review found
abstention appropriate; the original publication remains unidentified by the run.

| Observed metric | Value |
| --- | ---: |
| Model attempts | 11 |
| Logical tool attempts | 12 |
| Search dispatches / singleton lookups | 4 / 1 |
| Model / host local retrieval calls | 1 / 6 |
| Candidates / selected sources | 11 / 5 |
| Accepted excerpts / sources | 5 / 4 |
| Supported findings | 0 |
| Input / completion tokens | 39,095 / 1,580 |
| Estimated model cost | USD 0.03643125 |
| Runtime academic HTTP attempts | 10 |
| Graph / CLI latency | 22.426 s / 30.827 s |

The retained traces identify 11 canonical candidate IDs and five selections,
plus bibliographic records for the four cited sources. The accepted excerpts
were all from 2025–2026 results describing later work. The four assessed
objectives had insufficient support. The two recurring host queries account
for 24 excerpt positions and five unique accepted IDs. Some repetitions
occurred after the index grew, and the final two repeated the immediately
preceding queries against the same eligible set. Early ranking weighted broad
lexical overlap and an expansive four-objective plan. The first window consumed
four of five cumulative source slots. The second filled the fifth. A later
window could not add a fresh source even if it would have outranked prior
selections. These are observed constraints on the run.

The original per-dispatch provider payloads, full candidate bibliographies,
complete abstracts and temporary vector index were not retained. The artifacts
cannot establish whether the original paper appeared in any raw response,
entered the candidate pool, was excluded by ranking, had no usable abstract,
or had a relevant unretrieved chunk. Broad search, source suitability and
allocation timing are plausible contributors; the records do not adjudicate
among them. No historical API calls were replayed.

## Opt-in development path

`Dependencies.scientific_discovery=True` selects the revision 1 discovery
policy in the existing evidence-first graph. The academic service, operator
CLI, API, Streamlit and MCP server retain their frozen defaults. The flag
does not introduce a runtime authorization entry point.

- A bounded intent distinguishes original-publication identification, method
  comparison and literature synthesis. The verbatim question is always a
  required objective; even an omitted planner clause remains part of completion.
  A narrowly recognized single-part origin question uses only that objective.
  Compound and ambiguous requests keep planner objectives as well as the full
  question. The policy demotes a standalone citation-count expansion only for
  an unqualified two-operand comparison. The existing final semantic assessor
  must return a single supported assessment covering every material part of
  the verbatim request, including any clause absent from planner objectives.
  The report and structured-assessment wire shapes remain unchanged.
- The credential-free `OpenAlexProvider.offline_discovery` constructor accepts
  an explicit mock transport and one fixed search strategy per provider instance.
  Neither the offline graph nor the production investigator switches strategies
  within an investigation. Broad uses the existing
  `search` parameter. Title and title-plus-abstract use the documented Works
  filters `title.search` and `title_and_abstract.search`. Field values reject
  filter delimiters, and cache identities distinguish strategies. Year bounds
  remain explicit validated search/scope constraints. Canonical discovered work
  IDs use the existing singleton tool; no identifier expansion or DOI fan-out
  was added. All strategies use the same `/works` route and three-page per
  dispatch cap. These are mocked request-shape tests. Independent review of
  public documentation found the same published search rate of USD 0.001 per
  request for ordinary search and field-specific filters. Live compatibility,
  account billing and applicable free quota remain execution prerequisites.
  The existing baseline
  policy assumes USD 0.001 per search page, a verified USD 1 daily free quota,
  zero prepaid balance and free singleton lookups. It keeps the child preflight,
  runtime quota checks and 49-attempt HTTP cap. See the
  [OpenAlex searching](https://help.openalex.org/api/searching/) and
  [OpenAlex filtering](https://help.openalex.org/api/filtering/).
- Origin ranking combines topic overlap, an explicit contribution cue in the
  abstract, an application cue, bibliography and chronology as a late
  tie-breaker. Citation counts are ignored. Comparison and synthesis rank by
  uncovered required-objective fit and topical coverage across sources, with
  comparison also considering balanced fit across objectives. Generated content,
  secondary review, and preprint or repository patterns are logged as uncertain
  signals. Preprints and deposits may be selected. Retraction, scope, usable
  abstract and validation checks still control eligibility. A contribution cue
  can rank evidence or exclude a weak priority claim; it does not establish
  scientific priority. The exact excerpt and its claim still require verification.
- While follow-up remains possible, retain one unconsumed slot per remaining
  discovery round where capacity allows. Reserve before attempting ingestion.
  Failed writes, refreshes and quarantine do not reset or add slots. Include
  ranked source identities, bounded bibliography, signals and decisions in
  revised traces, along with returned canonical IDs and validated query scope.
- Host retrieval considers least-covered unresolved core objectives as focused
  queries and uses the question as a fallback. Hash the bounded normalized
  query and the currently eligible indexed source/chunk manifest. Skip an
  already attempted pair without spending a tool slot. A changed eligible or
  material source identity permits the same query again. A timestamp-only
  refresh preserves still-valid evidence by updating its source timestamp
  and revalidating its exact span against the refreshed manifest. Each actual
  retrieval is charged to the existing shared tool budget. Log skip reasons,
  corpus and query identities, and counts of new and repeated evidence.
  The ordered synthesis snapshot and final revalidation remain unchanged.

The graph uses existing dense MiniLM/Chroma retrieval and output validation.
The revised semantic verifier assesses claim-specific originality, attribution
and priority against the frozen cited excerpts. It treats mentions, later
applications or modifications, unsubstantiated self-description and
bibliographic metadata as insufficient on their own. Contribution cues remain
ranking and trace signals. First-person, third-person and passive voice can
all express valid evidence. Unsupported or ambiguous claims remain unanswered.
No additional model call, full-text ingestion, provider, request fan-out or BM25
was added.

## Constructed comparison, version 1

`tests/test_day07h.py` compares the frozen graph policy and revised policy
with identical scripted model behavior, mock HTTP responses, graph phase
limits, and test-specific indexing and retrieval scope. Fixture truth is
recorded in the comparison assertions. None of the ranking or query policies
receive the RRF gold answer. The test prints the measured run records
under `DAY07H_COMPARISON_*_V1`.

| Measure (frozen → revised) | Late original | Focused query | Missing abstract |
| --- | --- | --- | --- |
| Primary candidate recall | 1 → 1 | 1 → 1 | 1 → 1 |
| Primary selection recall | 0 → 1 | 1 → 1 | 0 → 0 |
| Required objective with accurate support | 0 → 1 | 0 → 1 | 0 → 0 |
| Unique accepted excerpts | 3 → 3 | 4 → 5 | 2 → 2 |
| Repeated / returned positions | 13/16 → 3/6 | 20/24 → 17/22 | 10/12 → 1/3 |
| Search dispatches | 6 → 6 | 6 → 6 | 6 → 6 |
| Logical tool attempts | 12 → 9 | 12 → 12 | 12 → 8 |
| Model attempts | 11 → 11 | 11 → 11 | 11 → 11 |
| Accurate / emitted supported claims | 0/0 → 1/1 | 0/0 → 1/1 | 0/0 → 0/0 |
| Abstained | yes → no | yes → no | yes → yes |
| Sum of local retrieval latency, one sample | 12.33 → 5.55 ms | 10.24 → 10.91 ms | 9.83 → 3.10 ms |

A denominator of zero means no supported claim was emitted. The datasets
are synthetic and small; the measurements do not generalize to external
provider search or real scientific correctness. The comparison uses
FakeEmbedding and actual local Chroma. A separate mocked-HTTP graph smoke
can use the pinned pretrained MiniLM CPU cache when
`RESEARCHPILOT_TEST_MINILM_CACHE` is set. Frozen evaluation data and labels
remain in place.

## PR #15 independent review remediation

The three scripted comparisons retained the same counts and conclusions after
remediation. Graph regressions cover plain and explicit citation-count
comparisons, compound origin questions with formula or citation-history
requirements, ambiguity, an omitted venue clause and incomplete evidence.
Additional cases use the real structured-assessment adapter with scripted
responses for first-person, third-person and passive contribution language,
later modifications, early mentions, misleading self-description and
uncertain priority. The reviewers' simulated negative verdicts exercise
abstention through the graph; they do not measure autonomous semantic accuracy.

## Execution and acceptance boundary

The historical Run 1 and Run 1B reservations remain USD 4.947456. Experiment A
remains consumed at USD 3.710592. The cumulative reserve is USD 8.658048
against the USD 50.00 application estimate, leaving USD 41.341952 unallocated.
B and C remain unadmitted and unauthorized, with no blind binding. The existing
grant binds the historical frozen revision. This development revision carries
no generation approval. Independent review must address future execution
authorization, applicable provider conditions and new scientific validation.
Day 7 scientific acceptance remains incomplete.
