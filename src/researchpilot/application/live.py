"""Operator-only, one-shot workflow for the proposed Day 7B grant."""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
from datetime import date
from pathlib import Path

from ..config import load_settings
from ..embeddings import MINILM_MODEL, MINILM_REVISION
from ..schemas import ResearchRequest
from .academic import (
    APPROVED_MODEL, EXPERIMENTAL_RUN_LIMIT, EXPERIMENTAL_TOTAL_LIMIT, QUESTIONS, STANDARD_RATES,
    AcademicAccess, AcademicUnavailable, BillingAuthorization, LiveApproval, Price,
)
from .export import markdown
from .recovery import ORIGINAL_JOURNAL, Run1RecoveryAccess
from .service import ResearchService

_WEIGHT_SHA256 = "53aa51172d142c89d9012cce15ae4d6cc0ca6895895114379cacb4fab128d9db"


def _proposed_grant(
    pricing_date: date, quota_date: date, bound_date: date | None, billing: BillingAuthorization | None = None,
) -> LiveApproval:
    price = Price(APPROVED_MODEL, *STANDARD_RATES, pricing_date)
    return LiveApproval(
        "openai", APPROVED_MODEL, frozenset(QUESTIONS), 2, 8, 60_000, 400_000, 2048,
        EXPERIMENTAL_TOTAL_LIMIT, price, quota_date, 49, bound_date, billing, EXPERIMENTAL_RUN_LIMIT,
    )


def _billing_authorization(accept_estimate: bool) -> tuple[BillingAuthorization, date | None]:
    status = os.environ.get("RESEARCHPILOT_BILLING_BOUND_STATUS", "unverified")
    bound_date = os.environ.get("RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON")
    risk_fields = (
        "RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON", "RESEARCHPILOT_OWNER_CONFIRMED_CREDIT",
        "RESEARCHPILOT_OWNER_MONTHLY_KEY_LIMIT_USD", "RESEARCHPILOT_PRICING_BASIS",
    )
    if status == "independently_verified" and bound_date and not accept_estimate and not any(
        name in os.environ for name in risk_fields
    ):
        return BillingAuthorization(status), date.fromisoformat(bound_date)
    if (
        status == "owner_accepted_estimate" and accept_estimate and bound_date is None
        and os.environ.get(risk_fields[1]) == "true"
        and os.environ.get(risk_fields[2]) == "5.00"
        and os.environ.get(risk_fields[3]) == "standard_global"
    ):
        return BillingAuthorization(
            status, date.fromisoformat(os.environ[risk_fields[0]]), True, EXPERIMENTAL_TOTAL_LIMIT,
            "standard_global",
        ), None
    raise AcademicUnavailable("academic_input_bound_unverified")


def _verify_experimental_prerequisites(journal: Path, output: Path, cache: Path) -> None:
    repo = Path(__file__).resolve().parents[3]
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repo, text=True, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
        dirty = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=repo, stderr=subprocess.DEVNULL, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        raise AcademicUnavailable("academic_revision_unverified") from None
    if revision != os.environ.get("RESEARCHPILOT_APPROVED_REVISION") or dirty:
        raise AcademicUnavailable("academic_revision_unverified")
    if (
        not journal.is_absolute() or journal.resolve().is_relative_to(repo)
        or not journal.is_file() or journal.is_symlink() or journal.stat().st_mode & 0o077
        or journal.parent.resolve().stat().st_mode & 0o077
        or output.parent.resolve().stat().st_mode & 0o077
        or output.resolve().is_relative_to(repo)
    ):
        raise AcademicUnavailable("academic_private_paths_required")
    weights = cache / ("models--" + MINILM_MODEL.replace("/", "--")) / "snapshots" / MINILM_REVISION / "model.safetensors"
    try:
        with weights.open("rb") as handle:
            if weights.stat().st_size != 90_868_376 or hashlib.file_digest(handle, "sha256").hexdigest() != _WEIGHT_SHA256:
                raise ValueError
    except (OSError, ValueError):
        raise AcademicUnavailable("academic_model_cache_unavailable") from None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--initialize-journal", action="store_true")
    action.add_argument("--run", type=int, choices=(1, 2))
    action.add_argument("--recover-run-1", action="store_true")
    parser.add_argument("--second-run-approved", action="store_true")
    parser.add_argument("--accept-estimated-billing", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        journal = Path(os.environ["RESEARCHPILOT_LIVE_JOURNAL"])
        if args.initialize_journal:
            AcademicAccess.initialize_journal(journal)
            return
        if args.recover_run_1 and (
            os.environ.get("RESEARCHPILOT_RUN1B_GENERATION_APPROVED") != "true"
            or os.environ.get("RESEARCHPILOT_LIVE_APPROVED") != "true"
            or journal != ORIGINAL_JOURNAL or journal.resolve() != ORIGINAL_JOURNAL
        ):
            raise AcademicUnavailable("academic_recovery_approval_required")
        billing, bound_date = _billing_authorization(args.accept_estimated_billing)
        settings = load_settings()
        if (
            os.environ.get("RESEARCHPILOT_LIVE_APPROVED") != "true"
            or (args.run == 1 and billing.status == "owner_accepted_estimate"
                and os.environ.get("RESEARCHPILOT_RUN1_GENERATION_APPROVED") != "true")
            or args.second_run_approved != (args.run == 2)
            or args.output is None or args.output.exists()
            or (settings.max_model_calls, settings.max_tool_calls, settings.max_research_retries,
                settings.run_timeout_seconds) != (8, 12, 2, 180)
        ):
            raise ValueError
        pricing_date = date.fromisoformat(os.environ["RESEARCHPILOT_PRICE_VERIFIED_ON"])
        quota_date = date.fromisoformat(os.environ["RESEARCHPILOT_QUOTA_VERIFIED_ON"])
        approval = _proposed_grant(pricing_date, quota_date, bound_date, billing)
        cache = Path(os.environ["RESEARCHPILOT_MINILM_CACHE"])
        if args.recover_run_1 and not approval.experimental:
            raise AcademicUnavailable("academic_recovery_terms_invalid")
        if approval.experimental:
            _verify_experimental_prerequisites(journal, args.output, cache)
        if args.recover_run_1:
            access = Run1RecoveryAccess(approval, settings, cache, journal=journal, recovery_approved=True)
            ordinal = 1
        else:
            access = AcademicAccess(
                approval, settings, cache, journal=journal,
                second_run_approved=args.second_run_approved, expected_run=args.run,
            )
            ordinal = args.run
        args.output.mkdir(mode=0o700, parents=False, exist_ok=False)
        try:
            result = asyncio.run(ResearchService(academic=access, evidence_first=not args.recover_run_1).research(
                ResearchRequest(QUESTIONS[ordinal - 1]), "academic", operator_run=True,
            ))
        except (Exception, KeyboardInterrupt) as exc:
            try:
                (args.output / "failure.json").write_text(json.dumps({
                    "operator_run": "1B" if args.recover_run_1 else args.run,
                    "status": "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed",
                    "reason": str(exc) if isinstance(exc, AcademicUnavailable) else "service_failure",
                }) + "\n", encoding="utf-8")
            except OSError:
                pass  # The journal remains authoritative if the output directory is unavailable.
            if isinstance(exc, AcademicUnavailable):
                raise
            parser.exit(1, "Academic execution did not produce a validated report\n")
        (args.output / "run.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
        (args.output / "report.json").write_text(result.run.report.to_json(), encoding="utf-8")
        (args.output / "report.md").write_bytes(markdown(result))
        if result.run.report.status != "complete":
            parser.exit(1, f"Research outcome: {result.run.report.status}\n")
    except AcademicUnavailable as exc:
        parser.exit(1, f"Academic execution unavailable: {exc}\n")
    except (KeyError, OSError, ValueError):
        parser.exit(1, "Invalid operator configuration or artifact path\n")


if __name__ == "__main__":
    main()
