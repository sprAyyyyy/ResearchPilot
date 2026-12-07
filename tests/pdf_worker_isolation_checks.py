"""Explicit same-launch integration checks for the WSL2 user-systemd worker.

Run this file by name on a provisioned Linux host. These cases make assertions
about the deployment capabilities, so missing capabilities fail these checks.
"""

import asyncio
import errno
import json
import os
import socket
from hashlib import sha256
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest

from researchpilot import pdf_worker as worker
from researchpilot import _pdf_worker_ownership as ownership
from researchpilot.academic_evidence import AcademicLocalPDF
from researchpilot.documents import LocalPDFBinding
from researchpilot.embeddings import FakeEmbedding
from researchpilot.full_text import FullTextAccess, PDFError, PDFLimits, parse_local_pdf
from researchpilot.retrieval import ChromaEvidenceStore
from researchpilot.schemas import Paper
from tests.test_day07k import pdf_bytes


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


async def _probe(name: str, data: bytes = b"fictional probe", *, seconds: float = 8) -> bytes:
    return await worker._run_worker(data, _digest(data), PDFLimits(), monotonic() + seconds, probe=name)


def test_c01_fictional_poppler_and_exact_pages(tmp_path):
    data = pdf_bytes(("Fictional first page.", "Exact second page."))
    fixture = tmp_path / "paper.pdf"
    fixture.write_bytes(data)
    result = asyncio.run(worker.parse_isolated_pdf(tmp_path, fixture.name, expected_sha256=_digest(data)))
    assert result == parse_local_pdf(tmp_path, fixture.name, expected_sha256=_digest(data))
    assert [page.number for page in result.pages] == [1, 2]
    assert result.pages[1].text == "Exact second page.\n\n"


def test_c01_launch_uses_only_the_already_hash_verified_buffer(tmp_path, monkeypatch):
    data = pdf_bytes(("Approved original page.",))
    fixture = tmp_path / "paper.pdf"
    fixture.write_bytes(data)
    run = worker._run_worker

    async def replace_path(buffer, digest, *args):
        fixture.write_bytes(pdf_bytes(("Replacement is not approved.",)))
        return await run(buffer, digest, *args)

    monkeypatch.setattr(worker, "_run_worker", replace_path)
    result = asyncio.run(worker.parse_isolated_pdf(tmp_path, fixture.name, expected_sha256=_digest(data)))
    assert result.pages[0].text == "Approved original page.\n\n"
    with pytest.raises(PDFError, match="pdf_identity_mismatch"):
        asyncio.run(worker.parse_isolated_pdf(tmp_path, fixture.name, expected_sha256=_digest(data)))


def test_c02_through_c10_restricted_worker_view(tmp_path, monkeypatch):
    sentinel = tmp_path / "private-marker"
    sentinel.write_text("fictional host sentinel")
    monkeypatch.setenv("RESEARCHPILOT_SYNTHETIC_SECRET", "fictional")
    args = worker._launch_args

    def launch(*items):
        command = args(*items)
        command[6:6] = ["--setenv=RESEARCHPILOT_SYNTHETIC_SECRET=fictional"]
        return command

    monkeypatch.setattr(worker, "_launch_args", launch)
    connected, peer = socket.socketpair()
    with (
        sentinel.open("rb") as inherited, socket.socket(socket.AF_UNIX) as pathname,
        socket.socket(socket.AF_UNIX) as abstract, connected, peer,
    ):
        pathname.bind(str(tmp_path / "path.sock"))
        abstract.bind("\0rp-fixture-" + uuid4().hex)
        pathname.listen()
        abstract.listen()
        os.set_inheritable(inherited.fileno(), True)
        os.set_inheritable(connected.fileno(), True)
        values = json.loads(asyncio.run(_probe("view", json.dumps({
            "sentinel": str(sentinel), "fd": inherited.fileno(), "socket_fd": connected.fileno(),
            "socket_path": pathname.getsockname(), "socket_abstract": abstract.getsockname()[1:].decode(),
        }).encode())))
    assert not values["sentinel"]  # C02
    assert values["runtime_readonly"]  # C03
    assert values["exe_write"] in (errno.EROFS, errno.EACCES) and values["lib_write"] in (errno.EROFS, errno.EACCES)
    assert values["temp"] == worker.TEMP_BYTES and values["temp_overflow"] == errno.ENOSPC  # C04
    assert not values["secret"]  # C05
    assert values["fd"] == errno.EBADF  # C06
    assert values["socket_fd"] == errno.EBADF  # C07
    assert values["unix_path"] == errno.ENOENT  # C08
    assert values["unix_abstract"] == errno.ECONNREFUSED  # C09
    assert values["ipv4"] == errno.ENETUNREACH  # C10
    assert values["ipv6"] in (errno.ENETUNREACH, errno.EADDRNOTAVAIL)
    assert values["root"] == "/" and values["pid"] == 1


class _Watch:
    def __init__(self, monkeypatch):
        self.unit = None
        self.group = None
        self.process = None
        self.started = asyncio.Event()
        self.line = None
        args = worker._launch_args
        capture = worker._capture
        spawn = asyncio.create_subprocess_exec

        def launch(unit, *items):
            self.unit = unit
            return args(unit, *items)

        async def create(command, *args, **kwargs):
            process = await spawn(command, *args, **kwargs)
            if command == worker.SYSTEMD_RUN:
                self.process = process
            return process

        async def watch(reader, limit):
            if limit != worker.MAX_RESULT:
                return await capture(reader, limit)
            self.line = await reader.readline()
            code, raw = await worker._manager("show", "--property=ControlGroup", self.unit)
            assert code == 0
            group = raw.decode().strip().removeprefix("ControlGroup=")
            assert group.endswith("/" + self.unit)
            self.group = Path("/sys/fs/cgroup") / group.lstrip("/")
            self.started.set()
            return self.line + await capture(reader, limit - len(self.line))

        monkeypatch.setattr(worker, "_launch_args", launch)
        monkeypatch.setattr(worker, "_capture", watch)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", create)

    def assert_reaped(self):
        events = self.group / "cgroup.events"
        try:
            assert "populated 0" in events.read_text().splitlines()
        except FileNotFoundError:
            pass
        assert self.process.returncode is not None
        root = Path(worker._control_env()["XDG_RUNTIME_DIR"]) / self.unit.removesuffix(".service")
        assert not root.exists()


def test_c11_aggregate_memory_exhaustion(monkeypatch):
    async def run():
        watch = _Watch(monkeypatch)
        started = monotonic()
        task = asyncio.create_task(_probe("memory"))
        await asyncio.wait_for(watch.started.wait(), 3)
        assert watch.line == b"resident\n"
        assert int((watch.group / "memory.current").read_text()) >= 300 * 1024 * 1024
        assert (watch.group / "memory.max").read_text().strip() == "536870912"
        assert (watch.group / "memory.oom.group").read_text().strip() == "1"
        assert (watch.group / "memory.swap.max").read_text().strip() == "0"
        with pytest.raises(PDFError, match="worker_failed"):
            await task
        watch.assert_reaped()
        assert monotonic() - started < 4  # Exits before the active deadline fallback.
    asyncio.run(run())


def test_c11_cpu_quota_under_contention(monkeypatch):
    async def run():
        watch = _Watch(monkeypatch)
        task = asyncio.create_task(_probe("cpu"))
        await asyncio.wait_for(watch.started.wait(), 3)
        assert (watch.group / "cpu.max").read_text().strip() == "100000 100000"
        assert (watch.group / "cpu.max.burst").read_text().strip() == "0"
        values = {key: (watch.group / name).read_text().strip() for key, name in {
            "parser_memory": "memory.max", "parser_swap": "memory.swap.max", "parser_tasks": "pids.max",
            "parser_cpu_quota": "cpu.max", "parser_cpu_burst": "cpu.max.burst", "parser_oom_group": "memory.oom.group",
        }.items()}
        print("PDF_POLICY_PARSER " + json.dumps({
            key: value.replace(" ", "/") if key.endswith("quota") else int(value) for key, value in values.items()
        }))
        throttled = 0
        previous = 0
        while not task.done():
            try:
                stats = dict(line.split() for line in (watch.group / "cpu.stat").read_text().splitlines())
                throttled = int(stats["nr_throttled"])
                previous = max(previous, throttled)
            except FileNotFoundError:
                break
            await asyncio.sleep(0.04)
        assert await task == b"burning\nburned\n"
        assert previous > 0
        watch.assert_reaped()
    asyncio.run(run())


def test_c12_worker_wide_task_limit():
    assert asyncio.run(_probe("tasks")) == f"{worker.TASKS - 3}\n".encode()


def test_c13_malformed_result(monkeypatch):
    async def run():
        watch = _Watch(monkeypatch)
        raw = await _probe("malformed")
        assert watch.line == b"detached\n"
        with pytest.raises(PDFError, match="invalid_worker_result"):
            worker._decode_result(raw, _digest(b"fictional probe"), PDFLimits())
        watch.assert_reaped()
    asyncio.run(run())


@pytest.mark.parametrize("raw", [
    b"\xff", b"null", b'[2,"digest","1.2",1,[[1,"x"]]]',
    b'[1,"other","1.2",1,[[1,"x"]]]', b'[1,"digest","1.2",2,[[1,"x"]]]',
    b'[1,"digest","1.2",2,[[1,"x"],[1,"y"]]]',
    b'[1,"digest","1.2",2,[[2,"x"],[1,"y"]]]', b'[1,"digest","1.2",1,[[0,"x"]]]',
    b'[1,"digest","1.2",1,[[1,"\\f"]]]', b'[1,"digest","1.2",1,[[1,"\\r"]]]',
    b'[1,"digest","1.2",1,[[1,"\\ud800"]]]', b'[1,"digest","1.2",1,[[1,"three"]]]',
])
def test_c13_protocol_field_validation(raw):
    with pytest.raises(PDFError, match="invalid_worker_result"):
        worker._decode_result(raw, "digest", PDFLimits(characters=2))


@pytest.mark.parametrize(("probe", "reason"), [("overflow", "worker_output_limit"), ("failed", "worker_failed")])
def test_c14_c15_discard_output_and_reap_on_failure(monkeypatch, probe, reason):
    async def run():
        watch = _Watch(monkeypatch)
        with pytest.raises(PDFError, match=reason):
            await _probe(probe)
        assert watch.line == b"detached\n"
        watch.assert_reaped()
    asyncio.run(run())


@pytest.mark.parametrize("finish", ["timeout", "cancellation", "normal", "launcher_exit"])
def test_c16_to_c18_reap_detached_descendants(monkeypatch, finish):
    async def run():
        watch = _Watch(monkeypatch)
        started = monotonic()
        task = asyncio.create_task(_probe("detached-normal" if finish == "normal" else "detached-wait", seconds=5))
        await asyncio.wait_for(watch.started.wait(), 2)
        assert watch.line == b"detached\n"
        assert int((watch.group / "pids.current").read_text()) == 4
        if finish == "cancellation":
            task.cancel()
            await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        elif finish == "normal":
            assert await task == b"detached\n"
        else:
            if finish == "launcher_exit":
                watch.process.kill()
            with pytest.raises(PDFError, match="worker_failed|parse_timeout"):
                await task
        watch.assert_reaped()
        assert monotonic() - started < 5
    asyncio.run(run())


def test_c19_unavailable_unit_manager_prevents_launch(monkeypatch):
    def no_launch(*args, **kwargs):
        pytest.fail("Worker launched without a reachable manager")

    monkeypatch.setattr(worker, "SYSTEMCTL", "/nonexistent/researchpilot-systemctl")
    original = asyncio.create_subprocess_exec

    async def create(command, *args, **kwargs):
        if command == worker.SYSTEMD_RUN:
            no_launch()
        return await original(command, *args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    with pytest.raises(PDFError, match="worker_isolation_unavailable"):
        asyncio.run(_probe("view"))


def test_c19_worker_refuses_unenforced_task_limit(tmp_path, monkeypatch):
    launch = worker._launch_args

    def weaken_limit(*items):
        args = launch(*items)
        args[args.index(f"TasksMax={worker.TASKS}")] = f"TasksMax={worker.TASKS + 1}"
        return args

    monkeypatch.setattr(worker, "_launch_args", weaken_limit)
    data = pdf_bytes(("Fictional page must not be accepted.",))
    fixture = tmp_path / "paper.pdf"
    fixture.write_bytes(data)
    with pytest.raises(PDFError, match="worker_failed"):
        asyncio.run(worker.parse_isolated_pdf(tmp_path, fixture.name, expected_sha256=_digest(data)))


def test_c20_failed_parse_keeps_existing_ledger_unchanged(tmp_path):
    fixture = tmp_path / "paper.pdf"
    rights = FullTextAccess("authorized_local", usage="permitted", redistribution="permitted", license="CC0-1.0")
    paper = Paper(
        "openalex:W123", "Fictional test", ("Fixture Author",), 2024, abstract="Fictional abstract evidence.",
        source="openalex", provider="openalex", openalex_id="https://openalex.org/W123", access_level="abstract",
    )
    valid = pdf_bytes(("Existing accepted method.", "Stable citation position."))
    fixture.write_bytes(valid)
    store = ChromaEvidenceStore(tmp_path / "store", FakeEmbedding(), "academic", full_text=True)

    def attach(data: bytes):
        binding = LocalPDFBinding(paper.paper_id, "academic", paper.title, None, "first", fixture.name,
                                  "fixture", _digest(data), rights)
        doc = AcademicLocalPDF(tmp_path, fixture.name, binding, "fictional authorization", cloud_excerpt_approved=True)
        return asyncio.run(doc.import_isolated_into(store, monotonic() + 8))

    try:
        store.ingest(paper)
        assert attach(valid)[0] == 2
        before = store.corpus_revision((paper.paper_id,))
        broken = b"%PDF-1.4\nbroken fictional document"
        fixture.write_bytes(broken)
        with pytest.raises(PDFError, match="worker_failed"):
            attach(broken)
        assert store.corpus_revision((paper.paper_id,)) == before
    finally:
        store.close()


def test_i04_real_input_watchdog_and_manager_reap(tmp_path, monkeypatch):
    """Run a harmless blocked trusted acquisition under the real transient-unit policy."""
    probe = tmp_path / "blocked_input.py"
    module = str(worker.INPUT_HELPER.parents[1])
    probe.write_text(
        "import signal, sys\n"
        f"sys.path.insert(0, {module!r})\n"
        "from researchpilot import _pdf_input\n"
        "def wait(directory, *_):\n"
        "    (directory / 'acquisition-started').touch()\n"
        "    signal.pause()\n"
        "_pdf_input._read_pdf = wait\n"
        "_pdf_input.main(*sys.argv[1:])\n"
    )
    monkeypatch.setattr(worker, "INPUT_HELPER", probe)

    async def no_parser(*args, **kwargs):
        pytest.fail("Parser launched after input deadline")

    monkeypatch.setattr(worker, "_run_worker", no_parser)
    started = monotonic()
    with pytest.raises(PDFError, match="parse_timeout|worker_failed"):
        asyncio.run(worker.parse_isolated_pdf(
            tmp_path, "fictional.pdf", PDFLimits(seconds=5), expected_sha256=_digest(b"%PDF-"),
        ))
    assert (tmp_path / "acquisition-started").exists()
    assert monotonic() - started < 5
    assert not (ownership.state_directory() / "unresolved.json").exists()


def test_l13_real_manager_expires_unit_without_host_stop(tmp_path, monkeypatch):
    """Observe the manager's runtime backstop before asking it to clean up."""
    probe = tmp_path / "runtime_backstop.py"
    marker = tmp_path / "started"
    probe.write_text(
        "import json, resource\n"
        "from pathlib import Path\n"
        "from time import sleep\n"
        "group = Path('/sys/fs/cgroup') / Path('/proc/self/cgroup').read_text().strip().removeprefix('0::/')\n"
        "policy = {key: int((group / name).read_text()) for key, name in "
        "{'acquisition_memory': 'memory.max', 'acquisition_swap': 'memory.swap.max', "
        "'acquisition_tasks': 'pids.max'}.items()}\n"
        "policy['acquisition_cpu_quota'] = (group / 'cpu.max').read_text().strip().replace(' ', '/')\n"
        "policy['acquisition_address_space'] = resource.getrlimit(resource.RLIMIT_AS)[0]\n"
        "policy['acquisition_descriptors'] = resource.getrlimit(resource.RLIMIT_NOFILE)[0]\n"
        f"Path({str(marker)!r}).write_text(json.dumps(policy))\n"
        "sleep(20)\n"
    )
    monkeypatch.setattr(worker, "INPUT_HELPER", probe)

    async def run():
        unit = worker._new_unit()
        command = worker._input_args(unit, monotonic() + 0.75)
        execution = ownership.Execution(unit)
        launcher = asyncio.create_task(asyncio.create_subprocess_exec(
            *command, env=worker._control_env(), close_fds=True, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        ))
        try:
            async with asyncio.timeout(4):
                process = await asyncio.shield(launcher)
                assert await process.wait() != 0
                code, result = await worker._manager("show", "--property=Result", unit)
                assert code == 0 and result.strip() == b"Result=timeout"
                print("PDF_POLICY_ACQUISITION " + json.dumps(json.loads(marker.read_text())))
        finally:
            await worker._finish(execution, launcher, [], monotonic() + 5)
    asyncio.run(run())
