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
