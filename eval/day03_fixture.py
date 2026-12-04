"""Development-only retrieval check with frozen evidence labels."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from researchpilot.embeddings import FakeEmbedding, MiniLMEmbedding
from researchpilot.rag_demo import SYNTHETIC_PAPERS
from researchpilot.retrieval import ChromaEvidenceStore

# Labels were assigned from the source text before running these queries.
# The first asks about an object and its destination. The second covers two nighttime events.
CASES = (
    ("amber compass observatory", {
        "evidence:161f2ee9bbe3d07702bd7f1af0bd281b24485b24b682e1f2675ce8e44bc05366",
        "evidence:9a3ac6b7f5c3ea0ef9b841799ef805f4caf56bbd1227aa261b502cf6b72aaae0",
    }),
    ("midnight clock train", {
        "evidence:4a5693fc0b341699ad1af02b2630d28d8e08102306c42ffdecbedebac8777e40",
        "evidence:28950d84fea0194d1b1b296b78633f6aed474754696b0558c8007ff6d4d1f215",
    }),
    ("fruit trees", {
        "evidence:b5a4caacd8f23c19ca65277c82a9deaa2171100e4c1eea43d0853c6a6d8ccaa4",
    }),
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-cache", type=Path, help="Local pinned MiniLM snapshot cache")
    args = parser.parse_args()
    start = perf_counter()
    embedding = FakeEmbedding() if args.model_cache is None else MiniLMEmbedding(args.model_cache)
    model_seconds = perf_counter() - start
    with TemporaryDirectory(prefix="researchpilot-fixture-") as path:
        start = perf_counter()
        store = ChromaEvidenceStore(Path(path), embedding, "synthetic")
        chunk_count = sum(len(store.ingest(paper)) for paper in SYNTHETIC_PAPERS)
        index_seconds = perf_counter() - start
        paper_ids = [paper.paper_id for paper in SYNTHETIC_PAPERS]
        cases = []
        for query, gold in CASES:
            start = perf_counter()
            result = store.retrieve_evidence(query, paper_ids, 5)
            query_seconds = perf_counter() - start
            assert all(store.validate_evidence(item) for item in result.evidence)
            predictions = [item.evidence_id for item in result.evidence]
            matched = gold.intersection(predictions)
            first = next((i for i, item in enumerate(predictions, 1) if item in gold), None)
            cases.append({
                "query": query, "relevant": sorted(gold), "predictions": predictions,
                "matched": len(matched), "denominator": len(gold),
                "query_seconds": query_seconds, "paper_ranking": [item.paper_id for item in result.evidence],
                "recall_at_5": len(matched) / len(gold),
                "reciprocal_rank_at_5": 0 if first is None else 1 / first,
            })
        print(json.dumps({
            "mode": "synthetic deterministic token hash" if args.model_cache is None else "synthetic pretrained MiniLM",
            "model": embedding.identity.model, "revision": embedding.identity.revision,
            "model_setup_seconds": model_seconds, "index_seconds": index_seconds,
            "query_seconds_total": sum(case["query_seconds"] for case in cases),
            "documents": len(paper_ids), "chunks": chunk_count, "query_count": len(cases),
            "recall_at_5_macro": sum(case["recall_at_5"] for case in cases) / len(cases),
            "recall_at_5_micro": sum(case["matched"] for case in cases) / sum(
                case["denominator"] for case in cases
            ),
            "mrr_at_5": sum(case["reciprocal_rank_at_5"] for case in cases) / len(cases),
            "cases": cases,
        }, indent=2))


if __name__ == "__main__":
    main()
