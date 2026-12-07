# v0.1.0 release candidate gates

Overall gate is **blocked** pending Day 7B validation and owner review.

| Requirement | Status | Evidence |
|---|---|---|
| Merged Day 7A main and post-merge CI | Passed | `cd36dd58d1160e9912026df9510ae917a2fb0b1e`, [Offline checks](https://github.com/sprAyyyyy/ResearchPilot/actions/runs/47443064556) |
| Merged Day 6 reference and post-merge CI | Passed | Main at `a802c432135de5cd550b52122b3b0a1cf273c593`, [Offline checks](https://github.com/sprAyyyyy/ResearchPilot/actions/runs/47433846736) |
| Academic adapter, stdio MCP, LangGraph, Chroma and exports | Passed offline | Mocked model and OpenAlex HTTP with local fixture embeddings; pinned offline MiniLM loading covered independently |
| Default synthetic mode and report lifecycle | Passed offline | Both locked regressions, seven offline demos, and focused API and Streamlit smokes passed |
| Development case inventory and replay | Passed offline | Frozen 20-case inventory and five synthetic replay cases; see the development report |
| Independently verified scientific gold and frozen academic corpus | Blocked | Source and license verification is pending for 15 provisional cases |
| Real-model tool-selection and report validation | Not yet tested | Requires owner-approved Day 7B and network access |
| Authorized model metadata and free OpenAlex quota preflight | Passed | Exact snapshot visible and both authenticated GETs returned HTTP 200. See [preflight evidence](demo/day-07b/PREFLIGHT.md). |
| Controlled experimental authorization engineering | Prepared for review | Local gated operator path with immutable estimates, usage checks and temporary-journal regressions. |
| Owner billing-risk acceptance | Recorded | Owner confirmed credit and an active USD 5 monthly key limit and accepted residual estimate uncertainty. |
| Provider billing evidence | Unverified | Account-specific rates and the authoritative maximum billed Chat Completions input remain unverified. |
| Actual generation authorization | Pending | Separate approval is required for Run 1 and again for Run 2 after review. |
| Owner scientific and release review | Blocked | Run artifacts and independent source verification required |
| Tag, publication and public deployment | Not authorized | Local release-candidate preparation only |

## Day 7B proposal for owner approval

Use `gpt-5.4-mini-2026-03-17` through OpenAI Chat Completions. On
2026-12-04 Pacific time the official model page listed the snapshot, Chat
Completions, function calling and Structured Outputs. Published standard
uncached text rates were $0.75 per million input tokens and $4.50 per million
output tokens. The exact model is visible through authenticated metadata. Project generation access remains unverified.
[Official model and pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
and [endpoint reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).

| Approval field | Proposed value |
|---|---|
| Public question 1 | Which original paper introduced reciprocal rank fusion? |
| Public question 2 | How do ColBERT and a single-vector dense retriever score document relevance? |
| Runs and attempts | Two serial runs, one per exact question, at most eight model attempts per run |
| Per-attempt input and output | 60,000 serialized UTF-8 bytes including messages and schemas, 400,000 input tokens as a planning assumption, at most 2,048 completion tokens |
| Model estimate and approval | $0.309216 per attempt, $2.473728 per run, $4.947456 for 16 attempts at standard rates without a caching discount. Owner-accepted estimated ceilings are $2.50 per run and $5.00 cumulative. Generation approval is separate. |
| Other limits | 12 tool attempts, two additional search rounds, 180 s graph deadline, 20 s model request timeout, and no automatic model or OpenAlex retries |
| OpenAlex | One quota check and at most three search pages per search dispatch. Allow at most 49 API requests per run, 98 total and $0.072 in free daily quota for up to 72 search pages. Lookups and quota checks are free under the verified policy. |
| Credentials and settings | `OPENAI_API_KEY`, `OPENALEX_API_KEY`, `LLM_PROVIDER=openai`, `LLM_MODEL=gpt-5.4-mini-2026-03-17`; operator-provided immutable question set, dated price, run/attempt limits and cache directory |
| Network | Fixed provider destinations `api.openai.com` and `api.openalex.org`. The current restricted Cloud policy covers both with domain-scoped credential bindings. The authorized read-only API routes passed; generation was not tested. |
| Local cache | `sentence-transformers/all-MiniLM-L6-v2` at `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. Provide through an approved cache before running. The authorized download and offline pretrained smoke passed in the selected Cloud workspace. |

OpenAlex policy was checked on 2026-12-04 Pacific time. Require an active free
key with $1 daily budget, zero prepaid balance and at least $0.072 quota
remaining before the pair. The MCP child checks room for all 36 potential search pages before each run. Keep the runs serial and respect the reported
per-second quota and pacing. The first account dollar may be paced at $0.10 per
five minutes. Search costs $0.001 per page.
[Authentication](https://help.openalex.org/api/authentication/),
[free plan](https://help.openalex.org/access/pricing/) and
[operation pricing](https://help.openalex.org/access/example-costs/).

### Verification order

1. Owner approves the exact question set, model, quote, limits and local
   cache. Recheck deprecation, project access, pricing and free-quota policy.
   Verify the local model without downloads. Any billable compatibility probe
   must count toward the eight attempts or receive a separate approval.
2. Use the one-shot operator entry point with the immutable `AcademicAccess` grant.
   Record the clean revision, settings, cache conditions and the quota
   preflight without credentials. Keep a separate folder for live exploration.
3. After the first run, review the plan, model-selected tools, actual
   observations, candidate/selected counts, token coverage, estimates,
   citations, flags and timings. Independently check every material claim
   or related abstention against the original publication. Distinguish abstract
   evidence from independently reviewed full text.
4. Record both validated exports, sanitized graph and MCP traces, quota
   and token summaries and a human adjudication rubric. If a run is partial
   or fails, retain it with the stopping reason. Stop for authentication or
   quota errors, unknown price, breached assumptions, malformed or incomplete
   outputs, invalid citations, plausible injection results or unexplained
   billing. Run the second question only if the first clears review.
5. Review findings with the owner before any change to the release gate.
   These exploratory questions overlap development and provide no held-out score.

### Operator workflow after approval

The estimate assumes the default processing tier, standard global endpoint,
uncached input pricing and the approved project. The API reference says
`service_tier=default` requests standard processing and that the reported
tier can differ. The adapter checks the returned tier and model snapshot.
`max_completion_tokens` includes reasoning tokens. The hard 60,000-byte
limit covers the serialized messages, tool definitions and output schemas.
It does not establish a bound on provider-added framing or tokenization.
The 400,000-token context window supports planning. Public documentation does
not establish a maximum billed input for this snapshot and tier, including
provider-added framing. Billing defaults to `unverified` and blocks execution.
`independently_verified` requires an actual independent verification date.
`owner_accepted_estimate` requires a separate operator flag, dated risk
acceptance, confirmed credit, the confirmed monthly key limit and explicit
Standard global pricing assumptions. No verified-input date is stored for an
owner-accepted estimate. The $5 monthly key limit is an additional
provider-side control. Neither it nor the planning estimate establishes an
absolute per-request or per-run ceiling.

The estimate uses global Standard, one choice, full uncached rates and no
hosted tools. OpenAlex is accounted for separately. The model page lists a
10% regional uplift, which would yield $5.4422016 for 16 attempts. Fast and
Flex/Batch have different rates and are outside the grant. Stop on any
applicable rate or tier discrepancy and seek revised authorization.
[Pricing](https://developers.openai.com/api/docs/pricing).


After future owner generation authorization, inject `OPENAI_API_KEY` and
`OPENALEX_API_KEY` through the trusted environment. Pass the checklist below,
confirm a fresh separately authorized free-quota preflight, and use one
private durable journal outside the checkout. The approved revision must be
clean. Use the actual verification and acceptance dates. Preserve the original
grant terms between runs. The child checks quota again before model use.
Keep the verified-input date unset in the experimental workflow.

```sh
# Future operator use only. First obtain explicit Run 1 generation approval.
umask 077
export LLM_PROVIDER=openai LLM_MODEL=gpt-5.4-mini-2026-03-17
export MAX_MODEL_CALLS=8 MAX_TOOL_CALLS=12 MAX_RESEARCH_RETRIES=2 RUN_TIMEOUT_SECONDS=180
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
export RESEARCHPILOT_MINILM_CACHE=/workspace/work/day07b-hf
export RESEARCHPILOT_LIVE_JOURNAL=/private/researchpilot/grant.sqlite3
export RESEARCHPILOT_APPROVED_REVISION='<owner-reviewed full commit SHA>'
export RESEARCHPILOT_PRICE_VERIFIED_ON='<actual public-rate verification ISO date>'
export RESEARCHPILOT_QUOTA_VERIFIED_ON='<actual grant quota verification ISO date>'
export RESEARCHPILOT_BILLING_BOUND_STATUS=owner_accepted_estimate
export RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON='<actual owner acceptance ISO date>'
export RESEARCHPILOT_OWNER_CONFIRMED_CREDIT=true RESEARCHPILOT_OWNER_MONTHLY_KEY_LIMIT_USD=5.00
export RESEARCHPILOT_PRICING_BASIS=standard_global
unset RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON

# Once per approved grant. The parent must already exist with private permissions.
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --initialize-journal

# A separate explicit generation authorization for ordinal 1.
RESEARCHPILOT_LIVE_APPROVED=true RESEARCHPILOT_RUN1_GENERATION_APPROVED=true \
  uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --run 1 --accept-estimated-billing --output /private/operator-results/run-1
```

After reviewing Run 1 and obtaining separate owner approval, use the same
grant terms and journal and a new private result path. Verify fresh quota
again before starting. The explicit second-run flag is required.

```sh
RESEARCHPILOT_LIVE_APPROVED=true \
  uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --run 2 --accept-estimated-billing --second-run-approved \
  --output /private/operator-results/run-2
```

Replace the output paths with new directories under an existing private
parent. The one-shot operator command starts no web listener. The environment
needs only `api.openai.com` and `api.openalex.org` for execution. The academic
child verifies the free quota and zero-cost singleton lookups before any
model use. It checks each uncached search again before sending search pages.
A process interruption may leave the paid-run slot reserved and active.
Stop and reconcile the journal and provider records before further work.

### Provider token-count verification

OpenAI's [token-counting guide](https://developers.openai.com/api/docs/guides/token-counting)
documents exact input counts for the Responses request format, including
formatting tokens, tool definitions and output schemas. That count endpoint
does not establish equivalence with Chat Completions framing. The
[Chat Completions counting example](https://developers.openai.com/cookbook/examples/how_to_count_tokens_with_tiktoken)
calls local framing calculations estimates. No authoritative bound for
these Chat Completions payloads and this snapshot was established.

Owner options are to seek provider confirmation of an upper bound for the
exact Chat Completions format, or separately approve a design change to
Responses with an exact count for each unchanged generation payload.
The second option requires separate owner approval and verification of
counting charges and quotas. Day 7B retains Chat Completions. No counting
or compatibility requests were sent.

A fatal academic outcome stops the workflow and suspends the journal.
The private SQLite journal is the evidence of record for unresolved
attempts. Inspect run and attempt state before any manual reconciliation.
The CLI writes a sanitized failure artifact on a best-effort basis after it
has created an output directory. Report rejection and interruption never
refund the reserved estimate.

### MiniLM cache recovery

The pinned cache was provisioned and verified on the selected Cloud
executor. See the [cache and smoke evidence](demo/day-07b/PREFLIGHT.md#minilm-cache-and-file-integrity).
For a fresh environment, obtain separate authorization before downloading.
The verified route uses `huggingface.co` and `us.aws.cdn.hf.co` with Xet
disabled. Stop if the proxy denies the route or the destination changes.

Required files and expected sizes are `model.safetensors` (90,868,376 bytes),
`tokenizer.json` (466 kB), `vocab.txt` (232 kB), `config.json` (612 bytes),
`config_sentence_transformers.json` (116 bytes), `modules.json` (349 bytes),
`sentence_bert_config.json` (53 bytes), `special_tokens_map.json` (112 bytes),
`tokenizer_config.json` (350 bytes) and `1_Pooling/config.json` (190 bytes).
[Pinned Hugging Face file tree](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/c9745ed1d9f207416be6d2e6f8de32d1f16199bf).

```sh
# Requires separate download approval and a private persistent cache root.
umask 077
env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE \
  HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 HF_HUB_DISABLE_TELEMETRY=1 \
  uv run --locked --offline --extra rag --extra semantic hf download \
  sentence-transformers/all-MiniLM-L6-v2 \
  --revision c9745ed1d9f207416be6d2e6f8de32d1f16199bf \
  --cache-dir "${RESEARCHPILOT_MINILM_CACHE:?}" \
  --include model.safetensors tokenizer.json vocab.txt config.json \
    config_sentence_transformers.json modules.json sentence_bert_config.json \
    special_tokens_map.json tokenizer_config.json 1_Pooling/config.json
```

Run the offline integrity and inference check before opening the journal.
The production adapter requires local files, CPU, safetensors and disabled
remote code. It validates the 384-dimensional finite unit vectors.

```sh
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
  uv run --locked --offline --extra rag --extra semantic python - <<'PY'
import hashlib
import os
from pathlib import Path

from researchpilot.embeddings import MINILM_MODEL, MINILM_REVISION, MiniLMEmbedding

cache = Path(os.environ["RESEARCHPILOT_MINILM_CACHE"]).resolve()
snapshot = cache / ("models--" + MINILM_MODEL.replace("/", "--")) / "snapshots" / MINILM_REVISION
weights = snapshot / "model.safetensors"
expected = "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db"
with weights.open("rb") as handle:
    if weights.stat().st_size != 90_868_376 or hashlib.file_digest(handle, "sha256").hexdigest() != expected:
        raise SystemExit("Pinned MiniLM weight failed integrity verification")
model = MiniLMEmbedding(cache)
model.embed(["Local embedding verification."])
print(model.identity, snapshot)
PY
```

### OpenAlex preflight

Obtain separate authorization for one free authenticated quota lookup. Use
the same private operator environment as the academic child, with shell
tracing off. The quota endpoint reports the singleton rate. The script prints
only a sanitized pass/fail status.

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app python - <<'PY'
import asyncio
import logging
import os

from researchpilot.academic_http import academic_http_client
from researchpilot.openalex import OpenAlexProvider

logging.disable(logging.CRITICAL)

async def check():
    try:
        async with academic_http_client() as client:
            provider = OpenAlexProvider(
                client, api_key=os.environ["OPENALEX_API_KEY"].strip(),
                retries=0, timeout_seconds=3, deadline_seconds=7,
            )
            await provider.preflight_free_run(max_searches=12)
    except Exception:
        raise SystemExit("OpenAlex preflight failed. Stop before Run 1.") from None
    print("OpenAlex free-quota preflight passed")

asyncio.run(check())
PY
```

Require $1 daily budget, zero prepaid balance, zero singleton price and
enough free quota for 36 search pages ($0.036 at the published rate).
Confirm current account pacing and pricing. The separate free lookup is
outside the run. The child repeats the check before model use and counts it
within the 49-request run ceiling. That ceiling covers one initial check
and up to 12 dispatches of one quota check and three search pages each.
Confirmed authentication, quota or paid-usage risk ends the run immediately.

### Run 1 authorization checklist

- [ ] Review the controlled authorization implementation and approve a clean full commit SHA.
- [ ] Record explicit experimental risk acceptance and the exact estimated ceilings. Confirm credit, the monthly key limit and that Standard global pricing applies without additional fees.
- [ ] Obtain separate Run 1 generation authorization for the fixed question, model and tier.
- [ ] Verify approved proxy and credentials, and the pinned MiniLM hash and offline inference on the execution host.
- [ ] Pass the separately authorized fresh OpenAlex free-quota preflight.
- [ ] Confirm a new private durable journal path outside the repository and a fresh private output directory. Preserve the same journal and terms across both runs.
- [ ] Run only ordinal 1. Reconcile provider charges and review the scientific report before any second-run decision.

### Run 1 independent scientific review

Keep expected answers and review labels in private reviewer materials
outside the investigator's prompt and retrieval corpus. Record pass, fail
or insufficient evidence with reasons.

| Check | Independent review |
|---|---|
| Original RRF publication | Verify independently from publisher or proceedings records that the cited work introduced RRF. Distinguish surveys and later uses. |
| Bibliographic identity | Match title, author order, year, venue and DOI. Verify resolution and identity. |
| Excerpt fidelity and source | Compare exact text and offsets to the independent source version. Record access level and unverified excerpts. |
| Claim support | Trace each claim to evidence and source IDs. Grade supported, partial, contradicted or unsupported, including uncited statements. |
| Scope and abstention | Confirm abstract-only limitations. Check appropriate abstention, false abstention and unwarranted certainty. |
| Tool selection | Check tool names, arguments and order against objectives and observations. Record rejected and failed attempts. |
| Requests and tokens | Reconcile model attempts, tool calls, OpenAlex quota/search/lookup requests, token counts and unknown usage. |
| Cost and termination | Compare actual provider charges with the reserved estimate. Record status, termination reason and discrepancies. |

Classify the output as exploratory validation and keep it outside held-out
evaluation metrics.

### Day 7C incident gate

Run 1 ended at a rejected retrieval call without accepted evidence.
[Offline hardening and the incident record](demo/day-07b/RUN1_POSTMORTEM.md)
do not close the live-model, scientific review or billing gates. The
original authorization remains suspended. An offline fix grants no
additional execution authority.

### Future Run 1B operator workflow

Run 1 is finished and suspended. Day 7D prepares offline recovery only.
The sole recovery question is “Which original paper introduced reciprocal
rank fusion?” with `academic-v2` and the Day 7C tool contract. ColBERT
remains outside this authorization. The capped recovery keeps the original
USD 2.473728 reserved and adds at most USD 2.473728 once, within USD 2.50
per recovery and USD 5.00 cumulative.

Before any recovery, complete independent review, approve a clean
execution revision and obtain explicit new generation authorization for
Run 1B. On execution day, independently confirm the pinned model and
Standard global rates, existing credit and key limit, and complete a
separately authorized free OpenAlex quota check. Both pricing and quota
verification dates must match the current Pacific date. Use the already
verified local MiniLM cache. The CLI requires the original private
journal at the fixed path and a new result directory under a private
parent. The journal is extended in place only after integrity checks and
a read-only archival snapshot. Keep that snapshot for audit. Never run
`--initialize-journal`, restore the archive over the authoritative journal,
or repeat an admitted recovery.

```sh
# Future authorized execution only. Use actual verified dates and approved SHA.
umask 077
export LLM_PROVIDER=openai LLM_MODEL=gpt-5.4-mini-2026-03-17
export MAX_MODEL_CALLS=8 MAX_TOOL_CALLS=12 MAX_RESEARCH_RETRIES=2 RUN_TIMEOUT_SECONDS=180
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
export RESEARCHPILOT_LIVE_JOURNAL=/workspace/shared/researchpilot-day07b/grant.sqlite3
export RESEARCHPILOT_MINILM_CACHE=/workspace/work/day07b-hf
export RESEARCHPILOT_APPROVED_REVISION='<approved clean execution SHA>'
export RESEARCHPILOT_PRICE_VERIFIED_ON='<actual same-day Pacific price verification ISO date>'
export RESEARCHPILOT_QUOTA_VERIFIED_ON='<actual same-day Pacific quota verification ISO date>'
export RESEARCHPILOT_BILLING_BOUND_STATUS=owner_accepted_estimate
export RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON=2026-12-04
export RESEARCHPILOT_OWNER_CONFIRMED_CREDIT=true RESEARCHPILOT_OWNER_MONTHLY_KEY_LIMIT_USD=5.00
export RESEARCHPILOT_PRICING_BASIS=standard_global
unset RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON
RESEARCHPILOT_LIVE_APPROVED=true RESEARCHPILOT_RUN1B_GENERATION_APPROVED=true \
  uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python -m researchpilot.application.live --recover-run-1 --accept-estimated-billing \
  --output /workspace/shared/researchpilot-day07b/run-1b
```

The incident reconciliation is dashboard aggregate consistency. It does not
close the exact per-request billing or live-model validation requirements.
Keep the release gate closed.

### Day 7E scientific acceptance gate

The two observed live experiments produced no supported scientific
conclusions. The new workflow remains pending independently adjudicated
live validation and fresh owner authorization. Use the reviewed
[scientific validation protocol](demo/day-07e/SCIENTIFIC_VALIDATION_PROTOCOL.md).
No prospective budget is active. Keep Day 7 pending
review. The release gate stays closed.

### Day 7F-A prospective gate

The [prospective operator procedure](demo/day-07f/EXPERIMENT_AUTHORIZATION.md)
requires separate production provisioning authorization, a reviewed clean
revision, verified local MiniLM, fresh pricing/account/free-quota checks and
explicit generation approval for one exact question and slot. All three
scientific assessments and provider billing reconciliation remain pending.

### Day 7H scientific gate

Experiment A demonstrated real evidence acquisition and appropriate abstention.
The original-publication objective remains unanswered. The constructed
comparison does not satisfy independent scientific acceptance. Alternate
OpenAlex filters need applicable price and quota review before any live
use. This revision requires separate independent execution authorization.

### Future lawful full-text feasibility

Before a live full-text feasibility run, obtain separate owner authorization
for hosts, actual access and use, request and byte limits, parser isolation,
and private artifact retention. Keep the evaluator ledger outside discovery.
The [proposed Day 7K preflight](demo/day-07k/ACQUISITION_PREFLIGHT_PROTOCOL.md)
has not been executed. Independent scientific acceptance remains pending.

### Day 7M-1 separate prospective authorization

The owner ended historical resource recovery. The existing evidence and
authorization remain unavailable or unverified. The proposed v2 journal
carries forward the repository-recorded historical estimates and has separate
provisioning and generation gates. Production grant provisioning and real
scientific execution remain pending.
[Historical closure, proposed controls and scientific prerequisites](demo/day-07m/PROSPECTIVE_EPOCH.md)

### Day 7M-2 mixed-evidence gate

Controlled academic mixed-evidence wiring is tested offline. Real-document
rights, parser isolation, production authorization and scientific validation
remain pending. Keep the real mixed-evidence operator path blocked.
[Readiness record](demo/day-07m/ACADEMIC_MIXED_EVIDENCE.md)

### Day 7M-3B isolated worker gate

The offline candidate passed the combined C01–C20 verification on the
recorded WSL2 environment. Production PDF readiness remains **BLOCKED**.
The exact target deployment and worker need independent review and owner
approval. Document rights, generation authorization and the existing
scientific acceptance procedure remain separate gates. Scientific
validation status is **NOT EXECUTED**.
[Worker verification and deployment prerequisites](demo/day-07m/PDF_WORKER_READINESS.md)

### Day 7M-3D mandatory target-host acceptance

Run the documented deployment acceptance command from the exact clean
revision under the target user manager. The procedure requires the full
CPU, explicit isolation, lifecycle fault and isolated comparison
inventories, the original CI XML gate and frozen synthetic replay.
Standard hosted CI verifies its portable profile. Production PDF
readiness remains **BLOCKED** and requires independent re-review and
separate owner approval.
[Mandatory target-host acceptance](demo/day-07m/PDF_WORKER_READINESS.md#mandatory-acceptance-command)
