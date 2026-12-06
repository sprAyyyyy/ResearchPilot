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
