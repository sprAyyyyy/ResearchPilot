# Day 7F-A learning note

`application/experiments.py` separates immutable planning terms from dated
preflight evidence. `ExperimentAccess.reserve` serializes admission with
`BEGIN IMMEDIATE` and persists a consumed slot and reservation in one insert.
`application/academic.py` then uses the shared meter to audit each attempt
before transmission. `application/live.py` supplies the operator checks.

In the offline interruption exercise, the admitted access is abandoned without
a terminal outcome. A newly created access observes the unresolved row and
rejects the next admission. The existing reservation remains visible in status.

1. Why lock before checking the allowance? A second writer could otherwise
   make its admission decision from the same pre-reservation state.
2. Why separate the blind question from grant terms? The reviewer selects it
   after the execution revision is frozen. A write-once binding then fixes it.
3. Why keep an estimate when actual usage appears lower? The reservation
   records the authorization committed at admission. Billing requires separate
   provider reconciliation.

For owner review, reproduce the offline admission tests and explain the
tradeoff of blocking all prospective admission when a prior result is
unresolved.
