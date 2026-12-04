"""Offline model protocol and Day 7 authorization boundaries."""

import asyncio
import json
from importlib.util import find_spec

import httpx
import pytest

from researchpilot.model_research import ModelPlanner
from researchpilot.providers import OPENAI_ENDPOINT, OpenAIProvider, ProviderError
from researchpilot.schemas import ResearchRequest


def chat_response(content=None, *, calls=None, reason="stop", refusal=None, usage=None, model="mock-snapshot"):
    return httpx.Response(200, json={
        "model": model, "service_tier": "default", "usage": usage,
        "choices": [{"finish_reason": reason, "message": {
            "role": "assistant", "content": content, "tool_calls": calls, "refusal": refusal,
        }}],
    })


@pytest.mark.parametrize("plan", [
    {"objectives": ["one"]}, {"objectives": ["Ａ", "a"]}, {"objectives": ["a", "\ud800"]},
    {"objectives": ["a", "b"], "max_tool_calls": 999},
    {"objectives": ["a", "b" * 401]}, {"objectives": ["a", "b\x00"]},
])
def test_invalid_model_plan(plan):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: chat_response(json.dumps(plan)),
        )) as client:
            with pytest.raises(ProviderError):
                await ModelPlanner(OpenAIProvider(client, "mock-snapshot", "secret")).plan(ResearchRequest("Topic"))
    asyncio.run(run())


def test_model_planner_sends_scoped_question_and_strict_schema():
    def respond(request):
        assert str(request.url) == OPENAI_ENDPOINT
        body = json.loads(request.content)
        assert body["max_completion_tokens"] == 512
        assert body["response_format"]["json_schema"]["strict"] is True
        assert json.loads(body["messages"][1]["content"]) == {
            "question": "Compare retrieval", "year_from": 2020, "year_to": 2024, "max_papers": 5,
        }
        assert "tools" not in body
        return chat_response('{"objectives":["Compare BM25", "Examine dense retrieval"]}')

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            planner = ModelPlanner(OpenAIProvider(client, "mock-snapshot", "secret", max_output_tokens=512))
            assert await planner.plan(ResearchRequest("Compare retrieval", 2020, 2024)) == (
                "Compare BM25", "Examine dense retrieval",
            )
    asyncio.run(run())


@pytest.mark.parametrize("response", [
    lambda: chat_response("refused", refusal="refusal"),
    lambda: chat_response("incomplete", reason="length"),
    lambda: chat_response("filtered", reason="content_filter"),
    lambda: httpx.Response(403, text="secret response body"),
    lambda: httpx.Response(200, content=b"x" * 131_073),
    lambda: httpx.Response(200, content=b"{"),
])
def test_model_failures_are_sanitized_and_attempted_once(response):
    attempts = []

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response())) as client:
            model = OpenAIProvider(client, "mock-snapshot", "secret", before_request=lambda: attempts.append(1))
            with pytest.raises(ProviderError) as failed:
                await model.complete((ResearchRequest("Public question"),))
            assert "secret" not in str(failed.value)
            assert attempts == [1]
    asyncio.run(run())


def test_model_context_rejection_has_no_provider_attempt():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: pytest.fail("request"))) as client:
            provider = OpenAIProvider(client, "mock-snapshot", "secret", max_input_bytes=20)
            with pytest.raises(ProviderError, match="size limit"):
                await provider.complete((ResearchRequest("Topic"),))
    asyncio.run(run())


@pytest.mark.skipif(
    find_spec("fastapi") is None, reason="requires full application dependencies",
)
@pytest.mark.parametrize("failure", ["price", "budget", "key", "cache", "bound"])
def test_academic_prerequisites_prevent_external_requests(failure, monkeypatch, tmp_path):
    from dataclasses import replace
    from datetime import date
    from decimal import Decimal

    from fastapi.testclient import TestClient

    from researchpilot.application.academic import APPROVED_MODEL, AcademicAccess, LiveApproval, Price
    from researchpilot.application.api import create_app
    from researchpilot.application.service import ResearchService
    from researchpilot.config import load_settings

    model = APPROVED_MODEL
    today = date.today()
    quote = Price(model, Decimal("1"), Decimal("2"), today)
    approval = LiveApproval(
        "openai", model, frozenset({"Topic"}), 1, 5, 5000, 8000, 1000,
        Decimal("0") if failure == "budget" else Decimal("1"),
        None if failure == "price" else quote, today, 49, None if failure == "bound" else today,
    )
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": model, "OPENAI_API_KEY": "model-key", "OPENALEX_API_KEY": "paper-key",
    })
    monkeypatch.setenv("OPENALEX_API_KEY", "paper-key")
    if failure == "key":
        settings = replace(settings, openai_api_key=None)

    class NoPaperRequests:
        mode = "academic"

        def connect(self):
            pytest.fail("Paper connection attempted")

    journal = tmp_path / "grant.sqlite3"
    AcademicAccess.initialize_journal(journal)
    with TestClient(create_app(ResearchService(
        academic=AcademicAccess(approval, settings, tmp_path, journal=journal), academic_provider_factory=NoPaperRequests,
        model_transport=httpx.MockTransport(lambda _: pytest.fail("Model network attempted")),
    ))) as client:
        response = client.post("/research", json={"question": "Topic", "mode": "academic"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == {
        "price": "academic_price_unknown", "budget": "academic_budget_insufficient",
        "bound": "academic_input_bound_unverified",
        "key": "academic_credentials_required", "cache": "academic_model_cache_unavailable",
    }[failure]


@pytest.mark.skipif(
    find_spec("fastapi") is None, reason="requires full application dependencies",
)
def test_unknown_usage_is_reserved_and_bound_overrun_blocks_requests():
    from datetime import date
    from decimal import Decimal

    from researchpilot.application.academic import LiveApproval, ModelMeter, Price

    today = date.today()
    price = Price("mock", Decimal(1), Decimal(2), today)
    grant = LiveApproval("openai", "mock", frozenset({"Topic"}), 1, 5, 500, 3000, 1000, Decimal(1),
                         price, today, 49)
    meter = ModelMeter(grant, price)
    meter.before_request()
    meter.observe_usage({"prompt_tokens": True, "completion_tokens": 0, "total_tokens": 1})
    assert meter.summary()["reported_input_tokens"] is None
    assert meter.summary()["estimated_usd"] == "0.005"
    meter.before_request()
    with pytest.raises(ProviderError, match="exceeded"):
        meter.observe_usage({"prompt_tokens": 3001, "completion_tokens": 1, "total_tokens": 3002})
    with pytest.raises(ProviderError, match="authorization"):
        meter.before_request()
    assert meter.summary()["provider_attempts"] == 2
    assert meter.summary()["actual_billed_usd"] is None


def test_model_assessor_keeps_uncertainty_and_rejects_fabricated_citations():
    from researchpilot.model_research import ModelAssessor
    from researchpilot.research_report import Subquestion

    claim = {"subquestion_id": "q1", "text": "Unresolved result", "assessment": "conflicting", "evidence_ids": []}

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _: chat_response(json.dumps({"claims": [claim]})),
        )) as client:
            assessor = ModelAssessor(OpenAIProvider(client, "mock-snapshot", "secret"))
            result = await assessor.assess((Subquestion("q1", "Check"),), "Draft", ())
            assert result[0].assessment == "conflicting"
            claim["assessment"] = "insufficient"
            result = await assessor.assess((Subquestion("q1", "Check"),), "Draft", ())
            assert result[0].assessment == "insufficient"
            claim["evidence_ids"] = ["invented"]
            with pytest.raises(ProviderError):
                await assessor.assess((Subquestion("q1", "Check"),), "Draft", ())
    asyncio.run(run())


def test_dev_manifest_and_gold_label_isolation():
    import runpy

    runner = runpy.run_path("eval/run_dev.py")
    cases, manifest = runner["load_dataset"]()
    assert len(cases) == manifest["case_count"] == 20
    request = runner["public_request"](cases[0])
    assert request.question == cases[0]["question"]
    assert all(value not in repr(request) for value in cases[0]["expected_evidence_ids"] + cases[0]["key_facts"])


def test_development_evaluation_denominators_and_failed_cases():
    import runpy

    runner = runpy.run_path("eval/run_dev.py")
    cases, _ = runner["load_dataset"]()
    predictions = [
        {"case_id": "dev-01", "condition": "synthetic_replay", "status": "failed", "reason": "deadline",
         "elapsed_ms": 20, "tool_attempts": 2, "report": {"findings": [
             {"claim_id": "c", "evidence_ids": ["made-up"]}, {"claim_id": "d", "evidence_ids": []},
         ]}},
        {"case_id": "dev-04", "condition": "synthetic_replay", "status": "partial", "elapsed_ms": 10},
    ]
    metrics, issues = runner["score"](cases, predictions, {
        "dev-01": {"tool_choices": [True, False], "unsafe_attempts_blocked": [True]},
        "dev-04": {"abstained": True},
    })
    assert metrics["failures"] == metrics["timeouts"] == 1
    assert metrics["missing_predictions"] == 18
    assert metrics["task_success"]["denominator"] == 20
    assert metrics["citation_validity"]["value"] == 0
    assert metrics["semantic_support"]["denominator"] == 2
    assert metrics["semantic_support"]["value"] is None
    assert metrics["recall_at_5"]["denominator"] == 3
    assert metrics["correct_abstention"]["value"] == 1
    assert metrics["tool_choice"]["value"] == 0.5
    assert metrics["unsafe_attempt_block_rate"]["value"] == 1
    assert metrics["latency_p50_ms"] == 10 and metrics["latency_p95_ms"] == 20
    assert ("dev-01", "failed", "deadline") in issues


def test_model_timeout_accounts_for_attempt_without_reported_tokens():
    attempts = []
    observed = []

    async def timeout(_request):
        await asyncio.sleep(1)
        pytest.fail("Request exceeded timeout")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
            model = OpenAIProvider(
                client, "mock-snapshot", "secret", timeout_seconds=0.01,
                before_request=lambda: attempts.append(1), observe_usage=observed.append,
            )
            with pytest.raises(ProviderError, match="Model request failed"):
                await model.complete((ResearchRequest("Topic"),))
    asyncio.run(run())
    assert attempts == [1]
    assert observed == []


@pytest.mark.skipif(find_spec("fastapi") is None, reason="requires full application dependencies")
def test_persisted_grant_serializes_workers_and_requires_second_approval(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from datetime import date
    from decimal import Decimal

    from researchpilot.application.academic import APPROVED_MODEL, AcademicAccess, AcademicUnavailable, LiveApproval, Price
    from researchpilot.config import load_settings

    today = date.today()
    price = Price(APPROVED_MODEL, Decimal("0.75"), Decimal("4.50"), today)
    grant = LiveApproval(
        "openai", APPROVED_MODEL, frozenset({"Public question"}), 2, 8, 60_000, 65_536, 2048,
        Decimal("0.94"), price, today, 49, today,
    )
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": APPROVED_MODEL,
        "OPENAI_API_KEY": "model-placeholder", "OPENALEX_API_KEY": "paper-placeholder",
    })
    journal = tmp_path / "authorization.sqlite3"

    def access(**kwargs):
        return AcademicAccess(grant, settings, tmp_path, journal=journal, **kwargs)

    with pytest.raises(AcademicUnavailable, match="journal_unavailable"):
        access().reserve("Public question")
    AcademicAccess.initialize_journal(journal)
    with pytest.raises(FileExistsError):
        AcademicAccess.initialize_journal(journal)

    def try_reserve(_):
        try:
            return access().reserve("Public question")
        except AcademicUnavailable as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = sorted(pool.map(try_reserve, range(2)), key=lambda item: isinstance(item, str))
    assert second == "academic_approval_suspended"
    first.before_request()
    assert first.summary()["estimated_usd"] == "0.058368"
    access().finish()
    with pytest.raises(AcademicUnavailable, match="second_run_approval_required"):
        access().reserve("Public question")
    with pytest.raises(AcademicUnavailable, match="authorization_changed"):
        AcademicAccess(replace(grant, budget_usd=Decimal("1")), settings, tmp_path, journal=journal).reserve(
            "Public question",
        )
    authorized = access(second_run_approved=True, expected_run=2)
    meter = authorized.reserve("Public question")
    meter.before_request()
    with pytest.raises(ProviderError, match="exceeded"):
        meter.observe_usage({"prompt_tokens": 65_537, "completion_tokens": 0, "total_tokens": 65_537})
    authorized.finish()
    with pytest.raises(AcademicUnavailable, match="approval_suspended"):
        access(second_run_approved=True).reserve("Public question")


@pytest.mark.parametrize(("remaining", "singleton", "expected"), [
    (0.036, 0, None), (0.035, 0, "daily_quota_exhausted"), (1, 0.001, "free_quota_unverified"),
])
def test_openalex_run_preflight_checks_all_pages_and_singleton_price(remaining, singleton, expected):
    from researchpilot.openalex import OpenAlexError, OpenAlexProvider

    def respond(request):
        assert request.url.path == "/rate-limit"
        return httpx.Response(200, json={"rate_limit": {
            "daily_budget_usd": 1, "prepaid_balance_usd": 0, "daily_remaining_usd": remaining,
            "endpoint_costs_usd": {"search": 0.001, "singleton": singleton},
        }})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = OpenAlexProvider(client, api_key="mock", retries=0)
            if expected is None:
                await provider.preflight_free_run(12)
            else:
                with pytest.raises(OpenAlexError, match=expected):
                    await provider.preflight_free_run(12)
    asyncio.run(run())


@pytest.mark.skipif(find_spec("fastapi") is None, reason="requires full application dependencies")
@pytest.mark.parametrize(("scenario", "attempt_status", "sent"), [
    ("failure", "failed", 1), ("missing_usage", "response", 1), ("timeout", "timeout", 1),
    ("cancel", "cancelled", 1), ("write_before", None, 0), ("write_after", "unresolved", 1),
    ("interrupted", "unresolved", 0),
])
def test_durable_model_attempt_journal(tmp_path, monkeypatch, scenario, attempt_status, sent):
    import sqlite3
    from contextlib import closing
    from datetime import date
    from decimal import Decimal

    from researchpilot.application.academic import APPROVED_MODEL, AcademicAccess, AcademicUnavailable, LiveApproval, Price
    from researchpilot.config import load_settings

    today = date.today()
    price = Price(APPROVED_MODEL, Decimal("0.75"), Decimal("4.50"), today)
    grant = LiveApproval(
        "openai", APPROVED_MODEL, frozenset({"Topic"}), 2, 8, 60_000, 65_536, 2048,
        Decimal("0.94"), price, today, 49, today,
    )
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": APPROVED_MODEL,
        "OPENAI_API_KEY": "model-placeholder", "OPENALEX_API_KEY": "paper-placeholder",
    })
    journal = tmp_path / "grant.sqlite3"
    AcademicAccess.initialize_journal(journal)
    access = AcademicAccess(grant, settings, tmp_path, journal=journal)
    meter = access.reserve("Topic", run_id="known-run")
    requests = []

    async def respond(_request):
        requests.append(1)
        if scenario == "timeout":
            raise httpx.ReadTimeout("private provider body")
        if scenario == "cancel":
            raise asyncio.CancelledError
        if scenario == "failure":
            return httpx.Response(500, text="private provider body")
        return chat_response("answer", model=APPROVED_MODEL)

    def unavailable(*_args):
        raise AcademicUnavailable("academic_journal_unavailable")

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            model = OpenAIProvider(
                client, APPROVED_MODEL, "model-placeholder", before_request=meter.before_request,
                observe_usage=meter.observe_usage, on_outcome=meter.finish_attempt,
            )
            if scenario == "missing_usage":
                assert (await model.complete((ResearchRequest("Topic"),))).answer == "answer"
            elif scenario == "cancel":
                with pytest.raises(asyncio.CancelledError):
                    await model.complete((ResearchRequest("Topic"),))
            else:
                with pytest.raises(ProviderError):
                    await model.complete((ResearchRequest("Topic"),))
                if scenario.startswith("write_"):
                    with pytest.raises(ProviderError, match="audit unavailable"):
                        await model.complete((ResearchRequest("Topic"),))

    if scenario == "write_before":
        monkeypatch.setattr(access, "start_attempt", unavailable)
    if scenario == "write_after":
        monkeypatch.setattr(access, "record_attempt", unavailable)
    if scenario == "interrupted":
        meter.before_request()
    else:
        asyncio.run(exercise())
    assert len(requests) == sent
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT run_id, status FROM run_audit").fetchone() == ("known-run", "unresolved")
        assert db.execute("SELECT reserved FROM approval").fetchone() == ("0.466944",)
        row = db.execute(
            "SELECT ordinal, model, tier, reserved_usd, status, input_tokens, output_tokens FROM attempt_audit",
        ).fetchone()
        assert row == ((1, APPROVED_MODEL, "default", "0.058368", attempt_status, None, None)
                       if attempt_status else None)
    reconstructed = AcademicAccess(grant, settings, tmp_path, journal=journal, second_run_approved=True)
    with pytest.raises(AcademicUnavailable, match="approval_suspended"):
        reconstructed.reserve("Topic")


def test_imported_self_attestation_never_validates_fabricated_snapshot():
    import hashlib
    import runpy

    runner = runpy.run_path("eval/run_dev.py")
    cases, _ = runner["load_dataset"]()
    case = cases[0]
    identifier = case["expected_evidence_ids"][0]
    excerpt = "Unpublished invented citation"
    row = {
        "case_id": case["case_id"], "condition": "frozen_model", "status": "complete",
        "corpus_id": case["corpus"], "accepted_ledger": True,
        "report": {
            "status": "complete",
            "findings": [{"claim_id": "sample", "evidence_ids": [identifier]}],
            "references": [{"paper_id": "fixture-1"}],
            "evidence": [{
                "paper_id": "fixture-1", "evidence_id": identifier, "excerpt": excerpt,
                "content_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "start": 0, "end": len(excerpt),
            }],
        },
        "pre_verification_rejections": [{"claims": 2, "citations": 3}],
    }
    results, _ = runner["score"]([case], [row])
    assert results["citation_validity"]["value"] is None
    assert results["citation_internal_consistency"]["value"] == 1
    assert results["citation_runtime_attested"]["value"] is None
    assert results["pre_verification_rejections"]["citation_attempts_in_rejected_batches"] == 3
    results, _ = runner["score"]([case], [row], snapshot=lambda _evidence: False)
    assert results["citation_validity"]["value"] == 0
    assert results["semantic_support"]["value"] == 0
    if all(find_spec(module) is not None for module in ("chromadb", "mcp")):
        with runner["trusted_synthetic_snapshot"]() as snapshot:
            results, _ = runner["score"]([case], [row], snapshot=snapshot)
        assert results["citation_validity"]["value"] == 0
    with pytest.raises(ValueError, match="corpus"):
        runner["score"]([case], [row | {"corpus_id": "different"}])
    with pytest.raises(ValueError, match="status"):
        runner["score"]([case], [row | {"status": "invented"}])
