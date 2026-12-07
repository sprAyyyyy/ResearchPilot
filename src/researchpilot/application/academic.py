"""Operator-owned academic configuration and conservative request accounting."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from ..config import Settings
from ..providers import ProviderError

APPROVED_MODEL = "gpt-5.4-mini-2026-03-17"
QUESTIONS = (
    "Which original paper introduced reciprocal rank fusion?",
    "How do ColBERT and a single-vector dense retriever score document relevance?",
)
STANDARD_RATES = (Decimal("0.75"), Decimal("4.50"))
EXPERIMENTAL_RUN_LIMIT = Decimal("2.50")
EXPERIMENTAL_TOTAL_LIMIT = Decimal("5.00")
PRICING_URL = "https://developers.openai.com/api/docs/models/gpt-5.4-mini"


class AcademicUnavailable(Exception):
    """A safe, public academic prerequisite error."""


@dataclass(frozen=True, slots=True)
class Price:
    model: str
    input_per_million: Decimal
    output_per_million: Decimal
    verified_on: date
    source: str = PRICING_URL
    service_tier: str = "default"

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (input_tokens * self.input_per_million + output_tokens * self.output_per_million) / 1_000_000


@dataclass(frozen=True, slots=True)
class BillingAuthorization:
    status: str = "unverified"
    risk_accepted_on: date | None = None
    credit_confirmed: bool = False
    monthly_key_limit_usd: Decimal | None = None
    pricing_basis: str | None = None


@dataclass(frozen=True, slots=True)
class LiveApproval:
    provider: str
    model: str
    questions: frozenset[str]
    max_runs: int
    attempts_per_run: int
    input_bytes: int
    input_token_bound: int
    output_tokens: int
    budget_usd: Decimal
    price: Price | None
    openalex_quota_verified_on: date | None
    openalex_requests_per_run: int
    input_bound_verified_on: date | None = None
    billing: BillingAuthorization | None = None
    per_run_budget_usd: Decimal | None = None

    @property
    def billing_status(self) -> str:
        if self.billing is not None:
            return self.billing.status
        # The original Python API supplies independent evidence through this date.
        return "independently_verified" if self.input_bound_verified_on else "unverified"

    @property
    def experimental(self) -> bool:
        return self.billing_status == "owner_accepted_estimate"

    def billing_metadata(self, price: Price) -> dict:
        billing = self.billing or BillingAuthorization()
        return {
            "billing_bound_status": self.billing_status,
            "input_bound_verified_on": self.input_bound_verified_on.isoformat() if self.input_bound_verified_on else None,
            "owner_risk_accepted_on": billing.risk_accepted_on.isoformat() if billing.risk_accepted_on else None,
            "owner_confirmed_available_credit": billing.credit_confirmed,
            "owner_confirmed_monthly_key_limit_usd": (
                str(billing.monthly_key_limit_usd) if billing.monthly_key_limit_usd is not None else None
            ),
            "pricing_basis": billing.pricing_basis,
            "price_source": price.source,
            "price_verified_on": price.verified_on.isoformat(),
            "input_usd_per_million": str(price.input_per_million),
            "output_usd_per_million": str(price.output_per_million),
            "model": self.model,
            "service_tier": price.service_tier,
            "input_token_assumption": self.input_token_bound,
            "max_completion_tokens": self.output_tokens,
            "per_run_estimated_ceiling_usd": (
                str(self.per_run_budget_usd) if self.per_run_budget_usd is not None else None
            ),
            "aggregate_estimated_ceiling_usd": str(self.budget_usd),
        }


class AcademicAccess:
    """Persist one immutable grant in an explicitly provisioned operator journal."""

    _max_runs = 2
    _max_attempts = 8

    def __init__(
        self, approval: LiveApproval, settings: Settings, cache_dir: Path, *,
        journal: Path, second_run_approved: bool = False, expected_run: int | None = None,
    ) -> None:
        self.approval = approval
        self.settings = settings
        self.cache_dir = cache_dir
        self.journal = journal.resolve()
        self.second_run_approved = second_run_approved
        self.expected_run = expected_run

    @staticmethod
    def initialize_journal(path: Path) -> None:
        path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute("""
                CREATE TABLE approval (
                    id INTEGER PRIMARY KEY CHECK (id = 1), terms TEXT NOT NULL,
                    runs INTEGER NOT NULL, reserved TEXT NOT NULL,
                    active INTEGER NOT NULL, suspended INTEGER NOT NULL
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.journal.as_uri() + "?mode=rw", uri=True, timeout=1)

    def _terms(self, price: Price) -> str:
        grant = self.approval
        terms = [
            grant.provider, grant.model, sorted(grant.questions), grant.max_runs,
            grant.attempts_per_run, grant.input_bytes, grant.input_token_bound, grant.output_tokens,
            grant.billing_metadata(price), grant.openalex_quota_verified_on.isoformat(), grant.openalex_requests_per_run,
            list(QUESTIONS) if grant.experimental else None,
            self.settings.max_model_calls, self.settings.max_tool_calls, self.settings.max_research_retries,
            self.settings.run_timeout_seconds,
        ]
        return hashlib.sha256(json.dumps(terms, ensure_ascii=False).encode()).hexdigest()

    @staticmethod
    def _audit_schema(connection: sqlite3.Connection) -> None:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS run_audit (
                run_id TEXT PRIMARY KEY, authorization_id TEXT NOT NULL, ordinal INTEGER NOT NULL UNIQUE,
                reserved_usd TEXT NOT NULL, status TEXT NOT NULL, reason TEXT
            )
        """)
        AcademicAccess._attempt_schema(connection)

    @staticmethod
    def _attempt_schema(connection: sqlite3.Connection) -> None:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS attempt_audit (
                run_id TEXT NOT NULL, ordinal INTEGER NOT NULL, model TEXT NOT NULL, tier TEXT NOT NULL,
                reserved_usd TEXT NOT NULL, status TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
                PRIMARY KEY (run_id, ordinal)
            )
        """)

    def _validate_billing(self, question: str, price: Price, *, operator_run: bool) -> None:
        grant = self.approval
        billing = grant.billing
        if grant.experimental:
            if not operator_run:
                raise AcademicUnavailable("academic_experimental_operator_required")
            if (
                grant.input_bound_verified_on is not None
                or billing.risk_accepted_on is None
                or not date.min < billing.risk_accepted_on <= date.today()
                or billing.credit_confirmed is not True
                or billing.monthly_key_limit_usd != EXPERIMENTAL_TOTAL_LIMIT
                or billing.pricing_basis != "standard_global"
                or (price.input_per_million, price.output_per_million) != STANDARD_RATES
                or not grant.budget_usd.is_finite() or not 0 < grant.budget_usd <= EXPERIMENTAL_TOTAL_LIMIT
                or grant.per_run_budget_usd is None or not grant.per_run_budget_usd.is_finite()
                or not 0 < grant.per_run_budget_usd <= EXPERIMENTAL_RUN_LIMIT
                or (grant.max_runs, grant.attempts_per_run, grant.input_bytes, grant.input_token_bound,
                    grant.output_tokens, grant.openalex_requests_per_run) != (2, 8, 60_000, 400_000, 2048, 49)
                or (self.settings.max_model_calls, self.settings.max_tool_calls, self.settings.max_research_retries,
                    self.settings.run_timeout_seconds) != (8, 12, 2, 180)
            ):
                raise AcademicUnavailable("academic_experimental_terms_invalid")
            if (
                self.expected_run not in (1, 2) or grant.questions != frozenset(QUESTIONS)
                or question != QUESTIONS[self.expected_run - 1]
            ):
                raise AcademicUnavailable("academic_unexpected_run")
        elif (
            grant.billing_status != "independently_verified" or grant.input_bound_verified_on is None
            or not date.min < grant.input_bound_verified_on <= date.today()
            or (billing is not None and billing != BillingAuthorization("independently_verified"))
        ):
            raise AcademicUnavailable("academic_input_bound_unverified")

    def _validate_reservation(self, question: str, *, operator_run: bool) -> tuple[Price, Decimal]:
        grant = self.approval
        price = grant.price
        if price is None or price.model != grant.model or price.source != PRICING_URL or price.service_tier != "default" or not (
            date.min < price.verified_on <= date.today()
            and all(rate.is_finite() and rate > 0 for rate in (price.input_per_million, price.output_per_million))
        ):
            raise AcademicUnavailable("academic_price_unknown")
        if (
            grant.provider != "openai" or grant.model != APPROVED_MODEL or grant.model != self.settings.llm_model
            or self.settings.llm_provider != grant.provider or question not in grant.questions
            or not 1 <= grant.max_runs <= self._max_runs or not 1 <= grant.attempts_per_run <= self._max_attempts
            or not 1 <= grant.input_bytes <= 262_144
            or grant.input_token_bound < grant.input_bytes + 2048
            or not 1 <= grant.output_tokens <= 16_384
            or grant.openalex_quota_verified_on is None
            or not date.min < grant.openalex_quota_verified_on <= date.today()
            or self.settings.max_tool_calls > 12
            or grant.openalex_requests_per_run < 1 + 4 * self.settings.max_tool_calls
        ):
            raise AcademicUnavailable("academic_authorization_invalid")
        if not self.settings.openai_api_key or not self.settings.openalex_api_key:
            raise AcademicUnavailable("academic_credentials_required")
        self._validate_billing(question, price, operator_run=operator_run)
        pending_cost = price.cost(grant.input_token_bound, grant.output_tokens)
        reserve = pending_cost * grant.attempts_per_run
        if not grant.budget_usd.is_finite() or (
            grant.per_run_budget_usd is not None and (
                not grant.per_run_budget_usd.is_finite() or reserve > grant.per_run_budget_usd
            )
        ):
            raise AcademicUnavailable("academic_budget_insufficient")
        return price, reserve

    def reserve(self, question: str, *, run_id: str | None = None, operator_run: bool = False) -> "ModelMeter":
        grant = self.approval
        price, reserve = self._validate_reservation(question, operator_run=operator_run)
        run_id = run_id or uuid4().hex
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                terms = self._terms(price)
                connection.execute(
                    "INSERT OR IGNORE INTO approval VALUES (1, ?, 0, '0', 0, 0)", (terms,),
                )
                saved, runs, reserved, active, suspended = connection.execute(
                    "SELECT terms, runs, reserved, active, suspended FROM approval WHERE id=1",
                ).fetchone()
                if saved != terms:
                    raise AcademicUnavailable("academic_authorization_changed")
                if suspended or active:
                    raise AcademicUnavailable("academic_approval_suspended")
                if runs >= grant.max_runs:
                    raise AcademicUnavailable("academic_run_limit")
                if self.expected_run is not None and self.expected_run != runs + 1:
                    raise AcademicUnavailable("academic_unexpected_run")
                if runs and not self.second_run_approved:
                    raise AcademicUnavailable("academic_second_run_approval_required")
                new_reserve = Decimal(reserved) + reserve
                if new_reserve > grant.budget_usd:
                    raise AcademicUnavailable("academic_budget_insufficient")
                self._audit_schema(connection)
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS billing_audit (
                        authorization_id TEXT PRIMARY KEY, provenance TEXT NOT NULL
                    )
                """)
                provenance = json.dumps(grant.billing_metadata(price), sort_keys=True)
                connection.execute("INSERT OR IGNORE INTO billing_audit VALUES (?, ?)", (terms, provenance))
                if connection.execute(
                    "SELECT provenance FROM billing_audit WHERE authorization_id=?", (terms,),
                ).fetchone() != (provenance,):
                    raise AcademicUnavailable("academic_authorization_changed")
                connection.execute(
                    "INSERT INTO run_audit VALUES (?, ?, ?, ?, 'unresolved', NULL)",
                    (run_id, terms, runs + 1, str(reserve)),
                )
                connection.execute(
                    "UPDATE approval SET runs=runs+1, reserved=?, active=1 WHERE id=1", (str(new_reserve),),
                )
        except sqlite3.Error:
            raise AcademicUnavailable("academic_journal_unavailable") from None
        return ModelMeter(grant, price, self.suspend, access=self, run_id=run_id)

    def start_attempt(self, run_id: str, ordinal: int, price: Price, reserved: Decimal) -> None:
        self._update(
            """INSERT INTO attempt_audit
               SELECT ?, ?, ?, ?, ?, 'unresolved', NULL, NULL
               WHERE EXISTS (SELECT 1 FROM run_audit JOIN approval ON approval.id=1
                 WHERE run_id=? AND run_audit.status='unresolved' AND active=1 AND suspended=0
                   AND run_audit.ordinal=approval.runs)""",
            (run_id, ordinal, price.model, price.service_tier, str(reserved), run_id),
        )

    def record_attempt(
        self, run_id: str, ordinal: int, status: str,
        tokens: tuple[int | None, int | None] = (None, None),
    ) -> None:
        self._update(
            """UPDATE attempt_audit SET status=?,
               input_tokens=COALESCE(?, input_tokens), output_tokens=COALESCE(?, output_tokens)
               WHERE run_id=? AND ordinal=? AND status='unresolved'""",
            (status, *tokens, run_id, ordinal),
        )

    def record_usage(self, run_id: str, ordinal: int, prompt: int, completion: int) -> None:
        self.record_attempt(run_id, ordinal, "unresolved", (prompt, completion))

    def finish_run(self, run_id: str, status: str, reason: str, *, locked: bool) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                changed = connection.execute(
                    "UPDATE run_audit SET status=?, reason=? WHERE run_id=? AND status='unresolved'",
                    (status, reason, run_id),
                )
                if changed.rowcount != 1:
                    raise AcademicUnavailable("academic_journal_unavailable")
                if not locked:
                    connection.execute(
                        "UPDATE approval SET active=0 WHERE runs=(SELECT ordinal FROM run_audit WHERE run_id=?)",
                        (run_id,),
                    )
        except sqlite3.Error:
            raise AcademicUnavailable("academic_journal_unavailable") from None

    def finish(self) -> None:
        self._update("UPDATE approval SET active=0 WHERE id=1")

    def suspend(self) -> None:
        self._update("UPDATE approval SET suspended=1 WHERE id=1")

    def _update(self, statement: str, values=()) -> None:
        try:
            with closing(self._connect()) as connection, connection:
                if connection.execute(statement, values).rowcount != 1:
                    raise AcademicUnavailable("academic_journal_unavailable")
        except sqlite3.Error:
            raise AcademicUnavailable("academic_journal_unavailable") from None


class ModelMeter:
    def __init__(
        self, grant: LiveApproval, price: Price, suspend: Callable[[], None] | None = None,
        *, access: AcademicAccess | None = None, run_id: str | None = None, recovery: dict | None = None,
        experiment: dict | None = None, observe_identity: Callable[[int, object, object], None] | None = None,
    ) -> None:
        self.grant = grant
        self.price = price
        self.attempts = 0
        self.reported_attempts = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.bound_exceeded = False
        self._suspend = suspend
        self._access = access
        self.run_id = run_id
        self.audit_failed = False
        self._recovery = recovery
        self.experiment = experiment
        self._observe_identity = observe_identity

    def observe_identity(self, model: object, tier: object) -> None:
        if self._observe_identity is not None:
            self._audit(self._observe_identity, self.attempts, model, tier)

    def before_request(self) -> None:
        if self.audit_failed:
            raise ProviderError("Model audit unavailable")
        if self.bound_exceeded or self.attempts >= self.grant.attempts_per_run:
            raise ProviderError("Model authorization limit")
        if self._access:
            reserve = self.price.cost(self.grant.input_token_bound, self.grant.output_tokens)
            self._audit(self._access.start_attempt, self.run_id, self.attempts + 1, self.price, reserve)
        self.attempts += 1

    def _audit(self, callback, *args) -> None:
        if self.audit_failed:
            raise ProviderError("Model audit unavailable")
        try:
            callback(*args)
        except AcademicUnavailable:
            self.audit_failed = True
            raise ProviderError("Model audit unavailable") from None

    def finish_attempt(self, status: str) -> None:
        if self._access:
            self._audit(self._access.record_attempt, self.run_id, self.attempts, status)
        if self.grant.experimental and status != "response":
            self.reject_configuration()

    def observe_usage(self, usage: object) -> None:
        fields = usage if isinstance(usage, dict) else {}
        prompt, completion, total = counts = tuple(
            fields.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        )
        if any(type(value) is not int or not 0 <= value <= 2**53 for value in counts) or total != prompt + completion:
            if self.grant.experimental:
                self.reject_configuration()
                raise ProviderError("Model usage unavailable or invalid")
            return
        if self._access:
            self._audit(self._access.record_usage, self.run_id, self.attempts, prompt, completion)
        self.reported_attempts += 1
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        if prompt > self.grant.input_token_bound or completion > self.grant.output_tokens:
            self.reject_configuration()
            raise ProviderError("Reported model usage exceeded authorization bound")

    def reject_configuration(self) -> None:
        self.bound_exceeded = True
        if self._suspend and not self.audit_failed:
            self._audit(self._suspend)

    def summary(self) -> dict:
        unknown = self.attempts - self.reported_attempts
        reported = self.price.cost(self.prompt_tokens, self.completion_tokens)
        conservative = (
            reported + unknown * self.price.cost(self.grant.input_token_bound, self.grant.output_tokens)
        )
        return {
            **self.grant.billing_metadata(self.price),
            **({"recovery": self._recovery} if self._recovery is not None else {}),
            **({"experiment": self.experiment} if self.experiment is not None else {}),
            "provider": "openai",
            "reserved_estimated_usd": str(
                self.price.cost(self.grant.input_token_bound, self.grant.output_tokens) * self.grant.attempts_per_run
            ),
            "unknown_usage_attempts": unknown,
            "provider_attempts": self.attempts, "attempts_with_usage": self.reported_attempts,
            "reported_input_tokens": self.prompt_tokens if self.reported_attempts else None,
            "reported_output_tokens": self.completion_tokens if self.reported_attempts else None,
            "estimated_usd": str(conservative),
            "cost_basis": "Uncached token rates; missing usage estimated at the authorized per-attempt estimate.",
            "actual_billed_usd": None,
            "actual_billed_cost_status": "unavailable_pending_provider_reconciliation",
        }
