"""Offline demonstrations against the actual SDK and a local stdio subprocess."""

import argparse
import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict
from importlib.metadata import version
from time import monotonic

from mcp import Client, StdioServerParameters, stdio_client

from ..agent import run_agent
from ..config import load_settings
from ..providers import ProviderError
from ..schemas import Message, ModelReply, ResearchRequest, ToolCall, ToolResult
from .client import MCPAcademicProvider, _MODULE, _Trace, _TracedReader, _TracedWriter, _error_code, _transport
from .contracts import GET, SEARCH, registry_for


class FakeModel:
    def __init__(self, papers: MCPAcademicProvider) -> None:
        self.tool_registry = registry_for(papers, papers.mode)

    async def complete(self, messages: tuple[Message, ...]) -> ModelReply:
        last = messages[-1]
        if isinstance(last, ResearchRequest):
            available = {item["function"]["name"] for item in self.tool_registry.specifications}
            if SEARCH not in available:
                raise ProviderError("Expected search tool")
            return ModelReply(calls=(ToolCall("fake-search", SEARCH, '{"query":"retrieval","limit":5}'),))
        if not isinstance(last, ToolResult) or last.error or len(last.papers) != 1:
            raise ProviderError("Expected one synthetic observation")
        paper = last.papers[0]
        if (last.source, paper.source, paper.access_level) != ("synthetic_fixture", "synthetic_fixture", "synthetic"):
            raise ProviderError("Unexpected fixture provenance")
        if last.call_id == "fake-search" and GET in self.tool_registry:
            return ModelReply(calls=(ToolCall("fake-get", GET, json.dumps({"paper_id": paper.paper_id})),))
        if last.call_id == "fake-get":
            return ModelReply(answer=f"Synthetic record {paper.paper_id} ({paper.year}).")
        raise ProviderError("Unexpected observation")


async def agent_demo() -> None:
    papers = MCPAcademicProvider()
    async with papers.connect():
        print(f"SDK {version('mcp')} protocol {papers.protocol_version} capabilities {papers.capabilities}")
        request = ResearchRequest("Find one fictional retrieval record", year_from=2023, max_papers=1)
        result = await run_agent(request, FakeModel(papers), load_settings({}))
    for event in papers.trace:
        print(json.dumps(asdict(event)))
    print(json.dumps(asdict(result)))
    if result.status != "complete":
        raise SystemExit(1)


async def protocol_demo() -> None:
    papers = MCPAcademicProvider()
    async with papers.connect():
        print(f"SDK {version('mcp')} protocol {papers.protocol_version} capabilities {papers.capabilities}")
        matches = await papers.search_papers("retrieval", limit=2)
        record = await papers.get_paper(matches[0].paper_id)
        print(json.dumps({"source": record.source, "search_count": len(matches), "get_id": record.paper_id}))
    for event in papers.trace:
        print(json.dumps(asdict(event)))

    # Explicit protocol probes bypass host authorization to exercise server-side rejection.
    trace = _Trace()
    started = monotonic()
    async with Client(_transport("synthetic", trace), cache=None, read_timeout_seconds=5) as client:
        await client.list_tools()
        for label, tool, args in (
            ("unknown_tool", "unregistered_probe", {}),
            ("invalid_arguments", SEARCH, {"query": "retrieval", "limit": True}),
            ("tool_failure", GET, {"paper_id": "fixture-missing"}),
        ):
            result = await client.session.call_tool(tool, args)
            if not result.is_error or len(result.content) != 1 or result.content[0].text != label:
                raise RuntimeError("Expected sanitized rejection")
            print(f"Probe {label} rejected")
    trace.add("stdio", "context_closed", started)
    for event in trace.events:
        print(json.dumps(asdict(event)))
    await startup_failure_probe()


async def startup_failure_probe() -> None:
    # Explicit academic startup, with no forwarded key. The child exits before provider creation.
    trace = _Trace()
    params = StdioServerParameters(
        command=sys.executable, args=["-I", "-m", _MODULE, "--mode", "academic"], env={},
    )

    @asynccontextmanager
    async def transport():
        async with stdio_client(params, errlog=subprocess.DEVNULL) as (reader, writer):
            yield _TracedReader(reader, trace), _TracedWriter(writer, trace)

    try:
        async with Client(transport(), read_timeout_seconds=5):
            raise RuntimeError("Expected child startup failure")
    except Exception as exc:
        if _error_code(exc, "unexpected_error") != "connection_closed":
            raise RuntimeError("Unexpected startup diagnostic") from None
        for request_id in tuple(trace.pending):
            trace.finish(request_id, "connection_closed")
    for event in trace.events:
        print(json.dumps(asdict(event)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", action="store_true")
    asyncio.run(agent_demo() if parser.parse_args().agent else protocol_demo())


if __name__ == "__main__":
    main()
