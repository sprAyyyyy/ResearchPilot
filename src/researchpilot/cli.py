"""Run the fixture demo, search OpenAlex, or explicitly launch a hosted smoke."""

import argparse
import asyncio
import json
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path

import httpx

from .agent import RunResult, run_agent
from .cache import PaperCache
from .config import Settings, load_settings
from .openalex import OpenAlexError, OpenAlexProvider
from .providers import DEMO_QUESTION, OfflineProvider, OpenAIProvider
from .schemas import ResearchRequest


async def _live_smoke(settings: Settings) -> RunResult:
    caps = replace(
        settings,
        max_model_calls=min(2, settings.max_model_calls),
        max_tool_calls=1,
        run_timeout_seconds=min(30, settings.run_timeout_seconds),
    )
    async with httpx.AsyncClient(timeout=10.0) as client:
        return await run_agent(
            ResearchRequest(DEMO_QUESTION, max_papers=2),
            OpenAIProvider(client, settings.llm_model or "", settings.openai_api_key or ""),
            caps,
        )


async def _academic_search(args: argparse.Namespace, settings: Settings) -> int:
    ttl = settings.academic_cache_ttl_seconds
    cache = PaperCache(args.cache_path, ttl) if ttl else None
    events: list[str] = []
    async with httpx.AsyncClient() as client:
        provider = OpenAlexProvider(
            client, api_key=settings.openalex_api_key, cache=cache, cache_event=events.append,
            retries=min(settings.max_research_retries, 3), deadline_seconds=settings.run_timeout_seconds,
        )
        try:
            papers = await provider.search_papers(
                args.academic_search, args.year_from, args.year_to, args.limit,
            )
        finally:
            for event in events:
                print(f"OpenAlex cache: {event}", file=sys.stderr)
    origin = "cached OpenAlex" if events == ["hit"] else "live OpenAlex"
    print(f"Academic search | source: {origin} | {len(papers)} record(s)", file=sys.stderr)
    print(json.dumps([paper.as_observation() for paper in papers], ensure_ascii=True, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live-smoke", action="store_true", help="Allow billable OpenAI requests")
    mode.add_argument("--academic-search", metavar="QUERY", help="Search public OpenAlex metadata")
    parser.add_argument("--year-from", type=int)
    parser.add_argument("--year-to", type=int)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--cache-path", type=Path)

    args = parser.parse_args(argv)
    if args.academic_search is None and any(
        value is not None for value in (args.year_from, args.year_to, args.limit, args.cache_path)
    ):
        parser.error("Academic filters and cache path require --academic-search")
    try:
        settings = load_settings()
        if args.academic_search is not None:
            args.limit = 5 if args.limit is None else args.limit
            args.cache_path = args.cache_path or Path(".cache/openalex.sqlite3")
            return asyncio.run(_academic_search(args, settings))
        if args.live_smoke:
            if settings.llm_provider != "openai" or not settings.llm_model or not settings.openai_api_key:
                raise ValueError("Set LLM_PROVIDER=openai, LLM_MODEL and OPENAI_API_KEY")
            print("Live model smoke | search data: synthetic offline fixtures")
            result = asyncio.run(_live_smoke(settings))
        else:
            print("Offline fake model | search data: synthetic offline fixtures")
            result = asyncio.run(run_agent(ResearchRequest(DEMO_QUESTION), OfflineProvider(), settings))
    except OpenAlexError as exc:
        print(f"Academic search failed: {exc}", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError):
        print("Academic cache operation failed", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    print(*result.trace, sep="\n")
    if not args.live_smoke and result.answer:
        print(result.answer)
    print(f"Calls: model={result.model_calls}, tool={result.tool_calls}")
    observed_fixture = "tool 1: ok (2 fixtures)" in result.trace
    if args.live_smoke and not (
        result.status == "complete" and result.model_calls == 2 and observed_fixture
    ):
        print("Live smoke failed to observe two fixtures and a final model response.", file=sys.stderr)
        return 1
    return 0 if result.status == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
