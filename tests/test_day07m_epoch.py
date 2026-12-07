import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from functools import partial
from importlib.util import find_spec
from threading import Barrier

import httpx
import pytest

from researchpilot.academic_accounting import append_event
from researchpilot.application import epoch, experiments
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
        output = private / slot
        output.mkdir(exist_ok=True, mode=0o700)
        return epoch.EpochAccess(
            settings, tmp_path, journal=journal, execution=replace(execution, **changes),
            price=Price(APPROVED_MODEL, *STANDARD_RATES, today), quota_verified_on=today,
            billing=BillingAuthorization("owner_accepted_estimate", today, True, pricing_basis="standard_global"),
            accounting_path=output / "academic-http.log",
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


def publish_fixture(access, run_id, status="partial"):
    directory = access.accounting_path.parent
    report = {"status": status}
    (directory / "run.json").write_text(json.dumps({"run_id": run_id, "report": report}))
    (directory / "report.json").write_text(json.dumps(report))
    (directory / "report.md").write_text("Fixture report")
    access.record_publication(run_id)


def approve_review(journal, run_id):
    epoch.record_epoch_review(journal, REVISION, epoch.EpochReview(
        run_id, "Independent test reviewer", "unavailable_owner_accepted",
        "The mock has no provider invoice.", "continue",
    ), owner_approved=True)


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
        "epoch_evidence",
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
        publish_fixture(backend, meter.run_id)
        approve_review(journal, meter.run_id)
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
    publish_fixture(first, meter.run_id)
    approve_review(journal, meter.run_id)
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
    meter_id = query(journal, "SELECT run_id FROM prospective_run")[0][0]
    publish_fixture(backend, meter_id)
    approve_review(journal, meter_id)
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


@pytest.mark.parametrize("mutation", ["truncate_pair", "change_content", "missing", "replace_identical"])
def test_finalized_http_binding_blocks_altered_audit(provisioned, mutation):
    journal, access = provisioned
    first = access()
    meter = admit(first)
    mark_quota_response(first)
    path = first.accounting_path
    prefix = path.read_bytes()
    append_event(path, 1, 2, "search_page", "started", durable=True)
    append_event(path, 1, 2, "search_page", "response", durable=True)
    first.finish_run(meter.run_id, "partial", "model_limit", locked=False)
    publish_fixture(first, meter.run_id)
    approve_review(journal, meter.run_id)
    assert not epoch.epoch_status(journal)["review_required"]
    binding = json.loads(query(journal, "SELECT evidence FROM epoch_evidence WHERE kind='http'")[0][0])
    assert binding["requests"] == 2 and binding["bytes"] == path.stat().st_size
    with pytest.raises(sqlite3.IntegrityError):
        query(journal, "UPDATE epoch_evidence SET evidence='{}' WHERE kind='http'")
    if mutation == "truncate_pair":
        path.write_bytes(prefix)
    elif mutation == "change_content":
        path.write_bytes(path.read_bytes().replace(b"search_page", b"singleton"))
    elif mutation == "missing":
        path.unlink()
    else:
        replacement = path.with_suffix(".new")
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
    with pytest.raises(AcademicUnavailable, match="review_required"):
        admit(access("B"))


def test_failed_outcome_requires_durable_independent_review_and_preserves_reservation(provisioned):
    journal, access = provisioned
    first = access()
    meter = admit(first)
    mark_quota_response(first)
    first.finish_run(meter.run_id, "failed", "insufficient_evidence", locked=False)
    publish_fixture(first, meter.run_id, status="failed")
    with pytest.raises(AcademicUnavailable, match="review_required"):
        admit(access("B"))
    disposition = epoch.EpochReview(meter.run_id, "Fixture reviewer", "pending", "No information yet", "continue")
    with pytest.raises(AcademicUnavailable, match="review_approval"):
        epoch.record_epoch_review(journal, REVISION, disposition, owner_approved=True)
    with pytest.raises(AcademicUnavailable, match="review_approval"):
        epoch.record_epoch_review(journal, REVISION, replace(disposition, reconciliation="reconciled"))
    approve_review(journal, meter.run_id)
    review = json.loads(query(journal, "SELECT evidence FROM epoch_evidence WHERE kind='review'")[0][0])
    assert review["reconciliation"] == "unavailable_owner_accepted" and review["decision"] == "continue"
    assert not epoch.epoch_status(journal)["review_required"]
    admit(access("B"))
    assert epoch.epoch_status(journal)["aggregate_reserved_usd"] == "16.079232"
    with pytest.raises(AcademicUnavailable, match="slot_consumed"):
        admit(access())


def test_missing_published_report_blocks_even_after_review(provisioned):
    journal, access = provisioned
    first = access()
    meter = admit(first)
    mark_quota_response(first)
    first.finish_run(meter.run_id, "partial", "model_limit", locked=False)
    publish_fixture(first, meter.run_id)
    approve_review(journal, meter.run_id)
    (first.accounting_path.parent / "report.md").unlink()
    with pytest.raises(AcademicUnavailable, match="review_required"):
        admit(access("B"))


@pytest.mark.skipif(
    any(find_spec(module) is None for module in ("chromadb", "langgraph", "mcp")),
    reason="requires the full operator CLI profile",
)
@pytest.mark.parametrize(("result_status", "damage"), [
    ("complete", None),
    ("partial", None),
    ("complete", "changed_markdown"),
    ("complete", "missing_run"),
    ("complete", "changed_run"),
    ("complete", "missing_report"),
    ("complete", "changed_report"),
    ("complete", "missing_publication"),
    ("complete", "wrong_publication"),
    ("complete", "missing_http"),
    ("complete", "changed_http"),
])
def test_epoch_cli_requires_integrity_before_reporting_outcome(provisioned, monkeypatch, capsys, result_status, damage):
    import sys
    from types import SimpleNamespace

    from researchpilot.application import live

    journal, make_access = provisioned
    template = make_access()
    output = journal.parent / "cli-output"
    today = epoch.pacific_today().isoformat()
    question = template.execution.question
    for name, value in {
        "RESEARCHPILOT_EPOCH_LIVE_APPROVED": "true",
        "RESEARCHPILOT_EPOCH_EXPERIMENT_A2_GENERATION_APPROVED": "true",
        "RESEARCHPILOT_EPOCH_EXPERIMENT_A2_APPROVED_QUESTION": question,
        "RESEARCHPILOT_BILLING_BOUND_STATUS": "owner_accepted_estimate",
        "RESEARCHPILOT_PRICING_BASIS": "standard_global",
        "RESEARCHPILOT_OWNER_CONFIRMED_CREDIT": "true",
        "RESEARCHPILOT_MINILM_CACHE": str(journal.parent / "synthetic-cache"),
        "RESEARCHPILOT_ACCOUNT_VERIFIED_ON": today,
        "RESEARCHPILOT_EPOCH_MODEL_VERIFIED_ON": today,
        "RESEARCHPILOT_EPOCH_LIMITS_VERIFIED_ON": today,
        "RESEARCHPILOT_PRICE_VERIFIED_ON": today,
        "RESEARCHPILOT_QUOTA_VERIFIED_ON": today,
        "RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON": today,
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON", "RESEARCHPILOT_OWNER_MONTHLY_KEY_LIMIT_USD"):
        monkeypatch.delenv(name, raising=False)

    class FictionalService:
        def __init__(self, *, academic, academic_provider_factory):
            self.access = academic

        async def research(self, request, mode, *, operator_run):
            assert mode == "academic"
            meter = self.access.reserve(request.question, operator_run=operator_run)
            mark_quota_response(self.access)
            meter.before_request()
            meter.observe_identity(APPROVED_MODEL, "default")
            meter.observe_usage({"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10})
            meter.finish_attempt("response")
            self.access.finish_run(meter.run_id, result_status, "fictional_result", locked=False)
            return SimpleNamespace(
                run_id=meter.run_id, run=SimpleNamespace(report=SimpleNamespace(status=result_status)),
            )

    def write_fictional_result(directory, result):
        report = {"status": result_status}
        (directory / "run.json").write_text(json.dumps({"run_id": result.run_id, "report": report}))
        (directory / "report.json").write_text(json.dumps(report))
        (directory / "report.md").write_text("Fictional Markdown report")

    publish = live._publish_epoch_result

    def publish_then_modify(directory, result, access):
        publish(directory, result, access)
        if damage is None:
            return
        if damage.endswith("_publication"):
            # Bypass append-only triggers for this disposable corruption fixture.
            if damage.startswith("missing"):
                query(journal, "DROP TRIGGER epoch_evidence_no_delete")
                query(journal, "DELETE FROM epoch_evidence WHERE kind='publication'")
            else:
                query(journal, "DROP TRIGGER epoch_evidence_no_update")
                query(journal, "UPDATE epoch_evidence SET evidence='{}' WHERE kind='publication'")
        else:
            action, artifact = damage.split("_")
            names = {"markdown": "report.md", "run": "run.json", "report": "report.json", "http": "academic-http.log"}
            path = directory / names[artifact]
            if action == "missing":
                path.unlink()
            else:
                path.write_text("Fictional modification")
        with closing(sqlite3.connect(journal)) as db:
            assert epoch._integrity_problem(db)

    monkeypatch.setattr(epoch, "PRODUCTION_JOURNAL", journal)
    monkeypatch.setattr(live, "_verify_revision", lambda: REVISION)
    monkeypatch.setattr(live, "_verify_experimental_prerequisites", lambda *args: None)
    monkeypatch.setattr(live, "load_settings", lambda: template.settings)
    monkeypatch.setattr(live, "ResearchService", FictionalService)
    monkeypatch.setattr(live, "_export_result", write_fictional_result)
    monkeypatch.setattr(live, "_publish_epoch_result", publish_then_modify)
    monkeypatch.setattr(sys, "argv", [
        "researchpilot-live", "--run-epoch", "A2", "--question", question,
        "--output", str(output), "--accept-estimated-billing",
    ])
    if damage or result_status == "partial":
        with pytest.raises(SystemExit, match="1"):
            live.main()
        reason = "academic_epoch_publication_unresolved" if damage else "academic_experiment_partial"
        assert reason in capsys.readouterr().err
    else:
        live.main()

    state = epoch.epoch_status(journal)
    assert state["review_required"]
    assert state["aggregate_reserved_usd"] == "12.368640"
    assert len(state["admissions"]) == 1
    _, run_id, status, _, locked = state["admissions"][0]
    assert status == result_status and locked == 0
    assert query(journal, "SELECT reserved_usd FROM prospective_run") == [("3.710592",)]
    assert query(journal, "SELECT status,input_tokens,output_tokens FROM attempt_audit") == [("response", 8, 2)]
    assert len(query(journal, "SELECT evidence FROM epoch_evidence WHERE kind='http'")) == 1
    with pytest.raises(AcademicUnavailable, match="slot_consumed"):
        admit(make_access())
    with pytest.raises(AcademicUnavailable, match="review_required"):
        admit(make_access(slot="B"))
    if damage:
        with pytest.raises(AcademicUnavailable, match="integrity_review_required"):
            approve_review(journal, run_id)
    else:
        approve_review(journal, run_id)
        assert not epoch.epoch_status(journal)["review_required"]
