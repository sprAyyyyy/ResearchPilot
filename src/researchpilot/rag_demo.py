"""Run a local RAG demo with original fixtures or explicitly selected OpenAlex abstracts."""

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from .config import load_settings
from .embeddings import FakeEmbedding, MiniLMEmbedding
from .openalex import OpenAlexError, OpenAlexProvider
from .retrieval import ChromaEvidenceStore
from .schemas import Paper, validate_text

SYNTHETIC_PAPERS = (
    Paper("fixture-compass", "Fictional compass", (), None,
          abstract="The amber compass points north beside the observatory."),
    Paper("fixture-orchard", "Fictional orchard", (), None,
          abstract="The orchard grows pears and plums beside the river."),
    Paper("fixture-clock", "Fictional clock", (), None,
          abstract="The brass clock chimes at midnight in the library."),
    Paper("fixture-train", "Fictional train", (), None,
          abstract="The midnight train carries letters through the valley."),
    Paper("fixture-lantern", "Fictional lantern", (), None,
          abstract="An amber lantern marks the path to the observatory."),
    Paper("fixture-piano", "Fictional piano", (), None,
          abstract="The wooden piano stands in the empty music hall."),
    Paper("fixture-kite", "Fictional kite", (), None,
          abstract="The blue kite floats above the windy beach."),
)


async def openalex_papers(query: str) -> tuple[Paper, ...]:
    settings = load_settings()
    if not settings.openalex_api_key:
        raise ValueError("Configure an OpenAlex free-tier API key")
    async with httpx.AsyncClient() as client:
        provider = OpenAlexProvider(
            client, api_key=settings.openalex_api_key, retries=0,
            deadline_seconds=min(30, settings.run_timeout_seconds),
        )
        return await provider.search_papers(query, limit=5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", default="amber compass")
    parser.add_argument("--openalex-query", help="Explicitly enable free-tier OpenAlex search")
    parser.add_argument("--model-cache", type=Path, help="Existing cache for the pinned MiniLM snapshot")
    args = parser.parse_args(argv)
    if args.openalex_query is not None and args.model_cache is None:
        parser.error("OpenAlex demo requires a pinned local model cache")
    try:
        validate_text(args.query, "Retrieval query", 500)
        if args.model_cache:
            embedding = MiniLMEmbedding(args.model_cache)
        else:
            embedding = FakeEmbedding()
        if args.openalex_query is not None:
            corpus = "academic"
            papers = asyncio.run(openalex_papers(args.openalex_query))
        else:
            corpus = "synthetic"
            papers = SYNTHETIC_PAPERS
        with TemporaryDirectory(prefix="researchpilot-rag-") as directory:
            store = ChromaEvidenceStore(Path(directory), embedding, corpus)
            indexed_ids = []
            chunk_count = 0
            for paper in papers:
                chunks = store.ingest(paper)
                if chunks:
                    indexed_ids.append(paper.paper_id)
                    chunk_count += len(chunks)
            if not indexed_ids:
                parser.exit(1, "No usable abstracts in the selected corpus.\n")
            result = store.retrieve_evidence(args.query, indexed_ids, 3)
            print(json.dumps({
                "embedding": asdict(embedding.identity),
                "documents": len(indexed_ids), "chunks": chunk_count,
                "result": asdict(result),
                "verified": all(store.validate_evidence(item) for item in result.evidence),
            }, indent=2, ensure_ascii=False))
    except ImportError:
        parser.exit(2, "Install the locked rag extra and the semantic extra for MiniLM.\n")
    except OpenAlexError as exc:
        parser.exit(1, f"OpenAlex demo failed: {exc}\n")
    except OSError:
        parser.exit(1, "Could not load the pinned local model or access the local index.\n")
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
