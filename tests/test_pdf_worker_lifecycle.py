"""Deterministic manager and acquisition faults with the real ownership gate."""

import asyncio
import json
import os
import subprocess
import sys
from hashlib import sha256
from time import monotonic

import pytest

from researchpilot import _pdf_input, _pdf_worker_ownership as ownership, pdf_worker as worker
from researchpilot.full_text import PDFError, PDFLimits

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux parser ownership")
DATA = b"%PDF-1.4\nfictional fixture"
HASH = sha256(DATA).hexdigest()


class _Process:
    def __init__(self, reply: bytes = b"", status: int | None = None):
        self.stdin = self
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.stdout.feed_data(reply)
        self.stdout.feed_eof()
        self.stderr.feed_eof()
        self.returncode = status

    def write(self, _data):
        pass

    def close(self):
        pass

    async def drain(self):
        pass

    async def wait(self):
        assert self.returncode is not None
        return self.returncode

    def kill(self):
        self.returncode = -9


class _Backend:
    def __init__(self):
        self.requested = asyncio.Event()
        self.release = asyncio.Event()
        self.inspected = asyncio.Event()
        self.stop_entered = asyncio.Event()
        self.allow_stop = asyncio.Event()
        self.units = []
        self.actions = []
        self.loaded = True
        self.active = True
        self.manager_fails = False
        self.stop_fails = False
        self.reply = b"fictional reply"
        self.exit_status = None

    async def spawn(self, *command, **_kwargs):
        self.units.append(next(arg.removeprefix("--unit=") for arg in command if arg.startswith("--unit=")))
        self.requested.set()
        await self.release.wait()
        return _Process(self.reply, self.exit_status)

    async def manager(self, command, *args):
        self.actions.append((command, *args))
        if args == ("--property=Version",):
            return int(self.manager_fails), b"Version=fixture"
        if args[0] == "--property=LoadState":
            self.inspected.set()
            return 0, b"LoadState=loaded" if self.loaded else b"LoadState=not-found"
        if command == "stop":
            self.stop_entered.set()
            await self.allow_stop.wait()
            if self.stop_fails:
                return 1, b""
            self.active = False
            return 0, b""
        return 0, ((f"ActiveState=active\nControlGroup=/fixture/{args[-1]}\nJob=1\n").encode() if self.active
                   else b"ActiveState=inactive\nControlGroup=\nJob=\n")


@pytest.fixture
def gate(tmp_path, monkeypatch):
    state = tmp_path / "ownership"
    monkeypatch.setattr(ownership, "state_directory", lambda: state)
    monkeypatch.setattr(worker, "_control_env", lambda: {"XDG_RUNTIME_DIR": str(tmp_path)})
    monkeypatch.setattr(worker, "CLEANUP_SECONDS", 0.15)
    return state / "unresolved.json"


def _backend(monkeypatch):
    backend = _Backend()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", backend.spawn)
    monkeypatch.setattr(worker, "_manager", backend.manager)
    return backend


def _parse(seconds=0.5):
    return worker._run_worker(DATA, HASH, PDFLimits(), monotonic() + seconds)


async def _event(event):
    await asyncio.wait_for(event.wait(), 2)


def test_l01_completion_settles_registered_unit(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        backend.exit_status = 0
        backend.release.set()
        backend.allow_stop.set()
        assert await _parse() == backend.reply
        assert len(backend.units) == 1 and not gate.exists()
    asyncio.run(run())


def test_l02_l06_cancel_pending_spawn_twice(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        task = asyncio.create_task(_parse())
        await _event(backend.requested)
        task.cancel()
        backend.release.set()
        await _event(backend.stop_entered)
        task.cancel()
        await asyncio.sleep(0)
        assert gate.exists() and not task.done()
        backend.allow_stop.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not gate.exists()
    asyncio.run(run())


def test_l03_l09_l10_l13_late_spawn_stays_owned_until_reconciled(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        task = asyncio.create_task(_parse(0.3))
        await _event(backend.requested)
        task.cancel()
        with pytest.raises(worker.PDFContainmentError, match="worker_cleanup_unverified"):
            await task
        assert gate.exists() and not backend.release.is_set()
        (reclamation,) = worker._OWNED_RECLAMATIONS
        before = json.loads(gate.read_text())["unit"]
        with pytest.raises(worker.PDFContainmentError, match="worker_ownership_busy"):
            await _parse()
        assert backend.units == [before]
        backend.release.set()
        await _event(backend.stop_entered)
        backend.allow_stop.set()
        await reclamation
        assert not gate.exists()
        backend.exit_status = 0
        assert await _parse() == backend.reply
        assert backend.units[1] != before
    asyncio.run(run())


def test_l04_l05_late_manager_start_requires_acknowledgment(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        backend.loaded = False
        backend.release.set()
        task = asyncio.create_task(_parse())
        await _event(backend.inspected)
        assert gate.exists() and not backend.stop_entered.is_set()
        backend.loaded = True
        await _event(backend.stop_entered)
        backend.allow_stop.set()
        with pytest.raises(PDFError, match="parse_timeout"):
            await task
        assert not gate.exists()
    asyncio.run(run())


def test_l07_manager_failure_prevents_dispatch(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        backend.manager_fails = True
        with pytest.raises(PDFError, match="worker_isolation_unavailable"):
            await _parse()
        assert not backend.units and not gate.exists()
    asyncio.run(run())


def test_l08_l09_active_stop_failure_retains_durable_record(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        backend.exit_status = 0
        backend.stop_fails = True
        backend.release.set()
        backend.allow_stop.set()
        with pytest.raises(worker.PDFContainmentError, match="worker_cleanup_unverified"):
            await _parse()
        assert backend.active and gate.exists()
        with pytest.raises(worker.PDFContainmentError, match="worker_cleanup_unverified"):
            await _parse()
        assert len(backend.units) == 1
    asyncio.run(run())


def test_l12_unexpected_exit_before_acknowledgment_retains_identity(gate, monkeypatch):
    async def run():
        backend = _backend(monkeypatch)
        backend.exit_status = -9
        backend.loaded = False
        backend.release.set()
        backend.allow_stop.set()
        with pytest.raises(worker.PDFContainmentError, match="worker_cleanup_unverified"):
            await _parse()
        assert json.loads(gate.read_text())["unit"] == backend.units[0]
        assert not backend.stop_entered.is_set()
    asyncio.run(run())


def test_l13_new_process_cannot_forget_same_boot_record(gate):
    unit = "researchpilot-pdf-" + "a" * 32 + ".service"
    previous = ownership.Execution(unit)
    previous.close()  # Model interpreter exit during unresolved ownership.
    check = """
import sys
from pathlib import Path
from researchpilot import _pdf_worker_ownership as owner
owner.state_directory = lambda: Path(sys.argv[1])
try:
    owner.Execution("researchpilot-pdf-" + "b" * 32 + ".service")
except owner.PDFContainmentError as error:
    assert str(error) == "worker_cleanup_unverified"
else:
    raise AssertionError("unresolved identity lost across process restart")
"""
    subprocess.run([sys.executable, "-c", check, str(gate.parent)], check=True, timeout=5)
    assert json.loads(gate.read_text())["unit"] == unit


def test_l10_verified_boot_change_allows_new_identity(gate, monkeypatch):
    first = ownership.Execution("researchpilot-pdf-" + "a" * 32 + ".service")
    first.close()
    saved = gate.read_bytes()
    previous_boot = json.loads(saved)["boot"]
    monkeypatch.setattr(ownership, "_boot_id", lambda: ("a" if previous_boot[0] != "a" else "b") + previous_boot[1:])
    with pytest.raises(worker.PDFContainmentError, match="worker_cleanup_unverified"):
        ownership.Execution("researchpilot-pdf-" + "b" * 32 + ".service")
    assert gate.read_bytes() == saved


def test_i01_i02_trusted_helper_reads_once_and_hashes_same_bytes(tmp_path, monkeypatch):
    import io

    observed = []
    fixture = tmp_path / "fixture.pdf"
    fixture.write_bytes(DATA)
    read = _pdf_input._read_pdf
    request = io.BytesIO(json.dumps([str(tmp_path), fixture.name, len(DATA), HASH]).encode())
    result = io.BytesIO()
    from types import SimpleNamespace

    def once(*args):
        observed.append(args)
        return read(*args)

    monkeypatch.setattr(_pdf_input, "_read_pdf", once)
    monkeypatch.setattr(_pdf_input, "_check_policy", lambda _unit: None)
    monkeypatch.setattr(_pdf_input.signal, "setitimer", lambda *_args: None)
    monkeypatch.setattr(_pdf_input, "sys", SimpleNamespace(
        stdin=SimpleNamespace(buffer=request), stdout=SimpleNamespace(buffer=result),
    ))
    _pdf_input.main("fixture", str(monotonic() + 3))
    assert observed == [(tmp_path, fixture.name, len(DATA))]
    assert result.getvalue() == b"D" + bytes.fromhex(HASH) + DATA


@pytest.mark.parametrize("outcome", ["timeout", "cancel", "repeat"])
def test_i04_i05_i06_input_cancellation_never_starts_parser(gate, monkeypatch, tmp_path, outcome):
    async def run():
        backend = _backend(monkeypatch)
        backend.release.set()
        task = asyncio.create_task(worker.parse_isolated_pdf(
            tmp_path, "fictional.pdf", PDFLimits(seconds=0.5), expected_sha256=HASH,
        ))
        await _event(backend.requested)
        if outcome != "timeout":
            task.cancel()
        await _event(backend.stop_entered)
        if outcome == "repeat":
            task.cancel()
        backend.allow_stop.set()
        expected = asyncio.CancelledError if outcome != "timeout" else PDFError
        with pytest.raises(expected):
            await task
        assert len(backend.units) == 1 and not gate.exists()
    asyncio.run(run())


def test_i09_i11_acquisition_uses_the_same_cross_process_gate(gate, monkeypatch, tmp_path):
    async def run():
        backend = _backend(monkeypatch)
        task = asyncio.create_task(worker._acquire(tmp_path, "fixture.pdf", len(DATA), HASH, monotonic() + 0.3))
        await _event(backend.requested)
        with pytest.raises(worker.PDFContainmentError, match="worker_ownership_busy"):
            await worker._acquire(tmp_path, "other.pdf", len(DATA), HASH, monotonic() + 1)
        with pytest.raises(worker.PDFContainmentError, match="worker_cleanup_unverified"):
            await task
        assert len(backend.units) == 1 and gate.exists()
        (reclamation,) = worker._OWNED_RECLAMATIONS
        backend.release.set()
        backend.allow_stop.set()
        await reclamation
        assert not gate.exists()
    asyncio.run(run())


def test_i12_acquisition_and_parser_share_absolute_deadline(tmp_path, monkeypatch):
    deadlines = []

    async def acquire(_directory, _name, _size, _hash, deadline):
        deadlines.append(deadline)
        return DATA

    async def parse(data, digest, _limits, deadline):
        assert data is DATA and digest == HASH
        deadlines.append(deadline)
        return json.dumps([1, HASH, "24.02", 1, [[1, "fictional"]]]).encode()

    monkeypatch.setattr(worker, "_acquire", acquire)
    monkeypatch.setattr(worker, "_run_worker", parse)
    absolute = monotonic() + 4
    result = asyncio.run(worker.parse_isolated_pdf(tmp_path, "fixture.pdf", expected_sha256=HASH, deadline=absolute))
    assert deadlines == [absolute, absolute] and result.pdf_sha256 == HASH


@pytest.mark.parametrize(("mode", "reason"), [
    ("oversize", "pdf_size_limit"), ("symlink", "inaccessible_pdf"), ("fifo", "invalid_file_type"),
])
def test_i07_i08_acquisition_file_boundary(tmp_path, mode, reason):
    from researchpilot.full_text import _read_pdf

    fixture = tmp_path / "fictional.pdf"
    if mode == "oversize":
        with fixture.open("wb") as stream:
            stream.truncate(10 * 1024 * 1024 + 1)
    elif mode == "symlink":
        target = tmp_path / "other.pdf"
        target.write_bytes(DATA)
        fixture.symlink_to(target)
    else:
        os.mkfifo(fixture)
    with pytest.raises(PDFError, match=reason):
        _read_pdf(tmp_path, fixture.name, 10 * 1024 * 1024)
