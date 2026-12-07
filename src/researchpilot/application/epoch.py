"""Day 7M authorization with an independent journal and an explicit historical gap."""

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory

from ..academic_accounting import read_accounting
from ..academic_evidence import MIXED_WORKFLOW
from ..offline_evidence import MAX_LOCAL_IMPORTS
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


def _terms(*, mixed_evidence: bool = False) -> str:
    terms = json.loads(_fixed_terms())
    for key in ("authorization", "original_run", "recovery_run"):
        del terms[key]
    if mixed_evidence:
        terms.update(
            workflow=MIXED_WORKFLOW, scientific_discovery=True, preserve_provider_rank=True,
            discovery_search_strategy="broad", local_import_limit=MAX_LOCAL_IMPORTS,
            evidence_policy="abstract_first_local_pdf_explicit_cloud_excerpt",
        )
    return json.dumps(terms | {
        "version": VERSION, "epoch": "day07m", "slots": EPOCH_SLOTS,
        "historical_evidence": EVIDENCE_GAP, "historical_recovery": "closed_by_owner",
        "historical_accounting_basis": "repository_recorded_carry_forward",
        "historical_reservations_usd": HISTORICAL_RESERVATIONS,
        "historical_reserved_usd": str(CARRY_FORWARD), "prospective_max_usd": str(MAX_PROSPECTIVE),
        "historical_provider_billed_usd": None, "historical_experiment_a_consumed": True,
        "development_exposed_slots": ["A2"], "production_provisioning_approved": True,
    }, sort_keys=True)


def _read_grant(db: sqlite3.Connection, *, mixed_evidence: bool | None = None) -> str:
    row = db.execute("SELECT revision, terms, epoch_version FROM prospective_grant WHERE id=1").fetchone()
    terms = (_terms(), _terms(mixed_evidence=True)) if mixed_evidence is None else (
        _terms(mixed_evidence=mixed_evidence),
    )
    if row is None or row[1] not in terms or row[2] != VERSION or re.fullmatch(r"[0-9a-f]{40}", row[0]) is None:
        raise AcademicUnavailable("academic_epoch_terms_changed")
    return row[0]


def provision_epoch(
    journal: Path, revision: str, *, approved: bool = False, mixed_evidence: bool = False,
) -> None:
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
                db.execute("INSERT INTO prospective_grant VALUES (1, ?, ?, ?)", (revision, _terms(mixed_evidence=mixed_evidence), VERSION))
                _create_run_schema(db, first_slot="A2")
                AcademicAccess._attempt_schema(db)
                db.execute("""
                    CREATE TABLE epoch_evidence (
                        run_id TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('http','publication','review')),
                        evidence TEXT NOT NULL, PRIMARY KEY(run_id, kind)
                    )
                """)
                db.execute("""
                    CREATE TRIGGER epoch_evidence_no_replace BEFORE INSERT ON epoch_evidence
                    WHEN EXISTS (SELECT 1 FROM epoch_evidence WHERE run_id=NEW.run_id AND kind=NEW.kind)
                    BEGIN SELECT RAISE(ABORT, 'epoch evidence already recorded'); END
                """)
                for operation in ("UPDATE", "DELETE"):
                    db.execute(f"""
                        CREATE TRIGGER epoch_evidence_no_{operation} BEFORE {operation} ON epoch_evidence
                        BEGIN SELECT RAISE(ABORT, 'immutable epoch evidence'); END
                    """)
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


def _http_binding(path: Path) -> dict | None:
    accounting = read_accounting(path, bind_file=True)
    if (
        accounting["status"] != "recorded" or any(accounting.get(key) for key in ("unresolved", "cancelled", "failed"))
        or not accounting["requests"] or accounting["requests"][0] != {
            "ordinal": 1, "dispatch": 0, "kind": "quota", "outcome": "response",
        }
    ):
        return None
    digest, size, device, inode, changed_ns = accounting["file"]
    return {
        "sha256": digest, "bytes": size, "requests": accounting["http_attempts"],
        "device": device, "inode": inode, "changed_ns": changed_ns,
    }


def _report_binding(directory: Path, run_id: str, status: str, *, sync: bool = False) -> dict:
    contents = {}
    for name in ("run.json", "report.json", "report.md"):
        path = directory / name
        with path.open("rb") as handle:
            data = handle.read()
            if not data or path.is_symlink():
                raise ValueError
            if sync:
                os.fsync(handle.fileno())
        contents[name] = data
    run = json.loads(contents["run.json"])
    report = json.loads(contents["report.json"])
    if run["run_id"] != run_id or run["report"] != report or report["status"] != status:
        raise ValueError
    if sync:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return {name: {"sha256": sha256(data).hexdigest(), "bytes": len(data)} for name, data in contents.items()}


def _integrity_problem(db: sqlite3.Connection) -> bool:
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
        for run_id, status, preflight, http, publication in db.execute("""
            SELECT r.run_id, r.status, r.preflight, h.evidence, p.evidence
            FROM prospective_run AS r
            LEFT JOIN epoch_evidence AS h ON h.run_id=r.run_id AND h.kind='http'
            LEFT JOIN epoch_evidence AS p ON p.run_id=r.run_id AND p.kind='publication'
        """):
            path = Path(json.loads(preflight)["academic_accounting_path"])
            binding = _http_binding(path)
            if binding is None or json.loads(http) != binding:
                return True
            if json.loads(publication) != _report_binding(path.parent, run_id, status):
                return True
    except (OSError, KeyError, TypeError, ValueError):
        return True
    return False


def _needs_review(db: sqlite3.Connection) -> bool:
    return _integrity_problem(db) or db.execute("""
        SELECT 1 FROM prospective_run AS r WHERE NOT EXISTS (
            SELECT 1 FROM epoch_evidence WHERE run_id=r.run_id AND kind='review'
        )
    """).fetchone() is not None


@dataclass(frozen=True, slots=True)
class EpochReview:
    run_id: str
    reviewer: str
    reconciliation: str
    uncertainty: str
    decision: str


def record_epoch_review(journal: Path, revision: str, review: EpochReview, *, owner_approved: bool = False) -> None:
    if (
        owner_approved is not True or review.decision != "continue"
        or review.reconciliation not in ("reconciled", "unavailable_owner_accepted")
        or not all(isinstance(value, str) and 0 < len(value.strip()) <= 1000
                   for value in (review.run_id, review.reviewer, review.uncertainty))
    ):
        raise AcademicUnavailable("academic_epoch_review_approval_required")
    with _journal(journal, write=True) as db:
        if _read_grant(db) != revision:
            raise AcademicUnavailable("academic_experiment_revision_mismatch")
        if _integrity_problem(db) or db.execute(
            "SELECT 1 FROM prospective_run WHERE run_id=? AND status IN ('complete','partial','failed')",
            (review.run_id,),
        ).fetchone() is None:
            raise AcademicUnavailable("academic_epoch_integrity_review_required")
        db.execute("INSERT INTO epoch_evidence VALUES (?, 'review', ?)", (
            review.run_id, json.dumps({
                "reviewer": review.reviewer, "reconciliation": review.reconciliation,
                "uncertainty": review.uncertainty, "decision": review.decision,
                "owner_approved": True, "recorded_on": pacific_today().isoformat(),
            }, sort_keys=True),
        ))


def verified_epoch_result(journal: Path, run_id: str) -> str:
    """Return the durable report status independently of continuation approval."""
    with _journal(journal, write=False) as db:
        db.execute("BEGIN")
        _read_grant(db)
        admission = db.execute("SELECT status, locked FROM prospective_run WHERE run_id=?", (run_id,)).fetchone()
        if admission is None or admission[1]:
            raise AcademicUnavailable("academic_experiment_review_required")
        if _integrity_problem(db):
            raise AcademicUnavailable("academic_epoch_publication_unresolved")
        return admission[0]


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
    mixed_evidence_approved: bool = False
    mixed_binding_sha256: str | None = None


class EpochAccess(ExperimentAccess):
    _slots = EPOCH_SLOTS
    _carry_forward = CARRY_FORWARD
    _prospective_limit = MAX_PROSPECTIVE
    _needs_review = staticmethod(_needs_review)
    _grant_metadata = {"grant_version": VERSION, "historical_evidence": EVIDENCE_GAP}

    def __init__(self, *args, execution: EpochApproval, accounting_path: Path, **kwargs) -> None:
        super().__init__(*args, execution=execution, **kwargs)
        self.accounting_path = accounting_path

    def _read_grant(self, db: sqlite3.Connection) -> str:
        return _read_grant(db, mixed_evidence=self.execution.mixed_evidence_approved is True)

    def _validate_billing(self, question: str, price: Price, *, operator_run: bool) -> None:
        super()._validate_billing(question, price, operator_run=operator_run)
        binding = self.execution.mixed_binding_sha256
        if self.execution.mixed_evidence_approved is True:
            if binding is None or re.fullmatch(r"[0-9a-f]{64}", binding) is None:
                raise AcademicUnavailable("academic_mixed_evidence_approval_required")
        elif binding is not None:
            raise AcademicUnavailable("academic_mixed_evidence_approval_required")
        today = pacific_today()
        if (
            self.execution.model_verified_on != today or self.execution.limits_verified_on != today
            or self.approval.billing.risk_accepted_on != today
        ):
            raise AcademicUnavailable("academic_experiment_preflight_stale")

    def _public_preflight_metadata(self) -> dict:
        return super()._public_preflight_metadata() | {
            "model_verified_on": self.execution.model_verified_on.isoformat(),
            "limits_verified_on": self.execution.limits_verified_on.isoformat(),
            "development_exposed": self.execution.slot == "A2",
            **({"workflow": MIXED_WORKFLOW, "mixed_binding_sha256": self.execution.mixed_binding_sha256}
               if self.execution.mixed_evidence_approved is True else {}),
        }

    def _private_preflight_metadata(self) -> dict:
        return {"academic_accounting_path": str(self.accounting_path)}

    def finish_run(self, run_id: str, status: str, reason: str, *, locked: bool) -> None:
        self._owned(run_id)
        binding = _http_binding(self.accounting_path)
        if binding is None:
            reason, locked = "academic_http_audit_review_required", True
        with _journal(self.journal, write=True) as db:
            changed = db.execute("""
                UPDATE prospective_run SET status=?, reason=?, locked=MAX(locked, ?)
                WHERE run_id=? AND status='unresolved'
            """, (status, reason, int(locked), run_id))
            if changed.rowcount != 1:
                raise AcademicUnavailable("academic_epoch_run_not_pending")
            if binding is not None:
                db.execute("INSERT INTO epoch_evidence VALUES (?, 'http', ?)", (
                    run_id, json.dumps(binding, sort_keys=True),
                ))

    def record_publication(self, run_id: str) -> None:
        self._owned(run_id)
        with _journal(self.journal, write=True) as db:
            row = db.execute("SELECT status FROM prospective_run WHERE run_id=?", (run_id,)).fetchone()
            if row is None or row[0] == "unresolved":
                raise AcademicUnavailable("academic_epoch_publication_unresolved")
            try:
                binding = _report_binding(self.accounting_path.parent, run_id, row[0], sync=True)
            except (OSError, KeyError, TypeError, ValueError):
                raise AcademicUnavailable("academic_epoch_publication_unresolved") from None
            db.execute("INSERT INTO epoch_evidence VALUES (?, 'publication', ?)", (
                run_id, json.dumps(binding, sort_keys=True),
            ))
