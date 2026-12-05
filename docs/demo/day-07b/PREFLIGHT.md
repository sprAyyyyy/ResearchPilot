# Day 7B authorized preflight

The online checks ran from clean revision
`495c7c3b69168bfd67093b8e61072b5ae28d88c2`, based on
`cd36dd58d1160e9912026df9510ae917a2fb0b1e`. API checks completed on
2026-12-04 at 19:57:43 Pacific time (2026-12-05 03:57:43 UTC). The offline
MiniLM smoke completed at 19:58:40 Pacific time.

## API results and request accounting

| Destination | Requests | Measured result |
|---|---:|---|
| `GET https://api.openai.com/v1/models/gpt-5.4-mini-2026-03-17` | 1 | HTTP 200. Returned model ID matched the exact snapshot. The project credentials have metadata visibility. |
| `GET https://api.openalex.org/rate-limit` | 1 | HTTP 200. Authenticated production preflight passed. |
| `huggingface.co`, pinned revision metadata and file routes | 11 GET, 19 HEAD | Approved file list and revision used. |
| `us.aws.cdn.hf.co`, safetensors delivery | 1 GET | Approved CDN delivered the weight. |

The selected Cloud environment applied the latest published restricted
configuration. Both API calls used the production HTTPS client, the
configured proxy and managed CA trust with TLS verification enabled.
Both destination-bound credentials succeeded on their intended routes.
API redirects and retries were disabled. The model download used an HTTPS
host allowlist, disabled Xet and omitted both API credentials. Account
identifiers, account balances and raw responses are omitted.

The OpenAlex account met the USD 1 daily free-quota requirement with zero
prepaid balance. Search was USD 0.001 per page and singleton lookups were
free. The remaining free quota covered both 36 pages (USD 0.036) and 72
pages (USD 0.072) at check time. The reported per-second limits were 30
total requests, two broad Boolean searches, one wide-filter search and
one semantic search. No account-specific initial pacing value was observed.
Recheck before a future run. The workflow still allows up to 49 OpenAlex
requests per run.

Zero model-generation requests and zero paid OpenAlex operations were
performed. No search or singleton paper lookup was sent. No live journal
was initialized and live execution remained disabled.

## MiniLM cache and file integrity

The official `sentence-transformers/all-MiniLM-L6-v2` repository resolved
to revision `c9745ed1d9f207416be6d2e6f8de32d1f16199bf`. Cache root on the
selected executor is `/workspace/work/day07b-hf`. The snapshot is under
`models--sentence-transformers--all-MiniLM-L6-v2/snapshots/c9745ed1d9f207416be6d2e6f8de32d1f16199bf`
relative to that root. Only the following 10 files were downloaded.

| File | Bytes |
|---|---:|
| `1_Pooling/config.json` | 190 |
| `config.json` | 612 |
| `config_sentence_transformers.json` | 116 |
| `model.safetensors` | 90,868,376 |
| `modules.json` | 349 |
| `sentence_bert_config.json` | 53 |
| `special_tokens_map.json` | 112 |
| `tokenizer.json` | 466,247 |
| `tokenizer_config.json` | 350 |
| `vocab.txt` | 231,508 |
| Total file content | 91,567,913 |

The exact weight size matched the independent record. SHA-256 matched
`53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db`.

## Pretrained offline smoke

The production `MiniLMEmbedding` loader used CPU, local files, safetensors
and disabled remote code. Both Hugging Face and Transformers offline flags
were set, telemetry was disabled and a Python socket audit guard rejected
network operations. The guard observed zero attempted operations.
The fast tokenizer allowed 254 content tokens plus two specials. The
254-token boundary encoded successfully and 255 content tokens were rejected.

The smoke encoded three synthetic information-retrieval abstracts and the
query below. Each output had 384 finite components. Vector norms were
0.999999996, 1.000000006, 1.000000015 and 1.000000032. Repeating the batch
produced a maximum component difference of 0 with a tolerance of 1e-6.

| Measured operation | Wall time |
|---|---:|
| Model initialization | 3400.55 ms |
| Four-vector encoding | 28.34 ms |
| Temporary Chroma index creation | 541.23 ms |
| Three-document ingestion | 90.28 ms |
| Local retrieval | 15.07 ms |

The fixtures described matching query terms, dense embedding similarity and
reranking. The query was “How does dense vector retrieval rank documents
by embedding similarity?” Ranked evidence from the temporary Chroma index:

1. `fixture-dense` — `evidence:0a5c40e3359e59dc40263a86d090cbef1495883c772745291d1071e4bb941266`
2. `fixture-rerank` — `evidence:7eeaded42e4fc70217ba4a655c873e975f956c409bf88cd3f99d975dc3d36a0c`
3. `fixture-sparse` — `evidence:4045b4155fbf2b68f37a71eb583f4dc99737d100a9f6b20313f72f7252036a65`

This was an engineering smoke on an AMD EPYC 9V74 with one PyTorch compute
thread, Python 3.12.14, PyTorch 2.10.0+cpu, Sentence Transformers 5.2.3,
Transformers 4.57.6, Chroma 1.5.9, safetensors 0.8.0 and huggingface-hub
0.36.2. It supports readiness of this cache and local path.

## Billing and Run 1 gate

The public model page lists Chat Completions, 400,000 context tokens and
Standard rates of USD 0.75 per million uncached input tokens and USD 4.50
per million output tokens. The request explicitly selects the default
processing tier in the proposed configuration. The public regional uplift
is 10%. Model metadata establishes snapshot visibility. Live generation
access, credit and account-specific billing terms remain unverified.
[Model and pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)
and [Chat Completions reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create).

The 400,000 billed-input figure is a planning assumption. With 2,048
completion tokens, the estimate is USD 0.309216 per attempt, USD 2.473728
per eight-attempt run and USD 4.947456 per 16 attempts. The grant proposal
is USD 5.00. The owner-reported USD 5 monthly key limit is an additional
control. There is no authoritative evidence here that the context window
bounds all billed input for this Chat Completions configuration.

Run 1 stays blocked. Obtain project-specific confirmation of applicable
pricing and credit, plus authoritative confirmation of the maximum
billable input for the exact snapshot, API and processing tier, including
provider-added framing. Review the billing-gate change only after that
evidence exists. If it remains unavailable, keep generation disabled and
return to the owner for a separate decision about the execution design.
Follow the [release gate checklist](../../RELEASE_GATE.md#run-1-authorization-checklist)
for explicit Run 1 authorization, fresh quota, approved cache, clean
revision and private journal and output paths. Run 2 requires separate
approval.
