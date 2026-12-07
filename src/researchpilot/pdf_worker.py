"""Host protocol and one-shot user-systemd Linux PDF worker lifecycle."""

import asyncio
import json
import os
import re
import struct
import sys
from contextlib import suppress
from pathlib import Path
from time import monotonic
from uuid import uuid4

from ._pdf_worker_ownership import Execution, PDFContainmentError
from .full_text import MAX_CHARS, PDFError, PDFLimits, PDFPage, ParsedPDF, _pdf_identity, page_text_sha256

VERSION = 1
HEADER = struct.Struct("!BIIIQ32s")
MAX_RESULT = 6 * MAX_CHARS + 4096
MEMORY = 512 * 1024 * 1024
TASKS = 8
TEMP_BYTES = 16 * 1024 * 1024
STOP_SECONDS = 1
CLEANUP_SECONDS = 3
SYSTEMD_RUN = "/usr/bin/systemd-run"
SYSTEMCTL = "/usr/bin/systemctl"
_CGROUP_FILESYSTEM = Path("/sys/fs/cgroup")
PYTHON = "/usr/bin/python3.12"
BOOTSTRAP = Path(__file__).with_name("_pdf_worker_bootstrap.py").resolve()
WORKER_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TMPDIR": "/tmp", "PYTHONCOERCECLOCALE": "0"}


INPUT_HELPER = BOOTSTRAP.with_name("_pdf_input.py")
INPUT_MEMORY = 64 * 1024 * 1024
INPUT_REQUEST_LIMIT = 32768
_INPUT_ERRORS = frozenset({
    b"invalid_path", b"invalid_directory", b"inaccessible_pdf", b"invalid_file_type",
    b"pdf_size_limit", b"invalid_pdf_header", b"pdf_identity_mismatch", b"parse_timeout",
})
_OWNED_RECLAMATIONS: set[asyncio.Task] = set()


def _control_env() -> dict[str, str]:
    runtime = f"/run/user/{os.getuid()}"
    return {
        "PATH": "/usr/bin:/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
    }


def _decode_result(raw: bytes, digest: str, limits: PDFLimits) -> ParsedPDF:
    try:
        if len(raw) > MAX_RESULT:
            raise ValueError
        version, identity, parser, count, rows = json.loads(raw.decode("utf-8"))
        if (
            type(version) is not int or version != VERSION or identity != digest
            or not isinstance(parser, str) or not re.fullmatch(r"[0-9][0-9.]{0,31}", parser)
            or type(rows) is not list or type(count) is not int or not 1 <= count <= limits.pages
            or count != len(rows)
        ):
            raise ValueError
        pages = []
        length = 0
        for number, row in enumerate(rows, 1):
            if (
                type(row) is not list or len(row) != 2 or type(row[0]) is not int or row[0] != number
                or type(row[1]) is not str or "\f" in row[1] or "\r" in row[1]
            ):
                raise ValueError
            length += len(row[1])
            if length > limits.characters:
                raise ValueError
            pages.append(PDFPage(number, row[1]))
        return ParsedPDF(digest, page_text_sha256(pages), parser, tuple(pages))
    except (ValueError, TypeError, RecursionError):
        raise PDFError("invalid_worker_result") from None


def _unit_args(unit: str, active_until: float, memory: int, tasks: int) -> list[str]:
    runtime = active_until - monotonic()
    if runtime <= 0:
        raise PDFError("parse_timeout")
    return [
        SYSTEMD_RUN, "--user", "--quiet", "--service-type=exec", "--pipe", "--wait",
        f"--unit={unit}", "-p", f"RuntimeDirectory={unit.removesuffix('.service')}",
        "-p", "RuntimeDirectoryMode=0700", "-p", "WorkingDirectory=/",
        "-p", "UnsetEnvironment=OPENAI_API_KEY OPENALEX_API_KEY LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT",
        "-p", f"MemoryMax={memory}", "-p", "MemorySwapMax=0", "-p", f"LimitAS={memory}", "-p", "LimitCORE=0",
        "-p", f"TasksMax={tasks}", "-p", "CPUQuota=100%", "-p", "CPUQuotaPeriodSec=100ms",
        "-p", "NoNewPrivileges=yes", "-p", "OOMPolicy=kill", "-p", "KillMode=control-group",
        "-p", f"TimeoutStopSec={STOP_SECONDS}s", "-p", f"RuntimeMaxSec={runtime:.6f}s",
    ]


def _launch_args(unit: str, active_until: float, probe: str = "") -> list[str]:
    return [
        *_unit_args(unit, active_until, MEMORY, TASKS),
        "/usr/bin/env", "-i", *(f"{name}={value}" for name, value in WORKER_ENV.items()),
        PYTHON, "-I", "-S", "-B", str(BOOTSTRAP), unit, str(os.getuid()), str(os.getgid()), str(active_until), probe,
    ]


def _input_args(unit: str, until: float) -> list[str]:
    return [
        *_unit_args(unit, until, INPUT_MEMORY, 1), "-p", "LimitNOFILE=32",
        "/usr/bin/env", "-i", "LC_ALL=C",
        PYTHON, "-I", "-S", "-B", str(INPUT_HELPER), unit, str(until),
    ]


async def _capture(reader: asyncio.StreamReader, limit: int) -> bytes:
    raw = bytearray()
    while chunk := await reader.read(min(65536, limit + 1 - len(raw))):
        raw.extend(chunk)
        if len(raw) > limit:
            raise PDFError("worker_output_limit")
    return bytes(raw)


async def _transmit(writer: asyncio.StreamWriter, header: bytes, data: bytes) -> None:
    try:
        writer.write(header)
        for offset in range(0, len(data), 65536):
            writer.write(data[offset:offset + 65536])
            await writer.drain()
    except (BrokenPipeError, ConnectionResetError):
        # Early worker exit is checked using the service result.
        pass
    finally:
        writer.close()


async def _manager(*args: str) -> tuple[int, bytes]:
    import pwd

    name = pwd.getpwuid(os.getuid()).pw_name
    process = await asyncio.create_subprocess_exec(
        SYSTEMCTL, "--user", f"--machine={name}@.host", *args,
        env=_control_env(), stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output = await _capture(process.stdout, 2048)
        return await process.wait(), output
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def _discard(reader: asyncio.StreamReader) -> None:
    while await reader.read(65536):
        pass


async def _unit_state(unit: str) -> tuple[bytes, bytes, bytes]:
    code, raw = await _manager("show", "--property=ActiveState,ControlGroup,Job", unit)
    fields = dict(line.split(b"=", 1) for line in raw.splitlines() if b"=" in line)
    if code or len(raw.splitlines()) != 3 or fields.keys() != {b"ActiveState", b"ControlGroup", b"Job"}:
        raise PDFContainmentError("worker_cleanup_unverified")
    return fields[b"ActiveState"], fields[b"ControlGroup"], fields[b"Job"]


async def _terminal_unit(execution: Execution, process: asyncio.subprocess.Process) -> None:
    unit = execution.unit
    root = Path(_control_env()["XDG_RUNTIME_DIR"]) / unit.removesuffix(".service")
    # Await acknowledgment of the unique start or successful --wait completion.
    while process.returncode != 0:
        code, load = await _manager("show", "--property=LoadState", unit)
        if code or load.strip() not in (b"LoadState=loaded", b"LoadState=not-found"):
            raise PDFContainmentError("worker_cleanup_unverified")
        if load.strip() == b"LoadState=loaded":
            break
        await asyncio.sleep(0.025)

    _, initial_group, _ = await _unit_state(unit)
    stopped, _ = await _manager("stop", unit)
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
    # The asyncio child watcher reaps the client before setting returncode.
    # Process.wait may additionally wait for the unit's inherited pipes.
    while process.returncode is None:
        await asyncio.sleep(0.02)

    final_stop, _ = await _manager("stop", unit)
    await process.wait()
    state, final_group, job = await _unit_state(unit)
    if final_stop:
        # An absent unit can make stop fail after an earlier successful manager
        # barrier or a successful --wait client. Require both absence and proof.
        code, load = await _manager("show", "--property=LoadState", unit)
        if code or load.strip() != b"LoadState=not-found" or (stopped and process.returncode != 0):
            raise PDFContainmentError("worker_cleanup_unverified")
    if state == b"failed" and not final_group and not job:
        reset, _ = await _manager("reset-failed", unit)
        if reset:
            raise PDFContainmentError("worker_cleanup_unverified")
        state, final_group, job = await _unit_state(unit)
    if state != b"inactive" or final_group or job or os.path.lexists(root):
        raise PDFContainmentError("worker_cleanup_unverified")
    if initial_group:
        group = Path(os.fsdecode(initial_group))
        if not group.is_absolute() or ".." in group.parts or group.name != unit:
            raise PDFContainmentError("worker_cleanup_unverified")
        try:
            (_CGROUP_FILESYSTEM / group.relative_to("/")).stat()
        except FileNotFoundError:
            pass
        else:
            raise PDFContainmentError("worker_cleanup_unverified")


async def _reclaim(execution: Execution, launcher: asyncio.Task, tasks: list[asyncio.Task]) -> None:
    try:
        await asyncio.gather(*tasks, return_exceptions=True)
        # This wait can outlive the caller. The lease and durable record remain owned.
        process = await asyncio.shield(launcher)
        process.stdin.close()
        async with asyncio.timeout(CLEANUP_SECONDS):
            async with asyncio.TaskGroup() as drain:
                drain.create_task(_discard(process.stdout))
                drain.create_task(_discard(process.stderr))
                try:
                    await _terminal_unit(execution, process)
                finally:
                    if process.returncode is None:
                        with suppress(ProcessLookupError):
                            process.kill()
        execution.settle()
    except (TimeoutError, OSError, ExceptionGroup):
        raise PDFContainmentError("worker_cleanup_unverified") from None
    finally:
        execution.close()


def _finished_reclamation(task: asyncio.Task) -> None:
    _OWNED_RECLAMATIONS.discard(task)
    if not task.cancelled():
        task.exception()


async def _finish(execution: Execution, launcher: asyncio.Task, tasks: list[asyncio.Task], deadline: float) -> None:
    for task in tasks:
        task.cancel()
    cleanup = asyncio.create_task(_reclaim(execution, launcher, tasks))
    _OWNED_RECLAMATIONS.add(cleanup)
    cleanup.add_done_callback(_finished_reclamation)
    cancellation = None
    while not cleanup.done():
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise PDFContainmentError("worker_cleanup_unverified")
        try:
            await asyncio.wait({cleanup}, timeout=remaining)
        except asyncio.CancelledError as exc:
            cancellation = exc
    cleanup.result()
    if cancellation is not None:
        raise cancellation


async def _wait_for_success(process: asyncio.subprocess.Process) -> None:
    # asyncio's wait may also wait for pipe EOF. A unit can keep those pipes
    # open after its systemd-run client dies, so check the exit independently.
    while process.returncode is None:
        await asyncio.sleep(0.02)
    if process.returncode != 0:
        raise PDFError("worker_failed")


async def _execute(
    unit: str, command: list[str], deadline: float, output_limit: int, header: bytes = b"", data: bytes = b"",
) -> bytes:
    active_until = deadline - CLEANUP_SECONDS
    try:
        execution = Execution(unit)
    except (OSError, ValueError):
        raise PDFContainmentError("worker_ownership_unavailable") from None
    try:
        async with asyncio.timeout_at(active_until):
            code, _ = await _manager("show", "--property=Version")
        if code:
            raise PDFError("worker_isolation_unavailable")
        if monotonic() >= active_until:
            raise PDFError("parse_timeout")
    except BaseException as exc:
        try:
            execution.settle()
        finally:
            execution.close()
        if isinstance(exc, TimeoutError):
            raise PDFError("parse_timeout") from None
        if isinstance(exc, OSError):
            raise PDFError("worker_isolation_unavailable") from None
        raise
    launcher = asyncio.create_task(asyncio.create_subprocess_exec(
        *command, env=_control_env(), close_fds=True, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    ))
    tasks = []
    try:
        async with asyncio.timeout_at(active_until):
            process = await asyncio.shield(launcher)
            tasks = [
                asyncio.create_task(_transmit(process.stdin, header, data)),
                asyncio.create_task(_capture(process.stdout, output_limit)),
                asyncio.create_task(_capture(process.stderr, 8192)),
                asyncio.create_task(_wait_for_success(process)),
            ]
            _, result, _, _ = await asyncio.gather(*tasks)
    except TimeoutError:
        raise PDFError("parse_timeout") from None
    except OSError:
        raise PDFError("worker_isolation_unavailable") from None
    finally:
        await _finish(execution, launcher, tasks, deadline)
    return result


def _new_unit() -> str:
    if sys.platform != "linux" or os.uname().machine != "x86_64" or os.getuid() == 0:
        raise PDFError("worker_isolation_unavailable")
    return f"researchpilot-pdf-{uuid4().hex}.service"


async def _run_worker(data: bytes, digest: str, limits: PDFLimits, deadline: float, *, probe: str = "") -> bytes:
    active_until = deadline - CLEANUP_SECONDS
    unit = _new_unit()
    command = _launch_args(unit, active_until, probe)
    header = HEADER.pack(VERSION, len(data), limits.pages, limits.characters,
                         int(active_until * 1_000_000_000), bytes.fromhex(digest))
    return await _execute(unit, command, deadline, MAX_RESULT, header, data)


async def _acquire(directory: Path, filename: str, size: int, expected: str, deadline: float) -> bytes:
    unit = _new_unit()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise PDFError("pdf_identity_mismatch")
    request = json.dumps([str(directory), filename, size, expected]).encode("ascii")
    if len(request) > INPUT_REQUEST_LIMIT:
        raise PDFError("invalid_path")
    command = _input_args(unit, deadline - CLEANUP_SECONDS)
    result = await _execute(unit, command, deadline, size + 33, request)
    if result[:1] == b"E" and result[1:] in _INPUT_ERRORS:
        raise PDFError(result[1:].decode("ascii"))
    if (
        result[:1] != b"D" or len(result) <= 33 or result[1:33].hex() != expected
        or result[33:38] != b"%PDF-"
    ):
        raise PDFError("invalid_worker_input")
    return result[33:]


async def parse_isolated_pdf(
    directory: Path, filename: str, limits: PDFLimits = PDFLimits(), *, expected_sha256: str,
    deadline: float | None = None,
) -> ParsedPDF:
    """Read the approved bytes once and admit only a complete, bounded worker result."""
    latest = monotonic() + limits.seconds
    deadline = latest if deadline is None else min(latest, deadline)
    data = await _acquire(directory, filename, limits.bytes, expected_sha256, deadline)
    digest = _pdf_identity(data, expected_sha256)
    result = _decode_result(await _run_worker(data, digest, limits, deadline), digest, limits)
    if monotonic() >= deadline:
        raise PDFError("parse_timeout")
    return result
