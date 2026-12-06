# Day 7E independent scientific validation protocol

Day 7 remains scientifically incomplete. The three experiments below are
limited exploratory capability checks. They provide no statistically
representative benchmark result.

| ID | Investigator-facing question |
| --- | --- |
| A | Which original paper introduced reciprocal rank fusion? |
| B | How do ColBERT and a single-vector dense retriever score document relevance? |
| C | Blind question chosen by an independent reviewer after freezing the implementation revision. |

Freeze the revision, graph configuration and access conditions before
submitting any of the questions. For C, the reviewer records the question
and judgment rubric privately after freezing the revision. Before each
run, the reviewer independently obtains authoritative primary sources and
records required material claims. Keep gold answers, required claims,
adjudication notes and reviewer-supplied source shortcuts outside all
investigator prompts, ranking rules, model-facing settings and retrieval
corpora. Provide the question with normal operator scope alone. Preserve
all outcomes including failures and partial reports.

## Record per experiment

| Field | Record |
| --- | --- |
| Question and controls | Experiment ID, question, frozen revision, model, prompt, scope and budget |
| Required material claims | Private reviewer list established before reading the output |
| Bibliographic correctness | Primary source, authors, title, date, venue and DOI where applicable |
| Accepted evidence | IDs, exact excerpts, source identities, access level and locator |
| Claim-level support | Each material claim, exact evidence IDs, sufficient/insufficient/conflicting verdict and reason |
| Unsupported claims and missing objectives | List each, including contradictions and false or appropriate abstentions |
| Retrieval and costs | Actual local retrieval invocation and initiator, tool/HTTP counts, latency, token use, estimated cost and bill reconciliation status |
| Final decision | Pass, fail or inconclusive, reviewer identity/date and rationale |

A pass requires a real host or model retrieval invocation, relevant
accepted excerpts and independent support for all material parts of the
answer. Check bibliographic details against primary records. Scientific
origin claims require direct priority evidence, which a later use of a
method cannot establish. Treat unsupported material conclusions as
failures even when structurally valid citations appear. When the corpus
cannot establish an objective, assess whether the report abstained
honestly. Mark an appropriately abstaining partial result as inconclusive
for the unanswered objective. Record abstract-only scope separately from
the reviewer's own full-text access. Review every material claim
independently of the model verifier.

## Prospective financial grant

The owner approved offline implementation with a USD 50.00 cumulative
application estimated ceiling. Production provisioning and generation remain
pending separate explicit approval. The additive journal retains the original
USD 4.947456 in historical reservations and separately records each admission.
Require fresh Standard global pricing, processing conditions, available credit,
applicable account limits and OpenAlex free-quota verification, plus explicit
owner acceptance of residual billing uncertainty before each run. See the
[authorization design and future commands](../day-07f/EXPERIMENT_AUTHORIZATION.md).

| Planning term | Value |
| --- | ---: |
| Prospective experiments | 3 |
| Max model attempts per experiment | 12 |
| Conservative estimate per attempt | USD 0.309216 |
| Estimated reservation per experiment | USD 3.710592 |
| Per-experiment estimated ceiling | USD 4.00 |
| Historical reservations retained | USD 4.947456 |
| Projected cumulative reservations | USD 16.079232 |
| Cumulative application estimated ceiling | USD 50.00 |
| Remaining unallocated allowance | USD 33.920768 |

The ceiling and reserves are application estimates. Actual provider charges
require independent reconciliation. The unallocated allowance provides no
additional experiment slots.
