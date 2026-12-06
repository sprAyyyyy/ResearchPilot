# Day 7F-A prospective experiment authorization

The owner approved offline development and planning for three individually
authorized experiments. Provisioning and each generation require later explicit
approval. The USD 50.00 ceiling is an application estimate. Owner confirmation of
available credit and account settings does not establish a provider-enforced cap
or a monthly API-key limit. Actual billed cost remains null pending independent
reconciliation.

## Ledger and admission

The version 1 grant extends the same private authoritative SQLite journal.
`prospective_grant` binds the frozen revision, fixed workflow terms and a digest
of historical billing, recovery provenance and attempt records. The validated
history includes the suspended Run 1 (`failed / provider_error`) and the
consumed Run 1B (`partial / model_limit`), totaling USD 4.947456 in reservations.
The historical tables and archive stay in place.

`prospective_blind` accepts a single immutable question of up to 1,000
characters after the revision is frozen. The reviewer supplies it independently.
The grant already fixes the exact A and B questions from the
[scientific protocol](../day-07e/SCIENTIFIC_VALIDATION_PROTOCOL.md). Each approval
binds the slot, exact question and frozen revision. The production request
carries the question and ordinary research scope alone.

`BEGIN IMMEDIATE` verifies the grant, history, clean execution revision binding,
question, slot and absence of another pending or locked run. The transaction
inserts one `prospective_run` row with its reservation and current pricing,
quota, account and owner-risk attestations. Journal uniqueness and immutable
terms prevent replacement or re-provisioning. The row commits before runtime
MCP or model traffic. A crash leaves the slot consumed and admission blocked.
A normal partial or scientifically unsuccessful run keeps its reservation.
Fatal execution, financial or audit failures and unresolved attempts prevent
subsequent experiments pending explicit review. The CLI offers no reset or
recovery action for prospective experiments.

`ModelMeter` writes intent into the existing `attempt_audit` before model HTTP
transmission. `prospective_identity` records the reported approved model and
tier or a missing/unexpected classification without storing arbitrary upstream
strings. Join by run ID and ordinal to recover the attempt outcome and token
usage. The run records its slot, question, reservation, status and reason.
The grant identifies its revision, prompt and workflow. Reports preserve
estimated costs and remaining provider billing uncertainty.

| Application estimate | USD |
| --- | ---: |
| One attempt at 400,000 input and 2,048 completion tokens | 0.309216 |
| Twelve attempts per slot | 3.710592 |
| Per-slot ceiling | 4.00 |
| Existing historical reservations | 4.947456 |
| Three prospective reservations | 11.131776 |
| Projected combined reservations | 16.079232 |
| Cumulative ceiling | 50.00 |
| Remaining unallocated allowance | 33.920768 |

Pricing assumes USD 0.75 per million uncached input tokens and USD 4.50 per
million output tokens. The remaining allowance provides no additional slots.

## Future operator commands

Run only after obtaining the corresponding authorization. The working tree
must match the reviewed clean commit. Use the existing private authoritative
journal and a pinned, locally provisioned MiniLM cache. Use one output directory
per run under a private parent. Do not copy or restore the archived journal.
Install the locked full profile before these commands.

```bash
export RESEARCHPILOT_LIVE_JOURNAL=/workspace/shared/researchpilot-day07b/grant.sqlite3
export RESEARCHPILOT_APPROVED_REVISION='<owner-approved frozen 40-character Git SHA>'
rp_live() {
  uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
    python -m researchpilot.application.live "$@"
}

# After one-time provisioning is explicitly authorized.
RESEARCHPILOT_PROSPECTIVE_PROVISION_APPROVED=true rp_live --provision-experiments

# Read-only; does not print the private blind question.
rp_live --experiment-status

# After the reviewer supplies the exact question for the frozen revision.
RESEARCHPILOT_BLIND_BINDING_APPROVED=true rp_live --bind-blind-question "$REVIEWER_QUESTION"
```

For **one** separately approved slot, verify the published Standard global
pricing and project processing conditions, available credit and applicable
account limits on the execution day in America/Los_Angeles. Under separate
authorization, verify OpenAlex free quota with the approved account and enough
headroom for at most 49 runtime HTTP attempts. Record the true owner risk
acceptance date for that experiment. Supply the two approved API keys privately.
Stop if the verified pricing or terms have changed. The CLI consumes operator
attestations and also retains runtime OpenAlex quota checks.

```bash
export LLM_PROVIDER=openai LLM_MODEL=gpt-5.4-mini-2026-03-17
export MAX_MODEL_CALLS=12 MAX_TOOL_CALLS=12 MAX_RESEARCH_RETRIES=2 RUN_TIMEOUT_SECONDS=180
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export RESEARCHPILOT_MINILM_CACHE='<absolute pinned local cache>'
export RESEARCHPILOT_BILLING_BOUND_STATUS=owner_accepted_estimate
export RESEARCHPILOT_PRICING_BASIS=standard_global RESEARCHPILOT_OWNER_CONFIRMED_CREDIT=true
export RESEARCHPILOT_PRICE_VERIFIED_ON='<date>' RESEARCHPILOT_QUOTA_VERIFIED_ON='<date>'
export RESEARCHPILOT_ACCOUNT_VERIFIED_ON='<date>' RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON='<date>'
unset RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON RESEARCHPILOT_OWNER_MONTHLY_KEY_LIMIT_USD

# Example for A. For B use the B variables and exact B question. For C use
# the C variables and the independently supplied, previously bound question.
QUESTION='Which original paper introduced reciprocal rank fusion?'
RESEARCHPILOT_LIVE_APPROVED=true RESEARCHPILOT_EXPERIMENT_A_GENERATION_APPROVED=true \
  RESEARCHPILOT_EXPERIMENT_A_APPROVED_QUESTION="$QUESTION" \
  rp_live --run-experiment A --question "$QUESTION" --accept-estimated-billing \
    --output /workspace/shared/researchpilot-day07b/experiment-A
```

The controlled runtime uses Chat Completions, gpt-5.4-mini-2026-03-17 on the
default tier, `academic-v3-evidence-first`, and the Day 7E graph. It retains
the original candidate, retrieval and synthesis limits, protects synthesis and
verification opportunities, and caps model calls and logical tool calls at 12
each, follow-up rounds at two and the graph deadline at 180 seconds. The model
payload cap is 60,000 UTF-8 bytes. Runtime academic HTTP has its own 49-attempt
ceiling. HTTP retry, experiment retry and model fallback are disabled.

Offline testing uses temporary journals and mock upstream transports. Before
scientific acceptance, run each approved experiment individually and apply the
independent claim-level protocol. The blind question and gold answer remain
pending the independent reviewer. Release remains gated.

## Offline verification

The locked lightweight profile passed 201 tests with 57 skips. The locked
full CPU profile passed 408 tests with zero skips, preserving all 394 baseline
case identifiers and adding 14 passing cases. Ruff and the CI XML integration
gate passed. The prospective integration exercised real stdio MCP, LangGraph
and Chroma with mock OpenAI and academic HTTP. It recorded six model attempts,
five academic HTTP attempts, host retrieval, grounded synthesis, final
verification, an exported report and a terminal ledger row. It passed with
FakeEmbedding and separately with the pinned pretrained MiniLM on CPU. The
pretrained cache was reused without downloading weights. The original journal
and archive hashes and the recorded Run 1 and Run 1B artifact hashes matched
their read-only references.

The frozen synthetic replay attempted five cases, preserved 15 exclusions and
recorded zero failures and zero provider requests. The frozen corpus, cases,
gold labels and prior artifacts were unchanged. Its semantic and task-success
judgments remain pending independent review.
