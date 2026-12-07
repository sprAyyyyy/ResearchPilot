# Day 7M-1 historical closure and prospective authorization

## Historical evidence

The owner could not locate the original Cloud executor or its authoritative
artifacts and ended recovery attempts. The original grant, archive, and raw
artifacts remain unavailable or unverified. Their existence elsewhere is
unknown. Day 7L-4 found the specified shared paths absent on the local executor
and verified cross-session persistence of the pinned genuine MiniLM cache.

The repository records Run 1 as failed after a provider error, Run 1B as
partial at the model limit, and Experiment A as consumed with an appropriate
abstention after a partial run at the search limit. Neither the earlier runs
nor A established the original publication. These are repository-recorded
outcomes. Authoritative journal state and actual provider-billed cost remain
unverified. The historical authorization remains blocked. See
[Run 1 postmortem](../day-07b/RUN1_POSTMORTEM.md),
[Day 7H](../day-07h/SCIENTIFIC_DISCOVERY_DESIGN.md) and
[Day 7J](../day-07j/RANK_PRESERVATION.md).

## Estimated accounting

| Repository-recorded or proposed amount | USD |
|---|---:|
| Run 1 | 2.473728 |
| Run 1B | 2.473728 |
| Experiment A | 3.710592 |
| Conservative repository-recorded carry-forward | 8.658048 |
| Original cumulative application estimated ceiling | 50.000000 |
| Proposed maximum prospective application allowance | 41.341952 |
| Proposed estimated ceiling per slot | 4.000000 |
| Estimated reservation per admission | 3.710592 |
| Three future admissions at the estimate | 11.131776 |
| Historical plus three proposed admissions | 19.789824 |
| Remaining unallocated application estimate under that scenario | 30.210176 |

The epoch implements decimal arithmetic and retains every reservation,
including failed and partial outcomes. Carry-forward is immutable grant
metadata. The historical journal remains unopened and historical rows are
absent in the separate epoch journal. The proposed amounts are planning
estimates. Account credit, provider enforcement and actual billing require
separate evidence. No production grant or spending authority is active.

## Operator entry points and transitions

The dedicated v2 journal is
`/home/sprayliu/projects/researchpilot-private/day07m-epoch-v2.sqlite3`.
The production CLI uses a single fixed journal in a private directory.
Treat the journal and all referenced accounting logs as one retained private
record. A missing or damaged record requires owner reconciliation and review
before any further admission. Provisioning a replacement would lose
anti-replay evidence.

1. **Absent → provisioned.** Only after independent review and separate
   production provisioning authorization, `--provision-epoch` requires
   `RESEARCHPILOT_EPOCH_PROVISION_APPROVED=true` and verifies that
   `RESEARCHPILOT_APPROVED_REVISION` matches the clean checkout. Each
   grant stores the exact SHA, version, terms and evidence gap. Atomic
   publication refuses to replace an existing file. No slots are admitted.
2. **C unbound → bound.** After the revision freeze, the independent reviewer
   selects C and privately retains the gold answer and rubric. The operator
   supplies only the exact approved question through
   `--bind-epoch-blind-question` with
   `RESEARCHPILOT_EPOCH_BLIND_BINDING_APPROVED=true`. The immutable binding
   is separate from permission to run C. Status reports only whether C is
   bound.
3. **Available slot → reserved and unresolved.** A2 is a development-exposed
   rerun of “Which original paper introduced reciprocal rank fusion?” and
   stays outside held-out metrics. B is “How do ColBERT and a single-vector
   dense retriever score document relevance?” C remains unbound at delivery.
   `--run-epoch` requires the exact slot, question, clean revision, private
   new output path, pinned MiniLM cache, live approval
   `RESEARCHPILOT_EPOCH_LIVE_APPROVED` and the matching
   `RESEARCHPILOT_EPOCH_EXPERIMENT_<slot>_GENERATION_APPROVED` and
   `RESEARCHPILOT_EPOCH_EXPERIMENT_<slot>_APPROVED_QUESTION`.
   The CLI also requires explicit estimate acceptance and standard pricing
   and credit attestations. For the same Pacific date record
   `RESEARCHPILOT_EPOCH_MODEL_VERIFIED_ON`,
   `RESEARCHPILOT_EPOCH_LIMITS_VERIFIED_ON`,
   `RESEARCHPILOT_PRICE_VERIFIED_ON`, `RESEARCHPILOT_ACCOUNT_VERIFIED_ON`,
   `RESEARCHPILOT_QUOTA_VERIFIED_ON` and
   `RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON`. Verify model, API, pricing,
   processing tier, account credit, applicable limits and free quota in the
   separately authorized preflight. The application records operator
   attestations and treats them as dated inputs. SQLite `BEGIN IMMEDIATE`
   serializes admission. The reservation commits before model or MCP/OpenAlex
   dispatch. A slot and run ID can each be admitted once.
4. **Attempt started → terminal outcome.** The existing model meter commits
   an unresolved attempt before dispatch and records response identity,
   reported usage and outcome. The MCP child appends and synchronizes
   credential-free OpenAlex attempt start and outcome lines in the
   private `academic-http.log` in the run output directory. It retains
   the existing 49-request limit and zero HTTP retries. At terminal outcome,
   the journal binds the exact log SHA-256, byte length, attempt count and
   file identity to the run ID in the same transaction. Each later admission
   verifies that binding against the retained log. Local integrity checks
   assume the operator retains the private journal and report directory.
   An incomplete reservation or audit survives process interruption.
5. **Reserved → terminal → published.** The terminal result and reservation
   remain in the journal. The CLI writes the required run JSON, report JSON
   and Markdown, synchronizes the files and directory, and records their
   digests against the run ID. Absence of this immutable record constitutes
   unresolved publication, including after a crash or write failure. A
   missing or changed report blocks later admission.
6. **Published → review disposition.** Before admitting another slot, record
   independent reviewer provenance and owner authorization for continuing.
   `--record-epoch-review PRIVATE_JSON` requires the same approved clean
   revision and `RESEARCHPILOT_EPOCH_REVIEW_APPROVED=true`. The private
   JSON supplies `run_id`, `reviewer`, `reconciliation`, `uncertainty`
   and `decision`. A continuation uses `decision: continue` and reports
   either `reconciled` or `unavailable_owner_accepted` with the actual
   remaining uncertainty. A failed or inconclusive scientific result
   may qualify. Fatal errors, unresolved attempts, invalid evidence and
   incomplete publication still block continuation. Review cannot reopen a
   consumed slot. `--epoch-status` reports whether review is required.

The reviewed run uses `gpt-5.4-mini-2026-03-17` through Chat Completions
at the default tier with at most 12 model attempts, 12 logical tool
attempts, 49 academic HTTP attempts, two follow-up rounds and the existing
180-second graph deadline. The planning estimate uses 400,000 input and
2,048 completion tokens per attempt, with the existing 60,000-byte
request cap. The legacy entry points continue to require the original
history where applicable. The new journal has no legacy approvals or
historical attempt rows.

## Scientific readiness

- A2's current academic entry point can perform ordinary abstract discovery.
  The only observed historical A run did not identify the original work.
  Day 7I observed the target at rank one across six development conditions
  and Day 7J selected it in six protected replays. The reviewed rank
  preservation option remains offline-only. Discovery by an actual A2 run
  on the current entry point is unverified.
- The replayed abstract described method use. It did not establish priority
  or exact method detail. Pursue lawful primary full text when abstracts
  leave material gaps. A page excerpt alone cannot establish scientific
  priority. Independent review of contemporaneous and comparative primary
  evidence remains required, with abstention where support is insufficient.
- Poppler presently has byte, page, output, memory and wall-time bounds for
  nominated local files. Resource limits and direct subprocess timeout do
  not provide filesystem, process-tree or IP isolation for hostile PDFs.
- The real academic entry point remains abstract-only. Day 7K mixed
  evidence runs through a separate offline synthetic fixture entry point
  with FakeEmbedding and trusted local PDF bindings. Before a mixed live
  run, review a bounded academic adapter that reuses the evidence-gap gate,
  eligible abstract and canonical-paper association, current page manifest
  and citation checks with pinned real embeddings. Keep independent gold
  and source shortcuts out of normal discovery and prompts. Separately
  review whether to enable the evaluated provider-rank protection for A2.
- Before first scientific execution, freeze and independently review the
  exact revision and scope, secure separate production provisioning and
  individual generation approval, verify same-day preflight conditions,
  and set up private audit and independent adjudication. Before adding full
  text, separately authorize lawful source access and use, host and quota
  bounds and private retention. Supply reviewed DNS/connection-peer/TLS and
  streaming enforcement for live acquisition if requested, and prove a
  restricted, no-egress parser worker before opening untrusted PDFs.
  Preserve the [scientific protocol](../day-07e/SCIENTIFIC_VALIDATION_PROTOCOL.md)
  and [Day 7K acquisition prerequisites](../day-07k/ACQUISITION_PREFLIGHT_PROTOCOL.md).

### Day 7M-5A abstract-only execution proposal

The merged PR #21 baseline supports the existing v2 abstract-only operator
workflow. The experimental CLI now verifies the durable report and HTTP audit
against the same integrity gate used for continuation before reporting the
stored scientific status. An intact complete result can succeed while
independent review is pending. An intact partial result remains published and
returns the existing nonzero partial outcome. Publication corruption blocks
success and continuation. The reservation and private attempt and HTTP
accounting remain authoritative.

The paused branch `day/07m-production-mixed-evidence` is preserved at
`576fb1dc30711aba21139aef926c7a5c262a56df`. Its publication semantics still
require an owner decision, including the authority of a post-commit
completion receipt and the distinction between private verification and
later delivery. Production mixed-evidence development is **PAUSED** and
production PDF readiness is **BLOCKED**. The abstract-only route uses
neither PDF parsing nor private document ingestion. Its authorization
does not depend on resolving the paused publication design.

The existing scientific protocol permits abstract-only exploratory runs
with frozen scope and independent claim-level review. A2 remains
development-exposed and outside held-out metrics. Its origin claim requires
direct priority evidence. An abstract that only describes later method use
cannot establish priority. For B, abstracts may support specific scoring
mechanics when they explicitly describe them. Name-only mentions, broad
similarities and partial descriptions cannot establish the full comparison.
C remains unbound. The independent reviewer selects its question and
privately records the rubric after the revision freeze. Keep answers, source
seeds and evaluator material out of investigator context. Record an
appropriately abstaining partial result as inconclusive for each unanswered
objective. Preserve unsupported claims as failures and assess false
abstention independently.

A run measures what the frozen abstract-only workflow retrieved and
supported for the approved question. These limited cases cannot establish
general effectiveness or the effect of PDF access. Consuming a slot uses
its one-shot authorization. A later mixed-evidence study would require a
separately approved comparison design with controlled access conditions and
adjudication, with no replay of a consumed slot or claim of comparability
from unmatched runs.

#### Owner checklist before any real execution

- [ ] Independently review the exact clean candidate SHA and explicitly
  select the abstract-only v2 workflow for the intended slot.
- [ ] Separately authorize provisioning of the existing proposed v2 grant
  under its fixed private path and terms. Preserve original journals and do
  not provision a replacement.
- [ ] Verify genuine pinned MiniLM locally against the recorded weight hash
  and size. Day 7M-5A verified the existing local cache and ran offline CPU
  inference with fictional inputs. Recheck availability on the authorized
  execution host before the run.
- [ ] Verify the actual approved model, processing tier, account and credit.
  Confirm same-day Pacific pricing, applicable limits and OpenAlex free
  quota. Accept estimated billing explicitly.
- [ ] Authorize the exact slot and question separately. Keep C unbound until
  its independently selected question receives separate binding approval.
- [ ] Use private journal, audit and new output locations. Retain the
  publication digests and independently review the evidence and abstentions.
- [ ] Reconcile billing and record independent review and explicit owner
  continuation approval before any later admission.

The historical carry-forward is USD 8.658048, with a USD 3.710592 estimated
reservation and USD 4.00 estimated ceiling per slot. The overall application
estimated ceiling is USD 50.00. These figures describe application estimates.
Actual billing requires separate reconciliation.
