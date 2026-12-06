# Day 7J learning note

Provider-return order, candidate rank, and actual index admission measure
different stages of discovery. In `research_graph.py`, the tool executor
retains a search position before admission filters can reorder or omit
records. In `discovery_policy.py`, `protected_candidate` checks that a
high-position paper matches the topic and has passed the graph's scope and
abstract checks. The graph uses its existing window allowance and ranks the
remaining candidates locally.

For a debugging example, the frozen diagnostic placed the target first in
every provider response, while Day 7H put it outside the available initial
slots in all three unrestricted candidate pools. Compare the raw and
normalized positions with the candidate selection trace before debugging
the downstream embedding or verifier.

1. Why are these normalized positions? The graph receives the tool's
   normalized results, after provider-side normalization and deduplication.
2. How are equal positions across queries resolved? Prefer the earlier
   dispatch, then canonical ID. No provider score comparison is needed.
3. Why can a protected paper still yield abstention? Its evidence must
   independently satisfy the original question and the semantic verifier.

Reproduce the focused checks in `tests/test_day07h.py` with the locked full
profile. Explain the tradeoff between deterministic earliest-dispatch
precedence and allowing later queries to displace the protected candidate.
