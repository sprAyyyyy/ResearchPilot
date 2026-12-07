import asyncio
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from functools import partial
from threading import Barrier

import httpx
import pytest

from researchpilot.academic_accounting import append_event
from researchpilot.application import epoch, experiments, live
from researchpilot.application.academic import APPROVED_MODEL, STANDARD_RATES, AcademicUnavailable, BillingAuthorization, Price
from researchpilot.config import Settings
from researchpilot.openalex import OpenAlexProvider
from researchpilot.providers import OpenAIProvider, ProviderError
from researchpilot.schemas import ResearchRequest

REVISION = "a" * 40
BLIND = "How does the synthetic archive preserve its index?"


def query(path, statement, values=()):
    with closing(sqlite3.connect(path)) as db, db:
        return db.execute(statement, values).fetchall()


@pytest.fixture
def epoch_fixture(tmp_path):
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    journal = private / "epoch.sqlite3"
    today = experiments.pacific_today()
    settings = Settings(
        llm_provider="openai", llm_model=APPROVED_MODEL, openai_api_key="mock-model",
        openalex_api_key="mock-papers", allow_cloud_private_input=False, max_model_calls=12, max_tool_calls=12,
        max_research_retries=2, run_timeout_seconds=180,
    )

    def access(slot="A2", question=None, **changes):
        execution = epoch.EpochApproval(
            slot, question or epoch.EPOCH_SLOTS.get(slot) or BLIND, REVISION, True, True, today, today, today,
        )
        return epoch.EpochAccess(
            settings, tmp_path, journal=journal, execution=replace(execution, **changes),
            price=Price(APPROVED_MODEL, *STANDARD_RATES, today), quota_verified_on=today,
            billing=BillingAuthorization("owner_accepted_estimate", today, True, pricing_basis="standard_global"),
            accounting_path=private / f"{slot}-http.log",
        )

    return journal, access


@pytest.fixture
def provisioned(epoch_fixture):
    journal, _ = epoch_fixture
    epoch.provision_epoch(journal, REVISION, approved=True)
    return epoch_fixture


def admit(access):
    return access.reserve(access.execution.question, operator_run=True)


def mark_quota_response(access):
    append_event(access.accounting_path, 0, 1, "quota", "started", durable=True)
    append_event(access.accounting_path, 0, 1, "quota", "response", durable=True)


def test_separate_provisioning_and_historical_gap(epoch_fixture):
    journal, access = epoch_fixture
    with pytest.raises(AcademicUnavailable, match="provisioning_approval"):
        epoch.provision_epoch(journal, REVISION)
    with pytest.raises(AcademicUnavailable):
        admit(access())
    with pytest.raises(AcademicUnavailable):
        experiments.provision(journal, REVISION, approved=True)
    assert not journal.exists()
    epoch.provision_epoch(journal, REVISION, approved=True)
    initial = journal.read_bytes()
    assert journal.stat().st_mode & 0o777 == 0o600
    with pytest.raises(AcademicUnavailable):
        epoch.provision_epoch(journal, REVISION, approved=True)
    with pytest.raises(AcademicUnavailable):
        experiments.provision(journal, REVISION, approved=True)
    assert journal.read_bytes() == initial
    assert {row[0] for row in query(journal, "SELECT name FROM sqlite_master WHERE type='table'")} == {
        "prospective_grant", "prospective_blind", "prospective_run", "prospective_identity", "attempt_audit",
    }
    terms = json.loads(query(journal, "SELECT terms FROM prospective_grant")[0][0])
    assert terms["historical_evidence"] == "unavailable_or_unverified"
    assert terms["historical_accounting_basis"] == "repository_recorded_carry_forward"
    assert terms["historical_reservations_usd"] == {"run_1": "2.473728", "run_1b": "2.473728", "experiment_a": "3.710592"}
    assert terms["historical_provider_billed_usd"] is None
    assert terms["prospective_max_usd"] == "41.341952"
    assert epoch.epoch_status(journal)["aggregate_reserved_usd"] == "8.658048"
    for statement in (
        "UPDATE prospective_grant SET terms='{}'",
        "DELETE FROM prospective_grant",
        "INSERT OR REPLACE INTO prospective_grant SELECT * FROM prospective_grant",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            query(journal, statement)
    # Verify the admission check independently of the immutability trigger.
    query(journal, "DROP TRIGGER prospective_grant_immutable")
    query(journal, "UPDATE prospective_grant SET terms='{}'")
    with pytest.raises(AcademicUnavailable, match="terms_changed"):
        admit(access())


@pytest.mark.parametrize(("changes", "reason"), [
    ({"generation_approved": False}, "generation_approval"),
    ({"live_approved": False}, "generation_approval"),
    ({"slot": "A"}, "question_mismatch"),
    ({"question": "A different question?"}, "question_mismatch"),
    ({"revision": "b" * 40}, "revision_mismatch"),
    ({"model_verified_on": None}, "preflight_stale"),
    ({"limits_verified_on": None}, "preflight_stale"),
    ({"account_verified_on": None}, "preflight_stale"),
])
def test_admission_binds_approval_terms_and_fresh_checks(provisioned, changes, reason):
    journal, access = provisioned
    with pytest.raises(AcademicUnavailable, match=reason):
        admit(access(**changes))
    assert epoch.epoch_status(journal)["admissions"] == []


def test_risk_acceptance_must_be_same_pacific_day(provisioned):
    journal, access = provisioned
    backend = access()
    billing = backend.approval.billing
    backend.approval = replace(backend.approval, billing=replace(
        billing, risk_accepted_on=billing.risk_accepted_on - timedelta(days=1),
    ))
    with pytest.raises(AcademicUnavailable, match="preflight_stale"):
        admit(backend)
    assert epoch.epoch_status(journal)["admissions"] == []


def test_blind_binding_and_three_slot_accounting(provisioned):
    journal, access = provisioned
    assert not epoch.epoch_status(journal)["blind_bound"]
    with pytest.raises(AcademicUnavailable, match="question_mismatch"):
        admit(access("C"))
    with pytest.raises(AcademicUnavailable, match="blind_binding_required"):
        epoch.bind_epoch_blind(journal, REVISION, BLIND)
    with pytest.raises(AcademicUnavailable, match="question_mismatch"):
        epoch.bind_epoch_blind(journal, REVISION, epoch.EPOCH_SLOTS["A2"], approved=True)
    with pytest.raises(AcademicUnavailable, match="revision_mismatch"):
        epoch.bind_epoch_blind(journal, "b" * 40, BLIND, approved=True)
    epoch.bind_epoch_blind(journal, REVISION, BLIND, approved=True)
    with pytest.raises(AcademicUnavailable):
        epoch.bind_epoch_blind(journal, REVISION, "Another synthetic question?", approved=True)
    for slot in epoch.EPOCH_SLOTS:
        backend = access(slot)
        meter = admit(backend)
        assert meter.experiment["development_exposed"] is (slot == "A2")
        assert meter.summary()["reserved_estimated_usd"] == "3.710592"
        mark_quota_response(backend)
        backend.finish_run(meter.run_id, "partial", "model_limit", locked=False)
        with pytest.raises(AcademicUnavailable, match="slot_consumed"):
            admit(access(slot))
    state = epoch.epoch_status(journal)
    assert state["aggregate_reserved_usd"] == "19.789824"
    assert Decimal(state["estimated_ceiling_usd"]) - Decimal(state["aggregate_reserved_usd"]) == Decimal("30.210176")
    assert not state["review_required"]


def test_cumulative_limit_rejects_second_admission(provisioned, monkeypatch):
    journal, access = provisioned
    monkeypatch.setattr(epoch.EpochAccess, "_prospective_limit", Decimal("7.421183"))
    first = access()
    meter = admit(first)
    mark_quota_response(first)
    first.finish_run(meter.run_id, "partial", "model_limit", locked=False)
    with pytest.raises(AcademicUnavailable, match="budget_insufficient"):
        admit(access("B"))
    assert epoch.epoch_status(journal)["aggregate_reserved_usd"] == "12.368640"


def test_concurrent_admission_and_crash_after_attempt_start(provisioned):
    journal, access = provisioned
    ready = Barrier(2)

    def race(slot):
        backend = access(slot)
        ready.wait(timeout=5)
        try:
            meter = admit(backend)
        except AcademicUnavailable as error:
            return str(error)
        meter.before_request()
        return meter

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, ("A2", "B")))
    assert "academic_experiment_review_required" in results
    winner = next(item for item in results if not isinstance(item, str))
    assert query(journal, "SELECT run_id, ordinal, status FROM attempt_audit") == [(winner.run_id, 1, "unresolved")]
    state = epoch.epoch_status(journal)
    assert state["review_required"] and state["aggregate_reserved_usd"] == "12.368640"
    with pytest.raises(AcademicUnavailable, match="slot_consumed"):
        admit(access(state["admissions"][0][0]))


def test_durable_audit_precedes_mock_dispatch(provisioned):
    journal, access = provisioned
    backend = access()
    dispatched = []

    def model_response(_request):
        dispatched.append("model")
        assert query(journal, "SELECT reserved_usd, status FROM prospective_run") == [("3.710592", "unresolved")]
        assert query(journal, "SELECT ordinal, status FROM attempt_audit") == [(1, "unresolved")]
        return httpx.Response(200, json={
            "model": APPROVED_MODEL, "service_tier": "default",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "mock"}}],
        })

    def papers_response(_request):
        dispatched.append("quota")
        assert query(journal, "SELECT reserved_usd, status FROM prospective_run") == [("3.710592", "unresolved")]
        assert backend.accounting_path.read_text() == "0 1 quota started\n"
        return httpx.Response(200, json={"rate_limit": {
            "daily_budget_usd": 1, "daily_remaining_usd": 1, "prepaid_balance_usd": 0,
            "endpoint_costs_usd": {"search": 0.001, "singleton": 0},
        }})

    async def run():
        with pytest.raises(AcademicUnavailable, match="not_admitted"):
            backend.start_attempt("unadmitted", 1, backend.approval.price, Decimal("0.309216"))
        assert not dispatched
        meter = admit(backend)
        async with httpx.AsyncClient(transport=httpx.MockTransport(model_response)) as client:
            model = OpenAIProvider(
                client, APPROVED_MODEL, "mock-model", before_request=meter.before_request,
                observe_identity=meter.observe_identity, observe_usage=meter.observe_usage,
                service_tier="default", on_outcome=meter.finish_attempt,
            )
            await model.complete((ResearchRequest(backend.execution.question),))
        async with httpx.AsyncClient(transport=httpx.MockTransport(papers_response)) as client:
            papers = OpenAlexProvider(client, api_key="mock-papers", retries=0, account_event=partial(
                append_event, backend.accounting_path, durable=True,
            ))
            await papers.preflight_free_run(1)
        backend.finish_run(meter.run_id, "partial", "model_limit", locked=False)

    asyncio.run(run())
    assert dispatched == ["model", "quota"]
    assert query(journal, "SELECT status, input_tokens, output_tokens FROM attempt_audit") == [("response", 10, 5)]
    assert query(journal, "SELECT model, tier FROM prospective_identity") == [(APPROVED_MODEL, "default")]
    assert not epoch.epoch_status(journal)["review_required"]
    with pytest.raises(sqlite3.IntegrityError):
        query(journal, "DELETE FROM attempt_audit")
    backend.accounting_path.unlink()
    with pytest.raises(AcademicUnavailable, match="review_required"):
        admit(access("B"))


def test_failure_never_releases_reservation_or_automatically_retries(provisioned):
    journal, access = provisioned
    backend = access()
    meter = admit(backend)
    calls = []

    def fail(_request):
        calls.append(1)
        raise httpx.ConnectError("simulated")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
            model = OpenAIProvider(
                client, APPROVED_MODEL, "mock-model", before_request=meter.before_request,
                on_outcome=meter.finish_attempt,
            )
            with pytest.raises(ProviderError):
                await model.complete((ResearchRequest(backend.execution.question),))

    asyncio.run(run())
    append_event(backend.accounting_path, 0, 1, "quota", "started", durable=True)
    backend.finish_run(meter.run_id, "failed", "provider_error", locked=False)
    assert len(calls) == 1
    assert query(journal, "SELECT locked, reserved_usd FROM prospective_run") == [(1, "3.710592")]
    with pytest.raises(AcademicUnavailable, match="review_required"):
        admit(access("B"))


def test_operator_cli_rejects_legacy_flags_and_unapproved_provisioning(epoch_fixture, monkeypatch, capsys):
    journal, _ = epoch_fixture
    monkeypatch.setattr(epoch, "PRODUCTION_JOURNAL", journal)
    monkeypatch.setattr(live, "_verify_revision", lambda: REVISION)
    monkeypatch.setenv("RESEARCHPILOT_PROSPECTIVE_PROVISION_APPROVED", "true")
    monkeypatch.setattr(sys, "argv", ["live", "--provision-epoch"])
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "epoch_provisioning_approval_required" in capsys.readouterr().err
    assert not journal.exists()
    monkeypatch.setenv("RESEARCHPILOT_EPOCH_PROVISION_APPROVED", "true")
    live.main()
    monkeypatch.setenv("RESEARCHPILOT_LIVE_APPROVED", "true")
    monkeypatch.setenv("RESEARCHPILOT_EXPERIMENT_A2_GENERATION_APPROVED", "true")
    monkeypatch.setenv("RESEARCHPILOT_EXPERIMENT_A2_APPROVED_QUESTION", epoch.EPOCH_SLOTS["A2"])
    monkeypatch.setattr(sys, "argv", ["live", "--run-epoch", "A2", "--question", epoch.EPOCH_SLOTS["A2"]])
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "generation_approval_required" in capsys.readouterr().err
    assert epoch.epoch_status(journal)["admissions"] == []
