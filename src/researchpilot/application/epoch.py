"""Day 7M authorization with an independent journal and an explicit historical gap."""

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory

from ..academic_accounting import read_accounting
from ..schemas import ResearchRequest
from .academic import AcademicAccess, AcademicUnavailable, Price
from .experiments import (
    SLOTS, TOTAL_LIMIT, ExperimentAccess, ExperimentApproval, _bind_blind, _create_run_schema,
    _fixed_terms, _journal, _review_required, _status, pacific_today,
)

PRODUCTION_JOURNAL = Path("/home/sprayliu/projects/researchpilot-private/day07m-epoch-v2.sqlite3")
EPOCH_SLOTS = {"A2": SLOTS["A"], "B": SLOTS["B"], "C": None}
HISTORICAL_RESERVATIONS = {"run_1": "2.473728", "run_1b": "2.473728", "experiment_a": "3.710592"}
CARRY_FORWARD = sum(map(Decimal, HISTORICAL_RESERVATIONS.values()), Decimal(0))
MAX_PROSPECTIVE = TOTAL_LIMIT - CARRY_FORWARD
EVIDENCE_GAP = "unavailable_or_unverified"
VERSION = 2


def _terms() -> str:
    terms = json.loads(_fixed_terms())
    for key in ("authorization", "original_run", "recovery_run"):
        del terms[key]
    return json.dumps(terms | {
        "version": VERSION, "epoch": "day07m", "slots": EPOCH_SLOTS,
        "historical_evidence": EVIDENCE_GAP, "historical_recovery": "closed_by_owner",
        "historical_accounting_basis": "repository_recorded_carry_forward",
        "historical_reservations_usd": HISTORICAL_RESERVATIONS,
        "historical_reserved_usd": str(CARRY_FORWARD), "prospective_max_usd": str(MAX_PROSPECTIVE),
        "historical_provider_billed_usd": None, "historical_experiment_a_consumed": True,
        "development_exposed_slots": ["A2"], "production_provisioning_approved": True,
    }, sort_keys=True)


def _read_grant(db: sqlite3.Connection) -> str:
    row = db.execute("SELECT revision, terms, epoch_version FROM prospective_grant WHERE id=1").fetchone()
    if row is None or row[1:] != (_terms(), VERSION) or re.fullmatch(r"[0-9a-f]{40}", row[0]) is None:
        raise AcademicUnavailable("academic_epoch_terms_changed")
    return row[0]


def provision_epoch(journal: Path, revision: str, *, approved: bool = False) -> None:
    if approved is not True or re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise AcademicUnavailable("academic_epoch_provisioning_approval_required")
    if (
        not journal.is_absolute() or journal.parent.resolve() != journal.parent
        or not journal.parent.is_dir() or S_IMODE(journal.parent.stat().st_mode) != 0o700
    ):
        raise AcademicUnavailable("academic_private_paths_required")

    # Publish only a committed database, without replacing an existing grant.
    try:
        with TemporaryDirectory(prefix=".epoch-", dir=journal.parent) as directory:
            staged = Path(directory) / "epoch.sqlite3"
            staged.touch(mode=0o600, exist_ok=False)
            with _journal(staged, write=True) as db:
                db.execute("""
                    CREATE TABLE prospective_grant (
                        id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT NOT NULL,
                        terms TEXT NOT NULL, epoch_version INTEGER NOT NULL CHECK(epoch_version=2)
                    )
                """)
                db.execute("INSERT INTO prospective_grant VALUES (1, ?, ?, ?)", (revision, _terms(), VERSION))
                _create_run_schema(db, first_slot="A2")
                AcademicAccess._attempt_schema(db)
                for table in ("attempt_audit", "prospective_identity"):
                    db.execute(f"""
                        CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
                        BEGIN SELECT RAISE(ABORT, 'immutable attempt history'); END
                    """)
                    db.execute(f"""
                        CREATE TRIGGER {table}_no_replace BEFORE INSERT ON {table}
                        WHEN EXISTS (
                            SELECT 1 FROM {table} WHERE run_id=NEW.run_id AND ordinal=NEW.ordinal
                        )
                        BEGIN SELECT RAISE(ABORT, 'attempt already recorded'); END
                    """)
                db.execute("""
                    CREATE TRIGGER epoch_attempt_terms BEFORE UPDATE ON attempt_audit
                    WHEN OLD.status!='unresolved' OR OLD.run_id!=NEW.run_id OR OLD.ordinal!=NEW.ordinal
                        OR OLD.model!=NEW.model OR OLD.tier!=NEW.tier OR OLD.reserved_usd!=NEW.reserved_usd
                    BEGIN SELECT RAISE(ABORT, 'immutable attempt terms or outcome'); END
                """)
                db.execute("""
                    CREATE TRIGGER epoch_identity_immutable BEFORE UPDATE ON prospective_identity
                    BEGIN SELECT RAISE(ABORT, 'immutable attempt identity'); END
                """)
            os.link(staged, journal)
            fd = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    except OSError:
        raise AcademicUnavailable("academic_epoch_journal_unavailable") from None


def bind_epoch_blind(journal: Path, revision: str, question: str, *, approved: bool = False) -> None:
    if approved is not True:
        raise AcademicUnavailable("academic_experiment_blind_binding_required")
    if ResearchRequest(question).question != question or question in (EPOCH_SLOTS["A2"], EPOCH_SLOTS["B"]):
        raise AcademicUnavailable("academic_experiment_question_mismatch")
    _bind_blind(journal, revision, question, _read_grant)


def _http_resolved(path: Path) -> bool:
    accounting = read_accounting(path)
    return accounting["status"] == "recorded" and not any(
        accounting.get(key) for key in ("unresolved", "cancelled", "failed")
    )


def _needs_review(db: sqlite3.Connection) -> bool:
    if _review_required(db):
        return True
    if db.execute("""
        SELECT 1 FROM attempt_audit AS a
        LEFT JOIN prospective_run AS r USING(run_id)
        LEFT JOIN prospective_identity AS i USING(run_id, ordinal)
        WHERE r.run_id IS NULL OR a.status!='response' OR a.input_tokens IS NULL OR a.output_tokens IS NULL
            OR i.model IS NOT a.model OR i.tier IS NOT a.tier
    """).fetchone():
        return True
    try:
        return any(
            not _http_resolved(Path(json.loads(preflight)["academic_accounting_path"]))
            for (preflight,) in db.execute("SELECT preflight FROM prospective_run")
        )
    except (KeyError, TypeError, ValueError):
        return True


def epoch_status(journal: Path) -> dict:
    return _status(journal, _read_grant, CARRY_FORWARD, _needs_review) | {
        "epoch_version": VERSION, "historical_evidence": EVIDENCE_GAP,
        "historical_accounting_basis": "repository_recorded_carry_forward",
        "prospective_max_usd": str(MAX_PROSPECTIVE),
    }


@dataclass(frozen=True, slots=True)
class EpochApproval(ExperimentApproval):
    model_verified_on: date | None = None
    limits_verified_on: date | None = None


class EpochAccess(ExperimentAccess):
    _slots = EPOCH_SLOTS
    _carry_forward = CARRY_FORWARD
    _prospective_limit = MAX_PROSPECTIVE
    _read_grant = staticmethod(_read_grant)
    _needs_review = staticmethod(_needs_review)
    _grant_metadata = {"grant_version": VERSION, "historical_evidence": EVIDENCE_GAP}

    def __init__(self, *args, execution: EpochApproval, accounting_path: Path, **kwargs) -> None:
        super().__init__(*args, execution=execution, **kwargs)
        self.accounting_path = accounting_path

    def _validate_billing(self, question: str, price: Price, *, operator_run: bool) -> None:
        super()._validate_billing(question, price, operator_run=operator_run)
        today = pacific_today()
        if (
            self.execution.model_verified_on != today or self.execution.limits_verified_on != today
            or self.approval.billing.risk_accepted_on != today
        ):
            raise AcademicUnavailable("academic_experiment_preflight_stale")

    def _preflight_metadata(self) -> dict:
        return super()._preflight_metadata() | {
            "model_verified_on": self.execution.model_verified_on.isoformat(),
            "limits_verified_on": self.execution.limits_verified_on.isoformat(),
            "academic_accounting_path": str(self.accounting_path),
            "development_exposed": self.execution.slot == "A2",
        }

    def finish_run(self, run_id: str, status: str, reason: str, *, locked: bool) -> None:
        self._owned(run_id)
        if not _http_resolved(self.accounting_path):
            reason, locked = "academic_http_audit_review_required", True
        super().finish_run(run_id, status, reason, locked=locked)
