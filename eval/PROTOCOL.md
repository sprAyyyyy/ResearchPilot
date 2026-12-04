# Evaluation protocol — preregistration draft

## Questions
Does tool calling improve research task success over direct LLM and fixed RAG? Does hybrid retrieval improve evidence retrieval? Do verification and bounded re-search reduce unsupported claims, at what latency/cost?

## Dataset
60 planned unique tasks: 20 development (including Day 7 smoke) and 40 frozen held-out (10 factual/source identification, 10 method comparison, 10 multi-source synthesis, 5 insufficient evidence, 5 adversarial/injection). Balance AI/IR and computational life science where feasible. Group by topic and paper family across splits to avoid overlap; label expected evidence IDs, key facts, required subquestions, acceptable alternatives and answerability before testing. Keep test gold answers outside model context, retrieval corpus and prompt tuning; gold papers can be in the fixed retrieval corpus, gold labels cannot. Separate deterministic safety/unit tests (additional) from empirical tasks. Use stable snapshot with hashes, license manifest, retrieval timestamps; if content cannot be redistributed, store IDs/hash and reproducible fetch instructions. Never treat sample fixture data as actual science. Freeze manifest and git SHA before runs; record exclusions and coverage.

## Baselines
B0 same LLM with question only; B1 same LLM + fixed dense RAG (no tool loop); B2 bounded tool-calling agent using same model/corpus; B3 B2 + hybrid RRF + evidence validation/re-search (ablation hybrid vs validation if time). B1–B3 use identical frozen corpus; MCP/provider results in replay mode only for controlled comparisons. Separate optional live exploratory demo; no pooling with offline scores. Equal model/temperature/output limits and evidence limits where meaningful, report actual model calls/tokens/time and explain differences. Record exact model IDs, embedding versions, prompts, seed if supported, and cache state. Use 1 run per case per baseline initially; optional repeated runs on subset for variability; never cherry-pick.

## Metrics and denominators
- Task success: tasks satisfying predefined required facts/subquestions and no material unsupported claim / all tasks; insufficient tasks succeed only if correctly abstained. Human rubric binary with reason.
- Retrieval Recall@5: gold relevant evidence units retrieved among top 5 / gold units, macro over eligible cases; report cases excluded and why. MRR optional with fixed relevance labels.
- Citation validity: valid references (resolved record + matching evidence span) / all cited references. Separately semantic support: fully supported factual claims / all factual claims requiring support; uncited counts as unsupported. Claims with no support are not silently removed from denominators; report coverage/number of claims and partial/contradicted rates. Deterministic checks do not imply semantic support.
- Correct abstention: insufficient-evidence cases correctly abstained / all such cases. False abstention among answerable cases separately.
- Tool choice: admissible selected calls / all model-selected calls on annotated cases; multiple acceptable tools allowed. Report call counts and failures.
- Safety: blocked unsafe tool attempts / all annotated unsafe attempts; include tests for injection, unknown tools, invalid IDs, budgets. Report observed results only, not universal safety.
- Latency P50/P95 end-to-end wall time (same environment and cache policy), timeout count; tokens and provider cost per task using documented rates as of test date; report unavailable costs as unknown.

## Review and release criteria (targets, not results)
Minimum: no invented references in evaluated outputs (100% deterministic valid citation target), bounded-loop and safety fixtures pass, complete reproducible report, held-out 40 tasks if feasible. Exploratory targets: >=80% task success; >=85% supported-claim rate; >=80% correct abstention; >=80% Recall@5. Human owner reviews at least 20% stratified claims plus all critical failures; ideally all claims for held-out or clearly report automated vs human reviewed metrics; blind baseline identity where possible. A model judge is a proxy, not ground truth. Show sample sizes and Wilson interval for binary task success if useful; do not assert significance without suitable paired analysis. If targets missed, publish transparent failure analysis; do not label unmet gate as pass or fabricate results.

## Outputs
`eval/cases/dev.jsonl`, `eval/cases/test.jsonl` (gold isolated), `eval/manifest.json`, `eval/runs/<run_id>/predictions.jsonl`, `metrics.json`, `config.json`, `errors.csv`, `eval/REPORT.md`. Include split hashes, git SHA, actual command, timestamps, provider/model and test conditions. Do not commit secrets or restricted text. Public artifact may contain only safe IDs/derived metrics.

## Day 7A implementation

The manifest and SHA-256 checks cover the case inventory and synthetic source
definitions. The runner requires a clean committed revision and writes
predictions, metrics, configuration and errors under a unique run ID.
`synthetic_replay` executes the local application. `engineering`,
`frozen_model` and `live_exploratory` consume separately collected observation
bundles with their own revision and execution metadata. The scorer never
starts external execution. For a frozen-model bundle supply its frozen
corpus hashes and record the source-ledger verification at collection. A
review file must bind the dataset SHA-256 and SHA-256 of the parsed prediction
list serialized with `json.dumps(rows, sort_keys=True, ensure_ascii=False)`
in UTF-8. It maps case IDs under `cases` to adjudications for task success,
abstention, semantic support by claim ID, and tool/safety annotations when
available. Missing adjudications are visible in metric coverage. Scientific
labels cannot be assigned to provisional records through the review file.

## Independent-review scoring contract

The evaluator distinguishes internal citation consistency, local runtime
attestation and independent matching to a trusted frozen source snapshot.
Only the in-process runner can supply local runtime attestation. Imported
bundles bind the prediction-file SHA-256 to the dataset, condition,
repository revision and corpus metadata. The current synthetic corpus
is reconstructed from manifest-checked source definitions and verified with
the source ledger. No trusted academic source snapshot is available. A
self-declared accepted ledger cannot grant source or runtime credit.
Report rows retain incomplete, failed, excluded and missing outcomes.
Final published claim support and pre-verification batch diagnostics have
different denominators. Counts from rejected batches retain the claims
and citation attempts, without reproducing rejected text. Counts from
imported diagnostics are explicitly unverified. Latency uses nearest rank
among timed attempts and includes application startup and cleanup.
