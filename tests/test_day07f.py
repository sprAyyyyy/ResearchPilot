import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal

import httpx
import pytest

from researchpilot.application import experiments as exp
from researchpilot.application.academic import APPROVED_MODEL, QUESTIONS, AcademicUnavailable
from researchpilot.providers import OpenAIProvider, ProviderError
from researchpilot.schemas import ResearchRequest


def rows(path, sql, parameters=()):
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql, parameters).fetchall()


@pytest.fixture
def granted(prospective_incident):
    journal, revision, access, old = prospective_incident
    exp.provision(journal, revision, approved=True)
    return journal, revision, access, old


def test_historical_reservations_and_three_single_use_slots(prospective_incident):
    journal, revision, access, old = prospective_incident
    archive = journal.with_name("grant.run1.readonly.sqlite3")
    original = archive.read_bytes()
    tables = ("approval", "run_audit", "billing_audit", "run1_recovery_audit", "attempt_audit")
    # Each historical row, including original financial provenance and attempts, survives provisioning and admissions.
    history = {table: rows(journal, f"SELECT * FROM {table}") for table in tables}
    with pytest.raises(AcademicUnavailable, match="provisioning_approval"):
        exp.provision(journal, revision)
    exp.provision(journal, revision, approved=True)
    assert exp.status(journal)["aggregate_reserved_usd"] == "4.947456"
    with pytest.raises(AcademicUnavailable, match="approval_suspended"):
        old.reserve(QUESTIONS[0], operator_run=True)
    exp.bind_blind(journal, revision, "Synthetic placeholder?", approved=True)
    for slot, question in zip("ABC", (*QUESTIONS, "Synthetic placeholder?"), strict=True):
        backend = access(slot, question)
        meter = backend.reserve(question, operator_run=True)
        assert meter.summary()["reserved_estimated_usd"] == "3.710592"
        assert meter.summary()["actual_billed_usd"] is None
        assert meter.summary()["owner_confirmed_monthly_key_limit_usd"] is None
        backend.finish_run(meter.run_id, "partial", "model_limit", locked=False)
        with pytest.raises(AcademicUnavailable, match="slot_consumed"):
            access(slot, question).reserve(question, operator_run=True)
    assert exp.status(journal)["aggregate_reserved_usd"] == "16.079232"
    assert Decimal("50.00") - Decimal(exp.status(journal)["aggregate_reserved_usd"]) == Decimal("33.920768")
    with pytest.raises(AcademicUnavailable):
        exp.provision(journal, "b" * 40, approved=True)
    for sql in (
        "UPDATE prospective_grant SET revision='new'",
        "DELETE FROM prospective_run",
        "INSERT OR REPLACE INTO prospective_run SELECT * FROM prospective_run WHERE slot='A'",
        "UPDATE prospective_run SET status='unresolved' WHERE slot='A'",
        "UPDATE prospective_blind SET question='changed'",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            rows(journal, sql)
    assert rows(journal, "SELECT reserved_usd FROM prospective_run") == [("3.710592",)] * 3
    assert archive.read_bytes() == original
    assert {table: rows(journal, f"SELECT * FROM {table}") for table in tables} == history


def test_separate_approval_binding_and_frozen_revision(granted):
    journal, revision, access, _ = granted
    cases = (
        (access(generation_approved=False), QUESTIONS[0], True),
        (access(live_approved=False), QUESTIONS[0], True),
        (access(), QUESTIONS[0], False),
        (access(), QUESTIONS[1], True),
        (access("B", QUESTIONS[0]), QUESTIONS[0], True),
        (access("D"), "Synthetic placeholder?", True),
        (access(revision="b" * 40), QUESTIONS[0], True),
        (access(account_verified_on=None), QUESTIONS[0], True),
        (access("C"), "Synthetic placeholder?", True),
    )
    for backend, question, operator in cases:
        with pytest.raises(AcademicUnavailable):
            backend.reserve(question, operator_run=operator)
    with pytest.raises(AcademicUnavailable, match="revision_mismatch"):
        exp.bind_blind(journal, "b" * 40, "Synthetic placeholder?", approved=True)
    exp.bind_blind(journal, revision, "Synthetic placeholder?", approved=True)
    with pytest.raises(AcademicUnavailable):
        exp.bind_blind(journal, revision, "Replacement?", approved=True)
    with pytest.raises(AcademicUnavailable, match="generation_approval"):
        access("C", generation_approved=False).reserve("Synthetic placeholder?", operator_run=True)
    assert exp.status(journal)["admissions"] == []


@pytest.mark.parametrize(("ceiling", "value"), [("RUN_LIMIT", "3.70"), ("TOTAL_LIMIT", "8.65")])
def test_budget_ceiling_is_enforced_under_transaction(prospective_incident, monkeypatch, ceiling, value):
    journal, revision, access, _ = prospective_incident
    monkeypatch.setattr(exp, ceiling, Decimal(value))
    exp.provision(journal, revision, approved=True)
    with pytest.raises(AcademicUnavailable, match="budget_insufficient"):
        access().reserve(QUESTIONS[0], operator_run=True)
    assert exp.status(journal)["aggregate_reserved_usd"] == "4.947456"


def test_concurrent_admission_and_interruption_remain_consumed(granted):
    journal, revision, access, _ = granted

    def attempt(slot):
        try:
            return access(slot).reserve(exp.SLOTS[slot], operator_run=True)
        except AcademicUnavailable as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.map(attempt, "AB")
    assert sum(isinstance(result, str) for result in (left, right)) == 1
    assert "academic_experiment_review_required" in (left, right)
    assert exp.status(journal)["aggregate_reserved_usd"] == "8.658048"
    consumed = exp.status(journal)["admissions"][0][0]
    assert attempt(consumed) == "academic_experiment_slot_consumed"
    with pytest.raises(AcademicUnavailable):
        exp.provision(journal, revision, approved=True)


@pytest.mark.parametrize("fault", [None, "missing_usage", "invalid_usage", "model", "tier", "audit"])
def test_durable_meter_and_fail_closed(granted, fault, monkeypatch):
    journal, _, access, _ = granted
    backend = access()
    meter = backend.reserve(QUESTIONS[0], operator_run=True)
    if fault == "audit":
        def broken(*_):
            raise AcademicUnavailable("synthetic audit failure")
        monkeypatch.setattr(backend, "start_attempt", broken)
    dispatched = []

    def respond(_):
        dispatched.append(len(dispatched) + 1)
        assert rows(journal, "SELECT status FROM attempt_audit WHERE run_id=? AND ordinal=?",
                    (meter.run_id, dispatched[-1])) == [("unresolved",)]
        data = {
            "model": APPROVED_MODEL, "service_tier": "default",
            "usage": {"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125},
            "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "mock"}}],
        }
        if fault == "missing_usage":
            del data["usage"]
        elif fault == "invalid_usage":
            data["usage"]["total_tokens"] = -1
        elif fault in ("model", "tier"):
            data["model" if fault == "model" else "service_tier"] = "UNTRUSTED_PROVIDER_STRING"
        return httpx.Response(200, json=data)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = OpenAIProvider(
                client, APPROVED_MODEL, "mock-key", service_tier="default",
                before_request=meter.before_request, observe_usage=meter.observe_usage,
                observe_identity=meter.observe_identity, on_configuration_error=meter.reject_configuration,
                on_outcome=meter.finish_attempt,
            )
            for _ in range(12 if fault is None else 0):
                await provider.complete((ResearchRequest("Mock question"),))
            with pytest.raises(ProviderError):
                await provider.complete((ResearchRequest("Mock question"),))
            if fault is not None:
                with pytest.raises(ProviderError):
                    await provider.complete((ResearchRequest("Mock question"),))

    asyncio.run(exercise())
    expected = 12 if fault is None else 0 if fault == "audit" else 1
    assert len(dispatched) == expected
    identities = rows(journal, "SELECT model,tier FROM prospective_identity WHERE run_id=?", (meter.run_id,))
    assert len(identities) == expected and all("UNTRUSTED_PROVIDER_STRING" not in pair for pair in identities)
    backend.finish_run(meter.run_id, "failed", "provider_error", locked=fault is not None)
    if fault is not None:
        with pytest.raises(AcademicUnavailable, match="review_required"):
            access("B").reserve(QUESTIONS[1], operator_run=True)


def test_changed_historical_evidence_blocks_admission(granted):
    journal, _, access, _ = granted
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute("UPDATE attempt_audit SET input_tokens=0 WHERE run_id=?", (exp.RECOVERY_RUN,))
    with pytest.raises(AcademicUnavailable, match="terms_changed"):
        access().reserve(QUESTIONS[0], operator_run=True)


def test_http_and_operator_cli_require_explicit_slot_approval(granted, monkeypatch, capsys):
    pytest.importorskip("fastapi")
    pytest.importorskip("langgraph")
    from fastapi.testclient import TestClient

    from researchpilot.application import live
    from researchpilot.application.api import create_app
    from researchpilot.application.service import ResearchService

    journal, revision, access, _ = granted
    journal.parent.chmod(0o700)
    service = ResearchService(academic=access("B"))
    with TestClient(create_app(service)) as client:
        assert client.get("/health").json()["execution"] == "offline_synthetic"
        response = client.post("/research", json={"question": QUESTIONS[1], "mode": "academic"})
        assert response.status_code == 403
    monkeypatch.setattr(live, "ORIGINAL_JOURNAL", journal)
    monkeypatch.setattr(live, "_verify_revision", lambda: revision)
    monkeypatch.setenv("RESEARCHPILOT_LIVE_JOURNAL", str(journal))
    monkeypatch.setenv("RESEARCHPILOT_LIVE_APPROVED", "true")
    monkeypatch.setenv("RESEARCHPILOT_EXPERIMENT_A_GENERATION_APPROVED", "true")
    monkeypatch.setenv("RESEARCHPILOT_EXPERIMENT_A_APPROVED_QUESTION", QUESTIONS[0])
    output = journal.parent / "blocked"
    monkeypatch.setattr("sys.argv", [
        "live", "--run-experiment", "B", "--question", QUESTIONS[1], "--output", str(output),
    ])
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "academic_experiment_generation_approval_required" in capsys.readouterr().err
    assert not output.exists()
    assert exp.status(journal)["admissions"] == []
