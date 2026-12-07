# Day 7M-1 learning note

An immutable carry-forward preserves historical financial uncertainty without
creating historical audit rows. Admission and attempt starts are committed
before dispatch so a process crash leaves a conservative, reviewable state.

- `application/epoch.py` defines versioned terms, explicit provisioning,
  exact blind binding and the audit review gate.
- `application/experiments.py` commits reservation before returning
  `ModelMeter`. `application/academic.py` writes the model start before
  the provider dispatches.
- `mcp_integration/client.py` retains the academic attempt log. The MCP
  child uses the existing OpenAlex accounting with synchronized writes.

Debug exercise. Reproduce the temporary-fixture concurrency and crash test in
`tests/test_day07m_epoch.py`. Observe the unresolved attempt and retained
reservation, then explain why serializing admissions reduces availability
after a crash.

1. Why require a transaction around both balance checks and admission?
   Two workers can otherwise observe the same available allowance.
2. Why record attempt start before dispatch?
   A worker can exit after dispatch and before it receives a provider outcome.
3. Why bind the blind question after freezing the revision?
   It reduces exposure during development, while keeping its answer and
   judgment criteria private from the investigator.

## Day 7M-2 mixed academic evidence

The grant freezes host workflow terms. The run separately binds approved
documents. `academic_evidence.py` checks rights and exact bytes;
`research_graph.py` waits for eligible abstracts and unresolved objectives;
`application/ledger.py` verifies both abstract and page citations within
one report.

Debug exercise. Reproduce the offline `stale` case and inspect why a
quarantined page cannot survive the snapshot check after synthesis.
Explain the tradeoff of requiring a real-document parser gate even when
trusted fixtures already pass.

1. Why keep document bindings outside discovery? It avoids leaking prior
   target knowledge into candidate generation and selection.
2. Why bind rights separately from bibliographic OA? An accessible location
   does not attest to permitted local processing or excerpt transmission.
3. Why preserve exact page offsets and hashes? The verifier and reviewer
   can resolve each citation against the same retained document revision.
