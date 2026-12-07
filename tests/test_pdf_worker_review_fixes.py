"""Regression coverage for Day 7M-3F ownership and policy review findings."""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from researchpilot import _pdf_worker_ownership as owner, pdf_worker as worker
from tests.test_pdf_worker_lifecycle import _parse

_SCRIPT = Path(__file__).resolve().parents[1] / "eval" / "accept_pdf_worker.py"
_SPEC = importlib.util.spec_from_file_location("accept_pdf_worker", _SCRIPT)
gate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gate)

BOOT = "12345678-1234-1234-1234-123456789abc"
UNIT = "researchpilot-pdf-" + "a" * 32 + ".service"
SHA = "a" * 40
POLICY = {
    "parser_memory": 536870912, "parser_address_space": 536870912, "parser_swap": 0,
    "parser_tasks": 8, "parser_cpu_quota": "100000/100000", "parser_cpu_burst": 0, "parser_oom_group": 1,
    "scratch": 16777216, "max_result": 604096, "acquisition_memory": 67108864,
    "acquisition_address_space": 67108864, "acquisition_swap": 0, "acquisition_tasks": 1,
    "acquisition_cpu_quota": "100000/100000", "acquisition_descriptors": 32, "max_input": 10485760,
    "pages": 30, "characters": 100000, "seconds": 30, "max_import_attempts": 2, "acquisition_parser_overlap": False,
}


@pytest.mark.parametrize("invalid", [
    "-" * 36, BOOT.upper(), BOOT.replace("-", ""), "0" * 36, "",
    BOOT[:-1], BOOT + "f", BOOT[:8] + "0" + BOOT[9:], BOOT[:-1] + "g",
    "00000000-0000-0000-0000-000000000000",
])
def test_b01_b02_b04_b07_b08_rejected_record_preserved(tmp_path, monkeypatch, invalid):
    if sys.platform != "linux":
        pytest.skip("Linux worker")
    monkeypatch.setattr(owner, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(owner, "_boot_id", lambda: BOOT)
    record = tmp_path / "unresolved.json"
    raw = json.dumps({"unit": UNIT, "boot": invalid}).encode()
    record.write_bytes(raw)

    async def unexpected(*args, **kwargs):
        pytest.fail("External dispatch with invalid ownership")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", unexpected)
    with pytest.raises(owner.PDFContainmentError, match="worker_ownership_invalid"):
        asyncio.run(_parse(5))
    assert record.read_bytes() == raw


@pytest.mark.parametrize("raw", [b" " * 1024, b"{}", b'{"unit":0}', b'{"boot":null,"unit":"x"}'])
def test_b04_b07_malformed_or_oversized_record_is_retained(tmp_path, monkeypatch, raw):
    monkeypatch.setattr(owner, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(owner, "_boot_id", lambda: BOOT)
    record = tmp_path / "unresolved.json"
    record.write_bytes(raw)
    with pytest.raises(owner.PDFContainmentError, match="worker_ownership_invalid"):
        owner.Execution(UNIT)
    assert record.read_bytes() == raw


def test_b03_b09_invalid_current_boot_prevents_new_record(tmp_path, monkeypatch):
    monkeypatch.setattr(owner, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(owner, "_boot_id", lambda: "-" * 36)
    with pytest.raises(owner.PDFContainmentError, match="worker_ownership_unavailable"):
        owner.Execution(UNIT)
    assert not (tmp_path / "unresolved.json").exists()
    monkeypatch.setattr(owner, "_boot_id", lambda: BOOT)
    execution = owner.Execution(UNIT)
    execution.settle()
    execution.close()


@pytest.mark.parametrize("finish", ["recover", "missing_then_active", "missing", "unavailable", "job", "cgroup", "empty_cgroup", "root"])
def test_q01_q07_post_launcher_barrier(tmp_path, monkeypatch, finish):
    monkeypatch.setattr(owner, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(owner, "_boot_id", lambda: BOOT)
    monkeypatch.setattr(worker, "_control_env", lambda: {"XDG_RUNTIME_DIR": str(tmp_path)})
    cgroup_root = tmp_path / "cgroups"
    monkeypatch.setattr(worker, "_CGROUP_FILESYSTEM", cgroup_root)
    if finish == "empty_cgroup":
        group = cgroup_root / UNIT
        group.mkdir(parents=True)
        (group / "cgroup.events").write_text("populated 0\n")
    calls = []

    async def run():
        process = SimpleNamespace(returncode=None, stdin=SimpleNamespace(close=lambda: None),
                                  stdout=asyncio.StreamReader(), stderr=asyncio.StreamReader())
        process.stdout.feed_eof()
        process.stderr.feed_eof()
        process.kill = lambda: setattr(process, "returncode", -9)

        async def wait():
            return process.returncode

        process.wait = wait

        async def manager(action, *args):
            calls.append((action, process.returncode))
            if "LoadState" in args[0]:
                return 0, b"LoadState=loaded" if process.returncode is None else b"LoadState=not-found"
            if action == "stop":
                return (0 if process.returncode is not None and finish != "missing" else 1), b""
            if process.returncode is None:
                group = ("/" + UNIT).encode() if finish == "empty_cgroup" else b""
                return 0, b"ActiveState=inactive\nControlGroup=" + group + b"\nJob=\n"
            if finish == "unavailable":
                return 1, b""
            state = b"active" if finish == "missing_then_active" else b"inactive"
            job = b"1" if finish == "job" else b""
            group = b"/unit" if finish == "cgroup" else b""
            return 0, b"ActiveState=" + state + b"\nJob=" + job + b"\nControlGroup=" + group + b"\n"

        monkeypatch.setattr(worker, "_manager", manager)
        execution = owner.Execution(UNIT)
        if finish == "root":
            (tmp_path / UNIT.removesuffix(".service")).mkdir()
        launcher = asyncio.get_running_loop().create_future()
        launcher.set_result(process)
        reclaim = worker._reclaim(execution, launcher, [])
        if finish == "recover":
            await reclaim
        else:
            with pytest.raises(owner.PDFContainmentError, match="worker_cleanup_unverified"):
                await reclaim
        assert ("show", -9) in calls
        assert (tmp_path / "unresolved.json").exists() == (finish != "recover")

    asyncio.run(run())


@pytest.mark.parametrize("switch", ["--expected-revision", "--expected-policy"])
def test_g01_g05_cli_requires_independent_inputs(tmp_path, monkeypatch, switch):
    args = ["accept", "--run-id", "fixture", "--expected-revision", SHA, "--expected-policy", str(tmp_path / "policy")]
    i = args.index(switch)
    monkeypatch.setattr(sys, "argv", args[:i] + args[i + 2:])
    with pytest.raises(SystemExit) as error:
        gate.main()
    assert error.value.code == 2


@pytest.mark.parametrize("actual,expected", [("b"*40, SHA), (SHA, "a"*7), (SHA, "g"*40)])
def test_g02_g03_reject_revision_before_test_execution(tmp_path, monkeypatch, actual, expected):
    monkeypatch.setattr(gate, "_stdout", lambda *args: actual)
    with pytest.raises(ValueError, match="revision"):
        gate._gate({}, "uv", "fixture", expected, tmp_path / "policy")


@pytest.mark.parametrize("policy", [{}, POLICY | {"parser_tasks": True}, POLICY | {"parser_cpu_quota": "200000/100000"}])
def test_g06_g09_reject_policy_schema_or_limits(tmp_path, policy):
    file = tmp_path / "policy"
    file.write_text(json.dumps(policy))
    with pytest.raises(ValueError, match="invalid_expected_policy"):
        gate._expected_policy(file)


@pytest.mark.parametrize("field,value", [
    ("parser_memory", 805306368), ("acquisition_memory", 134217728),
    ("parser_tasks", 9), ("acquisition_cpu_quota", "200000/100000"),
])
def test_g07_g08_g09_g10_reject_candidate_policy_mismatch(tmp_path, monkeypatch, field, value):
    file = tmp_path / "policy"
    file.write_text(json.dumps(POLICY))
    monkeypatch.setattr(gate, "_stdout", lambda *args: SHA if "rev-parse" in args else "")
    monkeypatch.setattr(gate, "_candidate_policy", lambda: POLICY | {field: value})
    report = {}
    with pytest.raises(ValueError, match="expected_policy_mismatch"):
        gate._gate(report, "uv", "fixture", SHA, file)
    assert report["policy_comparison"] is False


@pytest.mark.parametrize("changed", [False, True])
def test_g04_g12_accept_only_stable_matching_revision(tmp_path, monkeypatch, changed):
    file = tmp_path / "policy"
    file.write_text(json.dumps(POLICY))
    revisions = iter([SHA, "b"*40 if changed else SHA])

    def stdout(*args):
        return next(revisions) if "rev-parse" in args else "ext4" if "findmnt" in args[0] else ""

    async def version(*args):
        return 0, b"Version=255"

    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "_stdout", stdout)
    monkeypatch.setattr(gate, "_check_network", lambda: None)
    monkeypatch.setattr(gate, "_candidate_policy", lambda: POLICY.copy())
    def called(argv, **kwargs):
        if "eval/run_dev.py" in argv:
            folder = tmp_path / "eval/runs/fixture"
            folder.mkdir(parents=True)
            (folder / "config.json").write_text(json.dumps({"revision": SHA}))
            (folder / "metrics.json").write_text(json.dumps({
                "case_count": 20, "attempted_cases": 5, "excluded_cases": 15, "failures": 0,
                "usage_totals": {"provider_attempts": 0},
            }))
        return SimpleNamespace(returncode=0, stderr="pdftotext version 24.02.0")

    monkeypatch.setattr(gate, "_run", called)
    monkeypatch.setattr(gate, "_ci_gate", lambda *args: 0)
    def suite(name, directory, env, prefix, summary):
        summary["pass"] = True
        if name == "isolation":
            summary["parser_observed"] = {key: POLICY[key] for key in (
                "parser_memory", "parser_swap", "parser_tasks", "parser_cpu_quota", "parser_cpu_burst", "parser_oom_group",
            )}
            summary["acquisition_observed"] = {key: value for key, value in POLICY.items()
                                                if key.startswith("acquisition_") and key != "acquisition_parser_overlap"}

    monkeypatch.setattr(gate, "_suite", suite)
    monkeypatch.setattr(worker, "_manager", version)
    report = {"verdict": "FAIL", "frozen": {}, "suites": {key: {} for key in gate.SUITES}}
    if changed:
        with pytest.raises(ValueError, match="expected_clean_revision_mismatch"):
            gate._gate(report, "uv", "fixture", SHA, file)
    else:
        gate._gate(report, "uv", "fixture", SHA, file)
    assert report["verdict"] == ("FAIL" if changed else "PASS")


@pytest.mark.parametrize("outcome", ["missing", "skipped", "unexecuted", "failed"])
def test_g11_collection_and_junit_must_both_pass(tmp_path, monkeypatch, outcome):
    node = "tests/test_required.py::test_required"
    monkeypatch.setitem(gate.SUITES, "probe", (1, gate._fingerprint([node]), []))

    def run(command, **kwargs):
        if "--collect-only" in command:
            return SimpleNamespace(returncode=0, stdout="" if outcome == "missing" else node)
        details = {"skipped": "<skipped/>", "failed": "<failure/>"}.get(outcome, "")
        case = '<testcase file="tests/test_required.py" classname="tests.test_required" name="test_required">'
        xml = "<testsuite>" + (case + details + "</testcase>" if outcome != "unexecuted" else "") + "</testsuite>"
        (tmp_path / "probe.xml").write_text(xml)
        return SimpleNamespace(returncode=int(outcome == "failed"), stdout="")

    monkeypatch.setattr(gate, "_run", run)
    report = {}
    gate._suite("probe", tmp_path, {}, [], report)
    assert report["pass"] is False


def test_g11_stale_replay_never_runs(tmp_path, monkeypatch):
    file = tmp_path / "policy"
    file.write_text(json.dumps(POLICY))
    (tmp_path / "eval/runs/fixture").mkdir(parents=True)
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "_stdout", lambda *args: SHA if "rev-parse" in args else "")
    monkeypatch.setattr(gate, "_candidate_policy", lambda: POLICY.copy())
    with pytest.raises(ValueError, match="stale_replay_output"):
        gate._gate({}, "uv", "fixture", SHA, file)


def test_b10_cross_process_live_lease_excludes_second_owner(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(owner, "state_directory", lambda: tmp_path)
    execution = owner.Execution(UNIT)
    program = """
import sys
from pathlib import Path
from researchpilot import _pdf_worker_ownership as owner
owner.state_directory = lambda: Path(sys.argv[1])
try:
    owner.Execution(sys.argv[2])
except owner.PDFContainmentError as error:
    assert str(error) == "worker_ownership_busy"
else:
    raise AssertionError("second process admitted")
"""
    try:
        subprocess.run([sys.executable, "-c", program, str(tmp_path), UNIT], timeout=5, check=True)
        execution.settle()
    finally:
        execution.close()
