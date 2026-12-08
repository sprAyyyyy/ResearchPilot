# Day 8B learning notes

A logical tool attempt is a budgeted model action. A physical retrieval is one execution against the index. Exact result reuse removes the physical query while retaining logical admission and budget accounting.

In `research_graph.py`, `tool_execution` parses and charges the call before checking reuse. `offline_retrieval.py` binds an identity to the eligible store snapshot. `_current_evidence` rechecks content and provenance. `evidence_acquisition` retains its own skip policy and uses the shared novelty measurement. Trace observations remain separate from ledger acceptance.

Debug example from the controlled fixture. The second eligible source changes even though the model requests only the first. The eligible-set revision changes and the repeated call must dispatch. A prior evidence record from the changed source fails validation and drops out of the final report.

1. **Why include all eligible IDs?** An eligibility transition marks a different retrieval context even when the requested IDs happen to be the same.
2. **Why revalidate on a revision match?** A revision describes the manifest identity. Authoritative record validation separately checks current provenance, scope and source integrity.
3. **Why can latency increase with fewer physical queries?** Revision lookup and record validation still perform work, and a single fictional run has timing variance.

Owner exercise: reproduce both offline comparison cases and explain the tradeoff between validation work and avoiding a vector query.

R1 debug example: updating a vector can preserve every source and chunk ID while changing the cosine score from 1.0 to -1.0. The eligible manifest revision still matches. By reading all relevant vector rows, the offline fingerprint detects changes even when the updated vector was outside the previous top k. A successful lookup is tentative until inline acceptance checks the owned fixture again.
