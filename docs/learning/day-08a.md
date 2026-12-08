# Day 8A learning note

`tools.py` builds request-local schema constraints. `providers.py` serializes
them, and `research_graph.py` independently validates membership and meters
the original attempt and correction. In the matched regression, a script
ignores a correct enum and the host still rejects its proposal before
retrieval. Reproduce the three arms from the [offline design](../demo/day-08a/AGENT_RELIABILITY.md)
and explain why the recovery turns still count against the original budget.

1. Why does the enum not authorize a call? Selection can change and model
   output can violate the schema, so dispatch checks the current host state.
2. Why count the rejected tool attempt? Validation consumed an action and
   refunds would undermine the bounded run.
3. Why can successful recovery end in a partial report? Correct arguments
   allow retrieval, while scientific support still depends on evidence.
