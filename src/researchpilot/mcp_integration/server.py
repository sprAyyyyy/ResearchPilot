"""Trusted read-only metadata server. Stdout belongs exclusively to MCP."""

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path

from mcp import stdio_server, types
from mcp.server.lowlevel import Server

from ..academic import AcademicProvider
from ..academic_accounting import ACADEMIC_DISPATCH, append_event
from ..academic_http import academic_http_client
from ..cache import PaperCache
from ..openalex import OpenAlexProvider
from ..retrieval import evidence_in_scope
from ..schemas import FatalAcademicError, SourceIneligible, ToolCall
from ..tools import parse_search_arguments
from .contracts import (
    GET,
    SEARCH,
    WIRE_REQUEST,
    FixtureProvider,
    Mode,
    approved_tools,
    registry_for,
    source_for,
    validate_papers,
)


def _error(code: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=code)], is_error=True)


def build_server(provider: AcademicProvider, mode: Mode, *, startup_error=None) -> Server:
    registry = registry_for(provider, mode)
    tools = approved_tools(registry)
    provider_lock = asyncio.Lock()
    dispatch = 0

    async def list_tools(ctx, params):
        if startup_error:
            return types.ListToolsResult(tools=[], meta={"researchpilot/academic_failure": startup_error})
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx, params):
        nonlocal dispatch
        if startup_error:
            return _error(startup_error)
        if params.name not in registry:
            return _error("unknown_tool")
        if provider_lock.locked():
            return _error("server_busy")
        try:
            arguments = json.dumps(params.arguments if params.arguments is not None else {}, ensure_ascii=False)
            call = ToolCall("mcp", params.name, arguments)
            async with provider_lock, asyncio.timeout(8):
                dispatch += 1
                token = ACADEMIC_DISPATCH.set(dispatch)
                try:
                    result = await registry.execute(call, WIRE_REQUEST)
                finally:
                    ACADEMIC_DISPATCH.reset(token)
            issue = result.source_issue
            if (
                params.name == GET and issue is not None and issue.status == "retracted"
                and issue.paper_id == params.arguments["paper_id"]
            ):
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text="The requested paper is retracted.")],
                    structured_content={"source": source_for(mode), "papers": [], "retracted_paper_id": issue.paper_id},
                )
            if result.error:
                return _error(result.error)
            papers = result.papers
            scope = {}
            if params.name == SEARCH:
                args = parse_search_arguments(arguments, WIRE_REQUEST)
                scope = {"year_from": args.year_from, "year_to": args.year_to, "limit": args.limit}
                papers = tuple(
                    paper for paper in papers
                    if evidence_in_scope(paper.year, paper.is_retracted, args.year_from, args.year_to)
                )
            else:
                scope = {"paper_id": params.arguments["paper_id"]}
            if mode == "academic":
                # Avoid forwarding third-party landing links, including query tokens.
                papers = tuple(replace(paper, source_url=paper.openalex_id) for paper in papers)
            value = {"source": source_for(mode), "papers": [asdict(paper) for paper in papers]}
            # Use a JSON array for authors before validating the serialized boundary.
            for row in value["papers"]:
                row["authors"] = list(row["authors"])
            validate_papers(value, mode, **scope)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text="Use structured paper records.")],
                structured_content=value,
            )
        except (ValueError, TypeError, TimeoutError, RecursionError, SourceIneligible):
            return _error("tool_failure")

    return Server("ResearchPilot", version="0.0.0", on_list_tools=list_tools, on_call_tool=call_tool)


async def serve(provider: AcademicProvider, mode: Mode, *, startup_error=None) -> None:
    server = build_server(provider, mode, startup_error=startup_error)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


async def serve_academic(provider: OpenAlexProvider) -> None:
    try:
        await provider.preflight_free_run(max_searches=12)
    except FatalAcademicError as exc:
        await serve(provider, "academic", startup_error=exc.code)
    else:
        await serve(provider, "academic")


async def main(mode: Mode, accounting: Path | None = None, *, durable_accounting: bool = False) -> None:
    if mode == "synthetic":
        await serve(FixtureProvider(), mode)
        return
    key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if not key:
        raise ValueError("OpenAlex API key required")
    cache = PaperCache(Path(".cache/mcp-openalex.sqlite3"), 86_400)
    async with academic_http_client() as client:
        provider = OpenAlexProvider(
            client, api_key=key, cache=cache, retries=0, timeout_seconds=3, deadline_seconds=7,
            refresh_singletons=True,
            account_event=partial(append_event, accounting, durable=durable_accounting) if accounting is not None else None,
        )
        await serve_academic(provider)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("synthetic", "academic"), default="synthetic")
    parser.add_argument("--accounting", type=Path)
    parser.add_argument("--durable-accounting", action="store_true")
    logging.disable(logging.CRITICAL)
    args = parser.parse_args()
    try:
        asyncio.run(main(args.mode, args.accounting, durable_accounting=args.durable_accounting))
    except Exception:
        print("ResearchPilot MCP server failed", file=sys.stderr)
        sys.exit(1)
