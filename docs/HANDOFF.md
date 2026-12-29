# Handoff

## Phase 0 repository bootstrap, 2026-12-03

Baseline `fb1896a7a092f9e8837166e67b8cfd4e73b7ba14`, verified against GitHub `main`. Review branch `phase/0-bootstrap`.

- Packaging and tooling: `.python-version`, `pyproject.toml`, and `uv.lock`.
- Runtime and tests: `src/researchpilot/__init__.py`, `src/researchpilot/config.py`, and `tests/test_bootstrap.py`.
- Automation: `.github/workflows/ci.yml`.
- Documentation: `README.md`, `PROGRESS.md`, `docs/HANDOFF.md`, and `docs/DECISIONS.md`.

## Reproduce from the checkout

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
```

On Linux with Python 3.12.14 and uv 0.13.9, the locked sync exited 0, Ruff exited 0, and pytest exited 0 with 9 passed. The suite checks installed-package metadata and imports, settings defaults and overrides, on-demand environment reads, invalid values, key omission from settings repr, and an in-memory SQLite round trip. A fresh non-editable install also passed both checks, and the installed package imported in isolated Python outside the checkout. The GitHub Actions workflow runs the same lint and test commands after sync. Hosted CI runs on GitHub after push and pull request creation.

## Owner review and next task

Run the commands above and explain the tradeoff of using exported environment variables for Phase 0 configuration. The owner approved the Phase 0 pull request. Day 1 implementation requires a separate approval. Day 1 needs a provider and model decision before a live test, and a verified spend limit if using a paid endpoint.

The hosted option is a configured OpenAI model with tool calling. Its cost depends on the chosen model and actual input and output tokens. The local option is Ollama with a tool-capable model. Its feasibility depends on hardware, model availability, and tool-call behavior. Current cloud policy blocked direct pricing and Ollama documentation requests during this task. No provider calls or spend measurements were made. The existing $20 proposal is an experiment cap for owner review. Confirm rates before any paid smoke test. Project license selection remains with the owner.

## Day 1 agent foundation, 2026-12-03

The owner authorized Day 1 after reporting that post-merge Phase 0 CI passed. Branch `day/01-foundation` started at `8ff76db53346b7dff39c8b46cd2eb8567fd93012`, which matched the observed remote `main`. The local verification used Python 3.12.14 and uv 0.13.9.

```sh
export UV_CACHE_DIR="$PWD/.cache/uv"
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
uv run --locked --offline python -m researchpilot.cli
MAX_MODEL_CALLS=1 uv run --locked --offline python -m researchpilot.cli
```

Ruff exited 0 with `All checks passed!`. Pytest exited 0 with 30 passed, including all 9 Phase 0 checks. The offline CLI exited 0 with this trace:

```text
Offline fake model | search data: synthetic offline fixtures
model 1: requested
tool 1: search_fixture_papers requested
tool 1: ok (2 fixtures)
model 2: requested
stop: complete
Synthetic fixture matches: Synthetic benchmark for sparse retrieval, Synthetic benchmark for dense retrieval.
Calls: model=2, tool=1
```

The capped CLI exited 1 with `stop: model_limit` and `Calls: model=1, tool=1`. The live configuration preflight exited 2 with blank provider, model, and API key settings. Mock HTTP tests verified role serialization, tool ID correlation, and sanitized failures without hitting the provider.

### Optional real-model smoke

Obtain separate owner authorization for billable calls, confirm the spending limit and model, and provision access to `api.openai.com` if the environment restricts it. Configure `LLM_PROVIDER=openai`, `LLM_MODEL` with the approved tool-capable Chat Completions model, and `OPENAI_API_KEY` securely via the environment. From the checkout, run:

```sh
uv run --locked --offline python -m researchpilot.cli --live-smoke
```

The uv offline option applies to dependency resolution. The CLI flag explicitly enables HTTPS requests. The smoke sends a fixed public fixture question, with at most two model requests, one tool attempt, up to 256 completion tokens per request, and a run deadline of at most 30 seconds. A passing run observes the two synthetic fixtures and receives a final model response. The real smoke was unrun and live model compatibility and cost remain unverified.

### Scope and proposed PR

The proposed PR title is **Day 1 — bounded agent foundation and fixture tool calling**. Base `main`, head `day/01-foundation`. Review the typed contracts, fixture tool, explicit loop, offline CLI, optional OpenAI adapter, test evidence above, and [learning guide](learning/day-01.md).

The CLI uses a fixed demonstration question. Its lexical fixture search has no academic backend or evidence verification. The deadline cancels cooperative async operations, and the smoke has no retries. Day 2 academic provider work requires separate owner approval.

## Day 2 academic search, 2026-12-03

Branch `day/02-academic-search` starts at
`689068c52f2dcfe010a0d6efe393ff18c2cce57f`. The local baseline matched remote
`main` and passed 30 tests before any edits. Cloud ran Python 3.12.14 and the
existing HTTPX 0.28.1 lock. The OpenAlex network rule was enforced and the
configured credential binding was ready. The authenticated quota endpoint and
initial one-result search returned HTTP 200. Quota reported a $1 daily
allowance, $1 initially remaining, and $0 prepaid balance. No credits were
purchased and no LLM was called.

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
uv run --locked --offline python -m researchpilot.cli
uv run --locked --offline python -m researchpilot.cli --academic-search "information retrieval" --limit 1 --cache-path .cache/day02-demo.sqlite3
uv run --locked --offline python -m researchpilot.cli --academic-search "information retrieval" --limit 1 --cache-path .cache/day02-demo.sqlite3
```

Locked sync exited 0. Ruff exited 0 with `All checks passed!`. Pytest exited
0 with 78 passing tests (30 original and 48 additional). The offline CLI
exited 0 with two synthetic retrieval fixtures, two fake model calls and one
tool call. The live academic CLI exited 0 with a cache miss and one record.
Repeating the academic command exited 0 with a cache hit and the same original
retrieval timestamp. A separate direct live call to
`OpenAlexProvider.get_paper("W1660390307")` also exited 0.

| Mode | Verified record or trace |
|---|---|
| OpenAlex HTTP search | [Modern Information Retrieval](https://openalex.org/W1660390307), 1999, `openalex:W1660390307`. No DOI provided. OpenAlex OA flag false and retraction flag false. Abstract available. |
| Cached OpenAlex | Same record, original retrieval time `2026-12-04T04:54:44.485570+00:00` (UTC). |
| Offline fixture demo | Synthetic benchmark for sparse retrieval and Synthetic benchmark for dense retrieval. |

### Scope and proposed PR

**Day 2 — OpenAlex academic search with provenance and SQLite caching**
targets `main` from local branch `day/02-academic-search`. Review
`academic.py`, `openalex.py`, `cache.py`, registry integration, CLI and settings
changes, the deterministic test suite, and the
[Day 2 learning guide](learning/day-02.md).

Search returns at most 20 works and scans at most three pages, so duplicates
or missing IDs can reduce the result count. OpenAlex metadata and indexing
can change. The local cache refreshes expired entries on reuse and has no
eviction sweep or concurrent request coalescing. The free-tier check is a
point-in-time observation. A shared account can change allowance while a
request is running. Use the owner's configured free account for the demo.
The hosted model smoke remains fixture-only. Academic tool routing was
verified with an offline fake model and with the actual Chat Completions
adapter on MockTransport. The next planned work requires
owner approval.


### PR #3 independent review follow-up

`OpenAIProvider` reads tool specifications from its `tool_registry`, which
the agent also uses for dispatch. Use `ToolRegistry.for_academic(academic)`
with the adapter's `tool_registry` argument to enable only `search_papers`
and `get_paper`. This configuration defaults to automatic tool selection.
The fixture smoke retains the forced fixture search on its initial turn.
The academic CLI remains a direct OpenAlex client.

`get_paper` requires the returned canonical work ID to match the requested ID
before caching. Redirects and merged-work aliases are rejected. The cache
schema version changed to 2, so entries created before this validation are
bypassed and refreshed on demand.

Locked offline sync, Ruff and the complete offline suite each exited 0.
Pytest reported 83 passing tests, including the original 78 tests. The new
MockTransport tests verify the academic-only model payload, correlated
search and lookup tool turns, rejection of fixture calls and invalid
arguments, and successful completion. Singleton tests verify matching IDs,
rejected redirects and `miss, miss, hit` following a mismatch and then a
matching response. No live OpenAI or OpenAlex calls were made for the fixes.

## Day 3 RAG evidence

On 2026-12-03, the observed remote `main` was
`3a26ffae3d67bddb4f693157aff365b45a0bd65f`. Local branch
`day/03-rag-engine` starts at that commit. Before edits, locked sync,
Ruff, and pytest each exited 0, with 83 pytest passes. The Cloud environment
provided Linux x86_64, Python 3.12.14, uv 0.13.9, three visible logical CPUs,
a two-CPU cgroup quota, an 8 GiB cgroup memory limit, and 7.5 GiB initial
workspace disk availability. The optional installation occupied about
1.4 GiB in the virtual environment. Torch resolved to the CPU wheel.

### Reproduce verification

```sh
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q
uv run --locked --offline python -m researchpilot.cli

uv sync --locked --extra rag --extra semantic
uv run --locked --offline --extra rag --extra semantic ruff check .
uv run --locked --offline --extra rag --extra semantic pytest -q
uv run --locked --offline --extra rag python -m researchpilot.rag_demo
uv run --locked --offline --extra rag python eval/day03_fixture.py
```

Locked base sync and Ruff exited 0. Base pytest exited 0 with 111 passed
and 27 skipped (25 Chroma cases and two actual Sentence Transformers cases). Locked sync with both extras and Ruff
exited 0. The full offline suite exited 0 with 138 passed including the
original 83 cases. Tests exercise real local Chroma persistence, duplicate
and changed documents, interrupted writes, selection filters, namespace
isolation, corrupted manifest and evidence checks, and the registry's
attempt cap and deadline. A replayed OpenAlex singleton response passes
through the real Day 2 adapter, ingestion, Chroma, and evidence validation.
Day 3 tests deny Python socket connections and DNS. The demos and fixture
measurements use no LLM.

### Synthetic demo and development fixture

The demo returned three synthetic spans and `verified: true` (exit 0).
The first was `fixture-compass` at rank 1 with score 0.4264014959335327,
excerpt `The amber compass points north beside the observatory.`,
offsets `[0, 54)`, and these identities:

- Document `doc:57386c8f1c2718f7587a904f38e5d522d53fb2350d48120be97aac1e6f1c5f25`
- Chunk `chunk:465466f5d4538ba580989347a67fd060dcddad93849998499098781ec478521a`
- Evidence `evidence:161f2ee9bbe3d07702bd7f1af0bd281b24485b24b682e1f2675ce8e44bc05366`
- Source and excerpt SHA-256
  `8a1c008e85e558ebf16c8a1fe4234b12ee5771168c4967af8b00db8be331c5ef`

The fixture run used 7 documents, 7 chunks, 3 eligible queries, and the
128-dimensional deterministic token hash. Each alias in the recorded
ranking denotes one exact evidence ID.

| Alias | Evidence ID |
|---|---|
| compass | `evidence:161f2ee9bbe3d07702bd7f1af0bd281b24485b24b682e1f2675ce8e44bc05366` |
| orchard | `evidence:b5a4caacd8f23c19ca65277c82a9deaa2171100e4c1eea43d0853c6a6d8ccaa4` |
| clock | `evidence:4a5693fc0b341699ad1af02b2630d28d8e08102306c42ffdecbedebac8777e40` |
| train | `evidence:28950d84fea0194d1b1b296b78633f6aed474754696b0558c8007ff6d4d1f215` |
| lantern | `evidence:9a3ac6b7f5c3ea0ef9b841799ef805f4caf56bbd1227aa261b502cf6b72aaae0` |
| piano | `evidence:701422dff693d8d6b50038338457ec02a958bcf9b230e7a0dc1ace4f3aeacc13` |
| kite | `evidence:95f892bd105a8a37147acef4783aae5378be35c4ac7623f453eb42ac423ccc03` |

| Query | Relevant labels | Observed top 5, ranked | Recall@5 | RR@5 |
|---|---|---|---:|---:|
| amber compass observatory | compass, lantern | compass, lantern, piano, clock, kite | 2/2 | 1 |
| midnight clock train | clock, train | clock, train, piano, lantern, kite | 2/2 | 1 |
| fruit trees | orchard | clock, train, lantern, piano, kite | 0/1 | 0 |

The fixture command exited 0. Macro Recall@5 and MRR@5 were both
`(1 + 1 + 0) / 3 = 0.6667`. There were 4 retrieved relevant IDs out
of 5 labels overall. Chroma can choose different ordering at score ties.
The run is development-only and uses synthetic data and fake embeddings.

### Local MiniLM and optional OpenAlex run

Verified against the official [model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2),
[pinned configuration](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/blob/c9745ed1d9f207416be6d2e6f8de32d1f16199bf/sentence_bert_config.json)
and [safetensors metadata](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/blob/c9745ed1d9f207416be6d2e6f8de32d1f16199bf/model.safetensors).
The pinned snapshot is Apache-2.0 with 384 output dimensions, 256 total
input tokens, and a 90.9 MB safetensors file plus small tokenizer,
configuration, and pooling files. Cloud's proxy rejected direct model host
requests with HTTP 403. The local-only demonstration with an empty cache
exited 1 before OpenAlex search. The adapter passed mocked encode and
tokenizer contracts, the actual library's empty-cache test, and an actual
Sentence Transformers encode with generated test-only random weights.
That initial run stopped before downloading weights or calling OpenAlex.
See the completed pretrained verification below for measured results.

If the owner explicitly approves downloading this model and the restricted
network permits the pinned files, provision the snapshot in the ignored
cache directory. The download command is separate from inference.

```sh
uv sync --locked --extra rag --extra semantic
env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE \
  HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 \
  uv run --locked --offline --extra rag --extra semantic hf download \
  sentence-transformers/all-MiniLM-L6-v2 \
  --revision c9745ed1d9f207416be6d2e6f8de32d1f16199bf \
  --cache-dir .cache/hf \
  --include '*.json' 'vocab.txt' 'model.safetensors'

# Real embeddings over original synthetic text, entirely local after provisioning
HF_HUB_OFFLINE=1 uv run --locked --offline --extra rag --extra semantic \
  python -m researchpilot.rag_demo --model-cache .cache/hf

# Explicit OpenAlex search with an approved free-tier OPENALEX_API_KEY
HF_HUB_OFFLINE=1 uv run --locked --offline --extra rag --extra semantic \
  python -m researchpilot.rag_demo --model-cache .cache/hf \
  --openalex-query 'information retrieval' --query 'ranking methods'
```

The uv offline flag controls dependency access. Only the explicit
`--openalex-query` flag enables the demo's OpenAlex request. The demo uses
the existing Day 2 quota preflight and searches for at most five normalized
records, then ingests only available abstracts. It writes a temporary local
index and prints excerpts locally. Keep third-party source text, index
directories, and model files out of public artifacts.

### Review scope

Proposed PR **Day 3 — Abstract-first RAG and verified evidence retrieval**,
base `main`, head `day/03-rag-engine`. See the [Day 3 learning guide](learning/day-03.md)
for the code walkthrough, debugging case, and independent exercise. The
owner should reproduce the offline demo and explain the overlap tradeoff.

The index is intended for a small local corpus in one owning process.
Document ingestion is an explicit operator step. A timed-out native read
can finish in its worker thread after the agent stops accepting results.
The exact-span check establishes source integrity. Factual support and
real semantic retrieval performance require independent validation.

### Owner-approved pre-submission review

The workflow runs lightweight checks and the locked CPU RAG/semantic suite
as separate GitHub Actions jobs. The full job checks its pytest XML report
for zero skips and for both the Chroma persistence and local test-weight
encoding cases. Hugging Face offline flags are set in both jobs.

The replacement tests cover failure on both sides of manifest publication.
A failed vector batch leaves the prior revision active. A failed old-vector
delete leaves the new revision active and the old vectors invisible to
retrieval. The ingest call reports the cleanup failure. Retrying the same
replacement removes the inactive vectors. The local index may retain those
vectors until retry and should remain private.

Pretrained downloads require separate owner approval. Cloud status confirmed
that the restricted allowlist is enforced and excludes `huggingface.co`.
The recorded CONNECT to that exact host was denied before any redirect.
For the narrow HTTPS download path, use `HF_HUB_DISABLE_XET=1` and allow
`huggingface.co` plus the exact file-serving hostname returned by the
pinned safetensors request. Hugging Face can select the storage hostname by
region and protocol. After the hub host has been approved, an authorized
HEAD request without following redirects can identify the additional
hostname without fetching weights. Keep signed redirect URLs private.
The exact redirect host for this Cloud instance is unverified.
See [Hugging Face's proxy and firewall documentation](https://huggingface.co/docs/hub/en/models-downloading#downloading-behind-a-proxy-or-firewall).

Prefix the explicit `hf download` command above with
`HF_HUB_DISABLE_XET=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1` for the narrow
anonymous download path. Retain the pinned revision and file allowlist.
The weights are 90.9 MB plus small config and tokenizer files. Budget
about 200 MB of free cache space for the snapshot and temporary download
headroom, in addition to the measured 1.4 GiB installed environment and
package cache. Run the demo with `HF_HUB_OFFLINE=1` after provisioning.

The pre-submission locked rerun returned exit 0 for sync, Ruff, and pytest
in both profiles. Lightweight pytest reported 111 passed and 28 optional
skips. Full pytest reported 139 passed and zero skips. A separate Python
process reopened the Chroma index, resolved the compass excerpt at
`[0, 54)`, and independently recomputed its matching SHA-256.
The fixture's original labels were preserved. Macro Recall@5 was 2/3,
micro Recall@5 was 4/5, and MRR@5 was 2/3.

### Independent review follow-up

The evidence tool now applies the request's inclusive year bounds before
ranking. Undated sources are excluded if either bound is set. Confirmed
retractions are always excluded and old evidence becomes invalid when
the active source is marked retracted. Unknown retraction status remains
nullable. The source manifest version is 2. Rebuild a legacy index into
a fresh directory by re-ingesting its papers. The prior directory is
preserved and text-derived evidence IDs remain stable. The evidence
tool accepts up to 22,000 serialized characters while retaining its
original decoded query and paper limits. Duplicate, unknown, malformed,
and oversized arguments are rejected.

The locked lightweight rerun reported 117 passed and 34 optional skips.
The full CPU rerun reported 151 passed with zero skips, preserving the
139 reviewed cases. Sync, Ruff, pytest, the Day 1 offline demo and the
synthetic RAG demo all exited 0.

The authorized, anonymous HEAD request for the pinned safetensors file
ended with proxy CONNECT 403 at `huggingface.co`. Cloud reported a current
enforced restricted policy and that hostname was absent from the effective
allowlist. No redirect hostname was reached and no model files were
downloaded. Pretrained evaluation and the dependent OpenAlex semantic
demonstration remain unrun. The existing generated test-weight test passed
with the actual Sentence Transformers library.

The frozen token-hash fixture retained all seven documents, seven chunks
and three cases. Its ranked outputs matched the table above. Macro recall
and MRR at 5 were 2/3, and micro recall at 5 was 4/5. A single local run
spent 1.051 seconds initializing and populating the index and 13.64 ms
across three queries (4.00, 4.65 and 4.99 ms). Query timing includes
embedding and Chroma retrieval and excludes the post-query evidence
verification. This is a small development experiment.

Once the authorized pinned cache is available, run the same evaluation
with its original labels and queries:

```sh
HF_HUB_OFFLINE=1 uv run --locked --offline --extra rag --extra semantic \
  python eval/day03_fixture.py --model-cache .cache/hf
```

The evaluator reports model setup, index build and per-query timings with
ranked evidence IDs. Use the explicit OpenAlex demo above for a separate
free-tier academic abstract run.

### Initial pretrained verification attempt, 2026-12-03

PR #4 and remote branch `day/03-rag-engine` resolved to
`46c9a8ab7f5563a2f852cb461b49a70a6472aefe`. A separate checkout kept the
existing workspace checkout intact.

Cloud reported the restricted policy enforced with `huggingface.co` and
`api.openalex.org` allowed. An anonymous HEAD for the pinned
`model.safetensors` returned HTTP 302 at `huggingface.co`. A HEAD to the
redirect target failed during proxy CONNECT with 403 Forbidden. The exact
hostname is `us.aws.cdn.hf.co`. No weights were transferred. The offline
demo with an empty `.cache/hf` exited 1 at model loading. The pretrained
inference, semantic comparison, and abstract retrieval demo remain pending
until the file host is allowed. The existing OpenAlex free-quota preflight
passed using only the free `/rate-limit` endpoint. No works search ran.

```sh
uv sync --locked --extra rag --extra semantic
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
uv run --locked --offline --extra rag --extra semantic ruff check .
uv run --locked --offline --extra rag --extra semantic pytest -q -rs
uv run --locked --offline --extra rag --extra semantic python eval/day03_fixture.py
```

Sync, Ruff, pytest and the token-hash fixture exited 0. Pytest reported
151 passed, zero skips, in 12.79 seconds. The baseline reproduced the
recorded rankings over seven documents, seven chunks, and three queries.
Macro Recall@5 and MRR@5 were 2/3, and micro Recall@5 was 4/5.

After access is granted, repeat the HEAD probe before downloading. Use
the pinned download command above with `HF_HUB_DISABLE_XET=1` and
`HF_HUB_DISABLE_IMPLICIT_TOKEN=1`, with the two offline flags unset for
the download. After provisioning, restore both offline flags and run
the two demos above. Then run the same fixture with
`--model-cache .cache/hf` to measure the pretrained comparison against
the frozen labels.

### Completed pretrained verification, 2026-12-03

Verification used PR #4 source commit `46c9a8ab7f5563a2f852cb461b49a70a6472aefe`.
After the allowlist update, anonymous HEAD succeeded with HTTP 302 at
`huggingface.co` and HTTP 200 at `us.aws.cdn.hf.co`. The pinned download
command above exited 0 with Xet and implicit tokens disabled. The
90,868,376-byte model file had SHA-256
`53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db`.

With both offline flags enabled and Python socket connections and DNS
blocked, MiniLM loaded on CPU from the pinned local cache and encoded
three texts. All vectors had 384 finite components. Their L2 norms were
1.000000060, 1.000000026, and 1.000000058. The synthetic MiniLM demo
exited 0 and verified all three evidence spans.

The fixture commands above ran sequentially in fresh processes. The
original seven documents, seven chunks, three queries and exact
relevance labels were used for both embedders. Parentheses show
relevant hits over labels, reciprocal rank, and query time in ms.

| Query | Token hash top 5 (hits, RR, ms) | Pretrained MiniLM top 5 (hits, RR, ms) |
|---|---|---|
| `amber compass observatory` | compass, lantern, piano, clock, kite (2/2, 1, 1.83) | compass, lantern, clock, kite, train (2/2, 1, 10.22) |
| `midnight clock train` | clock, train, piano, lantern, kite (2/2, 1, 1.47) | train, clock, compass, piano, lantern (2/2, 1, 9.80) |
| `fruit trees` | clock, train, lantern, piano, kite (0/1, 0, 1.56) | orchard, kite, clock, lantern, compass (1/1, 1, 10.96) |

| Embedder | Macro Recall@5 | Micro Recall@5 | MRR@5 | Setup (s) | Index build (s) | Total query time (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Token hash | 0.6667 | 0.8000 | 0.6667 | 0.000001 | 0.528 | 4.87 |
| MiniLM | 1.0000 | 1.0000 | 1.0000 | 3.688226 | 0.786 | 30.97 |

Each run verified its returned fixture evidence. Query timing covers
embedding and Chroma retrieval and excludes evidence verification.
These are single-run CPU timings on a small synthetic development set.

The explicit live OpenAlex command above passed the adapter's free-quota
gate and returned 5 normalized records, yielding 4 indexed abstracts and
5 chunks. The model ran locally. The demo exited 0 and the following abstract spans
passed both built-in evidence validation and a separate recomputation
of the source slice, source and excerpt SHA-256, and document, chunk
and evidence IDs. Offsets are half-open Unicode code point ranges.

| Rank | Work | Offsets | Evidence ID | Source SHA-256 | Excerpt SHA-256 |
|---:|---|---|---|---|---|
| 1 | [W1660390307](https://openalex.org/W1660390307) | `[0, 718)` | `evidence:619497866a381dac38a4c020e42843aba164baa78f113152742e6ebbfac737f8` | `c26b0802ee4a2a956ae51203e9cf81a7a60e9246e6dcb04959bce5dc91801803` | `c26b0802ee4a2a956ae51203e9cf81a7a60e9246e6dcb04959bce5dc91801803` |
| 2 | [W4213009331](https://openalex.org/W4213009331) | `[0, 974)` | `evidence:9502452ff8f2cd491c8c5f4da60048259f813f1ede645a2c7dba89e49886b680` | `ea9402337b2d49876f6d27aee57283fa15ef47938eb5497037697490bbaeaaad` | `ea9402337b2d49876f6d27aee57283fa15ef47938eb5497037697490bbaeaaad` |
| 3 | [W1532325895](https://openalex.org/W1532325895) | `[0, 974)` | `evidence:e01cc18310c5805e0e81844ca11e6bc09eea82b4884895db789386fa246399bf` | `ea9402337b2d49876f6d27aee57283fa15ef47938eb5497037697490bbaeaaad` | `ea9402337b2d49876f6d27aee57283fa15ef47938eb5497037697490bbaeaaad` |

The OpenAlex run verified abstract retrieval and evidence integrity.
Ranks 2 and 3 had identical abstract text under distinct OpenAlex work IDs.
The run used abstracts and included no academic relevance judgments. No paid API calls
were made. Local full-profile Ruff and pytest exited 0 with 151 tests
passed, zero skips, in 7.45 seconds.

## Day 4 local MCP integration, 2026-12-04

Remote `main` and the clean checkout matched
`97b05527a06faa58b5969e1df967ce47a72a7187`. Before editing, locked lightweight
pytest exited 0 with 117 passed and 34 skipped. Locked CPU `rag` plus
`semantic` pytest exited 0 with 151 passed and zero skips.

### Verification commands

Use Python 3.12 and uv from the repository root. The Linux verification used
Python 3.12.14, uv 0.13.9, and Torch 2.10.0+cpu. Run each profile's sync
before its offline commands. The lightweight profile intentionally skips the
MCP test module when the optional dependency is absent.

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q

uv sync --locked --extra rag --extra semantic --extra mcp
uv run --locked --offline --extra rag --extra semantic --extra mcp ruff check .
uv run --locked --offline --extra rag --extra semantic --extra mcp pytest -q --junitxml=/tmp/researchpilot-day04-tests.xml
uv run --locked --offline --extra rag --extra semantic --extra mcp python -m researchpilot.cli
uv run --locked --offline --extra rag --extra semantic --extra mcp python -m researchpilot.rag_demo
uv run --locked --offline --extra rag --extra semantic --extra mcp python -m researchpilot.mcp_integration.demo
uv run --locked --offline --extra rag --extra semantic --extra mcp python -m researchpilot.mcp_integration.demo --agent
```

All commands exited 0. Lightweight pytest reported 117 passed and 35 skipped.
The full suite reported 170 passed and zero skips, including 19 Day 4 cases.
Day 1 completed with two model calls and one tool call. Day 3 validated three
synthetic evidence spans from seven documents and seven chunks using the
token-hash embedder. Day 4 completed with three fake model calls and two
MCP tool calls, returning `Synthetic record fixture-2 (2024).` GitHub Actions
now installs MCP in the complete CPU profile and requires zero skips.
The pre-submission rerun preserved those counts and exit codes.

### Observed protocol trace

Both `mcp` and `mcp-types` were 2.3.0. The child advertised `tools`. Auto mode
negotiated `2026-07-28`, and the explicit legacy test negotiated `2025-11-25`.
Timings below are milliseconds from one locked protocol demo. Correlation IDs
restart for each connection.

| Process | ID | Wire method | Approved tool | Status | ms |
|---|---:|---|---|---|---:|
| Fixture | 1 | `server/discover` | | OK | 560.74 |
| Fixture | 2 | `tools/list` | | OK | 1.62 |
| Fixture | 3 | `tools/call` | `search_papers` | OK, 2 synthetic records | 1.93 |
| Fixture | 4 | `tools/call` | `get_paper` | OK, `fixture-1` | 1.57 |
| Negative probe | 3 | `tools/call` | | Unknown tool rejected | 1.71 |
| Negative probe | 4 | `tools/call` | `search_papers` | Malformed arguments rejected | 1.05 |
| Negative probe | 5 | `tools/call` | `get_paper` | Missing fixture returned tool error | 1.47 |
| Academic preflight | 1 | `server/discover` | | Connection closed, no key forwarded | 702.47 |

Fixture and negative-probe stdio contexts closed after 739.14 ms and 649.58 ms
respectively. Subprocess tests independently asserted process return codes and
stream cleanup, including after external cancellation and an unexpected
server exit. A mock backend confirmed the quota check and successful cache
reuse with actual stdio framing. No real model or OpenAlex requests ran.
The agent demo exercises the existing function-call loop with `FakeModel`.
No external MCP host was connected.

### Pre-submission review

The review compared the branch history and lock with the verified baseline.
It found no baseline package version changes or removals. Both MCP packages
report MIT in their installed license files and require Python 3.10 or later
in their PyPI metadata. The checked-in SDK versions were tested together
under Python 3.12.14.

Run the following to reproduce the legacy and cancellation evidence against
real child processes. The suite exited 0 with 19 passing cases.

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp pytest -q -s tests/test_day04.py
```

In the explicit legacy run, `initialize` ID 1 negotiated `2025-11-25`
(524.37 ms), followed by an SDK-queued `notifications/initialized` and a
successful `tools/list` ID 2 (1.63 ms). The request timeout run queued
`notifications/cancelled` for `tools/call` ID 3 at 300.90 ms. The child
observed handler cancellation while the stdio connection was still open.
The adapter reported a local timeout at 301.16 ms. External task cancellation
also queued a cancellation for ID 3, propagated Python cancellation and
closed the stdio context. Tests independently verified child return codes
and pipe closure after normal exit, startup timeout, request timeout,
external cancellation, and unexpected exit.

Methods and response statuses come from SDK stdio stream observations.
A queued notification is an outgoing SDK stream observation. The timeout
test separately confirms its effect in the child. `connect`, `invoke`,
`stdio context_closed`, and model and registry traces are application events.

### Owner review

Pull request title **Day 4 — Read-only MCP server and agent client integration**.
Base `main`, head `day/04-mcp-integration`. The change adds the optional SDK,
a subprocess client and server, typed contract validation, an offline protocol
and fake-agent demo, and a complete CPU CI gate. Review [the architecture](ARCHITECTURE.md)
for remaining trust assumptions and [the learning note](learning/day-04.md)
for the standalone commands and exercise. Reproduce the offline protocol demo
and explain the schema-validation tradeoff before approving the next day.

### Independent review fixes

Use `registry_for(provider, provider.mode, evidence=store)` while the MCP
provider is connected. Pass a local `EvidenceBackend` whose corpus matches
the provider mode. Index creation and ingestion belong to the host. The
child exposes only `search_papers` and `get_paper`. It rejects evidence
retrieval calls. The adapter accepts academic aliases from the original
`AcademicProvider` call path and sends canonical IDs over stdio.

The combined regression uses a real stdio child with mocked OpenAlex HTTP
and a local Chroma abstract index with the token-hash embedder. It performs
search, canonical lookup and local retrieval in one scoped registry and
checks that retrieval emits no MCP calls.

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp pytest -q tests/test_day04.py -k host_registry_combines
```

Search accepts a maximum-length escaped Unicode query up to the new raw
JSON cap of 3,300 characters. The decoded 250-character cap and strict
validation remain in force. See the verification commands above for the
two full profiles and four offline demos.

The review-fix rerun exited 0 in both locked profiles and both Ruff runs.
Lightweight pytest reported 126 passed and 35 skipped. Full CPU/RAG/semantic/MCP
pytest reported 182 passed with zero skips. All four offline demos exited 0.

## Day 5 bounded LangGraph workflow, 2026-12-04

Verified remote `main` and the new branch base at
`f3429dbc49c4c8036c2a444c77c7fcf55d8f13b4`. Before editing, locked lightweight
pytest exited 0 with 126 passed and 35 skipped. The complete Day 4 profile
exited 0 with 182 passed and no skips.

### Verification

Python 3.12.14 resolved LangGraph 1.2.25 alongside MCP 2.3.0, Chroma 1.5.9,
Pydantic 2.14.4 and Torch 2.10.0+cpu. Full install added 16 locked packages
and preserved every baseline version. The official guide URL returned HTTP
403 from the development environment. The package metadata, installed source
and upstream StateGraph source established compatibility, and the full tests
executed the package successfully.

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q

uv sync --locked --extra rag --extra semantic --extra mcp --extra graph
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph ruff check .
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph pytest -q --junitxml=/tmp/graph-tests.xml
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph pytest -q tests/test_day05.py
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.cli
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.rag_demo
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.mcp_integration.demo
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.mcp_integration.demo --agent
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.research_demo normal
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.research_demo research
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph python -m researchpilot.research_demo partial
```

All commands exited 0. Lightweight pytest reported 126 passed and 36 skipped.
Full pytest reported 212 passed and no skips. The graph suite had 30 passed.
The GitHub Actions XML gate ran locally and exited 0. It retains the Day 3
and Day 4 integration checks and requires the real stdio plus Chroma graph
test. The workflow requires a push for hosted execution. No external
academic or paid model calls and no pretrained weights were used.

### Observed offline workflow

| Scenario | Verifier trace | Model calls | Tool calls | Additional searches | Report |
|---|---|---:|---:|---:|---|
| normal | sufficient | 3 | 2 | 0 | complete, q1 and q2 covered |
| research | research_again, sufficient | 6 | 4 | 1 | complete, q1 and q2 covered |
| partial | research_again, research_again, search_limit | 7 | 4 | 2 | partial, q2 missing |

The research run selected remote `search_papers` and local
`retrieve_evidence` twice, first for sparse and then for dense. The partial
run issued one retrieval and three searches. Its verified source was
`fixture-1`, evidence
`evidence:ae98957cafa4b64259d538c8f948d3452294dc61c6af9008c8b176bb7cd90ec3`.
The complete reports also included `fixture-2`, evidence
`evidence:0ffd27e959f28b1a6c18e4028c6d10612021a25fdf75653300fb7f17a519ee4e`.
All findings used explicitly scripted semantic assessment over original
synthetic abstracts. The separate source checks establish excerpt integrity.

### Review scope

Proposed pull request **Day 5 — Bounded LangGraph research workflow and verified reporting**.
Base `main`, head `day/05-langgraph-workflow`. Reproduce a demo and explain
the distinction between an absolute attempt budget and a graph recursion
limit before approving the next day.
[Graph diagram and exercise](learning/day-05.md) · [Runtime boundaries](ARCHITECTURE.md#day-5-bounded-research-workflow)

### Pre-submission review

The cumulative cap now reserves an ID before an index write. Removing a
retracted source from the active set cannot free a slot for a different
source. Tests check the 20-candidate and 8-source ceilings, failed planner
and assessor attempts, and actual MCP child reaping after normal completion,
provider failure, timeout, recursion exhaustion and external cancellation.
The full XML gate now also requires the real stdio partial-report path.
Duplicate positive assessments cannot overwrite a recorded contradiction.
A regression deadline uses a one-second allowance so cold graph startup
does not race the test's model attempt.

The pre-submission locked suites exited 0 with 126 passed and 36 skipped
in lightweight and 221 passed with zero skips in full. Targeted Day 5
pytest exited 0 with 39 passed. All seven offline demos exited 0.

| Graph case | Candidate / reserved source count | Graph wall time (ms) | Tool outcomes |
|---|---:|---:|---|
| normal | 2 / 2 | 60.92 | search ok, retrieval ok |
| research | 2 / 2 | 70.49 | search ok, retrieval ok, search ok, retrieval ok |
| partial | 1 / 1 | 58.99 | search ok, retrieval ok, search ok, search ok |

Graph times exclude MCP startup and store preparation. Successful tool
execution can return no matches, as happened in the two partial retries.
Review compared locked package versions and sources with Day 4 and found
no changes to existing entries. The commit and diff review found no
credential-pattern matches and no committed caches, databases or models.

### Independent review fixes

A canonical academic MCP get bypasses cached singleton results. Confirmed
retraction returns a content-free result bound to the singleton ID.
Ordinary lookup failure on a selected source records freshness unverified.
Either outcome quarantines the source for the run, even if a later cached
search still returns its old abstract. The graph removes the affected spans
and references and downgrades dependent claims. The budget reservation and
physical index snapshot are retained. There is no scheduled or implicit
remote refresh.

The text report now includes assessment provenance, evidence associations,
reference identifiers and access labels, missing objectives, source issues,
limitations and usage. The renderer only lists references backed by the
validated ledger.

The locked lightweight rerun exited 0 with 126 passing and 36 skipped.
The full CPU/RAG/semantic/MCP/graph rerun exited 0 with 225 passing and
zero skipped. Both Ruff checks, the CI XML gate and all seven offline demos
exited 0. The existing stdio and Chroma tests remain in the gate along with
both the confirmed-retraction and failed-lookup regressions. The mocked
server test seeds a singleton cache, switches provider state before the
explicit lookup and checks child exit and closed pipes.

```sh
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph \
  pytest -q tests/test_day04.py -k 'source_retraction_invalidation or source_refresh_failure or retraction_status'
```

## Day 6 verified local application, 2026-12-04

Remote `main` matched `63a4e6cf39867b873689eb6f692042bba46cd7e9`.
The [post-merge Offline checks workflow](https://github.com/sprAyyyyy/ResearchPilot/actions/runs/47424501745)
completed successfully before implementation. The dedicated local branch is
`day/06-product-interface`. The baseline lightweight and complete profiles
exited 0 with 126 passed / 36 skipped and 225 passed / zero skipped respectively.

### Locked verification

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false
export STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q --junitxml=/tmp/researchpilot-light.xml

uv sync --locked --extra rag --extra semantic --extra mcp --extra graph --extra app
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app ruff check .
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  pytest -q --junitxml=/tmp/researchpilot-full.xml
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  pytest -q tests/test_day06.py
```

Both locked installs and Ruff invocations exited 0. Lightweight pytest
exited 0 with 126 passed and 37 dependency skips, including the application
module. Full pytest exited 0 with 260 passed and zero skips, including
all 225 baseline cases and 35 Day 6 cases. The CI XML gate, extracted from
`.github/workflows/ci.yml` and run against the full XML, exited 0. The
full locked profile uses Python 3.12.14 and all 135 baseline locked
package name/version/source entries remain present. Package metadata and
the executed integration establish compatibility for FastAPI 0.165.1,
Uvicorn 0.55.0 and Streamlit 1.68.0 with HTTPX 0.28.1, Pydantic 2.14.4,
MCP 2.3.0, LangGraph 1.2.25 and ChromaDB 1.5.9.

All seven existing offline demos exited 0 with the locked full profile.
The command prefix is
`uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app python -m`
followed by:

- `researchpilot.cli`
- `researchpilot.rag_demo`
- `researchpilot.mcp_integration.demo`
- `researchpilot.mcp_integration.demo --agent`
- `researchpilot.research_demo normal`
- `researchpilot.research_demo research`
- `researchpilot.research_demo partial`

### Local application evidence

Reproduce with the two commands in the [README](../README.md#local-researchpilot-demo).
The managed host reserves port 8000. Verification used loopback backend
port 18000 and Streamlit port 8501 with `RESEARCHPILOT_API_PORT=18000`.
Health and Swagger returned HTTP 200. Whitespace-only question input
returned HTTP 422. The localhost concurrency test returned HTTP 429
for a second request and verified real MCP child reaping after the
first client disconnected. Injected startup failure returned an HTTP
200 failed research result with zero graph attempts. A graph timeout
returned a failed report and tests confirmed child and store cleanup.

| Scenario | HTTP / report | Termination | Candidates / selected | Model / tool / retry counts | Graph ms | Service ms |
|---|---|---|---|---|---:|---:|
| normal | 200 / complete | sufficient | 2 / 2 | 3 / 2 / 0 | 50.68 | 772.01 |
| research | 200 / complete | sufficient | 2 / 2 | 6 / 4 / 1 | 61.78 | 722.80 |
| partial | 200 / partial | search_limit | 1 / 1 | 7 / 4 / 2 | 54.95 | 749.50 |

In the measured normal trace, MCP discovery succeeded, `search_papers`
ran over stdio and `retrieve_evidence` ran locally. The graph reported
`verifier: sufficient` and `report_composer: complete`. The MCP connection
recorded `stdio: context_closed`. The independent process-handle tests
asserted exit status and stream closure. The browser verification launched
Chromium headless through Playwright. It displayed offline Swagger, complete
and partial results, the evidence tab and validation feedback. Browser
actions downloaded both formats, and the JSON and Markdown matched the
accepted ledger. The observed browser traffic stayed on loopback.
No live academic requests, paid model calls, or pretrained weights were used.

The local app retains 16 reports per process until overwritten or restart.
The graph deadline excludes startup and cleanup. Local evidence is an
as-of-run snapshot. Scripted assessment illustrates semantics and carries
no scientific-validation guarantee. The localhost app assumes a trusted
single user and has no production security or durable data layer.

Proposed pull request title **Day 6 — Verified research reports and local FastAPI/Streamlit application**.
Reproduce the UI and trace an evidence span through the exported report before
reviewing the next milestone. [Lesson and exercise](learning/day-06.md)

### Owner-approved pre-submission review

The review started from local commit
`c9fcf1db5470b09163d01cd02f4c2b121e742917`. The report boundary now checks the
reference title against the active source manifest, in addition to matching
the evidence ID, year, DOI, URL, and access level. A regression case rejects a
fabricated title. A 404 during UI download now explains that the run is no
longer stored. The UI tests cover this path and preserve the real localhost
integration. Normal completion, validation rejection, timeout, cancellation,
and disconnect retain the worker-join, MCP teardown, and store cleanup order.
A native call already in progress can delay the service response and cleanup
past the graph deadline.

The reviewed revision keeps all 260 full-profile tests. Both locked installs,
both Ruff checks, both pytest profiles, targeted Day 6 pytest, the XML gate,
and all seven offline demos exited 0. Lightweight pytest reported 126 passed
and 37 dependency skips. The full profile reported 260 passed with zero
skips, including 35 Day 6 cases.

The Chromium replay used loopback ports 18001 and 8502. It rendered Swagger
OpenAPI 3.1, displayed both report states and validation feedback, and
downloaded and compared the sample exports. Browser HTTP requests stayed
on loopback. [Actual demonstration captures and exports](demo/day-06/)

### Independent review follow-up for PR #7

The owned index executor serializes native operations. On cancellation, the
service joins it from another thread and shields the join until it finishes.
This keeps the API event loop available and preserves cancellation after the
worker exits. MCP teardown, Chroma close and temp-directory removal precede
admission release. Cleanup can run beyond the graph deadline.

The new localhost test holds a worker with synchronization events, disconnects
its HTTP client, and observes the executor enter shutdown. It cancels the owning
task again while the worker is held, verifies health returns 200 and a second
submission returns 429, then confirms that the worker can still query its
Chroma index. After release the test verifies that the worker and MCP child
have exited, Chroma has closed, the temp directory is gone, and a later
submission returns 200. The full CI XML gate requires this test.

At publication the service checks integer usage against its configured caps
and the graph's hard re-search cap. Candidate and selected-source counters
must respect graph and request bounds. Report references and distinct evidence
sources must fit within reserved selection slots, including when a source has
been invalidated. Graph and service timings must be finite and nonnegative,
and the service elapsed time must cover the graph elapsed time. Invalid
results return a sanitized 500 and neither report export can read them.

Re-running the locked commands above exited 0 in both profiles, including
both Ruff checks. Lightweight pytest had 126 passed and 37 skipped. Full
CPU pytest had 279 passed and zero skipped. Day 6 targeted pytest had 54
passed and zero skipped. The local XML gate, all seven offline demos,
the localhost and Streamlit integration tests, and the Chromium loopback
smoke exited 0. Existing browser captures and sample exports are unchanged.

## Day 7A

Branch `day/07-mvp-release` starts from `a802c432135de5cd550b52122b3b0a1cf273c593`.
Both locked baseline profiles passed, including 279 full tests with zero skips.
Use the same profile flags above for regressions and the seven demos. Run
`python eval/run_dev.py --run-id <unique-id>` in the full locked environment
from a clean checkout. See [the evaluation report](../eval/REPORT.md) for
results and [the release gates](RELEASE_GATE.md) for the unexecuted Day 7B plan.
The operator uses the same durable authorization journal across invocations.
See [the operator procedure](RELEASE_GATE.md#operator-workflow-after-approval).

### Local verification, 2026-12-04 Pacific time

Tested code and evaluation freeze:
`cd591bbb3481cb5d2e86847f2b77ad92e35396d9`.

| Check | Result | Exit |
|---|---|---:|
| Locked lightweight sync and Ruff | Passed | 0 each |
| Locked lightweight pytest | 144 passed, 42 skipped | 0 |
| Locked full CPU/RAG/semantic/MCP/graph/app sync and Ruff | Passed | 0 each |
| Locked full pytest | 303 passed, 0 skipped | 0 |
| Local CI XML gate | Required case names present and zero skipped | 0 |
| Focused Day 6 app smoke, API/exports and Streamlit HTTP | 2 passed | 0 |
| Focused Day 7 academic integration | 1 passed | 0 |
| Seven offline demos | Passed | 0 each |
| Development replay, `day07a-final` | Five replay cases, fifteen provisional rows retained | 0 |

The initial Day 7 regression found an HTTP status mismatch for academic mode
on the default app. The default route retains its legacy HTTP 422 and error
body. The UI reads an explicit reason header when academic execution is
disabled. An initial local invocation of the XML gate selected the wrong
heredoc marker. Running the exact workflow script on the generated XML
passed. The focused academic test uses mock model and OpenAlex HTTP,
actual stdio MCP and LangGraph, and local token-hash embeddings with Chroma.
The full suite separately checks the production MiniLM loader using locally
generated test weights. The pinned pretrained cache was unavailable in the
checked Day 7A locations.

To reproduce the final locked check with Python 3.12 and uv 0.13.9:

```sh
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
uv sync --locked
uv run --locked --offline ruff check .
uv run --locked --offline pytest -q

export RUNNER_TEMP="$(mktemp -d)"
uv sync --locked --extra rag --extra semantic --extra mcp --extra graph --extra app
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app ruff check .
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  pytest -q --junitxml="$RUNNER_TEMP/rag-tests.xml"
python - <<'PY'
from pathlib import Path
from textwrap import dedent

lines = Path(".github/workflows/ci.yml").read_text().splitlines()
start = next(i for i, line in enumerate(lines) if line.strip() == "python - <<'PYTHON'") + 1
end = next(i for i in range(start, len(lines)) if lines[i].strip() == "PYTHON")
exec(compile(dedent(chr(10).join(lines[start:end])), "CI XML gate", "exec"))
PY
uv run --locked --offline --extra rag --extra semantic --extra mcp --extra graph --extra app \
  python eval/run_dev.py --run-id reproduced-synthetic
```

### Owner review verification

On code revision `327e84e9b8c11ef28ba82e2fea716df5087e15e7`, both locked
syncs and Ruff passed. The lightweight run passed 147 tests with 44
skipped. The full run passed all 308 tests with zero skips. The CI XML
gate, all seven demos, two Day 6 application smoke tests, the mocked Day 7
academic integration and the development replay exited 0. The exact
free-quota boundary is calculated with decimal arithmetic. A focused
regression caught binary floating-point rounding at $0.036 before the fix.

The [tracked evaluation bundle](../eval/artifacts/day07a-review/) carries the
verified frozen corpus and full case accounting. The [operator workflow](RELEASE_GATE.md#operator-workflow-after-approval) remains conditional on
project pricing, verified input-token limits, access, cache provisioning
and live authorization.

### Independent review follow-up

See the [updated evaluation protocol](../eval/PROTOCOL.md) and
[provider token-count verification](RELEASE_GATE.md#provider-token-count-verification).
Historical evaluation outputs and gold labels are preserved. The manifest
file-integrity hash for the registry reflects its error-handling change;
the synthetic paper and abstract definitions are identical.

The final local run used clean code revision
`e16273fb9eba2157704559c1de01ed966afa909d`. The lightweight profile
passed 148 tests with 51 skipped. The full profile passed 324 tests with
zero skips. Both Ruff checks, both locked syncs, the XML gate, all seven
offline demos, the two Day 6 app smoke tests, nine academic integration tests,
sixteen focused review tests and the frozen replay exited 0. The corrected
cancellation regression cancels the owning service task during the mocked
HTTP request and checks both the persisted attempt and run outcomes.

## Day 7B live validation preparation

Cloud reports the published version active with restricted egress and both
domain-scoped secret bindings present. The HTTPS proxy and readable CA
bundle construct the academic HTTPX client offline. Local proxy and mocked
HTTP checks exercise the configuration. The pinned pretrained MiniLM cache
is missing in the checked locations. The [release gate](RELEASE_GATE.md)
contains conditional cache, preflight, execution and scientific review
procedures. Project rates and the input billing bound remain pending. The
one-shot CLI blocks research before creating output or dispatching a run.

### Authorized preflight follow-up

The [preflight report](demo/day-07b/PREFLIGHT.md) supersedes the earlier
cache and connectivity observations above. Both read-only API calls
returned HTTP 200. OpenAlex quota covered two runs at check time, and the
approved MiniLM revision passed offline CPU inference and local Chroma
retrieval. The cache stays outside the checkout and ordinary CI. The model
metadata result leaves project billing, the billed-input bound and actual
generation access unresolved. The CLI remains disabled for live research.

### Controlled experimental authorization

The new one-shot operator workflow defaults to unverified billing.
Experimental operation requires dated owner acceptance, explicit Standard
global estimates, confirmed credit and monthly key limit, and separate
approval for the specific run ordinal. The owner has accepted the planning
risk and authorized offline engineering only. See the
[future operator procedure](RELEASE_GATE.md#operator-workflow-after-approval).
The existing pinned MiniLM weight matched its recorded hash locally.
API connectivity checks were not repeated. Keep the release gate blocked
until actual generation approval, live model validation and scientific review.

Offline verification passed in both locked profiles. Lightweight had 169
passed and 54 skipped. Full CPU had 350 passed and zero skips. The unchanged
CI XML gate passed, and XML comparison confirmed all 327 baseline cases
passed again. The seven demonstrations, two application smokes, eleven
mocked academic integration cases and the offline pretrained cache check
all exited 0.

### Day 7C offline investigation

The [Run 1 postmortem](demo/day-07b/RUN1_POSTMORTEM.md) separates the
observed rejection from plausible argument-level causes. Exact rejected
arguments were not retained. The investigator now receives current
eligible indexed IDs and the tool schema uses the effective selection
limit. Controlled execution still stops on invalid arguments. Provider
boundary accounting distinguishes OpenAlex HTTP attempts from MCP dispatches
and cache hits. The frozen synthetic definitions and cases are unchanged.
The manifest refreshes the tracked tool implementation hash.

Keep the original journal and reports private and immutable. A future live
run requires separately reviewed recovery and authorization after provider
billing reconciliation.

### Day 7D controlled recovery preparation

Dashboard evidence is aggregate-consistent with the original failed run.
The original artifact hashes and suspended journal were verified in
read-only mode. The screenshot values and prices support a cache-adjusted
estimate. Exact request-level billing remains unverified.

`application/recovery.py` admits a single fixed incident through the
reviewed operator entry point, using the original authoritative journal.
It checks the original billing and attempt rows, the failed and suspended
state, current pricing/quota attestations, and the fixed research settings.
It archives the exact original database with read-only permissions before
committing the recovery admission. Historical records stay unchanged.
Offline tests use synthetic journals and mocked HTTP. See the
[conditional operator workflow](RELEASE_GATE.md#future-run-1b-operator-workflow).

The locked lightweight profile passed 189 tests with 55 skips. The locked
full profile passed 375 tests with zero skips. Both Ruff checks and the CI
XML gate passed. The full XML retained all 363 baseline cases and added
12 passing cases. The focused recovery and experimental integration
command passed 14 cases.

### Day 7E evidence-first preparation

The [evidence-first design](demo/day-07e/EVIDENCE_FIRST_DESIGN.md) records
the two observed live outcomes, phased retrieval and finalization, and
the offline verification route. The
[scientific validation protocol](demo/day-07e/SCIENTIFIC_VALIDATION_PROTOCOL.md)
defines independent adjudication, a blind question and a proposed future
grant. No new grant or live run is authorized by this work.

#### PR #13 independent review remediation

The evidence-first graph selects a bounded, deterministic context from the
current ledger at gap assessment and synthesis. Final verification uses
the same revalidated snapshot as synthesis. The constructed multi-window
test demonstrates the former omission and the corrected retention of
later relevant and earlier conflicting excerpts. Fatal host retrieval
errors stop the workflow. Ordinary backend failures stop the current
batch and keep valid evidence available to the existing bounded gap policy.
See the [design and verification details](demo/day-07e/EVIDENCE_FIRST_DESIGN.md#independent-review-remediation).

### Day 7F-A prospective authorization

Review the [design and future operator commands](demo/day-07f/EXPERIMENT_AUTHORIZATION.md).
The implementation appends prospective records to synthetic copies of the
historical shape for regression testing. The private authoritative journal and
archived Run 1 snapshot are unchanged. Freeze the reviewed execution revision,
obtain separate provisioning approval, then obtain fresh per-run attestations
and generation approval for each slot. The independent reviewer supplies C
after the freeze.

### Day 7H scientific discovery

Review the [diagnosis, design and constructed comparison](demo/day-07h/SCIENTIFIC_DISCOVERY_DESIGN.md).
Reproduce it with the full locked profile and `pytest -q tests/test_day07h.py`.
Set `RESEARCHPILOT_TEST_MINILM_CACHE` to the validated existing CPU cache to
exercise the separate pretrained smoke. The preserved Experiment A result
is partial with an appropriate abstention. Existing revision-bound grants
supply no generation approval for this revision.

#### Day 7H independent review remediation

The revised graph retains the full request as a required objective through
synthesis and semantic verification. It no longer gates origin support on
first-person wording. The hosted production path stays frozen. Each offline
OpenAlex instance uses one fixed strategy, and public search pricing does not
establish live account or quota compatibility.
[Remediation and regression details](demo/day-07h/SCIENTIFIC_DISCOVERY_DESIGN.md)

### Day 7J offline rank preservation

Review the [policy, validation, and replay results](demo/day-07j/RANK_PRESERVATION.md).
Run the locked full profile with `pytest -q tests/test_day07h.py` to exercise
the graph regressions. The authoritative journal and archive were unavailable
in the approved environment. Keep the replay inputs and evaluator outputs
private.

### Day 7K-A local full-text evidence

Use the locked full profile and
`RESEARCHPILOT_REQUIRE_LOCAL_PDF=1 pytest -q -s tests/test_day07k.py`
with the locally available Poppler and prlimit tools. The full-text store
requires a fresh directory. Review the
[design and offline comparison](demo/day-07k/FULL_TEXT_EVIDENCE_DESIGN.md)
and the [proposed preflight](demo/day-07k/ACQUISITION_PREFLIGHT_PROTOCOL.md).
The graph and application remain abstract-only.

### Day 7K-C offline mixed evidence

Run the locked full profile with
`RESEARCHPILOT_REQUIRE_LOCAL_PDF=1 pytest -q -s tests/test_day07k.py`.
The fixture runner uses actual local Poppler, in-memory scripted adapters,
FakeEmbedding and an owned temporary Chroma index. Review the
[mixed-evidence design and comparison](demo/day-07k/MIXED_EVIDENCE_GRAPH.md).
No production entry point activates this feature.

### Day 7M-1 prospective authorization

Review the [v2 epoch and scientific gates](demo/day-07m/PROSPECTIVE_EPOCH.md).
Reproduce `pytest -q tests/test_day07m_epoch.py tests/test_day07f.py` with the
locked full profile in an isolated network namespace. Keep the production
epoch absent pending independent review and separate owner approval.

### Day 7M-2 controlled academic mixed evidence

Reproduce the comparison in the locked full profile with
`pytest -q -s tests/test_day04.py -k controlled_academic_mixed` inside the
isolated network namespace. See the [workflow and parser readiness record](demo/day-07m/ACADEMIC_MIXED_EVIDENCE.md).
The CLI's real mixed-evidence run remains blocked before reservation.

### Day 7M-3B reviewer handoff

Based on merged PR #20 at `d519226017b026eb3fcda5d4ab76bfd56139dc37`.
Checkpoint A is `5ad7918b391ff7326cd712a7a3771000aa094c06`. On the baseline,
the live-provider regression reached the stdio launch hook and the export
regression found the synthetic private accounting path in run JSON. The
remediation binds the mixed-evidence provider to the fixed fictional child
and keeps the path in the private journal preflight. Existing audit
reconciliation, review and publication checks passed.

The candidate uses the same PDF extraction and evidence contracts through
the authorized fictional graph path. Reproduce the explicit same-launch
checks, inspect the precise deployment prerequisites and verify the CLI
readiness blocker before considering production authorization.
[Readiness record and C01–C20 results](demo/day-07m/PDF_WORKER_READINESS.md)

Offline results. Ruff and the original CI XML gate passed. The lightweight
profile passed 240 tests with 126 skips. The full CPU profile passed 524 with
zero skips, including actual Poppler. All 523 merged-baseline test IDs were
retained, with one additional live-provider rejection case. The explicit
WSL2 isolation suite passed 28 cases with zero skips.

The matched fictional baseline and candidate both completed the sufficient
abstract scenario. For the missing method detail the abstract-only arm
remained partial with three unresolved objectives, and the isolated mixed
arm completed with a page 2 citation. For the unsupported priority both arms
were partial at the search limit with one unresolved objective and zero
supported findings. Those runs used mock model and paper HTTP only.

### Day 7M-3D lifecycle remediation

The late-spawn finding reproduced on checkpoint B. The caller returned
before the event-gated launcher completed, and no stop operation was
recorded. The amended lifecycle preserves the per-user ownership lease and
durable unit identity before dispatch. An exceptional unresolved operation
blocks new acquisition and parser units and prevents publication.
[Ownership, acquisition and acceptance](demo/day-07m/PDF_WORKER_READINESS.md#day-7m-3d-lifecycle-and-target-host-acceptance)

The refresh investigation ran both singleton refresh variants together
three times (2/2 each) and the complete Day 4 module in source order twice
(47/47 each). Both variants use the same request-count assertion. The
reported failure summary does not identify which parameter-free node
failed or the exact order of the original 118-case selection. Each case
uses its own temporary cache and fixture state file, and the mocked
provider has zero HTTP retries. Singleton refresh bypasses the cache and
the last repeated search is expected to hit the search cache. The
existing assertions and refresh behavior were preserved. Intermittent
failure remains unexplained.

Lightweight verification exposed only the already installed lightweight
dependency subset and passed 258 tests with 126 optional skips. No
packages were installed. The explicit runtime backstop probe separately
confirmed a real systemd runtime expiry.

### Day 7M-5A abstract-only readiness review

Review the shared epoch CLI against merged PR #21, including the corruption
regressions and the distinction between publication integrity, scientific
status and review pending. The mixed-evidence branch is paused at
`576fb1dc30711aba21139aef926c7a5c262a56df`. Review the proposed abstract-only
route and confirm the exact revision, scope and explicit owner decisions
before any provisioning or generation. Scientific validation remains **NOT
EXECUTED**.
[Scope and operator checklist](demo/day-07m/PROSPECTIVE_EPOCH.md#day-7m-5a-abstract-only-execution-proposal)

### Day 8A offline argument recovery

Review the fictional retrieval constraints, correction budget and strict
negative cases before considering another phase. The Day 7 production
epoch remains blocked.
[Design and matched offline arms](demo/day-08a/AGENT_RELIABILITY.md)

### Day 8B offline retrieval efficiency

Review the [controlled comparison](demo/day-08b/RETRIEVAL_EFFICIENCY.md) and [learning notes](learning/day-08b.md). The candidate keeps production activation, the frozen corpus, and the existing host acquisition policy unchanged. Review dispatch accounting, evidence invalidation, deadline and cancellation behavior. Retain both Day 8A hosted storage failures as unresolved reliability debt.

## Day 9 · Windows personal preview

See [the operating guide](../live_review/README.md) and
[the public example](demo/full-text-review/README.md). The separate interactive
workflow was tested by opening the Windows build and uploading an open-access
article. The live example is not part of the frozen evaluation. Ruff and the
109 focused workbench tests passed on Windows. The full Windows pytest run
stopped at collection because the legacy PDF worker relies on Unix resource
limits. Both desktop signing and independent scientific review remain open.
