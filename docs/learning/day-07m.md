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

## Day 7M-3B one-shot PDF worker

A subprocess timeout limits how long the caller waits. It does not restrict
which files the process can open or which connections it can make, and a
detached child can survive a process-group signal. A network namespace
isolates routing and the abstract Unix namespace. The pathname Unix socket
boundary comes from the restricted filesystem, and inherited connected
sockets remain usable even after switching namespaces. Close unrelated
descriptors before parsing.

The mount namespace limits which files can be made visible. PID namespace
init gives the kernel a way to reclaim descendants that call `setsid()`.
The per-process address-space limit remains useful for each native command.
The cgroup adds a shared budget for memory, CPU and tasks across the launcher,
parser and descendants. A temporary mount bounds writable storage separately.

`pdf_worker.py` owns the single deadline, byte protocol and cleanup.
`_pdf_worker_bootstrap.py` establishes confinement before calling the existing
Poppler extraction routine in `full_text.py`. The academic graph requests
the import after abstract evidence leaves gaps. The host attaches validated
pages through the same Manifest v3 ledger and citations that the investigator
and verifier already use.

Reproduce the explicit worker suite before review. Run the timeout and
cancellation cases and explain why a cgroup stop and PID namespace exit are
both part of the cleanup design. Then reproduce the prior live-provider
regression conceptually by tracing how a factory used to select a live child.

1. What does a verified input hash establish? It binds the exact approved
   bytes sent to the parser. Verifying returned structure and testing known
   page text are separate checks.
2. Why measure task count per worker? A per-UID limit also counts unrelated
   work, while the worker cgroup measures the entire unit and only that unit.
3. Why keep the authoritative accounting path private? Later admission must
   verify the same file, while reporting needs the accounting totals and run
   identity.

## Day 7M-3D launch ownership

A caller timeout and a terminal launch disposition are separate events.
A PID may be unresolved while the operating system starts the launcher,
and the manager can still process a submitted operation after a client
stops waiting. The per-user lease in `_pdf_worker_ownership.py` protects
both cases. `pdf_worker.py` owns async reclamation and clears the record
only after verification. `_pdf_input.py` reads and hashes approved input
inside its trusted, terminable service.

Debug exercise. Reproduce the gated late spawn in
`test_l03_l09_l10_l13_late_spawn_stays_owned_until_reconciled` and explain
why a missing unit observation cannot clear a pending startup. Run the
target-host gate and explain the tradeoff between same-boot quarantine
and availability after an owner crash.

1. Why persist a unit identity before dispatch? A restart must be able to
   recognize uncertainty even if the launcher never returned a PID.
2. Why use a supervised input process? Cancelling a coroutine cannot
   terminate a thread blocked in a host filesystem read. A process can be
   signalled, and failure to confirm exit can be quarantined.
3. Why compare collection and JUnit identities? A successful pytest exit
   alone can coexist with skipped cases or a narrower suite selection.
