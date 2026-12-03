"""Run a local fixture demo or explicitly opt in to a hosted model smoke."""

import argparse
import asyncio
import sys
from dataclasses import replace

import httpx

from .agent import RunResult, run_agent
from .config import Settings, load_settings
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-smoke", action="store_true", help="Allow billable OpenAI requests")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        if args.live_smoke:
            if settings.llm_provider != "openai" or not settings.llm_model or not settings.openai_api_key:
                raise ValueError("Set LLM_PROVIDER=openai, LLM_MODEL and OPENAI_API_KEY")
            print("Live model smoke | search data: synthetic offline fixtures")
            result = asyncio.run(_live_smoke(settings))
        else:
            print("Offline fake model | search data: synthetic offline fixtures")
            result = asyncio.run(run_agent(ResearchRequest(DEMO_QUESTION), OfflineProvider(), settings))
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
