"""Operator-only, one-shot workflow for the proposed Day 7B grant."""

import argparse
import asyncio
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..config import load_settings
from ..schemas import ResearchRequest
from .academic import APPROVED_MODEL, AcademicAccess, AcademicUnavailable, LiveApproval, Price
from .export import markdown
from .service import ResearchService

# A dated operator attestation alone cannot clear the unresolved billing assumption.
INPUT_BILLING_BOUND_VERIFIED = False
QUESTIONS = (
    "Which original paper introduced reciprocal rank fusion?",
    "How do ColBERT and a single-vector dense retriever score document relevance?",
)


def _proposed_grant(pricing_date: date, quota_date: date, bound_date: date) -> LiveApproval:
    price = Price(APPROVED_MODEL, Decimal("0.75"), Decimal("4.50"), pricing_date)
    return LiveApproval(
        "openai", APPROVED_MODEL, frozenset(QUESTIONS), 2, 8, 60_000, 400_000, 2048,
        Decimal("5.00"), price, quota_date, 49, bound_date,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--initialize-journal", action="store_true")
    action.add_argument("--run", type=int, choices=(1, 2))
    parser.add_argument("--second-run-approved", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        journal = Path(os.environ["RESEARCHPILOT_LIVE_JOURNAL"])
        if args.initialize_journal:
            AcademicAccess.initialize_journal(journal)
            return
        if not INPUT_BILLING_BOUND_VERIFIED:
            raise AcademicUnavailable("academic_input_bound_unverified")
        settings = load_settings()
        if (
            os.environ.get("RESEARCHPILOT_LIVE_APPROVED") != "true"
            or args.second_run_approved != (args.run == 2)
            or args.output is None or args.output.exists()
            or (settings.max_model_calls, settings.max_tool_calls, settings.max_research_retries,
                settings.run_timeout_seconds) != (8, 12, 2, 180)
        ):
            raise ValueError
        pricing_date = date.fromisoformat(os.environ["RESEARCHPILOT_PRICE_VERIFIED_ON"])
        quota_date = date.fromisoformat(os.environ["RESEARCHPILOT_QUOTA_VERIFIED_ON"])
        bound_date = date.fromisoformat(os.environ["RESEARCHPILOT_INPUT_BOUND_VERIFIED_ON"])
        approval = _proposed_grant(pricing_date, quota_date, bound_date)
        access = AcademicAccess(
            approval, settings, Path(os.environ["RESEARCHPILOT_MINILM_CACHE"]),
            journal=journal, second_run_approved=args.second_run_approved, expected_run=args.run,
        )
        args.output.mkdir(mode=0o700, parents=False, exist_ok=False)
        try:
            result = asyncio.run(ResearchService(academic=access).research(
                ResearchRequest(QUESTIONS[args.run - 1]), "academic",
            ))
        except (Exception, KeyboardInterrupt) as exc:
            try:
                (args.output / "failure.json").write_text(json.dumps({
                    "operator_run": args.run,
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
