import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date
from decimal import Decimal

import httpx
import pytest

from researchpilot.application.academic import (
    APPROVED_MODEL, QUESTIONS, STANDARD_RATES, AcademicAccess, AcademicUnavailable,
    BillingAuthorization, LiveApproval, Price,
)
from researchpilot.config import load_settings
from researchpilot.providers import OpenAIProvider, ProviderError
from researchpilot.schemas import ResearchRequest


@pytest.fixture
def grant_context(tmp_path):
    today = date.today()
    grant = LiveApproval(
        "openai", APPROVED_MODEL, frozenset(QUESTIONS), 2, 8, 60_000, 400_000, 2048, Decimal("5.00"),
        Price(APPROVED_MODEL, *STANDARD_RATES, today), today, 49, None,
        BillingAuthorization("owner_accepted_estimate", today, True, Decimal("5.00"), "standard_global"),
        Decimal("2.50"),
    )
    journal = tmp_path / "grant.sqlite3"
    AcademicAccess.initialize_journal(journal)
    settings = load_settings({
        "LLM_PROVIDER": "openai", "LLM_MODEL": APPROVED_MODEL,
        "OPENAI_API_KEY": "mock-model", "OPENALEX_API_KEY": "mock-paper",
    })

    def access(approval=grant, *, run=1, second_approved=False):
        return AcademicAccess(
            approval, settings, tmp_path, journal=journal, expected_run=run, second_run_approved=second_approved,
        )

    return grant, journal, access


def test_experimental_reservations_and_provenance(grant_context):
    grant, journal, access = grant_context
    first = access()
    with pytest.raises(AcademicUnavailable, match="operator_required"):
        first.reserve(QUESTIONS[0])
    with pytest.raises(AcademicUnavailable, match="unexpected_run"):
        first.reserve(QUESTIONS[1], operator_run=True)
    meter = first.reserve(QUESTIONS[0], operator_run=True)
    with pytest.raises(AcademicUnavailable, match="approval_suspended"):
        access(run=2, second_approved=True).reserve(QUESTIONS[1], operator_run=True)
    first.finish_run(meter.run_id, "complete", "sufficient", locked=False)
    with pytest.raises(AcademicUnavailable, match="second_run_approval_required"):
        access(run=2).reserve(QUESTIONS[1], operator_run=True)
    changed = replace(grant, per_run_budget_usd=Decimal("2.49"))
    with pytest.raises(AcademicUnavailable, match="authorization_changed"):
        access(changed, run=2, second_approved=True).reserve(QUESTIONS[1], operator_run=True)
    access(run=2, second_approved=True).reserve(QUESTIONS[1], operator_run=True)
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT runs,reserved FROM approval").fetchone() == (2, "4.947456")
        rows = db.execute("SELECT provenance FROM billing_audit").fetchall()
    assert len(rows) == 1
    provenance = json.loads(rows[0][0])
    assert provenance["billing_bound_status"] == "owner_accepted_estimate"
    assert provenance["input_bound_verified_on"] is None
    assert provenance["owner_risk_accepted_on"] == grant.billing.risk_accepted_on.isoformat()


@pytest.mark.parametrize("ceiling", ["per_run_budget_usd", "budget_usd"])
def test_experimental_estimated_ceilings(grant_context, ceiling):
    grant, journal, access = grant_context
    capped = replace(grant, **{ceiling: Decimal("2.47" if ceiling == "per_run_budget_usd" else "4.94")})
    ordinal = 1
    if ceiling == "budget_usd":
        first = access(capped)
        meter = first.reserve(QUESTIONS[0], operator_run=True)
        first.finish_run(meter.run_id, "complete", "sufficient", locked=False)
        ordinal = 2
    with pytest.raises(AcademicUnavailable, match="budget_insufficient"):
        access(capped, run=ordinal, second_approved=True).reserve(QUESTIONS[ordinal - 1], operator_run=True)
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT runs,reserved FROM approval").fetchall() == (
            [] if ordinal == 1 else [(1, "2.473728")]
        )


@pytest.mark.parametrize("fault", ["unknown", "independent_without_date", "experiment_with_date", "credit", "pricing", "rate", "no_rate"])
def test_incomplete_or_conflicting_billing_is_blocked(grant_context, fault):
    grant, journal, access = grant_context
    change = {
        "unknown": {"billing": BillingAuthorization("other")},
        "independent_without_date": {"billing": BillingAuthorization("independently_verified")},
        "experiment_with_date": {"input_bound_verified_on": date.today()},
        "credit": {"billing": replace(grant.billing, credit_confirmed=False)},
        "pricing": {"billing": replace(grant.billing, pricing_basis="regional")},
        "rate": {"price": replace(grant.price, input_per_million=Decimal("0.825"))},
        "no_rate": {"price": None},
    }[fault]
    with pytest.raises(AcademicUnavailable):
        access(replace(grant, **change)).reserve(QUESTIONS[0], operator_run=True)
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT COUNT(*) FROM approval").fetchone() == (0,)


@pytest.mark.parametrize("fault", ["missing", "malformed", "limit", "identity", "tier", "http", "timeout", "refusal", "audit"])
def test_experimental_failures_close_model_admission(grant_context, monkeypatch, fault):
    grant, journal, access = grant_context
    first = access()
    meter = first.reserve(QUESTIONS[0], operator_run=True)
    requests = []

    def send(request):
        requests.append(request.method)
        if fault == "timeout":
            raise httpx.ReadTimeout("private timeout")
        if fault == "http":
            return httpx.Response(401, text="private failure")
        prompt = grant.input_token_bound + 1 if fault == "limit" else 100
        reply = {
            "model": "wrong" if fault == "identity" else grant.model,
            "service_tier": "priority" if fault == "tier" else "default",
            "choices": [{"finish_reason": "stop", "message": {
                "role": "assistant", "content": "answer", "refusal": "refused" if fault == "refusal" else None,
            }}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": 10, "total_tokens": prompt + 10},
        }
        if fault == "missing":
            del reply["usage"]
        if fault == "malformed":
            reply["usage"]["total_tokens"] = "110"
        return httpx.Response(200, json=reply)

    def audit_failed(*_args):
        raise AcademicUnavailable("academic_journal_unavailable")

    if fault == "audit":
        monkeypatch.setattr(first, "record_usage", audit_failed)

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            model = OpenAIProvider(
                client, grant.model, "mock-model", service_tier="default", before_request=meter.before_request,
                observe_usage=meter.observe_usage, on_configuration_error=meter.reject_configuration,
                on_outcome=meter.finish_attempt,
            )
            for _ in range(2):
                with pytest.raises(ProviderError):
                    await model.complete((ResearchRequest(QUESTIONS[0]),))

    asyncio.run(check())
    assert requests == ["POST"]
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("SELECT reserved, active, suspended FROM approval").fetchone() == (
            "2.473728", 1, int(fault != "audit"),
        )
        assert db.execute("SELECT status FROM attempt_audit").fetchone() == (
            "unresolved" if fault == "audit" else "timeout" if fault == "timeout" else "failed",
        )
    with pytest.raises(AcademicUnavailable, match="approval_suspended"):
        access(run=2, second_approved=True).reserve(QUESTIONS[1], operator_run=True)
