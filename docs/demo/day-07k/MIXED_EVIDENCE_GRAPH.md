# Day 7K-C offline mixed evidence

## Entry point and budget

`run_mixed_fixture_research` in `offline_evidence.py` requires explicit
operator authorization, bounded `LocalFixturePDF` bindings and trusted offline
fixture adapters. It owns a fresh temporary synthetic Manifest v3 index, uses
FakeEmbedding and joins outstanding native work before closing the index.
Live credentials and the live OpenAI adapter are rejected. This Python
interface assumes trusted fixture adapters. It is not an OS sandbox.
The default graph, application, CLI, API and Streamlit do not select it.

The existing plan, discovery, eligibility, candidate limits and provider rank
preservation remain in use. A binding cannot add a candidate or reserve an
academic source slot. The host waits for an eligible indexed abstract and a
coverage gap. With abstract evidence present, import requires an actual gap
assessment using the existing model budget. Without evidence there is already
an unresolved requirement. An abstract that covers the question avoids parsing.

With a research tool slot still available, the host selects the first eligible
unused binding in operator order. At most two local attempts can be made per
run, including failed permission, association, integrity or storage checks.
A binding is attempted only once. The current manifest must match the
synthetic parent, title, DOI, access and usage authorization and have an
available PDF slot. The parser hashes the exact file bytes before launching
Poppler. Import then checks the byte identity again and commits an authorized
current document revision. The existing two slots per paper, 256 chunks per
PDF, 10 MiB input, 30 physical pages, 100,000 extracted code points, 30-second
parse deadline and 512 MiB address-space limit apply. An import attempt covers
binding checks, file read, hash, parsing and indexing. It uses the separate
local allowance. Every subsequent local evidence query consumes the shared
logical tool budget. There are no model-callable file or acquisition tools.

## Ledger and invalidation

The mixed branch uses the existing retrieval argument parser and scope limits
with the temporary store. Abstracts retain the existing provenance checks.
Full-text hits must match an active Manifest v3 chunk exactly, including
source and document IDs, PDF and extracted-text identities, physical page,
bounds and excerpt. They share the abstract evidence ledger and context
cap. Import changes the corpus revision so a previously used query can
retrieve new eligible evidence. The verifier receives the exact ordered
synthesis snapshot only if every entry still validates.

The graph removes confirmed retractions from selection and evidence before
calling durable quarantine. Cached non-retracted observations cannot
restore them. Either a vector cleanup error after quarantine commits or an
authoritative SQLite rollback stops the graph before synthesis. Rollback
can leave old vectors and a formerly valid manifest on disk. The graph
excludes the source independently of storage and reports the failure.
A changed PDF revision between synthesis and verification invalidates the
snapshot before the assessor call.

The report keeps the existing JSON shape for abstract-only evidence. Mixed
reports distinguish references by access level and retain document identity,
physical PDF page, extracted span and exact excerpt. Text rendering labels
a physical PDF page without assigning a printed page number or section.
A page excerpt does not establish full-paper review or scientific priority.

## Constructed graph comparison

Both arms use the same fictional query per case, one discovered and indexed
paper, the same budget settings, the same scripted structured-assessment
adapter and temporary Chroma. The mixed arm uses actual Poppler on an
original fictional PDF. The embedding backend is FakeEmbedding throughout.
See `DAY07KC_COMPARE` records printed by the forced PDF test run.

| Case | Configuration | Import attempts / successes | PDF pages / PDF chunks | Logical tools / scripted model calls | Valid unique excerpts / page-aware | Required coverage / supported claims | Abstained | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
| Abstract sufficient | Abstract | 0 / 0 | 0 / 0 | 4 / 6 | 1 / 0 | 2 / 2 | No | complete |
| Abstract sufficient | Mixed | 0 / 0 | 0 / 0 | 4 / 6 | 1 / 0 | 2 / 2 | No | complete |
| Method detail | Abstract | 0 / 0 | 0 / 0 | 8 / 11 | 1 / 0 | 0 / 0 | Yes | partial |
| Method detail | Mixed | 1 / 1 | 2 / 2 | 6 / 7 | 3 / 2 | 2 / 2 | No | complete |
| Priority | Abstract | 0 / 0 | 0 / 0 | 7 / 11 | 1 / 0 | 0 / 0 | Yes | partial |
| Priority | Mixed | 1 / 1 | 2 / 2 | 6 / 9 | 3 / 2 | 0 / 0 | Yes | partial |

In one local run the abstract/mixed graph elapsed times were 43.62/42.95 ms
for abstract sufficiency, 48.54/105.09 ms for method detail, and
49.64/129.96 ms for priority. These are single-run fixture timings.
Each arm also indexed one abstract chunk. The method fixture's supported
detail is on physical page 2. The priority fixture provides a description
without priority evidence. Graph regressions also cover unapproved bindings,
no ingestion of mismatched bytes by Poppler, phase and tool limits, confirmed
retraction, cached re-observation, vector cleanup failure, SQLite rollback
and PDF revision invalidation. These are controlled parser, retrieval,
and workflow measurements with scripted semantic responses.

Autonomous acquisition and Day 7K-B2 remain deferred. Secure HTTPS
transport and independent parser isolation remain prerequisites for
acquired documents. Scientific acceptance still requires independent
claim-specific evaluation on appropriate authorized sources.
