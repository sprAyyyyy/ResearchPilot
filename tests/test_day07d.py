import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from importlib.util import find_spec

import pytest

from researchpilot.application import recovery
from researchpilot.application.academic import QUESTIONS, AcademicUnavailable
from researchpilot.providers import ProviderError


def _historical_rows(journal):
    with closing(sqlite3.connect(journal)) as db:
        return tuple(db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
                     for table in ("approval", "run_audit", "billing_audit")) + (
            db.execute("SELECT * FROM attempt_audit WHERE run_id=? ORDER BY ordinal", (recovery.ORIGINAL_RUN,)).fetchall(),
        )




@pytest.fixture
def incident(recovery_incident_factory):
    return recovery_incident_factory()


@pytest.mark.parametrize("case", ["no_owner", "no_operator", "ordinary_grant", "colbert", "original_id"])
def test_recovery_separate_authorization_and_fixed_scope(incident, case):
    journal, access, old_access = incident
    before = journal.read_bytes()
    call = {
        "no_owner": lambda: access(approved=False).reserve(QUESTIONS[0], operator_run=True),
        "no_operator": lambda: access().reserve(QUESTIONS[0]),
        "ordinary_grant": lambda: old_access.reserve(QUESTIONS[0], operator_run=True),
        "colbert": lambda: access().reserve(QUESTIONS[1], operator_run=True),
        "original_id": lambda: access().reserve(QUESTIONS[0], operator_run=True, run_id=recovery.ORIGINAL_RUN),
    }[case]
    with pytest.raises(AcademicUnavailable):
        call()
    assert journal.read_bytes() == before
    assert not journal.with_name("grant.run1.readonly.sqlite3").exists()


@pytest.mark.parametrize("sql", [
    "UPDATE approval SET terms='incorrect'",
    "UPDATE run_audit SET run_id='incorrect'",
    "UPDATE attempt_audit SET status='unresolved' WHERE ordinal=4",
])
def test_recovery_denies_changed_incident_history(incident, sql):
    journal, access, _ = incident
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute(sql)
    before = journal.read_bytes()
    with pytest.raises(AcademicUnavailable, match="recovery_history_mismatch"):
        access().reserve(QUESTIONS[0], operator_run=True)
    assert journal.read_bytes() == before


def test_recovery_denies_budget_change_or_archival_mismatch(incident, tmp_path):
    journal, access, _ = incident
    grant = access().approval
    with pytest.raises(AcademicUnavailable, match="budget_insufficient"):
        access(replace(grant, budget_usd=Decimal("4.94"))).reserve(QUESTIONS[0], operator_run=True)
    with pytest.raises(AcademicUnavailable, match="experimental_terms_invalid"):
        access(replace(grant, budget_usd=Decimal("5.01"))).reserve(QUESTIONS[0], operator_run=True)
    (tmp_path / "report.json").write_text('{"status":"changed"}')
    before = journal.read_bytes()
    with pytest.raises(AcademicUnavailable, match="evidence_mismatch"):
        access().reserve(QUESTIONS[0], operator_run=True)
    assert journal.read_bytes() == before


def test_recovery_admits_once_across_concurrency_interruption_and_failure(incident):
    journal, access, old = incident
    original = journal.read_bytes()
    history = _historical_rows(journal)

    def reserve():
        backend = access()
        try:
            return backend, backend.reserve(QUESTIONS[0], operator_run=True)
        except AcademicUnavailable as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: reserve(), range(2)))
    accepted = [item for item in attempts if isinstance(item, tuple)]
    assert len(accepted) == 1 and "academic_recovery_already_consumed" in attempts
    backend, meter = accepted[0]
    archive = journal.with_name("grant.run1.readonly.sqlite3")
    assert archive.read_bytes() == original and archive.stat().st_mode & 0o777 == 0o400

    meter.before_request()
    with closing(sqlite3.connect(journal)) as db:
        assert db.execute(
            "SELECT original_run_id,authorization_id,original_reserved_usd,reserved_usd,aggregate_reserved_usd,status "
            "FROM run1_recovery_audit"
        ).fetchone() == (
            recovery.ORIGINAL_RUN, recovery.ORIGINAL_AUTHORIZATION, "2.473728", "2.473728", "4.947456", "unresolved",
        )
        assert db.execute("SELECT status FROM attempt_audit WHERE run_id=?", (meter.run_id,)).fetchone() == ("unresolved",)
    with pytest.raises(AcademicUnavailable, match="recovery_already_consumed"):
        access().reserve(QUESTIONS[0], operator_run=True)
    with pytest.raises(AcademicUnavailable, match="recovery_not_admitted"):
        access().record_attempt(meter.run_id, 1, "failed")
    meter.finish_attempt("failed")
    backend.finish_run(meter.run_id, "failed", "provider_error", locked=True)
    with pytest.raises(ProviderError):
        meter.before_request()
    with pytest.raises(AcademicUnavailable, match="recovery_already_consumed"):
        access().reserve(QUESTIONS[0], operator_run=True)
    with pytest.raises(AcademicUnavailable, match="approval_suspended"):
        old.reserve(QUESTIONS[0], operator_run=True)
    assert _historical_rows(journal) == history
    assert meter.summary()["actual_billed_usd"] is None


@pytest.mark.skipif(
    any(find_spec(name) is None for name in ("chromadb", "fastapi", "langgraph", "mcp")),
    reason="requires the full application profile",
)
def test_operator_cli_old_approval_cannot_enable_recovery(monkeypatch, tmp_path, capsys):
    import sys
    from types import SimpleNamespace

    from researchpilot.application import live

    monkeypatch.setattr(live, "os", SimpleNamespace(environ={
        "RESEARCHPILOT_LIVE_JOURNAL": str(live.ORIGINAL_JOURNAL),
        "RESEARCHPILOT_LIVE_APPROVED": "true",
        "RESEARCHPILOT_RUN1_GENERATION_APPROVED": "true",
    }))
    monkeypatch.setattr(sys, "argv", ["live", "--recover-run-1", "--output", str(tmp_path / "run-1b")])
    monkeypatch.setattr(live, "Run1RecoveryAccess", lambda *_a, **_kw: pytest.fail("no recovery access"))
    with pytest.raises(SystemExit, match="1"):
        live.main()
    assert "academic_recovery_approval_required" in capsys.readouterr().err
    assert not (tmp_path / "run-1b").exists()
