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
from ..mcp_integration.client import MCPAcademicProvider
from ..schemas import ResearchRequest
from .academic import (
    APPROVED_MODEL, EXPERIMENTAL_RUN_LIMIT, EXPERIMENTAL_TOTAL_LIMIT, QUESTIONS, STANDARD_RATES,
    AcademicAccess, AcademicUnavailable, BillingAuthorization, LiveApproval, Price,
)
from .epoch import (
    EpochAccess, EpochApproval, EpochReview, bind_epoch_blind, epoch_status, provision_epoch, record_epoch_review,
)
from .experiments import ExperimentAccess, ExperimentApproval, bind_blind, provision, status
from .export import markdown
from .recovery import ORIGINAL_JOURNAL, Run1RecoveryAccess
from .service import ResearchService, StoredRun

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


def _verify_revision() -> str:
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
    return revision


def _verify_experimental_prerequisites(journal: Path, output: Path, cache: Path) -> None:
    _verify_revision()
    repo = Path(__file__).resolve().parents[3]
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


def _prospective(args, journal: Path) -> None:
    if (
        journal != ORIGINAL_JOURNAL or journal.resolve() != ORIGINAL_JOURNAL
        or not journal.is_file() or journal.is_symlink() or journal.stat().st_mode & 0o077
        or journal.parent.stat().st_mode & 0o077 or args.second_run_approved
    ):
        raise AcademicUnavailable("academic_private_paths_required")
    if args.experiment_status:
        print(json.dumps(status(journal), indent=2))
        return
    revision = _verify_revision()
    if args.provision_experiments:
        provision(journal, revision, approved=os.environ.get("RESEARCHPILOT_PROSPECTIVE_PROVISION_APPROVED") == "true")
        return
    if args.bind_blind_question is not None:
        bind_blind(journal, revision, args.bind_blind_question,
                   approved=os.environ.get("RESEARCHPILOT_BLIND_BINDING_APPROVED") == "true")
        return

    _run_experiment(args, journal, revision, slot=args.run_experiment)


def _run_experiment(args, journal: Path, revision: str, *, slot: str, epoch: bool = False) -> None:
    env = os.environ
    prefix = "RESEARCHPILOT_EPOCH_EXPERIMENT" if epoch else "RESEARCHPILOT_EXPERIMENT"
    live_flag = "RESEARCHPILOT_EPOCH_LIVE_APPROVED" if epoch else "RESEARCHPILOT_LIVE_APPROVED"
    if (
        env.get(live_flag) != "true"
        or env.get(f"{prefix}_{slot}_GENERATION_APPROVED") != "true"
        or env.get(f"{prefix}_{slot}_APPROVED_QUESTION") != args.question
        or not args.accept_estimated_billing or args.question is None
        or env.get("RESEARCHPILOT_BILLING_BOUND_STATUS") != "owner_accepted_estimate"
        or env.get("RESEARCHPILOT_PRICING_BASIS") != "standard_global"
        or env.get("RESEARCHPILOT_OWNER_CONFIRMED_CREDIT") != "true"
        or "RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON" in env or "RESEARCHPILOT_OWNER_MONTHLY_KEY_LIMIT_USD" in env
    ):
        raise AcademicUnavailable("academic_experiment_generation_approval_required")
    if args.output is None or not args.output.is_absolute() or args.output.exists() or args.output.is_symlink():
        raise ValueError
    request = ResearchRequest(args.question)
    cache = Path(env["RESEARCHPILOT_MINILM_CACHE"])
    _verify_experimental_prerequisites(journal, args.output, cache)
    approval_fields = dict(
        generation_approved=True, live_approved=True,
        account_verified_on=date.fromisoformat(env["RESEARCHPILOT_ACCOUNT_VERIFIED_ON"]),
    )
    access_type = ExperimentAccess
    access_options = {}
    service_options = {}
    if epoch:
        if request.question != args.question:
            raise AcademicUnavailable("academic_experiment_question_mismatch")
        execution = EpochApproval(
            slot, request.question, revision, **approval_fields,
            model_verified_on=date.fromisoformat(env["RESEARCHPILOT_EPOCH_MODEL_VERIFIED_ON"]),
            limits_verified_on=date.fromisoformat(env["RESEARCHPILOT_EPOCH_LIMITS_VERIFIED_ON"]),
        )
        accounting_path = args.output.resolve() / "academic-http.log"
        access_type = EpochAccess
        access_options["accounting_path"] = accounting_path
        service_options["academic_provider_factory"] = lambda: MCPAcademicProvider(
            "academic", accounting_path=accounting_path,
        )
    else:
        execution = ExperimentApproval(slot, request.question, revision, **approval_fields)
    access = access_type(
        load_settings(), cache, journal=journal, execution=execution, **access_options,
        price=Price(APPROVED_MODEL, *STANDARD_RATES, date.fromisoformat(env["RESEARCHPILOT_PRICE_VERIFIED_ON"])),
        quota_verified_on=date.fromisoformat(env["RESEARCHPILOT_QUOTA_VERIFIED_ON"]),
        billing=BillingAuthorization(
            "owner_accepted_estimate", date.fromisoformat(env["RESEARCHPILOT_OWNER_RISK_ACCEPTED_ON"]),
            True, pricing_basis="standard_global",
        ),
    )
    args.output.mkdir(mode=0o700, exist_ok=False)
    try:
        if epoch:
            fd = os.open(args.output.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        result = asyncio.run(ResearchService(academic=access, **service_options).research(
            request, "academic", operator_run=True,
        ))
        if epoch:
            _publish_epoch_result(args.output, result, access)
        else:
            _export_result(args.output, result)
    except (Exception, KeyboardInterrupt) as exc:
        try:
            (args.output / "failure.json").write_text(json.dumps({
                "experiment": slot, "status": "cancelled" if isinstance(exc, KeyboardInterrupt) else "failed",
                "reason": str(exc) if isinstance(exc, AcademicUnavailable) else "service_failure",
            }) + "\n", encoding="utf-8")
        except OSError:
            pass  # The journal remains authoritative.
        if isinstance(exc, AcademicUnavailable):
            raise
        raise AcademicUnavailable("academic_experiment_report_unavailable") from None
    if epoch and not any(
        run_id == result.run_id and not locked
        for _, run_id, _, _, locked in epoch_status(journal)["admissions"]
    ):
        raise AcademicUnavailable("academic_experiment_review_required")
    if result.run.report.status != "complete":
        raise AcademicUnavailable(f"academic_experiment_{result.run.report.status}")


def _epoch(args) -> None:
    from .epoch import PRODUCTION_JOURNAL

    journal = PRODUCTION_JOURNAL
    if args.epoch_mixed_evidence and not (args.provision_epoch or args.run_epoch):
        raise AcademicUnavailable("academic_mixed_evidence_approval_required")
    if args.epoch_mixed_evidence and args.run_epoch:
        # The offline fixture adapter is deliberately unavailable through the operator CLI.
        raise AcademicUnavailable("academic_pdf_parser_isolation_unverified")
    if args.second_run_approved or (args.question is not None and not args.run_epoch):
        raise AcademicUnavailable("academic_authorization_invalid")
    if args.provision_epoch:
        provision_epoch(journal, _verify_revision(),
                        approved=os.environ.get("RESEARCHPILOT_EPOCH_PROVISION_APPROVED") == "true",
                        mixed_evidence=args.epoch_mixed_evidence)
        return
    if (
        journal.resolve() != journal or not journal.is_file() or journal.stat().st_mode & 0o077
        or journal.parent.stat().st_mode & 0o077
    ):
        raise AcademicUnavailable("academic_private_paths_required")
    if args.epoch_status:
        print(json.dumps(epoch_status(journal), indent=2))
        return
    revision = _verify_revision()
    if args.record_epoch_review is not None:
        review = EpochReview(**json.loads(args.record_epoch_review.read_text(encoding="utf-8")))
        record_epoch_review(journal, revision, review,
                            owner_approved=os.environ.get("RESEARCHPILOT_EPOCH_REVIEW_APPROVED") == "true")
        return
    if args.bind_epoch_blind_question is not None:
        bind_epoch_blind(journal, revision, args.bind_epoch_blind_question,
                         approved=os.environ.get("RESEARCHPILOT_EPOCH_BLIND_BINDING_APPROVED") == "true")
        return
    _run_experiment(args, journal, revision, slot=args.run_epoch, epoch=True)


def _publish_epoch_result(output: Path, result: StoredRun, access: EpochAccess) -> None:
    _export_result(output, result)
    access.record_publication(result.run_id)


def _export_result(output: Path, result: StoredRun) -> None:
    (output / "run.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    (output / "report.json").write_text(result.run.report.to_json(), encoding="utf-8")
    (output / "report.md").write_bytes(markdown(result))

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--initialize-journal", action="store_true")
    action.add_argument("--run", type=int, choices=(1, 2))
    action.add_argument("--recover-run-1", action="store_true")
    action.add_argument("--provision-experiments", action="store_true")
    action.add_argument("--experiment-status", action="store_true")
    action.add_argument("--bind-blind-question")
    action.add_argument("--run-experiment", choices=("A", "B", "C"))
    action.add_argument("--provision-epoch", action="store_true")
    action.add_argument("--epoch-status", action="store_true")
    action.add_argument("--record-epoch-review", type=Path)
    action.add_argument("--bind-epoch-blind-question")
    action.add_argument("--run-epoch", choices=("A2", "B", "C"))
    parser.add_argument("--epoch-mixed-evidence", action="store_true")
    parser.add_argument("--question")
    parser.add_argument("--second-run-approved", action="store_true")
    parser.add_argument("--accept-estimated-billing", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if (
            args.provision_epoch or args.epoch_status or args.record_epoch_review is not None
            or args.bind_epoch_blind_question is not None or args.run_epoch
        ):
            _epoch(args)
            return
        if args.epoch_mixed_evidence:
            raise AcademicUnavailable("academic_mixed_evidence_approval_required")
        journal = Path(os.environ["RESEARCHPILOT_LIVE_JOURNAL"])
        if args.provision_experiments or args.experiment_status or args.bind_blind_question is not None or args.run_experiment:
            _prospective(args, journal)
            return
        if args.question is not None:
            raise ValueError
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
        _export_result(args.output, result)
        if result.run.report.status != "complete":
            parser.exit(1, f"Research outcome: {result.run.report.status}\n")
    except AcademicUnavailable as exc:
        parser.exit(1, f"Academic execution unavailable: {exc}\n")
    except (KeyError, OSError, TypeError, ValueError):
        parser.exit(1, "Invalid operator configuration or artifact path\n")


if __name__ == "__main__":
    main()
