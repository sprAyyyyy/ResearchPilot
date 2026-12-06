# Day 7H learning note

`discovery_policy.py` prioritizes core objectives and uses bibliographic
signals to rank candidates. `research_graph.py` preserves slots for follow-up
sources and checks query novelty before spending a tool attempt.
`retrieval.py` identifies material corpus changes using the current manifest.

In the constructed late-source case the frozen policy discovered a relevant
record after all slots were already committed. The revised policy retains a
slot for that window. In the metadata-only case both policies abstain.

1. Why key novelty on query and corpus? A query can reveal new evidence
   when a source changes even if the query text is identical.
2. Why preserve consumed slots? Reclaiming slots after failure could exceed
   the approved cumulative indexing budget.
3. Why does a contribution cue fail to establish priority? It can be an
   unreliable self-description or refer to a refinement of earlier work.

For owner review, reproduce the focused comparison and explain the tradeoff
between reserving a later slot and maximizing evidence from the first window.
