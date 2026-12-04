# Day 7A development evaluation

The development inventory has 20 unique questions. It contains four each
in factual identification, comparison, synthesis, insufficient evidence and
adversarial behavior. There are 10 AI/IR and 10 computational life science
questions. Five AI/IR rows are original fictional engineering fixtures. The
remaining 15 are provisional. No independently verified scientific gold
answers or frozen academic corpus were available.

The replay executes five fixture cases and retains an exclusion row for each
provisional case. Outcomes reflect the scripted Day 6 adapters and local
Chroma, including the fixture's query, source limits and ranked observations.
Abstention, task success and semantic support require independent
adjudication. The adversarial question is a scripted replay condition without
an unsafe tool attempt, so it does not measure unsafe-attempt blocking.
No held-out cases were used. Real-model frozen-corpus and live exploratory
conditions remain unexecuted.

## Observed synthetic replay

Run `day07a-final` used committed code
`cd591bbb3481cb5d2e86847f2b77ad92e35396d9` and development SHA-256
`7c80f4a31e348e8b7eaa6d8ad5df54dd7bc73feaf054e2f7e35b77e42cc2abfb`.
The runtime used a fresh temporary Chroma index per case and local token-hash
embeddings. The repository provides the original fixture text. External
scientific sources and licenses are still unverified.

| Observation | Result |
|---|---|
| Coverage | 5 attempted of 20 planned; 15 provisional exclusions, 0 missing rows |
| Run outcomes | 4 complete, 1 partial, 0 failures, 0 timeouts |
| Citation validity | 9/9 associations checked against accepted fixture evidence |
| Macro Recall@5 | 1.000 over 3 eligible fixture cases |
| End-to-end latency | P50 826.75 ms, P95 1,371.25 ms, nearest rank, n=5 |
| Usage | 22 scripted adapter turns, 14 tool attempts, 0 external model attempts |
| Task success | Pending independent adjudication, denominator 20 |
| Semantic support | Pending, denominator 9 factual claims |
| Correct and false abstention | Pending, denominators 1 insufficient and 4 answerable |
| Tool choice and unsafe-attempt blocking | Unavailable, zero annotated calls |

Artifacts are in `eval/runs/day07a-final/`. The runner writes
`predictions.jsonl`, `metrics.json`, `config.json` and `errors.csv`. Run output
directories are ignored by Git. These measurements describe a small
synthetic fixture and support no inference about model accuracy.

## Owner review replay

The committed bundle at [eval/artifacts/day07a-review](artifacts/day07a-review/)
contains all 20 rows, the complete exclusion list, metrics and configuration.
Its evaluated revision is `327e84e9b8c11ef28ba82e2fea716df5087e15e7`.
It used the original frozen dataset, corpus hashes, embedding, scripted
adapters and limits. The comparison matched every prediction and exclusion
apart from timings. The repeated wall-time P50/P95 were 785.19/1,132.93 ms
for five attempts. Counts and non-latency metrics matched the original
run. All excerpts are project-original synthetic fixtures. The tracked
configuration omits credential fields.

From that revision, with the full locked profile installed and a clean
checkout, run:

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python eval/run_dev.py --run-id review-reproduction
```

## Independent review scoring

The revised scorer independently reconstructs the trusted synthetic source
snapshot while retaining its runtime-attested citation metric. Imported
bundles have no runtime attestation. Matching a supplied excerpt hash
does not make an unknown source trustworthy. The development dataset and
earlier tracked results are preserved.

The [revised bundle](artifacts/day07a-independent/) was generated from clean
code revision `e16273fb9eba2157704559c1de01ed966afa909d`. It retains four complete, one partial
and fifteen excluded observations. The synthetic citation checks each
measured 9/9 for internal consistency, runtime attestation and independent
frozen-source matching. Recall@5 was 1.000 across three eligible cases.
The evaluator counted 12 claim proposals and 12 citation attempts across
recorded assessment batches and zero rejected proposals in this replay.
Neither the three evidence metrics nor the proposal count establishes
scientific support. Nearest-rank P50/P95 were 761.53/
1420.63 ms across five attempts. Task success,
semantic support and abstention remain pending.
