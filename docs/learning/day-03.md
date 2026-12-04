# Day 3 learning guide — RAG and evidence retrieval

## From a question to a source span

Retrieval-augmented generation (RAG) supplies a generator with passages
selected for its current question. It gives an answer access to concrete
sources outside the model's parameters. Day 3 implements the retrieval
side. The agent can receive the structured tool result and a downstream
consumer can independently verify its excerpt.

1. **Ingest.** In `documents.py`, `ingest_abstract` converts a
   Day 2 `Paper` into a `SourceDocument`. OpenAlex abstracts were
   reconstructed from token positions in `academic.reconstruct_abstract`.
   The source document preserves that string and labels it as an abstract.
   Check the provider, stable paper ID, URL, DOI, retrieval timestamp,
   access and known rights together. Metadata-only records yield no chunks.
2. **Tokenize and chunk.** A token is a unit consumed by a tokenizer. MiniLM
   can use multiple subword tokens for one written word. Its fast tokenizer
   returns character positions in the input. `chunk_document` moves across
   token windows and takes slices of the source. It checks each slice again
   because tokenization at a new boundary can change. Overlap reduces
   the chance that a boundary separates a key phrase from its context.
   Larger overlap also increases duplicate context and embedding work.
   The Day 3 defaults are 180 content tokens and 30 overlapping tokens.
   MiniLM's configured 256-token input leaves 254 content tokens once its
   two special tokens are included.
3. **Embed.** In `embeddings.py`, `MiniLMEmbedding.embed` maps each text
   to a 384-dimensional vector. The model learns a geometry that can place
   semantically related texts near each other. Dimension is the number
   of scalar coordinates. Normalization scales the vector to length one.
   `FakeEmbedding` hashes tokens into 128 coordinates for deterministic
   wiring tests. Hash collisions and missing shared words can distort its
   rankings.
4. **Index and search.** `ChromaEvidenceStore.ingest` supplies vectors to
   the persistent Chroma collection and publishes the source manifest.
   `retrieve_evidence` embeds the query with the same identity, applies
   the selected paper and active chunk filters, and requests the nearest
   results. Cosine similarity is the dot product divided by both vector
   norms. For unit vectors that is simply the dot product. Chroma's
   configured distance is `1 - similarity`, so smaller distance maps to
   higher returned score. A score is neither a calibrated probability
   nor an estimate of factual correctness.
5. **Verify.** `validate_evidence` reconstructs the expected evidence
   from the current source and its chunk boundaries. For the compass
   fixture, Python's `text[0:54]` returns the complete sentence including
   the period. Changing even one character changes its SHA-256 over
   UTF-8 bytes. End offsets are exclusive. They are character offsets,
   including for Unicode, while the hash uses encoded bytes.
6. **Dispatch.** `ToolRegistry.for_academic(provider, evidence=store)`
   publishes retrieval beside search and lookup when the academic store
   exists. Attach the registry to the model adapter; the agent uses the
   same object to validate and execute calls. Search returns candidate
   records. The operator ingests selected abstracts before the tool can
   retrieve them. The tool is read-only and returns spans with provenance
   and ranking data.

## What retrieval relevance measures

Recall@K divides the number of labeled relevant evidence IDs in the top
K by the total number of labeled relevant IDs for that query. Macro recall
averages those fractions across queries. Reciprocal rank at K is `1 / rank`
of the first relevant hit, or zero when none appears within K. MRR averages
these per-query values. A query can score 1 on reciprocal rank and only
0.5 on recall if it finds one of two relevant passages at rank one.

BM25 scores lexical matches with term rarity and length normalization.
It can be strong for exact names and technical terms. Sentence-BERT (SBERT)
uses a bi-encoder design to embed queries and documents independently,
which enables indexing document vectors ahead of time. FAISS is a library
for indexing and searching vectors. Chroma supplies vector search plus
persistent collections and metadata filters. A reranker can jointly score
a query and each candidate passage after initial retrieval. Day 3 uses a
single dense retrieval pass.

A relevant passage can mention a relationship without supporting its
direction, scope, or certainty. For example, a fictional abstract that
mentions a clock at midnight cannot support a claim that a particular
train arrives then. Matching offsets, hashes and IDs proves which exact
passage was returned. Assessing a claim requires reading the passage in
context and considering limitations and conflicting evidence.

## Run and inspect

```sh
uv sync --locked --extra rag
uv run --locked --offline --extra rag python -m researchpilot.rag_demo
uv run --locked --offline --extra rag python eval/day03_fixture.py
```

Inspect the first result's `paper_id`, `document_id`, `chunk_id`,
`content_sha256`, `start`, `end`, and `verified` output. The synthetic
source has no URL, DOI or retrieval timestamp. The [Day 3 handoff](../HANDOFF.md#day-3-rag-evidence)
lists the recorded predictions and describes the optional real model path.

## Debugging case observed in the development fixture

The query `fruit trees` missed the labeled orchard excerpt at rank five in
the recorded run. The query has no shared content tokens with the pear and
plum sentence. The fake embedder uses a fixed hash of each token, so ties
and collisions can rank unrelated chunks ahead. The orchard label remains
in the recall denominator. Check the token lists and cosine scores before
examining the source spans. A high lexical match on other queries says
little about this paraphrase.

## Independent coding exercise

After reproducing the demo, write a standalone script that ingests one
original synthetic abstract containing repeated Unicode phrases. Use
`Chunking(size=12, overlap=3)`. Print each chunk's ID, offsets and exact
source slice. Then append one sentence, ingest the updated record with the
same paper ID and check that evidence retained from the earlier revision
fails validation. Explain the cost of a higher overlap and why the whole
document revision changes when only the last sentence changes.

## Interview questions and answers

1. **Why chunk by tokens and store character offsets?** The model's limit
   counts tokens. Character offsets let a reader recover the exact quote
   without relying on how a tokenizer decodes a subsequence.
2. **How does cosine similarity relate to the index's distance?** Chroma
   returns `1 - cosine_similarity` here. For example, distance 0.25
   corresponds to similarity 0.75. Unit vectors also allow a dot product
   to express cosine similarity.
3. **Why include model revision in the collection name?** Equal vector
   dimensions do not imply equal embedding spaces. A new revision can
   change geometry and requires a separate index and re-embedding.
4. **Why might Recall@5 improve with unchanged MRR@5?** If the earliest
   relevant result stays at the same rank but another relevant result
   enters the top five, reciprocal rank stays unchanged and recall rises.
5. **What does an exact evidence hash prove?** It verifies the content
   bytes against the recorded source. With the IDs and offsets it detects
   stale or altered quotes. It cannot establish authorship, correctness,
   or entailment of a new claim.

### Review exercise — Scope and escaped arguments

Try retrieving a paper whose publication year is outside the request
bounds alongside an eligible paper with similar text. Trace the year
from `Paper` through `SourceDocument` and confirm the out-of-scope paper
is excluded before Chroma ranks the candidates. An undated paper is
eligible with no year filter. A confirmed retraction excludes it even
without year filters. A nullable retraction flag communicates uncertainty.

JSON can represent a single emoji with two six-character escape sequences.
The registry therefore checks the transport size and decoded character
count separately. Try serializing the same query with and without
`ensure_ascii` and inspect both sizes. The two accepted payloads should
decode to the same query.
