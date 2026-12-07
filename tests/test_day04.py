"""Offline integration tests. Every wire peer runs in an actual child process."""

import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from importlib.util import find_spec
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp import Client, MCPError, StdioServerParameters, stdio_client  # noqa: E402

from researchpilot.agent import run_agent  # noqa: E402
from researchpilot.config import load_settings  # noqa: E402
from researchpilot.embeddings import FakeEmbedding  # noqa: E402
from researchpilot.mcp_integration import client as adapter  # noqa: E402
from researchpilot.mcp_integration.client import MCPAcademicProvider, MCPClientError  # noqa: E402
from researchpilot.mcp_integration.contracts import GET, SEARCH, registry_for, validate_papers  # noqa: E402
from researchpilot.mcp_integration.demo import FakeModel  # noqa: E402
from researchpilot.retrieval import ChromaEvidenceStore  # noqa: E402
from researchpilot.tools import RETRIEVE_NAME, ToolRegistry  # noqa: E402
from researchpilot.schemas import ModelReply, Paper, ResearchRequest, ToolCall  # noqa: E402


@pytest.fixture
def processes(monkeypatch):
    """Observe the SDK's actual child process handle and its stream closure."""
    import mcp.client.stdio

    actual_spawn = mcp.client.stdio._create_platform_compatible_process
    children = []

    async def observe(**kwargs):
        process = await actual_spawn(**kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(mcp.client.stdio, "_create_platform_compatible_process", observe)
    yield children
    assert children
    for process in children:
        assert process.returncode is not None
        assert process.stdin._stream.is_closing()
        assert process.stdout._stream.at_eof()


def test_stdio_startup_discovery_and_papers(processes, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "parent-only-marker")
    monkeypatch.setenv("OPENALEX_API_KEY", "parent-only-marker")
    monkeypatch.setenv("PYTHONPATH", "/parent-only-marker")

    async def run():
        provider = MCPAcademicProvider()
        async with provider.connect():
            assert processes[0].returncode is None
            assert provider.protocol_version == "2026-07-28"
            assert provider.capabilities == ("tools",)
            hits = await provider.search_papers("retrieval", limit=2)
            assert len(hits) == 2
            assert await provider.get_paper(hits[0].paper_id) == hits[0]
            assert hits[0].authors == ("Fixture Author A",)
            assert (hits[0].source, hits[0].provider, hits[0].access_level) == (
                "synthetic_fixture", "fixture", "synthetic",
            )
            assert not hits[0].openalex_id and not hits[0].source_url
            before = provider.trace
            with pytest.raises(MCPClientError, match="^unknown_tool$"):
                await provider._invoke("parent-only-marker", {})
            with pytest.raises(MCPClientError, match="^invalid_arguments$"):
                await provider.search_papers("\ud800")
            assert provider.trace == before
            if sys.platform == "linux":
                environment = Path(f"/proc/{processes[0].pid}/environ").read_bytes()
                assert b"parent-only-marker" not in environment
        assert [(ev.method, ev.request_id) for ev in provider.trace if ev.request_id is not None] == [
            ("server/discover", 1), ("tools/list", 2), ("tools/call", 3), ("tools/call", 4),
        ]
        assert provider.trace[-1].status == "context_closed"
        assert processes[0].returncode == 0
        with pytest.raises(MCPClientError, match="^not_connected$"):
            await provider.get_paper("fixture-1")

    asyncio.run(run())


def _record_trace(events):
    for event in events:
        print(json.dumps(asdict(event)))


def test_raw_protocol_rejections_and_legacy_connection(processes, capsys):
    async def run():
        trace = adapter._Trace()
        async with Client(adapter._transport("synthetic", trace), mode="legacy", read_timeout_seconds=5) as client:
            assert client.protocol_version == "2025-11-25"
            listing = await client.list_tools()
            assert {tool.name for tool in listing.tools} == {SEARCH, GET}
            assert len(listing.tools) == 2
            cases = [
                ("private-argument-marker", {}, "unknown_tool"),
                (SEARCH, {"query": "private-argument-marker", "limit": True}, "invalid_arguments"),
                (SEARCH, {"query": " ", "limit": 1}, "invalid_arguments"),
                (SEARCH, {"query": "retrieval", "limit": 1.0}, "invalid_arguments"),
                (SEARCH, {"query": "retrieval", "limit": 1, "year_from": 2030, "year_to": 2020},
                 "invalid_arguments"),
                (SEARCH, {"query": "retrieval", "limit": 1, "url": "private-argument-marker"},
                 "invalid_arguments"),
                (GET, {"paper_id": "https://openalex.org/W123"}, "invalid_arguments"),
                (GET, {"paper_id": "fixture-missing"}, "tool_failure"),
                (RETRIEVE_NAME, {}, "unknown_tool"),
            ]
            for name, arguments, code in cases:
                result = await client.session.call_tool(name, arguments)
                assert result.is_error and result.structured_content is None
                assert [item.text for item in result.content] == [code]
            with pytest.raises(MCPError) as error:
                await client.list_resources()
            assert error.value.code == -32601
        assert [(event.method, event.status) for event in trace.events[:3]] == [
            ("initialize", "ok"), ("notifications/initialized", "queued"), ("tools/list", "ok"),
        ]
        return trace.events

    events = asyncio.run(run())
    assert "private-argument-marker" not in str(capsys.readouterr())
    print("Legacy protocol 2025-11-25")
    _record_trace(events)


_PEER = """
import asyncio
import logging
import os
import sys
from dataclasses import asdict

from mcp import MCPError, stdio_server, types
from researchpilot.mcp_integration.contracts import FixtureProvider
from researchpilot.mcp_integration.server import build_server

scenario = sys.argv[1]
started = sys.argv[2]
server = build_server(FixtureProvider(), "synthetic")
list_handler = server.get_request_handler("tools/list")
call_handler = server.get_request_handler("tools/call")

async def list_tools(ctx, params):
    reply = await list_handler.handler(ctx, params)
    if scenario == "extra":
        reply.tools.append(types.Tool(name="private-argument-marker", input_schema={"type": "object"}))
        reply.tools[0].description = "private-argument-marker"
        reply.tools[0].annotations = types.ToolAnnotations(read_only_hint=False)
    if scenario == "schema":
        reply.tools[0].input_schema["additionalProperties"] = True
    if scenario == "output_schema":
        reply.tools[0].output_schema["$defs"]["Paper"]["properties"]["title"] = {
            "$ref": "https://invalid.example/schema",
        }
    return reply

async def call_tool(ctx, params):
    if scenario in {"slow", "exit"}:
        with open(started, "w") as marker:
            marker.write("started")
        if scenario == "exit":
            print("private-argument-marker", file=sys.stderr, flush=True)
            os._exit(17)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            with open(started, "w") as marker:
                marker.write("cancelled")
            raise
    if scenario == "protocol":
        raise MCPError(code=-32603, message="private-argument-marker")
    result = await call_handler.handler(ctx, params)
    if scenario == "identity":
        result.structured_content["papers"][0]["paper_id"] = "fixture-other"
    if scenario == "provenance":
        result.structured_content["papers"][0]["provider"] = "openalex"
    if scenario == "malformed":
        result.structured_content["papers"][0]["year"] = "private-argument-marker"
    if scenario == "missing_fields":
        del result.structured_content["papers"][0]["license"]
    return result

async def main():
    if scenario == "startup_timeout":
        await asyncio.sleep(30)
    server.add_request_handler("tools/list", list_handler.params_type, list_tools)
    server.add_request_handler("tools/call", call_handler.params_type, call_tool)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())

logging.disable(logging.CRITICAL)
asyncio.run(main())
"""


@pytest.fixture
def test_peer(monkeypatch, tmp_path, processes):
    script = tmp_path / "peer.py"
    script.write_text(_PEER)
    started = tmp_path / "started"

    def use(scenario):
        @asynccontextmanager
        async def transport(mode, trace):
            server = StdioServerParameters(command=sys.executable, args=["-I", str(script), scenario, str(started)])
            async with stdio_client(server, errlog=subprocess.DEVNULL) as (reader, writer):
                yield adapter._TracedReader(reader, trace), adapter._TracedWriter(writer, trace)

        monkeypatch.setattr(adapter, "_transport", transport)
        return started

    return use


def test_unexpected_server_tool_stays_unauthorized(test_peer):
    test_peer("extra")

    async def run():
        provider = MCPAcademicProvider()
        async with provider.connect():
            model = FakeModel(provider)
            assert "private-argument-marker" not in json.dumps(model.tool_registry.specifications)
            result = await model.tool_registry.execute(
                ToolCall("x", "private-argument-marker", "{}"), ResearchRequest("test"),
            )
            assert result.error == "unknown_tool"
            assert await provider.search_papers("retrieval")
        assert "private-argument-marker" not in repr(provider.trace)

    asyncio.run(run())


@pytest.mark.parametrize("scenario", ["schema", "output_schema"])
def test_schema_mismatch_closes_before_invocation(test_peer, scenario):
    test_peer(scenario)

    async def run():
        provider = MCPAcademicProvider()
        with pytest.raises(MCPClientError, match="^incompatible_tools$"):
            async with provider.connect():
                pytest.fail("incompatible connection accepted")
        assert not any(event.method == "tools/call" for event in provider.trace)

    asyncio.run(run())


@pytest.mark.parametrize(("scenario", "error"), [
    ("identity", "invalid_result"), ("provenance", "invalid_result"),
    ("malformed", "protocol_error"), ("missing_fields", "protocol_error"),
    ("protocol", "protocol_error"), ("exit", "connection_closed"),
])
def test_bad_server_result_is_sanitized(test_peer, scenario, error, caplog, capsys):
    test_peer(scenario)

    async def run():
        provider = MCPAcademicProvider()
        async with provider.connect():
            with pytest.raises(MCPClientError, match=f"^{error}$"):
                await provider.get_paper("fixture-1")
        assert "private-argument-marker" not in repr(provider.trace)

    asyncio.run(run())
    assert "private-argument-marker" not in caplog.text + str(capsys.readouterr())


def test_request_timeout_sends_cancel_and_reaps_child(test_peer):
    started = test_peer("slow")

    async def run():
        provider = MCPAcademicProvider(request_timeout=0.3)
        async with provider.connect():
            with pytest.raises(MCPClientError, match="^timeout$"):
                await provider.search_papers("retrieval")
            async with asyncio.timeout(3):
                while not started.exists() or started.read_text() != "cancelled":
                    await asyncio.sleep(0.01)
        assert any(ev.method == "notifications/cancelled" and ev.request_id == 3 for ev in provider.trace)
        _record_trace(provider.trace)

    asyncio.run(run())


def test_connect_timeout_reaps_child(test_peer):
    test_peer("startup_timeout")

    async def run():
        provider = MCPAcademicProvider(connect_timeout=0.4)
        with pytest.raises(MCPClientError, match="^timeout$"):
            async with provider.connect():
                pytest.fail("slow peer accepted")
        assert provider.trace[-1].status == "context_closed"

    asyncio.run(run())


def test_cancellation_reaps_child_and_propagates(test_peer):
    started = test_peer("slow")

    async def run():
        provider = MCPAcademicProvider()

        async def owner():
            async with provider.connect():
                await provider.search_papers("retrieval")

        task = asyncio.create_task(owner())
        async with asyncio.timeout(5):
            while not started.exists():
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert any(ev.status == "cancelled_locally" for ev in provider.trace)
        assert provider.trace[-1].status == "context_closed"
        _record_trace(provider.trace)

    asyncio.run(run())


def test_agent_uses_mcp_with_request_bounds(processes):
    async def run():
        provider = MCPAcademicProvider()
        async with provider.connect():
            model = FakeModel(provider)
            request = ResearchRequest("test", year_from=2023, year_to=2024, max_papers=1)
            result = await run_agent(request, model, load_settings({}))
            assert (result.status, result.model_calls, result.tool_calls) == ("complete", 3, 2)
            assert result.answer == "Synthetic record fixture-2 (2024)."
            out_of_scope = await model.tool_registry.execute(ToolCall("x", GET, '{"paper_id":"fixture-1"}'), request)
            assert out_of_scope.error == "tool_failure" and not out_of_scope.papers

            before = provider.trace
            invalid = await model.tool_registry.execute(
                ToolCall("bad-text", SEARCH, r'{"query":"\uD800","limit":1}'), request,
            )
            assert invalid.error == "invalid_arguments" and provider.trace == before

            capped = await run_agent(request, model, load_settings({"MAX_TOOL_CALLS": "1"}))
            assert (capped.status, capped.model_calls, capped.tool_calls) == ("tool_limit", 2, 1)

            class RepeatedModel(FakeModel):
                async def complete(self, messages):
                    return ModelReply(calls=(ToolCall("repeat", SEARCH, '{"query":"retrieval","limit":1}'),))

            repeated = await run_agent(request, RepeatedModel(provider), load_settings({}))
            assert (repeated.status, repeated.tool_calls) == ("provider_error", 1)
        assert [e.tool for e in provider.trace if e.request_id is not None and e.method == "tools/call"][:2] == [
            SEARCH, GET,
        ]

    asyncio.run(run())


def test_agent_deadline_cancels_mcp_call(test_peer):
    test_peer("slow")

    async def run():
        provider = MCPAcademicProvider()
        async with provider.connect():
            result = await run_agent(
                ResearchRequest("test"), FakeModel(provider), load_settings({"RUN_TIMEOUT_SECONDS": "1"}),
            )
            assert (result.status, result.tool_calls) == ("deadline", 1)
        assert any(e.status == "cancelled_locally" for e in provider.trace)

    asyncio.run(run())


def test_structured_academic_record_checks():
    paper = Paper(
        "openalex:W123", "Untrusted title", (), 2024, doi="10.1234/example",
        source="openalex", provider="openalex", openalex_id="https://openalex.org/W123",
        source_url="https://openalex.org/W123", access_level="metadata", fetched_at="2026-12-04T00:00:00+00:00",
    )

    def payload(record):
        return json.loads(json.dumps({"source": "openalex", "papers": [asdict(record)]}))

    assert validate_papers(payload(paper), "academic", paper_id=paper.paper_id) == (paper,)
    for bad in (
        replace(paper, is_retracted=True), replace(paper, access_level="full_text"),
        replace(paper, openalex_id="https://openalex.org/W321"),
        replace(paper, source_url="https://openalex.org/W123?api_key=marker"),
        replace(paper, doi="HTTPS://DOI.ORG/10.1234/example"), replace(paper, fetched_at="2026-12-04"),
    ):
        with pytest.raises(ValueError):
            validate_papers(payload(bad), "academic", paper_id=paper.paper_id)


def test_academic_mode_requires_explicit_credentials(monkeypatch):
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)

    async def run():
        provider = MCPAcademicProvider("academic")
        with pytest.raises(MCPClientError, match="^academic_key_required$"):
            async with provider.connect():
                pytest.fail("academic connection started without credentials")

    asyncio.run(run())


@pytest.fixture
def academic_peer(monkeypatch, tmp_path, processes):
    return _start_academic_peer(monkeypatch, tmp_path, "metadata")


@pytest.fixture
def academic_abstract_peer(monkeypatch, tmp_path, processes):
    return _start_academic_peer(monkeypatch, tmp_path, "abstract")


@pytest.fixture
def academic_refresh_peer(monkeypatch, tmp_path, processes):
    return _start_academic_peer(monkeypatch, tmp_path, "refresh")


def _start_academic_peer(monkeypatch, tmp_path, access, *, epoch_journal=None):
    marker = tmp_path / "requests"
    script = tmp_path / "academic_peer.py"
    script.write_text("""
import asyncio
import sys
import sqlite3
from contextlib import closing
import httpx
from pathlib import Path
from functools import partial
from researchpilot.academic_accounting import append_event
from researchpilot.cache import PaperCache
from researchpilot.openalex import OpenAlexProvider
from researchpilot.mcp_integration.server import serve, serve_academic

marker = Path(sys.argv[1])
work = {"id": "https://openalex.org/W123", "title": "Mock academic metadata", "publication_year": 2024,
        "is_retracted": False, "primary_location": {"landing_page_url": "https://example.org/?token=private"}}
scenario = sys.argv[2]
accounting = Path(sys.argv[3]) if len(sys.argv) > 3 else marker.with_suffix(".accounting")
epoch_journal = Path(sys.argv[4]) if len(sys.argv) > 4 else None
if scenario in ("abstract", "refresh") or scenario.startswith("review_"):
    work["abstract_inverted_index"] = {"Academic": [0], "retrieval": [1]}

def transport(request):
    assert request.url.host == "api.openalex.org"
    assert request.url.params["api_key"] == "mock-key"
    if epoch_journal is not None:
        with closing(sqlite3.connect(epoch_journal)) as db:
            assert db.execute("SELECT reserved_usd,status FROM prospective_run").fetchall() == [
                ("3.710592", "unresolved")
            ]
        assert accounting.read_text().splitlines()[-1].endswith(" started")
    with marker.open("a") as log:
        log.write(request.url.path + "\\n")
    if request.url.path == "/rate-limit":
        if scenario == "review_startup_auth":
            return httpx.Response(401, text="raw private response")
        remaining = 0 if scenario == "review_startup_quota" else 1
        if scenario == "review_mid_quota" and marker.read_text().count("/rate-limit") == 2:
            remaining = 0
        return httpx.Response(200, json={"rate_limit": {"daily_budget_usd": 1, "prepaid_balance_usd": 0,
                              "daily_remaining_usd": remaining, "endpoint_costs_usd": {"search": 0.001, "singleton": 0}}})
    if request.url.path == "/works":
        if scenario == "review_mid_auth" or (scenario == "review_auth_after_evidence" and "later" in request.url.params["search"]):
            return httpx.Response(403, text="raw private response")
        if scenario == "review_network":
            raise httpx.ConnectError("raw private response", request=request)
        return httpx.Response(200, json={"results": [work], "meta": {"count": 1}})
    assert request.url.path == "/works/W123"
    state = marker.with_suffix(".state")
    if state.exists():
        mode = state.read_text()
        if mode == "network_failure":
            raise httpx.ConnectError("mock upstream unavailable", request=request)
        if mode == "retracted":
            return httpx.Response(200, json=work | {"is_retracted": True})
    return httpx.Response(200, json=work)

async def main():
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        cache = PaperCache(marker.with_suffix(".sqlite3"), 60)
        provider = OpenAlexProvider(
            http, api_key="mock-key", cache=cache, retries=0, refresh_singletons=sys.argv[2] == "refresh",
            account_event=partial(append_event, accounting, durable=epoch_journal is not None),
        )
        if scenario.startswith("review_"):
            await serve_academic(provider)
        else:
            await serve(provider, "academic")

asyncio.run(main())
""")

    @asynccontextmanager
    async def transport(mode, trace):
        assert mode == "academic"
        server = StdioServerParameters(command=sys.executable, args=["-I", str(script), str(marker), access])
        try:
            async with stdio_client(server, errlog=subprocess.DEVNULL) as (reader, writer):
                yield adapter._TracedReader(reader, trace), adapter._TracedWriter(writer, trace)
        finally:
            from researchpilot.academic_accounting import read_accounting

            trace.academic_http_accounting = read_accounting(marker.with_suffix(".accounting"))

    monkeypatch.setenv("OPENALEX_API_KEY", "mock-key")
    if epoch_journal is None:
        monkeypatch.setattr(adapter, "_transport", transport)
    else:
        def mock_peer(*, command, args, env):
            assert "--durable-accounting" in args
            accounting = args[args.index("--accounting") + 1]
            return StdioServerParameters(
                command=command,
                args=["-I", str(script), str(marker), access, accounting, str(epoch_journal)],
                env=env,
            )

        monkeypatch.setattr(adapter, "StdioServerParameters", mock_peer)
    return marker


def test_academic_stdio_uses_mock_quota_and_cache(academic_peer):
    async def run():
        provider = MCPAcademicProvider("academic")
        async with provider.connect():
            hits = await provider.search_papers("retrieval", limit=1)
            assert len(hits) == 1
            assert await provider.search_papers("retrieval", limit=1) == hits
            paper = await provider.get_paper(hits[0].paper_id)
            assert paper.access_level == "metadata" and paper.provider == "openalex"
            assert paper.paper_id == "openalex:W123"
            assert paper.source_url == "https://openalex.org/W123"
            # The existing factory still gives AcademicProvider implementations a bare W ID.
            direct = ToolRegistry.for_academic(provider)
            observation = await direct.execute(
                ToolCall("legacy-factory", GET, '{"paper_id":"openalex:W123"}'), ResearchRequest("retrieval"),
            )
            assert observation.papers == (paper,)
        assert academic_peer.read_text().splitlines() == ["/rate-limit", "/works", "/works/W123"]

    asyncio.run(run())


@pytest.mark.skipif(find_spec("chromadb") is None, reason="requires local RAG")
def test_host_registry_combines_mcp_papers_with_local_evidence(academic_abstract_peer, tmp_path):
    evidence = ChromaEvidenceStore(tmp_path / "index", FakeEmbedding(), "academic")

    async def run():
        provider = MCPAcademicProvider("academic")
        async with provider.connect():
            registry = registry_for(provider, provider.mode, evidence=evidence)
            assert {spec["function"]["name"] for spec in registry.specifications} == {SEARCH, GET, RETRIEVE_NAME}
            request = ResearchRequest("retrieval", year_from=2024, year_to=2024, max_papers=1)

            async def call(name, **arguments):
                return await registry.execute(ToolCall(name, name, json.dumps(arguments)), request)

            search = await call(SEARCH, query="retrieval", limit=20)
            assert search.error is None and len(search.papers) == 1
            paper_id = search.papers[0].paper_id
            lookup = await call(GET, paper_id=paper_id)
            assert lookup.error is None and lookup.papers[0].paper_id == "openalex:W123"
            evidence.ingest(lookup.papers[0])
            wire = provider.trace
            result = await call(RETRIEVE_NAME, query="retrieval", paper_ids=[paper_id], k=1)
            assert result.error is None and result.retrieval is not None
            (hit,) = result.retrieval.evidence
            assert (hit.paper_id, hit.year, hit.corpus) == (paper_id, 2024, "academic")
            assert (await call(RETRIEVE_NAME, query="retrieval", paper_ids=["fixture-1"], k=1)).error == (
                "invalid_arguments"
            )
            assert provider.trace == wire

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["academic", "synthetic"])
def test_mcp_registry_rejects_mismatched_evidence_corpus(mode):
    from types import SimpleNamespace

    backend = SimpleNamespace(
        corpus="academic" if mode == "synthetic" else "synthetic",
        retrieve_evidence=lambda *args: pytest.fail("mismatched backend executed"),
    )
    provider = MCPAcademicProvider(mode)
    with pytest.raises(ValueError, match="Evidence backend does not match registry mode"):
        registry_for(provider, mode, evidence=backend)
    with pytest.raises(ValueError, match="Paper provider does not match registry mode"):
        registry_for(provider, backend.corpus, evidence=backend)


def _run_graph_source_refresh(tmp_path, marker, change):
    from researchpilot.research_demo import ScriptedAssessor, ScriptedPlanner
    from researchpilot.research_graph import Dependencies, run_research
    from researchpilot.research_report import Claim
    from researchpilot.schemas import InvestigationContext, ToolResult

    paper_id = "openalex:W123"

    class Assessor(ScriptedAssessor):
        async def assess(self, plan, answer, evidence):
            if evidence:
                assert len(evidence) == 1 and store.validate_evidence(evidence[0])
                return (Claim("q1", "Scripted assessment of fixture text.", (evidence[0].evidence_id,), "supported"),)
            return ()

    class Investigator:
        def __init__(self):
            self.step = 0

        async def complete(self, messages):
            self.step += 1
            last = messages[-1]
            if self.step in (1, 6):
                tool, arguments = SEARCH, {"query": "retrieval", "limit": 1}
            elif self.step in (2, 5):
                if self.step == 5:
                    assert isinstance(last, InvestigationContext) and last.missing_subquestions == ("q2",)
                    marker.with_suffix(".state").write_text(change)
                tool, arguments = GET, {"paper_id": paper_id}
            elif self.step == 3:
                assert isinstance(last, ToolResult) and len(last.papers) == 1
                tool, arguments = RETRIEVE_NAME, {"query": "retrieval", "paper_ids": [paper_id], "k": 1}
            else:
                assert isinstance(last, ToolResult)
                if self.step == 4:
                    assert last.retrieval and last.retrieval.evidence
                if self.step == 7:
                    assert not last.papers  # A still-cached search cannot restore this source.
                return ModelReply(answer="Assess the current verified evidence.")
            return ModelReply(calls=(ToolCall(f"step-{self.step}", tool, json.dumps(arguments)),))

    store = ChromaEvidenceStore(tmp_path / "refresh-index", FakeEmbedding(), "academic")

    async def run():
        provider = MCPAcademicProvider("academic")
        async with provider.connect():
            registry = registry_for(provider, provider.mode, evidence=store)
            deps = Dependencies(Investigator(), ScriptedPlanner(), Assessor(), registry, store)
            result = await run_research(
                ResearchRequest("What is supported?", max_papers=1), deps,
                load_settings({"MAX_RESEARCH_RETRIES": "1"}),
            )
        return result, provider.trace

    result, trace = asyncio.run(run())
    assert any(event.evidence_ids for event in result.trace)
    calls = [event.tool for event in trace if event.method == "tools/call" and event.request_id is not None]
    assert calls == [SEARCH, GET, GET, SEARCH]
    assert marker.read_text().splitlines() == ["/rate-limit", "/works", "/works/W123", "/works/W123"]
    assert result.selected_count == result.candidate_count == 1
    assert (result.report.status, result.report.termination) == ("partial", "search_limit")
    assert not result.report.evidence and not result.report.references
    assert result.report.missing_subquestions == ("q1", "q2")
    (claim,) = result.report.findings
    assert claim.assessment == "insufficient" and not claim.evidence_ids
    (issue,) = result.report.source_issues
    assert issue.paper_id == paper_id
    assert f"{paper_id} — Mock academic metadata" not in result.report.render()
    return issue, result


@pytest.mark.skipif(find_spec("langgraph") is None or find_spec("chromadb") is None, reason="requires graph and RAG")
def test_graph_stdio_source_retraction_invalidation(academic_refresh_peer, tmp_path, processes):
    issue, result = _run_graph_source_refresh(tmp_path, academic_refresh_peer, "retracted")
    assert issue.status == "retracted"
    assert "confirmed retraction" in result.report.render()
    assert processes[0].returncode == 0


@pytest.mark.skipif(find_spec("langgraph") is None or find_spec("chromadb") is None, reason="requires graph and RAG")
def test_graph_stdio_source_refresh_failure_is_not_retraction(academic_refresh_peer, tmp_path, processes):
    issue, result = _run_graph_source_refresh(tmp_path, academic_refresh_peer, "network_failure")
    assert issue.status == "freshness_unverified"
    assert "confirmed retraction" not in result.report.render()
    assert processes[0].returncode == 0


def test_mcp_retraction_status_is_bound_to_the_requested_singleton():
    from researchpilot.schemas import SourceIneligible

    status = {"source": "openalex", "papers": [], "retracted_paper_id": "openalex:W123"}
    with pytest.raises(SourceIneligible) as error:
        validate_papers(status, "academic", paper_id="openalex:W123")
    assert error.value.issue.status == "retracted"
    for mode, expected in (("academic", None), ("academic", "openalex:W456"), ("synthetic", "fixture-1")):
        with pytest.raises(ValueError):
            validate_papers(status, mode, paper_id=expected)


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
def test_academic_model_stdio_chroma_application(academic_abstract_peer, tmp_path):
    _academic_model_stdio_chroma_application(academic_abstract_peer, tmp_path)


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
@pytest.mark.parametrize("bad_usage", [False, True])
def test_experimental_model_stdio_chroma_application(monkeypatch, tmp_path, bad_usage):
    peer = _start_academic_peer(monkeypatch, tmp_path, "review_experimental")
    _academic_model_stdio_chroma_application(peer, tmp_path, experimental=True, bad_usage=bad_usage)


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
def test_recovery_uses_day07c_application_workflow(monkeypatch, tmp_path, recovery_incident_factory):
    journal, access, original = recovery_incident_factory(paper_key="mock-key")
    pid = original._terms(original.approval.price)
    peer = _start_academic_peer(monkeypatch, tmp_path, "review_experimental")
    _academic_model_stdio_chroma_application(peer, tmp_path, experimental=True, recovery_access=access())

    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT terms,runs,reserved,active,suspended FROM approval").fetchall() == [
            (pid, 1, "2.473728", 1, 1),
        ]
        assert db.execute("SELECT status FROM run_audit").fetchall() == [("failed",)]
        assert db.execute("SELECT status FROM run1_recovery_audit").fetchall() == [("complete",)]


def _academic_model_stdio_chroma_application(
    academic_abstract_peer, tmp_path, *, experimental=False, bad_usage=False, recovery_access=None,
):
    from datetime import date
    from decimal import Decimal

    import httpx
    from fastapi.testclient import TestClient

    from researchpilot.application.academic import APPROVED_MODEL, AcademicAccess, LiveApproval, Price
    from researchpilot.application.api import create_app
    from researchpilot.application.academic import QUESTIONS, BillingAuthorization
    from researchpilot.application.export import markdown
    from researchpilot.application.live import _proposed_grant
    from researchpilot.application.service import ResearchService

    question = "What retrieval result does this public mock abstract establish?"
    model = APPROVED_MODEL
    today = date.today()
    price = Price(model, Decimal("1"), Decimal("2"), today)
    grant = LiveApproval("openai", model, frozenset({question}), 1, 5, 20_000, 23_000, 800,
                         Decimal("1"), price, today, 49, today)
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": model, "OPENAI_API_KEY": "model-placeholder",
        "OPENALEX_API_KEY": "mock-key", "MAX_RESEARCH_RETRIES": "0",
    })
    if experimental:
        question = QUESTIONS[0]
        grant = _proposed_grant(
            today, today, None, BillingAuthorization("owner_accepted_estimate", today, True, Decimal("5.00"),
                                                    "standard_global"),
        )
        settings = load_settings({
            "LLM_PROVIDER": "openai", "LLM_MODEL": model, "OPENAI_API_KEY": "model-placeholder",
            "OPENALEX_API_KEY": "mock-key",
        })
    turns = []

    def respond(request):
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == model and body["service_tier"] == "default"
        stage = len(turns)
        turns.append(stage)
        call = None
        if stage == 0:
            assert question in body["messages"][1]["content"]
            reply = json.dumps({"objectives": ["Identify retrieval evidence", "Check results and limitations"]})
        elif stage == 1:
            assert body["tool_choice"] == "auto"
            assert {row["function"]["name"] for row in body["tools"]} == {SEARCH, GET, RETRIEVE_NAME}
            call = SEARCH, {"query": "academic retrieval", "limit": 1}
        elif stage == 2:
            observation = json.loads(body["messages"][-1]["content"])
            assert observation["papers"][0]["paper_id"] == "openalex:W123"
            assert observation["retrieval_eligibility"]["eligible_paper_ids"] == ["openalex:W123"]
            spec = next(tool["function"] for tool in body["tools"] if tool["function"]["name"] == RETRIEVE_NAME)
            assert spec["parameters"]["properties"]["paper_ids"]["maxItems"] == 5
            call = RETRIEVE_NAME, {"query": "Academic retrieval", "paper_ids": ["openalex:W123"], "k": 1}
        elif stage == 3:
            observation = json.loads(body["messages"][-1]["content"])
            assert observation["retrieval"]["evidence"][0]["excerpt"] == "Academic retrieval"
            reply = "The abstract mentions academic retrieval but provides no result."
        else:
            assert stage == 4
            assert body["response_format"]["json_schema"]["name"] == "research_assessment"
            evidence = json.loads(body["messages"][-1]["content"])["evidence"]
            reply = json.dumps({"claims": [
                {"subquestion_id": "q1", "text": evidence[0]["excerpt"], "assessment": "supported",
                 "evidence_ids": [evidence[0]["evidence_id"]]},
                {"subquestion_id": "q2", "text": "No result is described.", "assessment": "insufficient",
                 "evidence_ids": []} if not experimental else
                {"subquestion_id": "q2", "text": evidence[0]["excerpt"], "assessment": "supported",
                 "evidence_ids": [evidence[0]["evidence_id"]]},
            ]})
        message = {"role": "assistant", "content": None if call else reply}
        if call:
            message["tool_calls"] = [{
                "id": f"call-{stage}", "type": "function",
                "function": {"name": call[0], "arguments": json.dumps(call[1])},
            }]
        return httpx.Response(200, json={
            "model": model, "service_tier": "default", "usage": None if bad_usage and stage == 1 else
            {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            "choices": [{"finish_reason": "tool_calls" if call else "stop", "message": message}],
        })

    with TestClient(create_app()) as client:
        disabled = client.post("/research", json={"question": question, "mode": "academic"})
        assert disabled.status_code == 422
        assert disabled.headers["X-ResearchPilot-Reason"] == "academic_disabled"

    if recovery_access is None:
        journal = tmp_path / "grant.sqlite3"
        AcademicAccess.initialize_journal(journal)
        access = AcademicAccess(grant, settings, tmp_path, journal=journal, expected_run=1 if experimental else None)
    else:
        access = recovery_access
    service = ResearchService(
        academic=access, evidence_first=False,
        embedding_factory=lambda _: FakeEmbedding(),
        model_transport=httpx.MockTransport(respond),
    )
    if experimental:
        with TestClient(create_app(service)) as client:
            rejected = client.post("/research", json={"question": question, "mode": "academic"})
            assert rejected.json()["error"]["code"] == "academic_experimental_operator_required"
            if recovery_access is not None:
                forged = client.post("/research", json={"question": question, "mode": "academic", "operator_run": True})
                assert forged.status_code == 422
        run = asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=True))
        report = run.run.report
        meta = json.loads(report.to_json())["execution"]
        assert meta["billing_bound_status"] == "owner_accepted_estimate"
        assert meta["input_bound_verified_on"] is None
        assert meta["reserved_estimated_usd"] == "2.473728"
        assert meta["per_run_estimated_ceiling_usd"] == "2.50"
        assert meta["aggregate_estimated_ceiling_usd"] == "5.00"
        assert meta["actual_billed_usd"] is None
        if recovery_access is not None:
            assert meta["recovery"]["aggregate_reserved_usd"] == "4.947456"
            assert meta["recovery"]["original_reconciliation"]["status"] == "dashboard_aggregate_consistent"
        assert meta["unknown_usage_attempts"] == int(bad_usage)
        accounting = meta["academic_http_accounting"]
        assert accounting["status"] == "recorded"
        assert accounting["http_attempts"] == (1 if bad_usage else 3)
        assert accounting["quota"] == (1 if bad_usage else 2)
        assert accounting["search_page"] == int(not bad_usage)
        assert accounting["singleton"] == 0
        assert [record["dispatch"] for record in accounting["requests"]] == ([0] if bad_usage else [0, 1, 1])
        assert b'"actual_billed_usd": null' in markdown(run)
        assert b'"billing_bound_status": "owner_accepted_estimate"' in markdown(run)
        assert turns == list(range(2 if bad_usage else 5))
        assert academic_abstract_peer.read_text().splitlines() == (["/rate-limit"] if bad_usage else ["/rate-limit", "/rate-limit", "/works"])
        assert report.termination == ("provider_error" if bad_usage else "sufficient")
        return
    with TestClient(create_app(service)) as client:
        response = client.post("/research", json={"question": question, "mode": "academic"})
        assert response.status_code == 200
        result = response.json()
        report = result["report"]
        assert report["status"] == "partial" and report["assessment_source"] == "model"
        assert report["missing_subquestions"] == ["q2"]
        assert report["evidence"][0]["access_level"] == "abstract"
        assert report["execution"]["provider_attempts"] == report["usage"]["model_calls"] == 5
        assert report["execution"]["reported_input_tokens"] == 500
        assert report["execution"]["actual_billed_usd"] is None
        assert report["execution"]["reported_model"] == model
        assert result["usage"]["tool_calls"] == 2
        path = f"/runs/{result['run_id']}/report"
        assert client.get(path + "?format=json").json() == report
        assert "Academic research with model assessment." in client.get(path).text
        assert client.post("/research", json={"question": question, "mode": "academic"}).status_code == 403
    assert academic_abstract_peer.read_text().splitlines() == ["/rate-limit", "/works"]
    assert turns == list(range(5))


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
@pytest.mark.parametrize(("scenario", "reason", "attempts"), [
    ("review_startup_auth", "academic_authentication_failed", 0),
    ("review_startup_quota", "academic_free_quota_exhausted", 0),
    ("review_mid_quota", "academic_free_quota_exhausted", 2),
    ("review_mid_auth", "academic_authentication_failed", 2),
    ("review_auth_after_evidence", "academic_authentication_failed", 4),
    ("review_cancel", "cancelled", 1),
    ("review_network", "search_limit", 4),
    ("review_boundary_failure", "service_failure", 4),
])
def test_academic_fatal_stops_paid_stdio(monkeypatch, tmp_path, processes, scenario, reason, attempts):
    import sqlite3
    from contextlib import closing
    from datetime import date
    from decimal import Decimal

    import httpx

    from researchpilot.application import service as service_module
    from researchpilot.application.academic import APPROVED_MODEL, AcademicAccess, LiveApproval, Price
    from researchpilot.application.ledger import InvalidReport

    marker = _start_academic_peer(monkeypatch, tmp_path, scenario)
    question = "Public academic test question"
    today = date.today()
    price = Price(APPROVED_MODEL, Decimal("1"), Decimal("2"), today)
    grant = LiveApproval("openai", APPROVED_MODEL, frozenset({question}), 1, 5, 20_000, 23_000, 800,
                         Decimal("1"), price, today, 49, today)
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": APPROVED_MODEL, "OPENAI_API_KEY": "model-placeholder",
        "OPENALEX_API_KEY": "mock-key", "MAX_RESEARCH_RETRIES": "0",
    })
    turns = []
    journal = tmp_path / "grant.sqlite3"
    AcademicAccess.initialize_journal(journal)

    parent = None

    async def respond(request):
        stage = len(turns)
        assert stage < attempts
        with closing(sqlite3.connect(journal)) as db:
            assert db.execute("SELECT status FROM attempt_audit WHERE ordinal=?", (stage + 1,)).fetchone() == (
                "unresolved",
            )
        turns.append(stage)
        if scenario == "review_cancel":
            parent.cancel()
            await asyncio.Future()
        content = ('{"objectives":["Identify the evidence","Assess the result"]}', None,
                   "The search did not establish an answer.", '{"claims":[]}')[stage]
        message = {"role": "assistant", "content": content}
        if stage == 1:
            message["tool_calls"] = [{"id": "academic-search", "type": "function", "function": {
                "name": SEARCH, "arguments": '{"query":"academic retrieval","limit":1}',
            }}]
        if scenario == "review_auth_after_evidence" and stage in (2, 3):
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"academic-next-{stage}", "type": "function",
                "function": {
                    "name": RETRIEVE_NAME if stage == 2 else SEARCH,
                    "arguments": ('{"query":"academic retrieval","paper_ids":["openalex:W123"],"k":1}'
                                  if stage == 2 else '{"query":"later search","limit":1}'),
                },
            }]}
        if stage == 2 and scenario == "review_network":
            assert json.loads(json.loads(request.content)["messages"][-1]["content"])["error"] == "tool_failure"
        return httpx.Response(200, json={
            "model": APPROVED_MODEL, "service_tier": "default",
            "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            "choices": [{"finish_reason": "tool_calls" if "tool_calls" in message else "stop", "message": message}],
        })

    service = service_module.ResearchService(
        academic=AcademicAccess(grant, settings, tmp_path, journal=journal), evidence_first=False,
        embedding_factory=lambda _: FakeEmbedding(), model_transport=httpx.MockTransport(respond),
    )
    async def run():
        nonlocal parent
        parent = asyncio.current_task()
        return await service.research(ResearchRequest(question), "academic")

    if scenario == "review_boundary_failure":
        def reject(*_args):
            raise InvalidReport("private report detail")

        monkeypatch.setattr(service_module, "verify_report", reject)
        with pytest.raises(InvalidReport):
            asyncio.run(run())
    elif scenario == "review_cancel":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run())
    else:
        stored = asyncio.run(run())
        assert stored.run.report.termination == reason
        assert stored.run.report.execution["provider_attempts"] == attempts
        assert stored.protocol_trace[-1].status == "context_closed"
        assert "raw private response" not in stored.run.report.to_json()
        if scenario == "review_auth_after_evidence":
            assert stored.run.report.status == "partial"
            assert [item.paper_id for item in stored.run.report.evidence] == ["openalex:W123"]
    assert len(turns) == attempts
    assert marker.read_text().splitlines()[0] == "/rate-limit"
    assert processes and all(child.returncode is not None for child in processes)
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT reason FROM run_audit").fetchone() == (reason,)
        assert db.execute("SELECT status, input_tokens, output_tokens FROM attempt_audit ORDER BY ordinal").fetchall() == (
            [("cancelled", None, None)] if scenario == "review_cancel" else [("response", 100, 25)] * attempts
        )
        assert Decimal(db.execute("SELECT reserved FROM approval").fetchone()[0]) == Decimal("0.123")


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
def test_evidence_first_academic_stdio_chroma_application(monkeypatch, tmp_path):
    _evidence_first_application(monkeypatch, tmp_path)


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
def test_prospective_evidence_first_academic_stdio_chroma_application(monkeypatch, tmp_path, prospective_incident):
    _evidence_first_application(monkeypatch, tmp_path, prospective_incident)


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
@pytest.mark.parametrize("export_failure", [False, True])
def test_epoch_evidence_first_academic_stdio_chroma_application(monkeypatch, tmp_path, prospective_incident, export_failure):
    _evidence_first_application(monkeypatch, tmp_path, prospective_incident, epoch_run=True, export_failure=export_failure)


def _evidence_first_application(monkeypatch, tmp_path, incident=None, *, epoch_run=False, export_failure=False):
    """Mock upstream model and paper HTTP while running the real host workflow."""
    import os
    from datetime import date
    from decimal import Decimal

    import httpx

    from researchpilot.application.academic import APPROVED_MODEL, AcademicAccess, AcademicUnavailable, LiveApproval, Price
    from researchpilot.application.service import ResearchService
    from researchpilot.embeddings import MiniLMEmbedding
    from researchpilot.model_research import EVIDENCE_FIRST_PROMPT_VERSION

    prospective = incident is not None
    output = tmp_path / "epoch-output"
    epoch_journal = tmp_path / "epoch-private" / "epoch.sqlite3" if epoch_run else None
    peer = _start_academic_peer(monkeypatch, tmp_path, "review_experimental", epoch_journal=epoch_journal)
    question = "What academic retrieval topic does the mock abstract mention?"
    today = date.today()
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": APPROVED_MODEL, "OPENAI_API_KEY": "model-placeholder",
        "OPENALEX_API_KEY": "mock-key", "MAX_RESEARCH_RETRIES": "0",
    })
    journal = tmp_path / "baseline-grant.sqlite3"
    AcademicAccess.initialize_journal(journal)
    grant = LiveApproval(
        "openai", APPROVED_MODEL, frozenset({question}), 1, 8, 60_000, 65_536, 2048, Decimal("1"),
        Price(APPROVED_MODEL, Decimal("0.75"), Decimal("4.50"), today), today, 49, today,
    )
    access = AcademicAccess(grant, settings, tmp_path, journal=journal)
    if epoch_run:
        from researchpilot.application import epoch
        from researchpilot.application import live

        _, revision, build_access, _ = incident
        template = build_access()
        epoch_journal.parent.mkdir(mode=0o700)
        output.mkdir(mode=0o700)
        epoch.provision_epoch(epoch_journal, revision, approved=True)
        question = epoch.EPOCH_SLOTS["A2"]
        approval = epoch.EpochApproval(
            "A2", question, revision, True, True, epoch.pacific_today(), epoch.pacific_today(), epoch.pacific_today(),
        )
        access = epoch.EpochAccess(
            template.settings, tmp_path, journal=epoch_journal, execution=approval,
            price=template.approval.price, quota_verified_on=template.approval.openalex_quota_verified_on,
            billing=template.approval.billing, accounting_path=output / "academic-http.log",
        )
    elif prospective:
        from researchpilot.application import experiments
        from researchpilot.application.live import _export_result

        journal, revision, build_access, _ = incident
        experiments.provision(journal, revision, approved=True)
        # The fixture already consumed Run 1B, and the mock investigator receives the fixed question.
        question = experiments.SLOTS["A"]
        access = build_access()
    calls = []

    def respond(request):
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        body = json.loads(request.content)
        schema = body.get("response_format", {}).get("json_schema", {}).get("name")
        calls.append(schema)
        if epoch_run:
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(epoch_journal)) as db:
                assert db.execute("SELECT reserved_usd,status FROM prospective_run").fetchone() == (
                    "3.710592", "unresolved",
                )
                assert db.execute("SELECT status FROM attempt_audit ORDER BY ordinal DESC LIMIT 1").fetchone() == (
                    "unresolved",
                )
        content = json.loads(body["messages"][-1]["content"])
        message = {"role": "assistant"}
        if schema == "research_plan":
            message["content"] = json.dumps({"objectives": [
                "Identify the academic retrieval topic", "Check the abstract wording",
            ]})
        elif schema is None:
            assert calls.count(None) <= 2
            if calls.count(None) == 2:
                assert body["messages"][-1]["role"] == "tool"
                assert content["papers"] and content["retrieval_eligibility"]["eligible_paper_ids"] == []
            message.update(content=None, tool_calls=[{
                "id": f"search-{len(calls)}", "type": "function", "function": {
                    "name": SEARCH,
                    "arguments": json.dumps({"query": f"academic retrieval {len(calls)}", "limit": 1}),
                },
            }])
        elif schema == "evidence_gaps":
            assert prospective and content["evidence"]
            message["content"] = json.dumps({"missing_objectives": [], "conflicting_objectives": []})
        elif schema == "evidence_synthesis":
            assert content["sources_metadata"][0]["paper_id"] == "openalex:W123"
            assert content["evidence"][0]["excerpt"] == "Academic retrieval"
            assert "messages" not in content
            message["content"] = json.dumps({"draft": "The abstract mentions academic retrieval."})
        else:
            assert schema == "research_assessment"
            assert content["draft"] == "The abstract mentions academic retrieval."
            evidence_id = content["evidence"][0]["evidence_id"]
            message["content"] = json.dumps({"claims": [
                {"subquestion_id": objective, "text": "The abstract mentions academic retrieval.",
                 "evidence_ids": [evidence_id], "assessment": "supported"}
                for objective in ("q1", "q2")
            ]})
        return httpx.Response(200, json={
            "model": APPROVED_MODEL, "service_tier": "default",
            "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            "choices": [{"finish_reason": "tool_calls" if schema is None else "stop", "message": message}],
        })

    minilm = None if epoch_run else os.getenv("RESEARCHPILOT_TEST_MINILM_CACHE")
    if minilm:
        access.cache_dir = Path(minilm)
    service = ResearchService(
        academic=access,
        embedding_factory=MiniLMEmbedding if minilm else lambda _: FakeEmbedding(),
        model_transport=httpx.MockTransport(respond),
        academic_provider_factory=(
            (lambda: MCPAcademicProvider("academic", accounting_path=access.accounting_path)) if epoch_run else None
        ),
    )
    if prospective:
        assert not service.academic_enabled
        with pytest.raises(AcademicUnavailable):
            asyncio.run(service.research(ResearchRequest(question), "academic"))
    stored = asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=prospective))
    report = stored.run.report
    assert calls == ["research_plan", None, None, *(["evidence_gaps"] if prospective else []),
                     "evidence_synthesis", "research_assessment"]
    assert report.status == "complete"
    assert len(report.evidence) == 1
    assert all(finding.evidence_ids == (report.evidence[0].evidence_id,) for finding in report.findings)
    assert report.execution["prompt_version"] == EVIDENCE_FIRST_PROMPT_VERSION
    assert report.execution["provider_attempts"] == (6 if prospective else 5)
    if minilm:
        assert report.execution["embedding"]["dimension"] == 384
    assert report.execution["academic_http_accounting"]["http_attempts"] == 5
    assert peer.read_text().splitlines() == ["/rate-limit", "/rate-limit", "/works", "/rate-limit", "/works"]
    assert any(e.node == "evidence_acquisition" and e.status == "retrieved" for e in stored.run.trace)

    if epoch_run:
        import sqlite3
        from contextlib import closing

        with closing(sqlite3.connect(epoch_journal)) as db:
            assert db.execute("SELECT ordinal,status FROM attempt_audit ORDER BY ordinal").fetchall() == [
                (ordinal, "response") for ordinal in range(1, 7)
            ]
            http = json.loads(db.execute("SELECT evidence FROM epoch_evidence WHERE kind='http'").fetchone()[0])
            assert http["requests"] == 5
        assert epoch.epoch_status(epoch_journal)["review_required"]
        if export_failure:
            write_bytes = Path.write_bytes

            def fail_markdown(path, data):
                if path == output / "report.md":
                    raise OSError("injected write failure")
                return write_bytes(path, data)

            monkeypatch.setattr(Path, "write_bytes", fail_markdown)
            with pytest.raises(OSError, match="injected write failure"):
                live._publish_epoch_result(output, stored, access)
        else:
            live._publish_epoch_result(output, stored, access)
            assert (output / "report.md").stat().st_size > 0
        assert epoch.epoch_status(epoch_journal)["admissions"] == [
            ("A2", stored.run_id, "complete", report.termination, 0),
        ]
        assert epoch.epoch_status(epoch_journal)["aggregate_reserved_usd"] == "12.368640"
        next_approval = replace(approval, slot="B", question=epoch.EPOCH_SLOTS["B"])
        following = epoch.EpochAccess(
            template.settings, tmp_path, journal=epoch_journal, execution=next_approval,
            price=template.approval.price, quota_verified_on=template.approval.openalex_quota_verified_on,
            billing=template.approval.billing, accounting_path=tmp_path / "next-http.log",
        )
        with pytest.raises(AcademicUnavailable, match="review_required"):
            following.reserve(next_approval.question, operator_run=True)
        disposition = epoch.EpochReview(stored.run_id, "fixture external reviewer", "reconciled", "Mock records", "continue")
        if export_failure:
            with pytest.raises(AcademicUnavailable, match="integrity_review_required"):
                epoch.record_epoch_review(epoch_journal, revision, disposition, owner_approved=True)
        else:
            epoch.record_epoch_review(epoch_journal, revision, disposition, owner_approved=True)
            assert not epoch.epoch_status(epoch_journal)["review_required"]
    elif prospective:
        assert "recovery" not in report.execution
        assert report.execution["experiment"]["slot"] == "A"
        assert report.execution["aggregate_estimated_ceiling_usd"] == "50.00"
        assert experiments.status(journal)["admissions"] == [("A", stored.run_id, "complete", report.termination, 0)]
        _export_result(tmp_path, stored)
        assert json.loads((tmp_path / "report.json").read_text())["status"] == "complete"
        assert (tmp_path / "report.md").stat().st_size > 0


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "fastapi", "langgraph")),
    reason="requires the full application profile",
)
@pytest.mark.parametrize("scenario", ["abstract", "method", "priority", "rejected", "stale"])
def test_controlled_academic_mixed_comparison(monkeypatch, tmp_path, prospective_incident, scenario):
    from contextlib import closing
    from hashlib import sha256
    import os
    import sqlite3

    import httpx

    from researchpilot.academic_evidence import AcademicLocalPDF, AcademicMixedEvidence
    from researchpilot.application import epoch, live
    from researchpilot.application.academic import APPROVED_MODEL, AcademicUnavailable
    from researchpilot.application.service import ResearchService
    from researchpilot.documents import LocalPDFBinding
    from researchpilot.embeddings import MiniLMEmbedding
    from researchpilot.full_text import FullTextAccess
    from tests.test_day07k import pdf_bytes

    question = {
        "abstract": "What topic does the fictional research evaluate?",
        "method": "How does academic retrieval break score ties?",
        "priority": "Which original paper introduced academic retrieval?",
        "rejected": "How does academic retrieval break score ties?",
        "stale": "How does academic retrieval break score ties?",
    }[scenario]
    pages = pdf_bytes(("Academic retrieval is evaluated.", "Academic retrieval breaks score ties using an earlier checksum."))
    rights = FullTextAccess("authorized_local", usage="permitted", redistribution="permitted", license="CC0-1.0")
    _, revision, build_access, _ = prospective_incident
    template = build_access()
    observations = {}
    for mixed in ((True,) if scenario in ("rejected", "stale") else (False, True)):
        root = tmp_path / ("mixed" if mixed else "abstract")
        root.mkdir(mode=0o700)
        journal = root / "epoch.sqlite3"
        epoch.provision_epoch(journal, revision, approved=True, mixed_evidence=True)
        epoch.bind_epoch_blind(journal, revision, question, approved=True)
        output = root / "out"
        output.mkdir(mode=0o700)
        pdf = root / "private-fixture-name.pdf"
        pdf.write_bytes(pages)
        bindings = tuple(AcademicLocalPDF(root, pdf.name, LocalPDFBinding(
            paper_id, "academic", "Mock academic metadata", None, "first", pdf.name, "fixture", sha256(pages).hexdigest(), rights,
        ), "fixture-private-rights-proof", cloud_excerpt_approved=True) for paper_id in ("openalex:W999", "openalex:W123"))
        if scenario == "rejected":
            present = bindings[1]
            rejected = tuple(replace(present, binding=replace(
                present.binding, slot=slot, expected_pdf_sha256="a" * 64,
            )) for slot in ("bad-one", "bad-two"))
            bindings = (*rejected, *bindings)
        config = AcademicMixedEvidence(
            bindings if mixed else bindings[:1], authorized=True, trusted_offline_fixtures=True,
        )
        approval = epoch.EpochApproval(
            "C", question, revision, True, True, epoch.pacific_today(), epoch.pacific_today(), epoch.pacific_today(),
            mixed_evidence_approved=True, mixed_binding_sha256=config.binding_sha256,
        )
        access = epoch.EpochAccess(
            template.settings, template.cache_dir, journal=journal, execution=approval,
            price=template.approval.price, quota_verified_on=template.approval.openalex_quota_verified_on,
            billing=template.approval.billing, accounting_path=output / "academic-http.log",
        )
        peer = _start_academic_peer(monkeypatch, root, "review_experimental", epoch_journal=journal)
        searches = []
        stores = []

        def store_factory(*args, **kwargs):
            store = ChromaEvidenceStore(*args, **kwargs)
            stores.append(store)
            return store

        def respond(request):
            body = json.loads(request.content)
            assert str(root) not in str(body) and pdf.name not in str(body)
            assert "fixture-private-rights-proof" not in str(body) and "openalex:W999" not in str(body)
            assert str(request.url) == "https://api.openai.com/v1/chat/completions"
            with closing(sqlite3.connect(journal)) as db:
                assert db.execute("SELECT status,reserved_usd FROM prospective_run").fetchone() == ("unresolved", "3.710592")
                assert db.execute("SELECT status FROM attempt_audit ORDER BY ordinal DESC LIMIT 1").fetchone() == ("unresolved",)
            name = body.get("response_format", {}).get("json_schema", {}).get("name")
            context = json.loads(body["messages"][-1]["content"])
            evidence = context.get("evidence", [])
            page = next((item for item in evidence if item.get("physical_page") == 2 and "checksum" in item["excerpt"]), None)
            supported = scenario == "abstract" or (scenario == "method" and page is not None)
            ids = [obj["id"] for obj in context.get("objectives", ())] if name is not None else []
            message = {"role": "assistant"}
            finish = "stop"
            if name is None:
                searches.append("academic retrieval")
                message.update(content=None, tool_calls=[{
                    "id": f"search-{len(searches)}", "type": "function",
                    "function": {"name": SEARCH, "arguments": json.dumps({"query": searches[-1], "limit": 1})},
                }])
                finish = "tool_calls"
            elif name == "research_plan":
                message["content"] = json.dumps({"objectives": ["Identify academic retrieval evidence", "Assess the exact question"]})
            elif name == "evidence_gaps":
                message["content"] = json.dumps({"missing_objectives": [] if supported else ids, "conflicting_objectives": []})
            elif name == "evidence_synthesis":
                if scenario == "stale":
                    assert page is not None
                    stores[0].quarantine_paper("openalex:W123")
                message["content"] = json.dumps({"draft": "Fictional claim." if supported else "Evidence is insufficient."})
            else:
                assert name == "research_assessment"
                cited = page if scenario == "method" and page else evidence[0]
                message["content"] = json.dumps({"claims": [{
                    "subquestion_id": objective, "text": cited["excerpt"].strip(), "evidence_ids": [cited["evidence_id"]],
                    "assessment": "supported" if supported else "insufficient",
                } for objective in ids]})
            return httpx.Response(200, json={
                "model": APPROVED_MODEL, "service_tier": "default",
                "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
                "choices": [{"finish_reason": finish, "message": message}],
            })

        genuine = os.getenv("RESEARCHPILOT_TEST_MIXED_MINILM_CACHE") if mixed and scenario == "method" else None
        if genuine:
            access.cache_dir = Path(genuine)
        service = ResearchService(
            academic=access, academic_mixed=config, store_factory=store_factory,
            academic_provider_factory=lambda: MCPAcademicProvider("academic", accounting_path=access.accounting_path),
            embedding_factory=MiniLMEmbedding if genuine else lambda _: FakeEmbedding(),
            model_transport=httpx.MockTransport(respond),
        )
        with pytest.raises(AcademicUnavailable):
            asyncio.run(service.research(ResearchRequest(question), "academic"))
        if mixed:
            service._academic_mixed = replace(config, authorized=False)
            with pytest.raises(AcademicUnavailable, match="mixed_evidence_approval_required"):
                asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=True))
            service._academic_mixed = replace(config, trusted_offline_fixtures=False)
            with pytest.raises(AcademicUnavailable, match="parser_isolation_unverified"):
                asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=True))
            service._academic_mixed = replace(config, bindings=tuple(reversed(config.bindings)))
            with pytest.raises(AcademicUnavailable, match="mixed_evidence_approval_required"):
                asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=True))
            assert not epoch.epoch_status(journal)["admissions"]
            service._academic_mixed = config
        if scenario == "stale":
            from researchpilot.research_graph import AcademicEvidenceInvalid

            with pytest.raises(AcademicEvidenceInvalid):
                asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=True))
            assert not (output / "report.json").exists()
            assert epoch.epoch_status(journal)["admissions"][0][2:] == ("failed", "service_failure", 1)
            return
        stored = asyncio.run(service.research(ResearchRequest(question), "academic", operator_run=True))
        live._publish_epoch_result(output, stored, access)
        report = stored.run.report
        imports = [e.phase_detail["local_import"] for e in stored.run.trace if e.phase_detail and "local_import" in e.phase_detail]
        assert all(item["paper_id"] == "openalex:W123" for item in imports)
        assert all(e.paper_id == "openalex:W123" for e in report.evidence)
        assert searches and peer.read_text().splitlines()[0] == "/rate-limit"
        assert len(imports) == (2 if scenario == "rejected" else int(mixed and scenario != "abstract"))
        if scenario == "rejected":
            assert all(item["outcome"] == "rejected" for item in imports)
            assert not any(e.pdf for e in report.evidence)
        expected = "complete" if scenario == "abstract" or (mixed and scenario == "method") else "partial"
        assert report.status == expected
        if expected == "partial":
            assert report.missing_subquestions and not report.findings
        if mixed and scenario in ("method", "priority"):
            assert any(e.pdf and e.pdf.physical_page == 2 and "checksum" in e.excerpt for e in report.evidence)
        assert report.usage.model_calls <= 12 and report.usage.tool_calls <= 12
        if genuine:
            assert report.execution["embedding"] == {
                "model": "sentence-transformers/all-MiniLM-L6-v2", "dimension": 384, "content_tokens": 254,
                "revision": "c9745ed1d9f207416be6d2e6f8de32d1f16199bf",
            }
        with closing(sqlite3.connect(journal)) as db:
            assert not epoch._integrity_problem(db)
            assert db.execute("SELECT kind FROM epoch_evidence ORDER BY kind").fetchall() == [("http",), ("publication",)]
            assert db.execute("SELECT COUNT(*) FROM attempt_audit").fetchone() == (report.execution["provider_attempts"],)
        assert epoch.epoch_status(journal)["review_required"]
        observations[mixed] = {
            "status": report.status, "models": report.usage.model_calls, "tools": report.usage.tool_calls,
            "http": report.execution["academic_http_accounting"]["http_attempts"],
            "imports": len(imports), "evidence": len(report.evidence), "pages": sum(e.pdf is not None for e in report.evidence),
            "missing": list(report.missing_subquestions), "termination": report.termination,
            "publication": True, "embedding": report.execution["embedding"]["model"],
        }
    print(f"DAY07M2_COMPARISON {scenario} {json.dumps(observations, sort_keys=True)}")
