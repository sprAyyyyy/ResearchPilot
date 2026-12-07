"""Run the mandatory offline target-host PDF worker engineering acceptance."""

import argparse
import asyncio
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from researchpilot import pdf_worker as worker
from researchpilot.full_text import MAX_BYTES, MAX_CHARS, MAX_PAGES, MAX_PARSE_SECONDS

ROOT = Path(__file__).resolve().parents[1]
EXTRAS = ["--extra", "rag", "--extra", "semantic", "--extra", "mcp", "--extra", "graph", "--extra", "app"]
SUITES = {
    "full": (544, "d97f0f974fe585e612f0f2241b77a2ffd622636a72ec99b3c837c6906532e3d1", []),
    "isolation": (30, "84d50199aab83c732a1c89c10f50874f21e98ccaee0d53f09a94ec8238b3661f",
                  ["tests/pdf_worker_isolation_checks.py"]),
    "faults": (18, "93d86c96a586940e90928c8f41bb74fb32461be7972e315712bc2be09602a1ec",
               ["tests/test_pdf_worker_lifecycle.py"]),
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


def _gate(report, uv, run_id):
    _check_network()
    if os.getuid() == 0 or _stdout("git", "status", "--porcelain"):
        raise ValueError("clean_non_root_checkout_required")
    report["revision"] = _stdout("git", "rev-parse", "HEAD")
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
    policy = {
        "memory": worker.MEMORY, "address_space": worker.MEMORY, "swap": 0,
        "tasks": worker.TASKS, "cpu_quota": "100000/100000",
        "scratch": worker.TEMP_BYTES, "max_result": worker.MAX_RESULT, "max_input": MAX_BYTES,
        "pages": MAX_PAGES, "characters": MAX_CHARS, "seconds": MAX_PARSE_SECONDS,
        "cleanup_reserve_seconds": worker.CLEANUP_SECONDS,
        "acquisition_memory": worker.INPUT_MEMORY, "acquisition_tasks": 1, "acquisition_descriptors": 32,
    }
    report["resource_policy"] = policy | {
        "sha256": hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest(),
    }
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
            folder = ROOT / "eval" / "runs" / run_id
            metrics = json.loads((folder / "metrics.json").read_text())
            config = json.loads((folder / "config.json").read_text())
            replay_summary = {key: metrics[key] for key in ("case_count", "attempted_cases", "excluded_cases", "failures")}
            replay_summary["external_provider_requests"] = metrics["usage_totals"]["provider_attempts"]
            report["frozen"].update(replay_summary)
            report["frozen"]["pass"] = config["revision"] == report["revision"] and replay_summary == {
                "case_count": 20, "attempted_cases": 5, "excluded_cases": 15, "failures": 0,
                "external_provider_requests": 0,
            }
    if (
        report["ruff_exit"] == report["ci_xml_gate_exit"] == 0 and report["frozen"]["pass"]
        and all(result["pass"] for result in report["suites"].values())
        and not _stdout("git", "status", "--porcelain") and _stdout("git", "rev-parse", "HEAD") == report["revision"]
    ):
        report["verdict"] = "PASS"


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--uv", default="uv")
    args.add_argument("--run-id", required=True)
    options = args.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", options.run_id):
        args.error("invalid frozen run ID")
    report = {
        "verdict": "FAIL", "suites": {name: {"pass": False, "exit": None} for name in SUITES},
        "ci_xml_gate_exit": None, "frozen": {"pass": False, "exit": None},
    }
    try:
        _gate(report, options.uv, options.run_id)
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        report["gate_error"] = type(exc).__name__
    print(json.dumps(report, sort_keys=True, indent=2))
    return int(report["verdict"] != "PASS")


if __name__ == "__main__":
    sys.exit(main())
