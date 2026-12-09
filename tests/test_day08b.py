"""Offline exact retrieval reuse and bounded trace tests."""

import asyncio
import json
from contextlib import closing
from dataclasses import replace
from time import monotonic
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip("langgraph")
pytest.importorskip("chromadb")
pytest.importorskip("mcp")

from researchpilot.agent import RunBudget  # noqa: E402
from researchpilot.embeddings import FakeEmbedding  # noqa: E402
from researchpilot.offline_retrieval import OfflineRetrievalRegistry, RetrievalReuse  # noqa: E402
from researchpilot.providers import OpenAIProvider  # noqa: E402
from researchpilot.research_demo import ScriptedPlanner  # noqa: E402
from researchpilot.research_graph import (  # noqa: E402
    Dependencies, PhasePolicy, _Context, evidence_acquisition, run_research, tool_execution,
)
from researchpilot.retrieval import ChromaEvidenceStore, RetrievalResult  # noqa: E402
from researchpilot.schemas import SourceIssue, ToolCall, ToolResult  # noqa: E402
from researchpilot.tools import RETRIEVE_NAME, SEARCH_NAME  # noqa: E402
from tests.test_day08a import PAPERS, REQUEST, SETTINGS, Assessor, Roles, call_reply, draft_reply  # noqa: E402

IDS = tuple(p.paper_id for p in PAPERS[:2])


def arguments(query="exact", ids=IDS[:1], k=2):
    return json.dumps({"query": query, "paper_ids": ids, "k": k})


def fixture(tmp_path):
    store = ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")
    calls = []
    retrieve = store.retrieve_evidence

    def dispatch(*args, **kwargs):
        calls.append(args)
        return retrieve(*args, **kwargs)

    store.retrieve_evidence = dispatch

    async def search(_):
        return PAPERS

    return store, OfflineRetrievalRegistry(fixture_search=search, evidence=store), calls


def context_for(store, registry):
    deps = Dependencies(None, None, None, registry, store, evidence_roles=Roles())
    return _Context(deps, RunBudget(SETTINGS, monotonic() + 180), retrieval_reuse=RetrievalReuse(12))


def initial_state():
    return {
        "request": REQUEST, "candidates": PAPERS[:2], "selected": IDS, "source_issues": (),
        "observations": (), "messages": (), "evidence": (), "search_history": (), "trace": (),
        "errors": (), "plan": (), "missing": (),
    }


async def step(context, state, args=None, name=RETRIEVE_NAME):
    state["pending"] = (ToolCall(f"call-{context.budget.tool_calls + 1}", name, args or arguments()),)
    state.update(await tool_execution(state, SimpleNamespace(context=context)))
    return state["observations"][-1]


@pytest.mark.parametrize("change", [
    "none", "query", "k", "ids", "id_order", "eligible", "revision", "quarantine", "content",
    "validation", "empty", "failure", "unknown", "malformed", "ineligible", "another_run",
    "tool_limit", "deadline", "correction", "revision_unavailable",
])
def test_reuse_boundaries(tmp_path, change):
    store, registry, calls = fixture(tmp_path)

    async def run():
        for paper in PAPERS[:2]:
            store.ingest(paper)
        context = context_for(store, registry)
        state = initial_state()
        backend = store.retrieve_evidence

        def dispatch(*args, **kwargs):
            if not calls and change in ("empty", "failure"):
                calls.append(args)
                if change == "failure":
                    raise ValueError("fixture backend error")
                return RetrievalResult("synthetic", ())
            return backend(*args, **kwargs)

        store.retrieve_evidence = dispatch
        first_args = arguments(ids=IDS) if change == "id_order" else arguments()
        first = await step(context, state, first_args)
        second_args = {
            "query": arguments(query="Exact"), "k": arguments(k=3), "ids": arguments(ids=IDS),
            "id_order": arguments(ids=IDS[::-1]), "malformed": "{", "ineligible": arguments(ids=("fixture-999",)),
        }.get(change, first_args)
        if change == "eligible":
            state["selected"] = IDS[:1]
        if change in ("revision", "content"):
            i = int(change == "revision")
            paper = replace(PAPERS[i], abstract="A changed fictional archive description.")
            store.ingest(paper)
            state["candidates"] = tuple(paper if p.paper_id == paper.paper_id else p for p in PAPERS[:2])
        if change == "quarantine":
            state["source_issues"] = (SourceIssue(IDS[0], "retracted"),)
        if change == "validation":
            store.validate_evidence = lambda record: False
        if change == "revision_unavailable":
            def unavailable(_):
                raise ValueError("fixture revision unavailable")
            store.corpus_revision = unavailable
        if change == "another_run":
            context = context_for(store, registry)
            state = initial_state()
        if change == "tool_limit":
            context.budget.tool_calls = SETTINGS.max_tool_calls
        if change == "deadline":
            context.budget.expires_at = monotonic() - 1
        if change == "correction":
            state["observations"] += (ToolResult("rejected", argument_recovery=True),)
        second = await step(context, state, second_args, "unrecognized" if change == "unknown" else RETRIEVE_NAME)
        event = state["trace"][-1]
        no_dispatch = {"none", "quarantine", "unknown", "malformed", "ineligible", "tool_limit", "deadline"}
        assert len(calls) == (1 if change in no_dispatch else 2)
        if change not in {"unknown", "tool_limit", "deadline"}:
            assert event.phase_detail["retrieval"]["reused"] == (change == "none")
        if change == "none":
            assert second.call_id != first.call_id and second.retrieval == first.retrieval
            assert context.budget.tool_calls == 2
            assert event.phase_detail["retrieval"]["repeated"] == 1
        if change == "validation":
            assert second.error == "tool_failure"
            novelty = event.phase_detail["retrieval"]
            assert (novelty["accepted"], novelty["new"], novelty["rejected"]) == (0, 0, 1)
        if change in {"quarantine", "malformed", "ineligible", "unknown"}:
            assert second.error in {"unknown_tool", "invalid_arguments"}
        if change in {"tool_limit", "deadline"}:
            assert state["termination"] == change

    with closing(store):
        asyncio.run(run())


def test_cancellation_propagates_before_reusing(tmp_path, monkeypatch):
    store, registry, calls = fixture(tmp_path)

    async def exercise():
        for paper in PAPERS[:2]:
            store.ingest(paper)
        context = context_for(store, registry)
        state = initial_state()
        await step(context, state)
        import researchpilot.research_graph as graph
        local = graph.local_work

        async def cancel(fn, *args, **kwargs):
            result = await local(fn, *args, **kwargs)
            if fn == context.retrieval_reuse.lookup:
                asyncio.current_task().cancel()
            return result

        monkeypatch.setattr(graph, "local_work", cancel)
        with pytest.raises(asyncio.CancelledError):
            await step(context, state)
        assert len(calls) == 1 and len(state["observations"]) == 1 and context.budget.tool_calls == 2

    with closing(store):
        asyncio.run(exercise())


def test_host_skip_policy_unchanged(tmp_path):
    store, registry, calls = fixture(tmp_path)

    async def exercise():
        for paper in PAPERS[:2]:
            store.ingest(paper)
        for enabled in (False, True):
            calls.clear()
            context = context_for(store, registry)
            if not enabled:
                context.retrieval_reuse = None
            context.intent = SimpleNamespace()
            state = initial_state()
            runtime = SimpleNamespace(context=context)
            state.update(await evidence_acquisition(state, runtime))
            state.update(await evidence_acquisition(state, runtime))
            assert len(calls) == context.budget.tool_calls == 1
            assert len(state["trace"][-1].phase_detail["skips"]) == 1

    with closing(store):
        asyncio.run(exercise())


async def controlled(tmp_path, enabled, invalid):
    store, registry, calls = fixture(tmp_path)
    ordinal = 0

    def respond(_):
        nonlocal ordinal
        ordinal += 1
        if ordinal == 1:
            return call_reply(SEARCH_NAME, '{"query":"lantern","limit":9}', ordinal)
        if ordinal == 2 or (ordinal == 7 and not invalid):
            return draft_reply()
        if ordinal == 6:
            store.ingest(replace(PAPERS[1], abstract="A changed fictional record in the eligible set."))
        ids = ("fixture-999",) if ordinal == 7 else IDS[:1]
        return call_reply(RETRIEVE_NAME, arguments(ids=ids, k=3 if ordinal == 5 else 2), ordinal)

    with closing(store):
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
            model = OpenAIProvider(client, "fixture-model", "fixture-key", tool_registry=registry)
            run = await run_research(
                REQUEST, Dependencies(model, ScriptedPlanner(), Assessor(), registry, store,
                                      evidence_roles=Roles(), phase_policy=PhasePolicy(discovery_window=3)),
                SETTINGS, _offline_retrieval="recover_once", _offline_retrieval_reuse=enabled,
            )
    details = [event.phase_detail or {} for event in run.trace]
    retrievals = [d["retrieval"] for d in details if "retrieval" in d]
    retrievals += [a["retrieval"] for d in details for a in d.get("attempts", ()) if "retrieval" in a]
    unauthorized = sum(not set(ids).issubset(IDS + tuple(p.paper_id for p in PAPERS[2:4])) for _, ids, _ in calls)
    accepted = [key for event, detail in zip(run.trace, details, strict=True)
                for key in (event.evidence_ids if event.node == "tool_execution" else
                            tuple(key for a in detail.get("attempts", ()) for key in a["retrieved_evidence_ids"]))]
    assert unauthorized == 0
    if enabled:
        assert sum(r["backend_dispatched"] for r in retrievals) == len(calls)
        assert sum(r["reused"] for r in retrievals) == 1
        assert sum(r["new"] for r in retrievals) == 4
        assert any(d.get("discovery", {}).get("normalized_count") == 9 for d in details)
    else:
        assert not retrievals
    return run, calls, retrievals, (len(set(accepted)), len(accepted) - len(set(accepted)))


@pytest.mark.parametrize("invalid", [True, False], ids=["ineligible", "verification"])
def test_controlled_arms(tmp_path, invalid):
    a, physical_a, _, novelty_a = asyncio.run(controlled(tmp_path / "a", False, invalid))
    b, physical_b, trace, novelty_b = asyncio.run(controlled(tmp_path / "b", True, invalid))
    assert a.report == b.report
    assert novelty_a == novelty_b == (4, 16)
    assert sum(r["repeated"] for r in trace) == novelty_b[1]
    assert sum((e.phase_detail or {}).get("invalidated_evidence_count", 0) for e in b.trace) == 1
    assert len(physical_a) == len(physical_b) + 1
    assert any(e.node == "final_verification" for e in b.trace) == (not invalid)
    print("DAY8B", "ineligible" if invalid else "verification", a.report.usage,
          a.report.termination, "unique", len(a.report.evidence), "backend", len(physical_a), len(physical_b),
          "reused", sum(r["reused"] for r in trace), "new", sum(r["new"] for r in trace),
          "repeated", novelty_a[1], novelty_b[1], "unauthorized", 0, 0,
          "invalidated", sum((e.phase_detail or {}).get("invalidated_evidence_count", 0) for e in b.trace),
          "elapsed_ms", a.elapsed_ms, b.elapsed_ms,
          "overhead", next(e.phase_detail["retrieval_overhead"] for e in reversed(b.trace)
                           if e.phase_detail and "retrieval_overhead" in e.phase_detail))


def test_reuse_activation_requires_mock_and_matching_registry(tmp_path):
    store, registry, calls = fixture(tmp_path)

    async def exercise():
        async with httpx.AsyncClient(trust_env=False) as client:
            model = OpenAIProvider(client, "fixture-model", "fixture-key", tool_registry=registry)
            deps = Dependencies(model, ScriptedPlanner(), Assessor(), registry, store, evidence_roles=Roles())
            with pytest.raises(ValueError, match="mock model transport"):
                await run_research(REQUEST, deps, SETTINGS, _offline_retrieval_reuse=True)
            other, _, _ = fixture(tmp_path / "other")
            with closing(other), pytest.raises(ValueError, match="fictional evidence registry"):
                await run_research(REQUEST, replace(deps, store=other), SETTINGS, _offline_retrieval_reuse=True)
        assert not calls

    with closing(store):
        asyncio.run(exercise())
