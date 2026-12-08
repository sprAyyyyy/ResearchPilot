"""Fictional reliability experiments with intercepted Chat Completions."""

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
from researchpilot.config import load_settings  # noqa: E402
from researchpilot.providers import OPENAI_ENDPOINT, OpenAIProvider, ProviderError, _with_retrieval_constraints  # noqa: E402
from researchpilot.research_graph import (  # noqa: E402
    Dependencies, PhasePolicy, _Context, _eligibility, _may_correct_arguments, run_research, tool_execution,
)
from researchpilot.schemas import Paper, ResearchRequest, RetrievalEligibility, SourceIssue, ToolCall  # noqa: E402
from researchpilot.tools import RETRIEVE_NAME, SEARCH_NAME, ToolRegistry  # noqa: E402

from researchpilot.embeddings import FakeEmbedding  # noqa: E402
from researchpilot.research_demo import ScriptedAssessor, ScriptedPlanner  # noqa: E402
from researchpilot.retrieval import ChromaEvidenceStore  # noqa: E402

REQUEST = ResearchRequest("How does the fictional archive rank lanterns?", max_papers=9)
PAPERS = tuple(Paper(f"fixture-{i}", "Fictional archive lantern ranking", (), 2020,
                     abstract=f"The fictional archive ranks lanterns by color in record {i}." if i < 4 else None) for i in range(9))
SETTINGS = load_settings({"MAX_MODEL_CALLS": "12", "MAX_TOOL_CALLS": "12"})


def call_reply(name, args, ordinal):
    return httpx.Response(200, json={"choices": [{"finish_reason": "tool_calls", "message": {
        "role": "assistant", "tool_calls": [{"id": f"call-{ordinal}", "type": "function", "function": {"name": name, "arguments": args}}],
    }}]})


def draft_reply():
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": "The fictional method is not established.",
    }}]})


class Assessor(ScriptedAssessor):
    async def verify(self, *args):
        return ()


class Roles:
    async def gaps(self, request, plan, evidence, sources, missing):
        return missing, ()

    async def synthesize(self, *args):
        return "The fictional method is not established."


async def exercise(tmp_path, mode, correction="valid", invalid="membership", *, searches=None):
    sent, dispatches, feedback = [], [], []
    invalid_count = 0
    store = ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")
    retrieve = store.retrieve_evidence

    def record_dispatch(query, ids, *args, **kwargs):
        dispatches.append((query, tuple(ids)))
        result = retrieve(query, ids, *args, **kwargs)
        if correction == "integrity" and query == "correction":
            return replace(result, evidence=(replace(result.evidence[0], content_sha256="0" * 64),))
        return result

    store.retrieve_evidence = record_dispatch

    async def search(args):
        if searches is not None:
            searches.append(args.query)
        return PAPERS

    registry = ToolRegistry(fixture_search=search, evidence=store)

    def respond(request):
        nonlocal invalid_count
        assert str(request.url) == OPENAI_ENDPOINT
        payload = json.loads(request.content)
        sent.append(payload)
        i = len(sent)
        if i == 1:
            return call_reply(SEARCH_NAME, '{"query":"lantern","limit":9}', i)
        if i == 2 or i > 4:
            return draft_reply()
        tools = {x["function"]["name"]: x["function"]["parameters"] for x in payload["tools"]}
        last = json.loads(payload["messages"][-1]["content"])
        eligible = last["retrieval_eligibility"]["eligible_paper_ids"]
        assert len(eligible) == 4
        candidate_only = next(p.paper_id for p in PAPERS if p.paper_id not in eligible)
        if mode:
            ids = tools[RETRIEVE_NAME]["properties"]["paper_ids"]
            assert ids["items"]["enum"] == eligible and ids["maxItems"] == 4
            assert ids["uniqueItems"] and ids["minItems"] == 1 and ids["items"]["pattern"]
        if invalid == "provider":
            return httpx.Response(503)
        if i == 4:
            feedback.append(last["argument_recovery"])
            assert payload["messages"][-1]["tool_call_id"] == "call-3"
            assert payload["messages"][-2]["tool_calls"][0]["id"] == "call-3"
            assert payload["messages"][-2]["tool_calls"][0]["function"]["arguments"] == "{}"
            if correction == "search":
                return call_reply(SEARCH_NAME, '{"query":"undispatched correction","limit":2}', i)
            if correction in ("valid", "integrity"):
                return call_reply(RETRIEVE_NAME, json.dumps({"query": "correction", "paper_ids": eligible[:2], "k": 2}), i)
        ids = [*eligible[:2], candidate_only if invalid != "fabricated" else "fixture-unknown"]
        invalid_count += 1
        return call_reply(
            "unknown_tool" if invalid == "unknown_tool" else RETRIEVE_NAME,
            "{" if invalid == "json" else json.dumps({"query": "invalid", "paper_ids": ids, "k": 99 if invalid == "schema" else 3}),
            1 if invalid == "duplicate" else i,
        )

    def before_request():
        if invalid == "audit" and len(sent) == 2:
            raise ProviderError("Synthetic audit failure")

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
            model = OpenAIProvider(client, "fixture-model", "fixture-key", tool_registry=registry,
                                   before_request=before_request)
            result = await run_research(
                REQUEST, Dependencies(model, ScriptedPlanner(), Assessor(), registry, store,
                                      evidence_roles=Roles()), SETTINGS, _offline_retrieval=mode,
            )
    finally:
        store.close()
    return result, sent, dispatches, feedback, invalid_count


@pytest.mark.parametrize("mode", [None, "dynamic", "recover_once"], ids=["A", "B", "C"])
def test_matched_reliability_arms(tmp_path, mode):
    result, sent, dispatches, feedback, proposed = asyncio.run(exercise(tmp_path, mode))
    schemas = [{tool["function"]["name"]: tool["function"]["parameters"] for tool in p["tools"]} for p in sent]
    rejected = [event for event in result.trace if event.argument_diagnostic]
    final = any(event.node == "final_verification" for event in result.trace)
    assert rejected[0].argument_diagnostic.code == "unindexed_or_unselected_id"
    assert rejected[0].argument_diagnostic.requested_id_count == 3
    assert result.candidate_count == 9 and rejected[0].eligible_id_count == 4
    assert (RETRIEVE_NAME in schemas[0]) is (mode is None)
    assert SEARCH_NAME in schemas[0]
    assert not any(query == "invalid" for query, _ in dispatches)
    if mode == "recover_once":
        assert result.report.termination == "search_limit"
        assert final and len(feedback) == 1 and result.report.status == "partial" and not result.report.findings
        allowed = set(feedback[0]["allowed_paper_ids"])
        assert feedback[0] | {"allowed_paper_ids": []} == {
            "category": "unindexed_or_unselected_id", "field": "paper_ids", "allowed_paper_ids": [],
            "min_items": 1, "max_items": 4, "retrieval_executed": False, "remaining_corrections": 1,
            "instruction": "The previous retrieval was not executed. Submit a corrected retrieval using only these IDs.",
        }
        assert len(allowed) == 4 and any(q == "correction" and set(ids) <= allowed for q, ids in dispatches)
        assert rejected[0].phase_detail["final_model_reserve"] == 2
        assert any(e.phase_detail and e.phase_detail.get("correction_outcome") == "accepted" for e in result.trace)
        assert result.report.usage.model_calls >= len(sent) + 2
    else:
        assert not final and not feedback and result.report.termination == "provider_error"
    assert proposed == len(rejected) == 1
    assert rejected[0].usage.tool_calls == rejected[0].call_ordinal
    print(mode, result.report.status, result.report.termination, result.report.usage,
          "evidence", len(result.report.evidence), "final", final, "recovery", len(feedback))


@pytest.mark.parametrize("invalid", ["fabricated", "json", "schema", "unknown_tool", "duplicate", "provider", "audit"])
def test_non_recoverable_model_calls(tmp_path, invalid):
    result, _, dispatches, feedback, _ = asyncio.run(exercise(tmp_path, "recover_once", invalid=invalid))
    assert result.report.termination == ("duplicate_call_id" if invalid == "duplicate" else "provider_error")
    assert not feedback and not any(query == "invalid" for query, _ in dispatches)


def test_second_invalid_call_is_strictly_rejected(tmp_path):
    result, _, dispatches, feedback, proposed = asyncio.run(exercise(tmp_path, "recover_once", correction="invalid"))
    rejected = [e for e in result.trace if e.argument_diagnostic]
    assert proposed == len(rejected) == 2 and len(feedback) == 1
    assert rejected[1].call_ordinal == rejected[0].call_ordinal + 1
    assert rejected[1].phase_detail["correction_outcome"] == "rejected"
    assert not any(query == "invalid" for query, _ in dispatches)
    assert result.report.termination == "provider_error"


@pytest.mark.parametrize("blocker", ["none", "model", "tool", "phase", "deadline", "used", "quarantine", "errors", "empty"])
def test_recovery_budget_and_state_boundaries(blocker):
    context = _Context(SimpleNamespace(phase_policy=PhasePolicy()), RunBudget(SETTINGS, monotonic() + 180),
                       offline_retrieval="recover_once")
    state = {"errors": (), "trace": ()}
    eligibility = RetrievalEligibility(5, eligible_paper_ids=("fixture-0",))
    if blocker == "model":
        context.budget.model_calls = SETTINGS.max_model_calls - 2
    elif blocker == "tool":
        context.budget.tool_calls = SETTINGS.max_tool_calls - 1
    elif blocker == "phase":
        context.window_calls = context.dependencies.phase_policy.discovery_window
    elif blocker == "deadline":
        context.budget.expires_at = 0
    elif blocker == "used":
        context.recovery_used = True
        context.window_calls = 0
        context.budget.search_rounds = 2
    elif blocker == "quarantine":
        eligibility = replace(eligibility, quarantined_paper_ids=("fixture-1",))
    elif blocker == "errors":
        state["errors"] = ("audit_failure",)
    elif blocker == "empty":
        eligibility = replace(eligibility, eligible_paper_ids=())
    assert _may_correct_arguments(state, context, eligibility) is (blocker == "none")


def test_schema_refresh_and_quarantine_do_not_mutate_registry(tmp_path):
    with closing(ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")) as store:
        registry = ToolRegistry(evidence=store)
        state = {"request": REQUEST, "candidates": PAPERS, "selected": ("fixture-0",), "source_issues": ()}

        def enum(updates):
            tools = _with_retrieval_constraints(registry.specifications, _eligibility(state, updates))
            return next((t["function"]["parameters"]["properties"]["paper_ids"]["items"]["enum"]
                         for t in tools if t["function"]["name"] == RETRIEVE_NAME), [])

        assert enum({}) == ["fixture-0"]
        assert enum({"selected": ("fixture-0", "fixture-1")}) == ["fixture-0", "fixture-1"]
        assert enum({"source_issues": (SourceIssue("fixture-0", "retracted"),)}) == []
        assert enum({}) == ["fixture-0"]
        static = registry.specifications[-1]["function"]["parameters"]["properties"]["paper_ids"]
        assert "enum" not in static["items"]


@pytest.mark.parametrize(("selected", "issues", "code"), [
    (("fixture-0",), (), "unindexed_or_unselected_id"),
    (("fixture-0", "fixture-1"), (SourceIssue("fixture-1", "retracted"),), "quarantined_id"),
    ((), (), "unindexed_or_unselected_id"),
])
def test_stale_advertisement_cannot_authorize_dispatch(selected, issues, code):
    class Registry:
        def __contains__(self, name):
            return name == RETRIEVE_NAME

        async def execute(self, *args):
            pytest.fail("Unauthorized retrieval reached dispatch")

    context = _Context(
        SimpleNamespace(registry=Registry(), store=SimpleNamespace(corpus="synthetic"), evidence_roles=Roles(),
                        strict_model_output=True, phase_policy=PhasePolicy()),
        RunBudget(SETTINGS, monotonic() + 180), offline_retrieval="recover_once",
    )
    call = ToolCall("stale", RETRIEVE_NAME, '{"query":"lantern","paper_ids":["fixture-1"],"k":1}')
    state = {
        "request": REQUEST, "pending": (call,), "observations": (), "messages": (), "search_history": (),
        "trace": (), "errors": (), "selected": selected, "candidates": PAPERS, "source_issues": issues,
    }
    result = asyncio.run(tool_execution(state, SimpleNamespace(context=context)))
    event = result["trace"][0]
    assert event.argument_diagnostic.code == code
    assert event.phase_detail["dispatched"] is False and event.usage.tool_calls == 1
    assert event.phase_detail["recovery_offered"] is (bool(selected) and not issues)
    if not selected or issues:
        assert result["termination"] == "provider_error"


@pytest.mark.parametrize(("corpus", "mock"), [("academic", True), ("synthetic", False)])
def test_offline_mode_rejects_academic_corpus_and_network_transport(corpus, mock):
    async def verify():
        def forbidden(_):
            pytest.fail("Provider dispatch reached")

        async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden) if mock else None,
                                     trust_env=False) as client:
            registry = ToolRegistry()
            deps = Dependencies(OpenAIProvider(client, "fixture-model", "fixture-key", tool_registry=registry),
                                ScriptedPlanner(), Assessor(), registry, SimpleNamespace(corpus=corpus),
                                evidence_roles=Roles())
            with pytest.raises(ValueError, match="mock model transport"):
                await run_research(REQUEST, deps, SETTINGS, _offline_retrieval="recover_once")

    asyncio.run(verify())


def test_concurrent_schema_snapshots_are_request_local(tmp_path):
    async def verify():
        enums = []

        async def respond(request):
            await asyncio.sleep(0)
            tool = next(t for t in json.loads(request.content)["tools"] if t["function"]["name"] == RETRIEVE_NAME)
            enums.append(tuple(tool["function"]["parameters"]["properties"]["paper_ids"]["items"]["enum"]))
            return draft_reply()

        with closing(ChromaEvidenceStore(tmp_path, FakeEmbedding(), "synthetic")) as store:
            registry = ToolRegistry(evidence=store)
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
                model = OpenAIProvider(client, "fixture-model", "fixture-key", tool_registry=registry)
                await asyncio.gather(*(
                    model.complete_with_retrieval_eligibility(
                        (REQUEST,), RetrievalEligibility(4, eligible_paper_ids=(paper_id,)),
                    ) for paper_id in ("fixture-a", "fixture-b")
                ))
            assert sorted(enums) == [("fixture-a",), ("fixture-b",)]
            assert "enum" not in registry.specifications[-1]["function"]["parameters"]["properties"]["paper_ids"]["items"]

    asyncio.run(verify())


def test_corrected_retrieval_does_not_accept_corrupt_evidence(tmp_path):
    result, _, dispatches, feedback, _ = asyncio.run(exercise(tmp_path, "recover_once", correction="integrity"))
    assert len(feedback) == 1 and any(q == "correction" for q, _ in dispatches)
    assert result.report.termination == "provider_error"
    event = next(e for e in result.trace if e.phase_detail and e.phase_detail.get("correction_outcome") == "rejected")
    assert event.failure_kind == "evidence_backend" and not event.evidence_ids


def test_rejected_correction_search_is_not_recorded_as_dispatched(tmp_path):
    searches = []
    baseline, _, baseline_retrievals, _, _ = asyncio.run(exercise(tmp_path / "baseline", "dynamic"))
    run, sent, retrievals, feedback, _ = asyncio.run(exercise(
        tmp_path / "recovery", "recover_once", correction="search", searches=searches,
    ))
    first, rejected = [event for event in run.trace if event.argument_diagnostic]
    assert first.argument_diagnostic.code == "unindexed_or_unselected_id"
    assert first.phase_detail["recovery_offered"] and len(feedback) == 1
    assert rejected.tool == SEARCH_NAME and rejected.status == "invalid_arguments"
    assert len(sent) == 4 and rejected.phase_detail["correction_outcome"] == "rejected"
    assert rejected.phase_detail["dispatched"] is False
    assert rejected.phase_detail["recovery_consumed"] and not rejected.phase_detail["recovery_offered"]
    assert rejected.call_ordinal == first.call_ordinal + 1 == rejected.usage.tool_calls == run.report.usage.tool_calls
    assert searches == ["lantern"]
    assert retrievals == baseline_retrievals
    assert {item.evidence_id for item in run.report.evidence} == {item.evidence_id for item in baseline.report.evidence}
    assert (run.report.status, run.report.termination) == ("partial", "provider_error")
    assert [query.query for query in run.report.search_history] == ["lantern"]
