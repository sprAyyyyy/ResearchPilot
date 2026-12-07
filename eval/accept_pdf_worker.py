"""Run the mandatory offline target-host PDF worker engineering acceptance."""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic
from xml.etree import ElementTree

from researchpilot import pdf_worker as worker
from researchpilot.full_text import MAX_BYTES, MAX_CHARS, MAX_PAGES, MAX_PARSE_SECONDS

ROOT = Path(__file__).resolve().parents[1]
EXTRAS = ["--extra", "rag", "--extra", "semantic", "--extra", "mcp", "--extra", "graph", "--extra", "app"]
SUITES = {
    "full": (587, "c0d90484ea65675463a44c6793627b417d762da301fcf17d223e750c9bdf322a", []),
    "isolation": (30, "84d50199aab83c732a1c89c10f50874f21e98ccaee0d53f09a94ec8238b3661f",
                  ["-s", "tests/pdf_worker_isolation_checks.py"]),
    "faults": (18, "93d86c96a586940e90928c8f41bb74fb32461be7972e315712bc2be09602a1ec",
               ["tests/test_pdf_worker_lifecycle.py"]),
    "review": (43, "dc9a7a654801ab9dd85a9577d00f4879ae6acbe7ef9adedf6d26046db3f45b79",
               ["tests/test_pdf_worker_review_fixes.py"]),
    "mixed": (8, "ef07b8b0702996f54ebb7dfcad34f589e2425427fa006068713aa30ad2fd24e6",
              ["-s", "tests/test_day04.py", "-k", "controlled_academic_mixed"]),
}


def _fingerprint(nodes):
    return hashlib.sha256("\n".join(sorted(nodes)).encode()).hexdigest()


def _run(command, *, env=None, timeout=30, script=None):
    return subprocess.run(command, cwd=ROOT, env=env, check=False, capture_output=True, text=True,
                          timeout=timeout, input=script)


def _stdout(*command):
    result = _run(command)
    if result.returncode:
        raise ValueError("host_probe_failed")
    return result.stdout.strip()


def _check_network():
    links = json.loads(_stdout("/usr/sbin/ip", "-j", "link", "show"))
    if [link.get("ifname") for link in links] != ["lo"] or "UP" not in links[0]["flags"]:
        raise ValueError("offline_namespace_required")
    for family in ("-4", "-6"):
        routes = json.loads(_stdout("/usr/sbin/ip", "-j", family, "route", "show", "table", "all"))
        if any(route.get("dev") != "lo" or "gateway" in route for route in routes):
            raise ValueError("offline_namespace_required")


def _environment():
    # Forward only ordinary local execution settings. Provider keys and test
    # selectors from the invoking shell are outside the acceptance environment.
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "UV_CACHE_DIR") if key in os.environ}
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false",
               STREAMLIT_BROWSER_GATHER_USAGE_STATS="false", RESEARCHPILOT_REQUIRE_LOCAL_PDF="1")
    return env


def _junit(path):
    report = ElementTree.parse(path)
    cases = list(report.iter("testcase"))
    nodes = []
    for case in cases:
        file = case.attrib["file"]
        module = file.removesuffix(".py").replace("/", ".")
        classname = case.attrib["classname"]
        if classname != module and not classname.startswith(module + "."):
            raise ValueError("unexpected_classname")
        classes = classname.removeprefix(module).strip(".").replace(".", "::")
        nodes.append("::".join(part for part in (file, classes, case.attrib["name"]) if part))
    issues = {kind: len(list(report.iter(kind))) for kind in ("failure", "error", "skipped")}
    return nodes, issues


def _suite(name, directory, env, run_prefix, summary):
    expected, identity, args = SUITES[name]
    summary["expected"] = expected
    if name == "mixed":
        env = env | {"RESEARCHPILOT_TEST_ISOLATED_PDF": "1"}
    collection = _run([*run_prefix, "pytest", "--collect-only", "-q", *args], env=env)
    nodes = [line for line in collection.stdout.splitlines() if line.startswith("tests/") and "::" in line]
    summary.update(collection_exit=collection.returncode, collected=len(nodes))
    xml = directory / (("rag-tests" if name == "full" else name) + ".xml")
    run = _run([*run_prefix, "pytest", "-q", "-o", "junit_family=legacy", f"--junitxml={xml}", *args],
               env=env, timeout=600)
    summary["exit"] = run.returncode
    recorded, issues = _junit(xml)
    summary.update(executed=len(recorded) - issues["skipped"], **issues)
    summary["pass"] = (
        collection.returncode == run.returncode == 0 and len(nodes) == len(recorded) == expected
        and _fingerprint(nodes) == _fingerprint(recorded) == identity and not any(issues.values())
    )
    if name == "isolation":
        for role in ("PARSER", "ACQUISITION"):
            matches = re.findall(rf"PDF_POLICY_{role} (\{{[^\n]+\}})", run.stdout)
            if len(matches) == 1:
                values = json.loads(matches[0])
                summary[role.lower() + "_observed"] = {
                    key: value for key, value in values.items() if key in APPROVED_LIMITS
                    and (type(value) is int or (type(value) is str and re.fullmatch(r"[0-9]+/[0-9]+", value)))
                }
    if name == "mixed":
        matches = re.findall(r"DAY07M2_COMPARISON (abstract|method|priority) (\{[^\n]+\})", run.stdout)
        observations = {}
        for scenario, raw in matches:
            arms = json.loads(raw)
            observations[scenario] = {
                arm: [detail["status"], detail["termination"], len(detail["missing"]),
                      detail["supported"], detail["imports"], detail["publication"]]
                for arm, detail in arms.items()
            }
        sufficient = ["complete", "sufficient", 0, 3, 0, True]
        priority = ["partial", "search_limit", 1, 0]
        summary["pass"] &= len(matches) == 3 and observations == {
            "abstract": {"false": sufficient, "true": sufficient},
            "method": {"false": ["partial", "search_limit", 3, 0, 0, True],
                       "true": ["complete", "sufficient", 0, 3, 1, True]},
            "priority": {"false": [*priority, 0, True], "true": [*priority, 1, True]},
        }


def _ci_gate(directory, env, run_prefix):
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    (body,) = re.findall(r"^          python - <<'PYTHON'\n(.*?)^          PYTHON$", workflow, re.M | re.S)
    source = "\n".join(line.removeprefix(" " * 10) for line in body.splitlines())
    return _run([*run_prefix, "python", "-"], env=env | {"RUNNER_TEMP": str(directory)}, script=source).returncode


POLICY_LIMIT = 4096
APPROVED_LIMITS = {
    "parser_memory": 536870912, "parser_address_space": 536870912, "parser_swap": 0,
    "parser_tasks": 8, "parser_cpu_quota": "100000/100000", "parser_cpu_burst": 0, "parser_oom_group": 1,
    "scratch": 16777216, "max_result": 604096, "acquisition_memory": 67108864,
    "acquisition_address_space": 67108864, "acquisition_swap": 0, "acquisition_tasks": 1,
    "acquisition_cpu_quota": "100000/100000", "acquisition_descriptors": 32, "max_input": 10485760,
    "pages": 30, "characters": 100000, "seconds": 30, "max_import_attempts": 2, "acquisition_parser_overlap": False,
}


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate_policy_field")
    return fields


def _expected_policy(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("expected_policy_requires_regular_file")
        raw = handle.read(POLICY_LIMIT + 1)
    if len(raw) > POLICY_LIMIT:
        raise ValueError("oversized_policy")
    value = json.loads(raw, object_pairs_hook=_unique_fields)
    if (
        type(value) is not dict or value.keys() != APPROVED_LIMITS.keys()
        or any(type(value[key]) is not type(limit) or value[key] != limit for key, limit in APPROVED_LIMITS.items())
    ):
        raise ValueError("invalid_expected_policy")
    return value, hashlib.sha256(raw).hexdigest()


def _launch_properties(command):
    return dict(command[index + 1].split("=", 1) for index, arg in enumerate(command) if arg == "-p")


def _candidate_policy():
    from researchpilot.offline_evidence import MAX_LOCAL_IMPORTS

    unit = "researchpilot-pdf-" + "0" * 32 + ".service"
    parser = _launch_properties(worker._launch_args(unit, monotonic() + 10))
    acquisition = _launch_properties(worker._input_args(unit, monotonic() + 10))

    def quota(properties):
        percent, period = properties["CPUQuota"], properties["CPUQuotaPeriodSec"]
        micros = int(period.removesuffix("ms")) * 1000
        return f"{int(percent.removesuffix('%')) * micros // 100}/{micros}"

    return {
        "parser_memory": int(parser["MemoryMax"]), "parser_address_space": int(parser["LimitAS"]),
        "parser_swap": int(parser["MemorySwapMax"]), "parser_tasks": int(parser["TasksMax"]),
        "parser_cpu_quota": quota(parser), "parser_cpu_burst": 0,
        "parser_oom_group": int(parser["OOMPolicy"] == "kill"),
        "scratch": worker.TEMP_BYTES, "max_result": worker.MAX_RESULT,
        "acquisition_memory": int(acquisition["MemoryMax"]), "acquisition_address_space": int(acquisition["LimitAS"]),
        "acquisition_swap": int(acquisition["MemorySwapMax"]), "acquisition_tasks": int(acquisition["TasksMax"]),
        "acquisition_cpu_quota": quota(acquisition), "acquisition_descriptors": int(acquisition["LimitNOFILE"]),
        "max_input": MAX_BYTES, "pages": MAX_PAGES, "characters": MAX_CHARS, "seconds": MAX_PARSE_SECONDS,
        "max_import_attempts": MAX_LOCAL_IMPORTS, "acquisition_parser_overlap": False,
    }


def _verify_revision(report, expected_revision, phase):
    actual = _stdout("git", "rev-parse", "HEAD")
    report[phase] = actual
    if actual != expected_revision or _stdout("git", "status", "--porcelain"):
        raise ValueError("expected_clean_revision_mismatch")


def _gate(report, uv, run_id, expected_revision, expected_policy):
    if not re.fullmatch(r"[0-9a-f]{40}", expected_revision):
        raise ValueError("invalid_expected_revision")
    report["expected_revision"] = expected_revision
    _verify_revision(report, expected_revision, "revision")
    policy, digest = _expected_policy(expected_policy)
    report["expected_policy_sha256"] = digest
    observed = _candidate_policy()
    report["resource_policy"] = observed
    report["policy_comparison"] = observed == policy
    if not report["policy_comparison"]:
        raise ValueError("expected_policy_mismatch")
    folder = ROOT / "eval" / "runs" / run_id
    if folder.exists() or folder.is_symlink():
        raise ValueError("stale_replay_output")
    _check_network()
    if os.getuid() == 0:
        raise ValueError("non_root_target_required")
    code, systemd = asyncio.run(asyncio.wait_for(worker._manager("show", "--property=Version"), timeout=5))
    controllers = sorted(Path("/sys/fs/cgroup/cgroup.controllers").read_text().split())
    filesystem = _stdout("/usr/bin/findmnt", "-n", "-o", "FSTYPE", "-T", str(ROOT))
    poppler = _run(["/usr/bin/pdftotext", "-v"])
    version = re.search(r"^pdftotext version ([0-9.]+)$", poppler.stderr, re.M)
    manager_version = re.fullmatch(rb"Version=([\w.+~-]+)", systemd.strip())
    report["host"] = {
        "kernel": platform.release(), "architecture": platform.machine(), "distro": platform.freedesktop_os_release()["ID"],
        "filesystem": filesystem, "poppler": version[1] if version and poppler.returncode == 0 else None,
        "systemd": manager_version[1].decode() if manager_version and code == 0 else None,
        "cgroup_v2_controllers": controllers,
    }
    if (
        filesystem != "ext4" or not report["host"]["poppler"] or not report["host"]["systemd"]
        or not {"cpu", "memory", "pids"}.issubset(controllers)
    ):
        raise ValueError("target_host_prerequisites_unavailable")
    env = _environment()
    report["locked_environment_exit"] = _run([uv, "sync", "--locked", "--offline", "--check", *EXTRAS], env=env).returncode
    if report["locked_environment_exit"] != 0:
        raise ValueError("presynced_full_environment_required")
    prefix = [uv, "run", "--locked", "--offline", "--no-sync", *EXTRAS]
    report["ruff_exit"] = _run([*prefix, "ruff", "check", "."], env=env).returncode
    with tempfile.TemporaryDirectory(prefix="researchpilot-worker-checks-") as temp:
        directory = Path(temp)
        for name in SUITES:
            try:
                _suite(name, directory, env, prefix, report["suites"][name])
            except (OSError, ValueError, KeyError, subprocess.SubprocessError, ElementTree.ParseError):
                continue
        try:
            report["ci_xml_gate_exit"] = _ci_gate(directory, env, prefix)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        replay = _run([*prefix, "python", "eval/run_dev.py", "--run-id", run_id], env=env, timeout=120)
        report["frozen"]["exit"] = replay.returncode
        if replay.returncode == 0:
            metrics = json.loads((folder / "metrics.json").read_text())
            config = json.loads((folder / "config.json").read_text())
            replay_summary = {key: metrics[key] for key in ("case_count", "attempted_cases", "excluded_cases", "failures")}
            replay_summary["external_provider_requests"] = metrics["usage_totals"]["provider_attempts"]
            report["frozen"].update(replay_summary)
            report["frozen"]["pass"] = config["revision"] == report["revision"] and replay_summary == {
                "case_count": 20, "attempted_cases": 5, "excluded_cases": 15, "failures": 0,
                "external_provider_requests": 0,
            }
    _verify_revision(report, expected_revision, "final_revision")
    isolation = report["suites"]["isolation"]
    host_policy = isolation.get("parser_observed", {}) | isolation.get("acquisition_observed", {})
    keys = {
        "parser_memory", "parser_swap", "parser_tasks", "parser_cpu_quota", "parser_cpu_burst", "parser_oom_group",
        "acquisition_memory", "acquisition_address_space", "acquisition_swap", "acquisition_tasks",
        "acquisition_cpu_quota", "acquisition_descriptors",
    }
    report["host_observed_policy"] = host_policy
    report["host_policy_checks_pass"] = isolation["pass"] and host_policy == {key: policy[key] for key in keys}
    if (
        report["policy_comparison"] and report["host_policy_checks_pass"]
        and report["ruff_exit"] == report["ci_xml_gate_exit"] == 0 and report["frozen"]["pass"]
        and all(result["pass"] for result in report["suites"].values())
    ):
        report["verdict"] = "PASS"


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--uv", default="uv")
    args.add_argument("--run-id", required=True)
    args.add_argument("--expected-revision", required=True)
    args.add_argument("--expected-policy", required=True, type=Path)
    options = args.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", options.run_id):
        args.error("invalid frozen run ID")
    report = {
        "verdict": "FAIL", "suites": {name: {"pass": False, "exit": None} for name in SUITES},
        "ci_xml_gate_exit": None, "frozen": {"pass": False, "exit": None},
    }
    try:
        _gate(report, options.uv, options.run_id, options.expected_revision, options.expected_policy)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        report["gate_error"] = type(exc).__name__
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(report["verdict"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
