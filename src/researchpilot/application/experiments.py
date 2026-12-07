"""Additive, one-shot prospective authorization for the frozen evidence-first workflow."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..config import Settings
from ..model_research import EVIDENCE_FIRST_PROMPT_VERSION
from ..schemas import ResearchRequest
from .academic import (
    APPROVED_MODEL, QUESTIONS, STANDARD_RATES, AcademicAccess, AcademicUnavailable, BillingAuthorization,
    LiveApproval, ModelMeter, Price,
)
from .recovery import ORIGINAL_AUTHORIZATION, ORIGINAL_RESERVATION, ORIGINAL_RUN

RECOVERY_RUN = "f2a31d7e2f2b44548507b2b769bd83b9"
HISTORICAL = ORIGINAL_RESERVATION * 2
TOTAL_LIMIT = Decimal("50.00")
RUN_LIMIT = Decimal("4.00")
SLOTS = dict(zip("AB", QUESTIONS, strict=True)) | {"C": None}
LIMITS = (12, 12, 2, 180)
PROMPT = "academic-v3-evidence-first"


def pacific_today() -> date:
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()


def _fixed_terms() -> str:
    return json.dumps({
        "version": 1, "slots": SLOTS, "historical_reserved_usd": str(HISTORICAL),
        "authorization": ORIGINAL_AUTHORIZATION, "original_run": ORIGINAL_RUN, "recovery_run": RECOVERY_RUN,
        "per_experiment_usd": str(RUN_LIMIT), "cumulative_usd": str(TOTAL_LIMIT),
        "provider": "openai", "model": APPROVED_MODEL, "api": "chat_completions", "tier": "default",
        "pricing_basis": "standard_global", "billing_status": "owner_accepted_estimate",
        "prompt": PROMPT, "workflow": "day07e_evidence_first",
        "model_tool_round_deadline_limits": LIMITS, "input_bytes": 60_000, "planning_tokens": 400_000,
        "completion_tokens": 2048, "academic_http_limit": 49, "automatic_retries": 0, "model_fallback": False,
        "planning_rates_usd_per_million": [str(rate) for rate in STANDARD_RATES],
    }, sort_keys=True)


def _history_digest(db: sqlite3.Connection) -> str:
    original = str(ORIGINAL_RESERVATION)
    if (
        db.execute("SELECT * FROM approval").fetchall() != [(1, ORIGINAL_AUTHORIZATION, 1, original, 1, 1)]
        or db.execute("SELECT * FROM run_audit").fetchall() != [
            (ORIGINAL_RUN, ORIGINAL_AUTHORIZATION, 1, original, "failed", "provider_error"),
        ]
        or db.execute("""
            SELECT slot, run_id, original_run_id, authorization_id, original_reserved_usd, reserved_usd,
                   aggregate_reserved_usd, status, reason, suspended FROM run1_recovery_audit
        """).fetchall() != [
            (1, RECOVERY_RUN, ORIGINAL_RUN, ORIGINAL_AUTHORIZATION, original, original,
             str(HISTORICAL), "partial", "model_limit", 0),
        ]
    ):
        raise AcademicUnavailable("academic_experiment_history_mismatch")
    attempts = db.execute(
        "SELECT * FROM attempt_audit WHERE run_id IN (?, ?) ORDER BY run_id, ordinal",
        (ORIGINAL_RUN, RECOVERY_RUN),
    ).fetchall()
    if [(row[0], row[1]) for row in attempts] != [
        (run_id, ordinal) for run_id, count in ((ORIGINAL_RUN, 4), (RECOVERY_RUN, 8))
        for ordinal in range(1, count + 1)
    ] or any(row[2:6] != (APPROVED_MODEL, "default", "0.309216", "response") for row in attempts):
        raise AcademicUnavailable("academic_experiment_history_mismatch")
    billing = db.execute("SELECT * FROM billing_audit").fetchall()
    if len(billing) != 1 or billing[0][0] != ORIGINAL_AUTHORIZATION:
        raise AcademicUnavailable("academic_experiment_history_mismatch")
    evidence = (billing, attempts, db.execute("SELECT provenance FROM run1_recovery_audit").fetchall())
    return hashlib.sha256(json.dumps(evidence).encode()).hexdigest()


@contextmanager
def _journal(path: Path, *, write: bool):
    mode = "rw" if write else "ro"
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=1)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    except sqlite3.Error:
        raise AcademicUnavailable("academic_experiment_journal_unavailable") from None


def provision(journal: Path, revision: str, *, approved: bool = False) -> None:
    if approved is not True or re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise AcademicUnavailable("academic_experiment_provisioning_approval_required")
    with _journal(journal, write=True) as db:
        history = _history_digest(db)
        db.execute("""
            CREATE TABLE prospective_grant (
                id INTEGER PRIMARY KEY CHECK(id=1), revision TEXT NOT NULL, terms TEXT NOT NULL, history TEXT NOT NULL
            )
        """)
        db.execute("INSERT INTO prospective_grant VALUES (1, ?, ?, ?)", (revision, _fixed_terms(), history))
        _create_run_schema(db)


def _create_run_schema(db: sqlite3.Connection, *, first_slot: str = "A") -> None:
    db.execute("CREATE TABLE prospective_blind (id INTEGER PRIMARY KEY CHECK(id=1), question TEXT NOT NULL)")
    db.execute(f"""
        CREATE TABLE prospective_run (
            slot TEXT PRIMARY KEY CHECK(slot IN ('{first_slot}','B','C')), run_id TEXT NOT NULL UNIQUE,
            question TEXT NOT NULL, reserved_usd TEXT NOT NULL, preflight TEXT NOT NULL,
            status TEXT NOT NULL, reason TEXT, locked INTEGER NOT NULL CHECK(locked IN (0,1))
        )
    """)
    db.execute("""
        CREATE TABLE prospective_identity (
            run_id TEXT NOT NULL, ordinal INTEGER NOT NULL, model TEXT, tier TEXT, PRIMARY KEY(run_id, ordinal)
        )
    """)
    for table in ("prospective_grant", "prospective_blind", "prospective_run"):
        db.execute(f"""
            CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
            BEGIN SELECT RAISE(ABORT, 'immutable prospective authorization'); END
        """)
    for table in ("prospective_grant", "prospective_blind"):
        db.execute(f"""
            CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT, 'immutable prospective authorization'); END
        """)
    for table, predicate in (("prospective_grant", "id=NEW.id"), ("prospective_blind", "id=NEW.id"),
                             ("prospective_run", "slot=NEW.slot OR run_id=NEW.run_id")):
        db.execute(f"""
            CREATE TRIGGER {table}_no_replace BEFORE INSERT ON {table}
            WHEN EXISTS (SELECT 1 FROM {table} WHERE {predicate})
            BEGIN SELECT RAISE(ABORT, 'consumed prospective authorization'); END
        """)
    db.execute("""
        CREATE TRIGGER prospective_run_final BEFORE UPDATE ON prospective_run
        WHEN OLD.status!='unresolved' OR NEW.locked<OLD.locked
        BEGIN SELECT RAISE(ABORT, 'final prospective outcome'); END
    """)
    db.execute("""
        CREATE TRIGGER prospective_run_terms BEFORE UPDATE OF slot, run_id, question, reserved_usd, preflight
        ON prospective_run BEGIN SELECT RAISE(ABORT, 'immutable prospective reservation'); END
    """)


def _grant(db: sqlite3.Connection) -> str:
    row = db.execute("SELECT revision, terms, history FROM prospective_grant WHERE id=1").fetchone()
    if row is None or row[1:] != (_fixed_terms(), _history_digest(db)):
        raise AcademicUnavailable("academic_experiment_terms_changed")
    return row[0]


def bind_blind(journal: Path, revision: str, question: str, *, approved: bool = False) -> None:
    if approved is not True:
        raise AcademicUnavailable("academic_experiment_blind_binding_required")
    _bind_blind(journal, revision, question, _grant)


def _bind_blind(journal: Path, revision: str, question: str, read_grant) -> None:
    ResearchRequest(question)
    with _journal(journal, write=True) as db:
        if read_grant(db) != revision:
            raise AcademicUnavailable("academic_experiment_revision_mismatch")
        db.execute("INSERT INTO prospective_blind VALUES (1, ?)", (question,))


def _reserved(db: sqlite3.Connection, historical: Decimal = HISTORICAL) -> Decimal:
    rows = db.execute("SELECT reserved_usd FROM prospective_run").fetchall()
    expected = Price(APPROVED_MODEL, *STANDARD_RATES, date.min).cost(400_000, 2048) * LIMITS[0]
    if len(rows) > len(SLOTS) or any(row != (str(expected),) for row in rows):
        raise AcademicUnavailable("academic_experiment_reservation_mismatch")
    return historical + expected * len(rows)


def _review_required(db: sqlite3.Connection) -> bool:
    return db.execute("""
        SELECT 1 FROM prospective_run WHERE status='unresolved' OR locked=1
        UNION ALL SELECT 1 FROM attempt_audit JOIN prospective_run USING(run_id)
        WHERE attempt_audit.status='unresolved'
    """).fetchone() is not None


def status(journal: Path) -> dict:
    return _status(journal, _grant, HISTORICAL)


def _status(journal: Path, read_grant, historical: Decimal, needs_review=_review_required) -> dict:
    with _journal(journal, write=False) as db:
        db.execute("BEGIN")
        revision = read_grant(db)
        return {
            "revision": revision, "historical_reserved_usd": str(historical),
            "aggregate_reserved_usd": str(_reserved(db, historical)), "estimated_ceiling_usd": str(TOTAL_LIMIT),
            "review_required": needs_review(db),
            "blind_bound": db.execute("SELECT 1 FROM prospective_blind").fetchone() is not None,
            "admissions": db.execute("SELECT slot, run_id, status, reason, locked FROM prospective_run ORDER BY slot").fetchall(),
        }


@dataclass(frozen=True, slots=True)
class ExperimentApproval:
    slot: str
    question: str
    revision: str
    generation_approved: bool = False
    live_approved: bool = False
    account_verified_on: date | None = None


class ExperimentAccess(AcademicAccess):
    _max_runs = len(SLOTS)
    _max_attempts = LIMITS[0]
    _slots = SLOTS
    _carry_forward = HISTORICAL
    _read_grant = staticmethod(_grant)
    _needs_review = staticmethod(_review_required)
    _grant_metadata = {"grant_version": 1, "historical_authorization_id": ORIGINAL_AUTHORIZATION}

    @property
    def _prospective_limit(self) -> Decimal:
        return TOTAL_LIMIT - self._carry_forward

    def _public_preflight_metadata(self) -> dict:
        return {
            "quota_verified_on": self.approval.openalex_quota_verified_on.isoformat(),
            "account_verified_on": self.execution.account_verified_on.isoformat(),
            "experiment_generation_approved": True,
        }

    def _private_preflight_metadata(self) -> dict:
        return {}

    def __init__(
        self, settings: Settings, cache_dir: Path, *, journal: Path, execution: ExperimentApproval,
        price: Price, quota_verified_on: date, billing: BillingAuthorization,
    ) -> None:
        super().__init__(LiveApproval(
            "openai", APPROVED_MODEL, frozenset({execution.question}), self._max_runs, self._max_attempts,
            60_000, 400_000, 2048, TOTAL_LIMIT, price, quota_verified_on, 49,
            billing=billing, per_run_budget_usd=RUN_LIMIT,
        ), settings, cache_dir, journal=journal)
        self.execution = execution
        self._run_id: str | None = None

    def _validate_billing(self, question: str, price: Price, *, operator_run: bool) -> None:
        approval = self.execution
        billing = self.approval.billing
        today = pacific_today()
        if not operator_run or approval.generation_approved is not True or approval.live_approved is not True:
            raise AcademicUnavailable("academic_experiment_generation_approval_required")
        if approval.slot not in self._slots or question != approval.question:
            raise AcademicUnavailable("academic_experiment_question_mismatch")
        if (price.verified_on, self.approval.openalex_quota_verified_on, approval.account_verified_on) != (today,) * 3:
            raise AcademicUnavailable("academic_experiment_preflight_stale")
        if (
            billing is None or billing.status != "owner_accepted_estimate"
            or billing.risk_accepted_on is None or not date.min < billing.risk_accepted_on <= today
            or billing.credit_confirmed is not True or billing.monthly_key_limit_usd is not None
            or billing.pricing_basis != "standard_global" or self.approval.input_bound_verified_on is not None
            or (price.input_per_million, price.output_per_million) != STANDARD_RATES
            or self.settings.allow_cloud_private_input
            or EVIDENCE_FIRST_PROMPT_VERSION != PROMPT
            or (self.settings.max_model_calls, self.settings.max_tool_calls, self.settings.max_research_retries,
                self.settings.run_timeout_seconds) != LIMITS
        ):
            raise AcademicUnavailable("academic_experiment_terms_invalid")

    def reserve(self, question: str, *, run_id: str | None = None, operator_run: bool = False) -> ModelMeter:
        price, reservation = self._validate_reservation(question, operator_run=operator_run)
        approval = self.execution
        run_id = run_id or uuid4().hex
        provenance = self.approval.billing_metadata(price) | self._public_preflight_metadata()
        private_audit = provenance | self._private_preflight_metadata()
        with _journal(self.journal, write=True) as db:
            revision = self._read_grant(db)
            if revision != approval.revision:
                raise AcademicUnavailable("academic_experiment_revision_mismatch")
            binding = (self._slots[approval.slot],)
            if approval.slot == "C":
                binding = db.execute("SELECT question FROM prospective_blind WHERE id=1").fetchone()
            if binding != (question,):
                raise AcademicUnavailable("academic_experiment_question_mismatch")
            if db.execute("SELECT 1 FROM prospective_run WHERE slot=?", (approval.slot,)).fetchone():
                raise AcademicUnavailable("academic_experiment_slot_consumed")
            if self._needs_review(db):
                raise AcademicUnavailable("academic_experiment_review_required")
            aggregate = _reserved(db, self._carry_forward) + reservation
            if reservation > RUN_LIMIT or aggregate - self._carry_forward > self._prospective_limit:
                raise AcademicUnavailable("academic_budget_insufficient")
            if run_id in (ORIGINAL_RUN, RECOVERY_RUN):
                raise AcademicUnavailable("academic_experiment_run_identity_conflict")
            db.execute(
                "INSERT INTO prospective_run VALUES (?, ?, ?, ?, ?, 'unresolved', NULL, 0)",
                (approval.slot, run_id, question, str(reservation), json.dumps(private_audit, sort_keys=True)),
            )
        self._run_id = run_id
        return ModelMeter(self.approval, price, self.suspend, access=self, run_id=run_id, experiment={
            **self._grant_metadata,
            "slot": approval.slot, "revision": revision,
            "prompt_version": PROMPT, "aggregate_reserved_usd": str(aggregate), **provenance,
        }, observe_identity=self._record_identity)

    def _owned(self, run_id: str | None) -> None:
        if not run_id or run_id != self._run_id:
            raise AcademicUnavailable("academic_experiment_not_admitted")

    def start_attempt(self, run_id: str, ordinal: int, price: Price, reserved: Decimal) -> None:
        self._owned(run_id)
        self._update("""
            INSERT INTO attempt_audit
            SELECT ?, ?, ?, ?, ?, 'unresolved', NULL, NULL
            WHERE EXISTS (SELECT 1 FROM prospective_run WHERE run_id=? AND status='unresolved' AND locked=0)
              AND NOT EXISTS (SELECT 1 FROM attempt_audit WHERE run_id=? AND status='unresolved')
              AND ? = 1 + (SELECT COUNT(*) FROM attempt_audit WHERE run_id=?)
              AND ? BETWEEN 1 AND 12
        """, (run_id, ordinal, price.model, price.service_tier, str(reserved), run_id, run_id, ordinal, run_id, ordinal))

    def _record_identity(self, ordinal: int, model: object, tier: object) -> None:
        # Retain approved values and classify mismatches without storing arbitrary upstream strings.
        self._update("""
            INSERT INTO prospective_identity
            SELECT ?, ?, ?, ? FROM attempt_audit WHERE run_id=? AND ordinal=? AND status='unresolved'
        """, (
            self._run_id, ordinal, APPROVED_MODEL if model == APPROVED_MODEL else "missing" if model is None else "unexpected",
            "default" if tier == "default" else "missing" if tier is None else "unexpected", self._run_id, ordinal,
        ))

    def record_attempt(self, run_id: str, ordinal: int, status: str, tokens=(None, None)) -> None:
        self._owned(run_id)
        super().record_attempt(run_id, ordinal, status, tokens)

    def finish_run(self, run_id: str, status: str, reason: str, *, locked: bool) -> None:
        self._owned(run_id)
        self._update("""
            UPDATE prospective_run SET status=?, reason=?, locked=MAX(locked, ?)
            WHERE run_id=? AND status='unresolved'
        """, (status, reason, int(locked), run_id))

    def suspend(self) -> None:
        self._owned(self._run_id)
        self._update("UPDATE prospective_run SET locked=1 WHERE run_id=? AND status='unresolved'", (self._run_id,))

    def finish(self) -> None:
        raise AcademicUnavailable("academic_experiment_operator_required")
