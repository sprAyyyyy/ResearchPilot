"""One-time recovery of the recorded Day 7B Run 1 incident."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..config import Settings
from ..model_research import PROMPT_VERSION
from .academic import (
    EXPERIMENTAL_RUN_LIMIT, EXPERIMENTAL_TOTAL_LIMIT, AcademicAccess, AcademicUnavailable, LiveApproval, ModelMeter, Price,
)

ORIGINAL_RUN = "5a430dadd6ae47309366375dbce0f6ed"
ORIGINAL_AUTHORIZATION = "b9476fd0516716fdd84e7ee35607d98be562285a9228e69902c396d149af3c9e"
ORIGINAL_JOURNAL = Path("/workspace/shared/researchpilot-day07b/grant.sqlite3")
ORIGINAL_DATE = date(2026, 12, 4)
ORIGINAL_RESERVATION = Decimal("2.473728")
_RECONCILIATION = {
    "status": "dashboard_aggregate_consistent",
    "source": "Owner-supplied OpenAI Usage Dashboard screenshot, 2026-11-29 through 2026-12-05",
    "scope": "Aggregate, not filtered to a single API key; rounded expenditure and inferred cache tokens",
    "requests": 4,
    "tokens": 8081,
    "displayed_usd": "0.0051",
    "cache_read_ratio_percent": "34.24",
    "inferred_cached_input_tokens": 2688,
    "inferred_uncached_input_tokens": 5163,
    "cache_adjusted_estimate_usd": "0.00510885",
}
_EVIDENCE_HASHES = {
    "grant.sqlite3": "ff938c7a36fecbca0e608b2afb4abfa991a37b2cafffa3c94f6f6d6749dbc52b",
    "run-1/run.json": "0dbdeb861f6a74f62d90ff698ca02d646eb4eee96ca9c3d817c4121043703a21",
    "run-1/report.json": "0b316fc4477782cc87573c080fb541f93e82d58ef86a5b8937a1ebbe1ab1bd41",
    "run-1/report.md": "98a1fe97391d529b824e5fc41b3566ab88b1a6c371e4d4ce54b43c2dd691e511",
    "operator-handoff.json": "b43cced16b310bf9576671c30ac9fc31fdf2659bd2a16722095cfdfed44b44ac",
    "operational-summary.json": "4f3d03e52f0aed2b1039fd6c56f1e0fc4a83056a58e9897a1a43506ea9d3d96a",
    "run.stdout": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "run.stderr": "f7355e7bb72e62959b721c447ad5dabe297ca7d5d97397620715c969eb2f5067",
}


def _archive_original(journal: Path) -> None:
    """Verify and archive the known rollback-mode database before any extension."""
    try:
        snapshot = journal.read_bytes()
        for name, digest in _EVIDENCE_HASHES.items():
            payload = snapshot if name == "grant.sqlite3" else (journal.parent / name).read_bytes()
            if hashlib.sha256(payload).hexdigest() != digest:
                raise AcademicUnavailable("academic_recovery_evidence_mismatch")
        archive = journal.with_name("grant.run1.readonly.sqlite3")
        try:
            descriptor = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        except FileExistsError:
            if (
                archive.is_symlink() or not archive.is_file() or archive.stat().st_mode & 0o777 != 0o400
                or archive.read_bytes() != snapshot
            ):
                raise AcademicUnavailable("academic_recovery_evidence_mismatch") from None
        else:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(snapshot)
                handle.flush()
                os.fsync(handle.fileno())
        parent = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    except OSError:
        raise AcademicUnavailable("academic_recovery_archive_unavailable") from None


class Run1RecoveryAccess(AcademicAccess):
    """Append one protected Run 1B admission while leaving the suspended grant intact."""

    def __init__(
        self, approval: LiveApproval, settings: Settings, cache_dir: Path, *, journal: Path, recovery_approved: bool = False,
    ) -> None:
        super().__init__(approval, settings, cache_dir, journal=journal, expected_run=1)
        self._recovery_approved = recovery_approved
        self._recovery_run_id: str | None = None

    def _validate_history(self, connection: sqlite3.Connection, price: Price) -> None:
        historical_price = replace(price, verified_on=ORIGINAL_DATE)
        historical = replace(self.approval, price=historical_price, openalex_quota_verified_on=ORIGINAL_DATE)
        terms = AcademicAccess(historical, self.settings, self.cache_dir, journal=self.journal)._terms(historical_price)
        original = str(ORIGINAL_RESERVATION)
        if (
            terms != ORIGINAL_AUTHORIZATION
            or connection.execute("SELECT * FROM approval").fetchall() != [(1, terms, 1, original, 1, 1)]
            or connection.execute("SELECT * FROM run_audit").fetchall() != [
                (ORIGINAL_RUN, terms, 1, original, "failed", "provider_error"),
            ]
            or connection.execute("SELECT * FROM billing_audit").fetchall() != [
                (terms, json.dumps(historical.billing_metadata(historical_price), sort_keys=True)),
            ]
            or connection.execute("SELECT * FROM attempt_audit ORDER BY ordinal").fetchall() != [
                (ORIGINAL_RUN, ordinal, price.model, price.service_tier, "0.309216", "response", prompt, completion)
                for ordinal, (prompt, completion) in enumerate(((122, 77), (600, 41), (2888, 51), (4241, 61)), 1)
            ]
        ):
            raise AcademicUnavailable("academic_recovery_history_mismatch")

    def reserve(self, question: str, *, run_id: str | None = None, operator_run: bool = False) -> ModelMeter:
        if not operator_run or self._recovery_approved is not True or not self.approval.experimental:
            raise AcademicUnavailable("academic_recovery_approval_required")
        price, reservation = self._validate_reservation(question, operator_run=operator_run)
        today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
        if price.verified_on != today or self.approval.openalex_quota_verified_on != today:
            raise AcademicUnavailable("academic_recovery_preflight_stale")
        if PROMPT_VERSION != "academic-v2" or self.approval.billing.risk_accepted_on != ORIGINAL_DATE:
            raise AcademicUnavailable("academic_recovery_terms_invalid")
        aggregate = ORIGINAL_RESERVATION + reservation
        if aggregate > min(EXPERIMENTAL_TOTAL_LIMIT, self.approval.budget_usd):
            raise AcademicUnavailable("academic_budget_insufficient")
        if (reservation, self.approval.per_run_budget_usd, self.approval.budget_usd) != (
            ORIGINAL_RESERVATION, EXPERIMENTAL_RUN_LIMIT, EXPERIMENTAL_TOTAL_LIMIT,
        ):
            raise AcademicUnavailable("academic_recovery_terms_invalid")
        run_id = run_id or uuid4().hex
        if run_id == ORIGINAL_RUN:
            raise AcademicUnavailable("academic_recovery_history_mismatch")
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                if connection.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                    raise AcademicUnavailable("academic_recovery_history_mismatch")
                if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='run1_recovery_audit'",
                ).fetchone():
                    raise AcademicUnavailable("academic_recovery_already_consumed")
                self._validate_history(connection, price)
                _archive_original(self.journal)
                connection.execute("""
                    CREATE TABLE run1_recovery_audit (
                        slot INTEGER PRIMARY KEY CHECK (slot = 1),
                        run_id TEXT NOT NULL UNIQUE, original_run_id TEXT NOT NULL, authorization_id TEXT NOT NULL,
                        original_reserved_usd TEXT NOT NULL, reserved_usd TEXT NOT NULL,
                        aggregate_reserved_usd TEXT NOT NULL, provenance TEXT NOT NULL,
                        status TEXT NOT NULL, reason TEXT, suspended INTEGER NOT NULL
                    )
                """)
                provenance = self.approval.billing_metadata(price) | {
                    "prompt_version": PROMPT_VERSION,
                    "openalex_quota_verified_on": today.isoformat(),
                    "original_reconciliation": _RECONCILIATION,
                }
                connection.execute(
                    "INSERT INTO run1_recovery_audit VALUES (1, ?, ?, ?, ?, ?, ?, ?, 'unresolved', NULL, 0)",
                    (run_id, ORIGINAL_RUN, ORIGINAL_AUTHORIZATION, str(ORIGINAL_RESERVATION), str(reservation),
                     str(aggregate), json.dumps(provenance, sort_keys=True)),
                )
        except sqlite3.Error:
            raise AcademicUnavailable("academic_journal_unavailable") from None
        self._recovery_run_id = run_id
        return ModelMeter(self.approval, price, self.suspend, access=self, run_id=run_id, recovery=provenance | {
            "label": "Run 1B — Post-Fix Validation",
            "original_run_id": ORIGINAL_RUN,
            "authorization_id": ORIGINAL_AUTHORIZATION,
            "original_reserved_usd": str(ORIGINAL_RESERVATION),
            "aggregate_reserved_usd": str(aggregate),
        })

    def _require_owned_run(self, run_id: str | None) -> None:
        if run_id != self._recovery_run_id or self._recovery_run_id is None:
            raise AcademicUnavailable("academic_recovery_not_admitted")

    def start_attempt(self, run_id: str, ordinal: int, price: Price, reserved: Decimal) -> None:
        self._require_owned_run(run_id)
        self._update(
            """INSERT INTO attempt_audit
               SELECT ?, ?, ?, ?, ?, 'unresolved', NULL, NULL WHERE EXISTS (
                   SELECT 1 FROM run1_recovery_audit WHERE slot=1 AND run_id=? AND status='unresolved' AND suspended=0
               )""",
            (run_id, ordinal, price.model, price.service_tier, str(reserved), run_id),
        )

    def record_attempt(self, run_id: str, ordinal: int, status: str, tokens=(None, None)) -> None:
        self._require_owned_run(run_id)
        super().record_attempt(run_id, ordinal, status, tokens)

    def finish_run(self, run_id: str, status: str, reason: str, *, locked: bool) -> None:
        self._require_owned_run(run_id)
        self._update(
            """UPDATE run1_recovery_audit SET status=?, reason=?, suspended=MAX(suspended, ?)
               WHERE slot=1 AND run_id=? AND status='unresolved'""",
            (status, reason, int(locked), run_id),
        )

    def suspend(self) -> None:
        self._require_owned_run(self._recovery_run_id)
        self._update("UPDATE run1_recovery_audit SET suspended=1 WHERE slot=1 AND run_id=?", (self._recovery_run_id,))

    def finish(self) -> None:
        raise AcademicUnavailable("academic_recovery_operator_required")
