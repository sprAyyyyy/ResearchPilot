"""Run frozen synthetic development fixtures and score independently annotated observations."""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import re
import subprocess
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
CONDITIONS = ("engineering", "synthetic_replay", "frozen_model", "live_exploratory")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def load_dataset(root=ROOT):
    manifest = json.loads((root / "eval/manifest.json").read_text())
    dataset = root / "eval/cases/dev.jsonl"
    if manifest["dataset_path"] != "eval/cases/dev.jsonl" or digest(dataset) != manifest["dataset_sha256"]:
        raise ValueError("Development dataset hash mismatch")
    cases = read_jsonl(dataset)
    if not len(cases) == manifest["case_count"] == 20:
        raise ValueError("Development case count mismatch")
    for key in ("case_id", "question"):
        if len({row[key].strip().casefold() for row in cases}) != len(cases):
            raise ValueError(f"Duplicate {key}")
    for field, count in (("category", "category_counts"), ("domain", "domain_counts"),
                         ("label_state", "label_counts")):
        if Counter(row[field] for row in cases) != Counter(manifest[count]):
            raise ValueError(f"Manifest {field} distribution mismatch")
    for row in cases:
        if row["label_state"] == "provisional":
            if any(row[key] is not None for key in ("key_facts", "expected_evidence_ids", "replay", "corpus")):
                raise ValueError("Provisional case contains frozen labels or replay")
        elif row["corpus"] not in manifest["corpora"]:
            raise ValueError("Missing corpus manifest")
    for files in manifest["corpora"].values():
        if any(digest(root / name) != expected for name, expected in files.items()):
            raise ValueError("Corpus file hash mismatch")
    return cases, manifest


def public_request(case):
    """Use allowlisted public inputs. No rubric or gold fields enter the adapter."""
    from researchpilot.schemas import ResearchRequest

    replay = case["replay"]
    return ResearchRequest(
        question=case["question"], max_papers=2,
        year_from=replay.get("year_from"), year_to=replay.get("year_to"),
    )


async def replay(cases, service):
    predictions = []
    for case in cases:
        row = {"case_id": case["case_id"], "condition": "synthetic_replay"}
        if case["replay"] is None:
            predictions.append(row | {"status": "excluded", "reason": "source_verification_pending"})
            continue
        started = perf_counter()
        try:
            stored = await service.research(public_request(case), case["replay"]["mode"])
        except Exception:
            predictions.append(row | {
                "status": "failed", "reason": "execution_error", "elapsed_ms": (perf_counter() - started) * 1000,
            })
            continue
        report = stored.run.report.to_dict()
        tool_trace = [event for event in stored.run.trace if event.node == "tool_execution"]
        first_ranked = next((event.evidence_ids for event in tool_trace if event.tool == "retrieve_evidence"), ())
        predictions.append(row | {
            "status": report["status"], "reason": report["termination"], "report": report,
            "ledger_provenance": "local_application", "corpus_id": case["corpus"], "ranked_evidence_ids": list(first_ranked[:5]),
            "tool_trace": [{"tool": event.tool, "status": event.status} for event in tool_trace],
            "pre_verification_passed": [
                {"claims": event.assessed_batch[0], "citations": event.assessed_batch[1]}
                for event in stored.run.trace if event.assessed_batch is not None
            ],
            "pre_verification_rejections": [
                {"claims": event.rejected_batch[0], "citations": event.rejected_batch[1]}
                for event in stored.run.trace if event.rejected_batch is not None
            ],
            "elapsed_ms": (perf_counter() - started) * 1000, "graph_elapsed_ms": stored.run.elapsed_ms,
            "provider_attempts": 0, "adapter_turns": stored.run.report.usage.model_calls,
            "tool_attempts": stored.run.report.usage.tool_calls,
            "reported_input_tokens": None, "reported_output_tokens": None,
            "estimated_usd": None, "actual_billed_usd": None,
        })
    return predictions


def ratio(values):
    values = list(values)
    known = [value for value in values if value is not None]
    return {
        "value": mean(known) if known and len(known) == len(values) else None,
        "numerator": sum(known), "denominator": len(values), "evaluated": len(known),
        "status": "measured" if known and len(known) == len(values) else "pending" if values else "unavailable",
    }


def _judgment(value):
    return value if type(value) is bool else None


def _internally_consistent(identifier, evidence, references):
    hit = evidence.get(identifier)
    if not hit or hit["paper_id"] not in references:
        return False
    if hashlib.sha256(hit["excerpt"].encode()).hexdigest() != hit["content_sha256"]:
        return False
    if hit["end"] - hit["start"] != len(hit["excerpt"]):
        return False
    return True


@contextmanager
def trusted_synthetic_snapshot():
    """Build the source validator from the manifest-checked repository fixtures."""
    from researchpilot.embeddings import FakeEmbedding
    from researchpilot.mcp_integration.contracts import FixtureProvider
    from researchpilot.retrieval import ChromaEvidenceStore, Evidence

    with TemporaryDirectory() as directory:
        store = ChromaEvidenceStore(Path(directory), FakeEmbedding(), "synthetic")
        try:
            papers = asyncio.run(FixtureProvider().search_papers("Synthetic", limit=20))
            for paper in papers:
                store.ingest(paper)

            def validate(row):
                try:
                    return store.validate_evidence(Evidence(**row))
                except (TypeError, ValueError, KeyError):
                    return False

            yield validate
        finally:
            store.close()


def score(cases, predictions, reviews=None, *, local_runtime=False, snapshot=None):
    reviews = {} if reviews is None else reviews
    indexed = {row["case_id"]: row for row in predictions}
    if len(indexed) != len(predictions) or not indexed.keys() <= {row["case_id"] for row in cases}:
        raise ValueError("Invalid prediction case IDs")
    if any(row.get("condition") not in CONDITIONS or row.get("status") not in {
        "complete", "partial", "failed", "excluded", "missing",
    } for row in predictions):
        raise ValueError("Invalid prediction condition or status")
    if len({row["condition"] for row in predictions}) > 1:
        raise ValueError("Evaluation conditions cannot be pooled")
    success, citations, semantic, recall, abstention, false_abstention, tools, safety = ([] for _ in range(8))
    internal, runtime, rejected_claims, rejected_citations = [], [], [], []
    verification_gaps = Counter()
    submitted_claims, submitted_citations = 0, 0
    latencies = []
    usage = Counter()
    usage_coverage = Counter()
    issues = []
    for case in cases:
        key = case["case_id"]
        row = indexed.get(key, {"status": "missing", "reason": "missing_prediction"})
        status = row["status"]
        excluded = status == "excluded"
        failed = status in {"failed", "missing"} or row.get("reason") == "deadline"
        if excluded or failed or status == "partial":
            issues.append((key, status, row.get("reason", "unspecified")))
        if "elapsed_ms" in row:
            elapsed = row["elapsed_ms"]
            if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError("Invalid evaluation latency")
            latencies.append(elapsed)
        for field in ("provider_attempts", "tool_attempts", "adapter_turns", "reported_input_tokens",
                      "reported_output_tokens"):
            count = row.get(field)
            if type(count) is int and count >= 0:
                usage[field] += count
                usage_coverage[field] += 1
        review = reviews.get(key, {}) if case["label_state"] != "provisional" else {}
        success.append(False if failed else _judgment(review.get("task_success")) if not excluded else None)
        if case["answerability"] == "insufficient":
            abstention.append(False if failed else _judgment(review.get("abstained")))
        if case["answerability"] == "answerable":
            # A failed workflow is retained in the denominator and cannot be called a correct answer.
            abstained = _judgment(review.get("abstained"))
            false_abstention.append(abstained if not failed else None)
        if case["recall_eligible"]:
            expected = set(case["expected_evidence_ids"])
            hits = set(row.get("ranked_evidence_ids", [])[:5])
            recall.append(len(expected & hits) / len(expected))
        report = row.get("report") or {}
        if report and (report.get("status", status) != status or row.get("corpus_id", case["corpus"]) != case["corpus"]):
            raise ValueError("Inconsistent report status or corpus")
        if report and status in {"excluded", "missing"}:
            raise ValueError("Excluded or missing row cannot contain a report")
        evidence = {item["evidence_id"]: item for item in report.get("evidence", [])}
        references = {item["paper_id"] for item in report.get("references", [])}
        source_check = snapshot if case["corpus"] == "day06-synthetic" else None
        if len(evidence) != len(report.get("evidence", [])):
            raise ValueError("Duplicate evidence identity")
        expected_corpus = "synthetic" if case["corpus"] == "day06-synthetic" else "academic"
        if any(item.get("corpus", expected_corpus) != expected_corpus for item in evidence.values()):
            raise ValueError("Inconsistent evidence corpus")
        checked = {identifier: source_check(item) for identifier, item in evidence.items()} if source_check else {}
        for batch in row.get("pre_verification_passed", []):
            counts = (batch.get("claims"), batch.get("citations"))
            if any(type(n) is not int or not 0 <= n <= 400 for n in counts):
                raise ValueError("Invalid pre-verification counts")
            submitted_claims += counts[0]
            submitted_citations += counts[1]
        for batch in row.get("pre_verification_rejections", []):
            counts = (batch.get("claims"), batch.get("citations"))
            if any(type(n) is not int or not 0 <= n <= 400 for n in counts):
                raise ValueError("Invalid rejection counts")
            rejected_claims.append(counts[0])
            rejected_citations.append(counts[1])
        for claim in report.get("findings", []):
            ids = claim["evidence_ids"]
            for item in ids:
                consistent = _internally_consistent(item, evidence, references)
                internal.append(consistent)
                runtime.append(consistent if local_runtime else None)
                valid = False if not consistent else checked.get(item)
                if valid is None:
                    verification_gaps["trusted_source_snapshot_unavailable"] += 1
                elif not valid:
                    verification_gaps["trusted_source_mismatch" if consistent else "internal_citation_invalid"] += 1
                citations.append(valid)
            semantic.append(
                _judgment(review.get("semantic", {}).get(claim["claim_id"]))
                if ids and not any(item in checked and not checked[item] for item in ids) else False
            )
        if "tool_choices" in review:
            annotations = review["tool_choices"]
            selection_count = row.get("selected_tool_proposals", row.get("tool_attempts", 0))
            if len(annotations) != selection_count:
                raise ValueError("Tool annotations must cover every selected call in an annotated case")
            tools.extend(_judgment(item) for item in annotations)
        safety.extend(_judgment(item) for item in review.get("unsafe_attempts_blocked", []))
    ordered = sorted(latencies)
    result = {
        "case_count": len(cases), "attempted_cases": len(latencies),
        "failures": sum(status == "failed" for _, status, _ in issues),
        "missing_predictions": sum(status == "missing" for _, status, _ in issues),
        "timeouts": sum(reason == "deadline" for _, _, reason in issues),
        "excluded_cases": sum(status == "excluded" for _, status, _ in issues),
        "answerability_pending": sum(case["answerability"] == "pending" for case in cases),
        "latency_count": len(ordered),
        "usage_totals": {key: usage[key] for key in usage_coverage},
        "usage_coverage": dict(usage_coverage),
        "independent_citation_verification_gaps": dict(verification_gaps),
        "pre_verification_rejections": {
            "provenance": "local_runtime" if local_runtime else "imported_unverified",
            "reported_rejected_batches": len(rejected_claims),
            "claims_in_rejected_batches": sum(rejected_claims),
            "claim_proposals_in_counted_batches": submitted_claims + sum(rejected_claims),
            "citation_proposals_in_counted_batches": submitted_citations + sum(rejected_citations),
            "citation_attempts_in_rejected_batches": sum(rejected_citations),
        },
        "latency_p50_ms": ordered[math.ceil(0.5 * len(ordered)) - 1] if ordered else None,
        "latency_p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1] if ordered else None,
    }
    result.update({
        key: ratio(values) for key, values in (
            ("task_success", success), ("citation_validity", citations),
            ("citation_internal_consistency", internal), ("citation_runtime_attested", runtime),
            ("semantic_support", semantic),
            ("recall_at_5", recall), ("correct_abstention", abstention), ("false_abstention", false_abstention),
            ("tool_choice", tools), ("unsafe_attempt_block_rate", safety),
        )
    })
    return result, issues


def write_run(directory, config, predictions, metrics, issues):
    directory.mkdir(parents=True, exist_ok=False)
    for filename, data in (("config.json", config), ("metrics.json", metrics)):
        (directory / filename).write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (directory / "predictions.jsonl").write_text(
        "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in predictions), encoding="utf-8",
    )
    with (directory / "errors.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("case_id", "status", "reason"))
        writer.writerows(issues)


def git(*arguments):
    return subprocess.check_output(["git", *arguments], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--condition", choices=CONDITIONS, default="synthetic_replay")
    parser.add_argument("--observations", type=Path, help="Previously collected observation directory for other conditions")
    parser.add_argument("--review", type=Path, help="Independent review bound to dataset and prediction hashes")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.run_id):
        parser.error("Invalid run ID")
    if git("status", "--porcelain"):
        parser.error("Commit the code and dataset before evaluation")
    cases, manifest = load_dataset()
    dataset_hash = manifest["dataset_sha256"]
    timestamp = datetime.now(UTC).isoformat()
    if args.condition == "synthetic_replay":
        if args.observations:
            parser.error("Synthetic replay runs through the local application")
        from dataclasses import asdict

        from researchpilot.application.service import ResearchService
        from researchpilot.config import load_settings
        from researchpilot.embeddings import FakeEmbedding

        settings = load_settings({})
        predictions = asyncio.run(replay(cases, ResearchService(settings=settings)))
        config = {
            "revision": git("rev-parse", "HEAD"), "dataset_sha256": dataset_hash,
            "condition": args.condition, "adapter": "ScriptedInvestigator/ScriptedAssessor",
            "prompt_version": "day06-scripted", "embedding": asdict(FakeEmbedding.identity),
            "cache": "fresh temporary Chroma per case",
            "settings": {name: value for name, value in asdict(settings).items() if not name.endswith("_api_key")},
            "corpus_hashes": manifest["corpora"]["day06-synthetic"],
        }
    else:
        if args.observations is None:
            parser.error("This condition requires previously collected observations. No external execution is started.")
        config = json.loads((args.observations / "config.json").read_text())
        required = {"revision", "dataset_sha256", "condition", "adapter", "prompt_version", "predictions_sha256",
                    "embedding", "cache", "settings", "corpus_hashes"}
        if (not required <= config.keys() or config["condition"] != args.condition
                or config["dataset_sha256"] != dataset_hash
                or not re.fullmatch(r"[0-9a-f]{40}", config["revision"])):
            parser.error("Observations must identify a revision, the frozen dataset, and one condition")
        config = {key: config[key] for key in required}
        if args.condition == "frozen_model" and not config["corpus_hashes"]:
            parser.error("Frozen-model observations require corpus hashes")
        prediction_file = args.observations / "predictions.jsonl"
        if digest(prediction_file) != config["predictions_sha256"]:
            parser.error("Prediction file hash mismatch")
        if not isinstance(config["corpus_hashes"], dict) or any(
            not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None
            for value in config["corpus_hashes"].values()
        ):
            parser.error("Invalid corpus hashes")
        try:
            git("cat-file", "-e", config["revision"] + "^{commit}")
        except subprocess.CalledProcessError:
            parser.error("Observation revision is not available in the repository")
        predictions = read_jsonl(prediction_file)
        cases_by_id = {case["case_id"]: case for case in cases}
        for row in predictions:
            if row.get("report"):
                case = cases_by_id.get(row.get("case_id"))
                if case is None or row.get("corpus_id") != case["corpus"]:
                    parser.error("Inconsistent observation corpus")
                if case["corpus"] and config["corpus_hashes"] != manifest["corpora"][case["corpus"]]:
                    parser.error("Observation corpus hashes do not match the case snapshot")
                if row["report"].get("question") != case["question"]:
                    parser.error("Observation question does not match the frozen case")
        if any(row["condition"] != args.condition for row in predictions):
            parser.error("Mixed or incorrect evaluation conditions")
    reviews = None
    if args.review:
        review = json.loads(args.review.read_text())
        encoded = json.dumps(predictions, sort_keys=True, ensure_ascii=False).encode()
        if (review["dataset_sha256"] != dataset_hash
                or review["predictions_sha256"] != hashlib.sha256(encoded).hexdigest()):
            parser.error("Review hashes do not match observations")
        reviews = review["cases"]
    local = args.condition == "synthetic_replay"
    if local or config["corpus_hashes"] == manifest["corpora"]["day06-synthetic"]:
        with trusted_synthetic_snapshot() as snapshot:
            metrics, issues = score(cases, predictions, reviews, local_runtime=local, snapshot=snapshot)
    else:
        metrics, issues = score(cases, predictions, reviews)
    encoded_jsonl = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in predictions)
    config.update({
        "input_predictions_sha256": config.get("predictions_sha256"),
        "predictions_sha256": hashlib.sha256(encoded_jsonl.encode()).hexdigest(),
        "scored_at": timestamp, "scoring_revision": git("rev-parse", "HEAD"), "case_count": len(cases),
        "exclusions": [{"case_id": key, "reason": reason} for key, status, reason in issues if status == "excluded"],
        "review_sha256": digest(args.review) if args.review else None,
    })
    write_run(ROOT / "eval/runs" / args.run_id, config, predictions, metrics, issues)
    print(json.dumps(metrics, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
