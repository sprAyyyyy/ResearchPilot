import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from researchpilot.application import recovery
from researchpilot.application.academic import (
    APPROVED_MODEL, QUESTIONS, STANDARD_RATES, AcademicAccess, BillingAuthorization, LiveApproval, Price,
)
from researchpilot.config import load_settings


@pytest.fixture
def recovery_incident_factory(monkeypatch, tmp_path):
    def make(*, paper_key="mock-paper"):
        today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
        billing = BillingAuthorization(
            "owner_accepted_estimate", recovery.ORIGINAL_DATE, True, Decimal("5.00"), "standard_global",
        )
        approval = LiveApproval(
            "openai", APPROVED_MODEL, frozenset(QUESTIONS), 2, 8, 60_000, 400_000, 2048, Decimal("5.00"),
            Price(APPROVED_MODEL, *STANDARD_RATES, today), today, 49, None, billing, Decimal("2.50"),
        )
        settings = load_settings({
            "LLM_PROVIDER": "openai", "LLM_MODEL": APPROVED_MODEL,
            "OPENAI_API_KEY": "mock-model", "OPENALEX_API_KEY": paper_key,
        })
        journal = tmp_path / "grant.sqlite3"
        original_price = replace(approval.price, verified_on=recovery.ORIGINAL_DATE)
        original = replace(approval, price=original_price, openalex_quota_verified_on=recovery.ORIGINAL_DATE)
        AcademicAccess.initialize_journal(journal)
        old_access = AcademicAccess(original, settings, tmp_path, journal=journal, expected_run=1)
        assert old_access._terms(original_price) == recovery.ORIGINAL_AUTHORIZATION
        with closing(sqlite3.connect(journal)) as db, db:
            old_access._audit_schema(db)
            db.execute("INSERT INTO approval VALUES (1, ?, 1, '2.473728', 1, 1)", (recovery.ORIGINAL_AUTHORIZATION,))
            db.execute("INSERT INTO run_audit VALUES (?, ?, 1, '2.473728', 'failed', 'provider_error')",
                       (recovery.ORIGINAL_RUN, recovery.ORIGINAL_AUTHORIZATION))
            db.execute("CREATE TABLE billing_audit (authorization_id TEXT PRIMARY KEY, provenance TEXT NOT NULL)")
            db.execute("INSERT INTO billing_audit VALUES (?, ?)",
                       (recovery.ORIGINAL_AUTHORIZATION, json.dumps(original.billing_metadata(original_price), sort_keys=True)))
            db.executemany("INSERT INTO attempt_audit VALUES (?, ?, ?, 'default', '0.309216', 'response', ?, ?)", [
                (recovery.ORIGINAL_RUN, n, APPROVED_MODEL, a, b)
                for n, (a, b) in enumerate(((122, 77), (600, 41), (2888, 51), (4241, 61)), 1)
            ])
        report = tmp_path / "report.json"
        report.write_text('{"status":"failed"}')
        monkeypatch.setattr(recovery, "_EVIDENCE_HASHES", {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (journal, report)
        })

        def access(selected=approval, *, approved=True):
            return recovery.Run1RecoveryAccess(
                selected, settings, tmp_path, journal=journal, recovery_approved=approved,
            )
        return journal, access, old_access
    return make


@pytest.fixture
def prospective_incident(recovery_incident_factory, tmp_path):
    from researchpilot.application import experiments

    journal, recovery_access, old = recovery_incident_factory(paper_key="mock-key")
    historical = recovery_access()
    meter = historical.reserve(QUESTIONS[0], run_id=experiments.RECOVERY_RUN, operator_run=True)
    for _ in range(8):
        meter.before_request()
        meter.observe_usage({"prompt_tokens": 100, "completion_tokens": 25, "total_tokens": 125})
        meter.finish_attempt("response")
    historical.finish_run(meter.run_id, "partial", "model_limit", locked=False)
    revision = "a" * 40
    today = experiments.pacific_today()
    billing = BillingAuthorization("owner_accepted_estimate", today, True, pricing_basis="standard_global")

    def access(slot="A", question=None, **changes):
        settings = replace(historical.settings, max_model_calls=12)
        execution = experiments.ExperimentApproval(
            slot, question if question is not None else experiments.SLOTS.get(slot) or "Synthetic placeholder?",
            revision, True, True, today,
        )
        return experiments.ExperimentAccess(
            settings, tmp_path, journal=journal, execution=replace(execution, **changes),
            price=Price(APPROVED_MODEL, *STANDARD_RATES, today), quota_verified_on=today, billing=billing,
        )

    return journal, revision, access, old
