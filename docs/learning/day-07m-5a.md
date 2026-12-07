# Day 7M-5A learning note

## Concepts and walkthrough

`application/live.py` delegates its post-export check to
`application/epoch.py::verified_epoch_result`. The epoch code reads the
admission and the existing publication integrity gate in one journal
snapshot. Scientific status controls the CLI outcome after integrity is
established. The separate review record still governs continuation.

The baseline corruption fixture altered Markdown after the publication row
was written. The integrity gate detected the digest mismatch, while the
unlocked admission alone let the CLI return success. Exercise the fixed case
offline with
`pytest -q tests/test_day07m_epoch.py -k changed_markdown`. For the review
handoff, reproduce the fixture and explain the tradeoff between reusing the
epoch-wide integrity gate and maintaining a separate per-run verifier.

## Interview questions

1. Why is a durable reservation insufficient to prove publication? It
   establishes admission. The publication and HTTP digests establish retained
   artifacts and audit integrity.
2. Why can a complete CLI result precede independent review? The result is
   available for review. A separate disposition controls later admission.
3. Can an honest partial report succeed scientifically? Its supported claims
   can be independently validated. An unanswered objective remains
   inconclusive and the CLI preserves the partial outcome.
