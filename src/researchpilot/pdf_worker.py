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

from .full_text import MAX_CHARS, PDFError, PDFLimits, PDFPage, ParsedPDF, _pdf_identity, _read_pdf, page_text_sha256
from .local_work import local_work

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
PYTHON = "/usr/bin/python3.12"
BOOTSTRAP = Path(__file__).with_name("_pdf_worker_bootstrap.py").resolve()
WORKER_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TMPDIR": "/tmp", "PYTHONCOERCECLOCALE": "0"}


class PDFContainmentError(RuntimeError):
    """The host could not confirm that the worker's containment unit was reclaimed."""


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


def _launch_args(unit: str, active_until: float, probe: str = "") -> list[str]:
    runtime = active_until - monotonic()
    if runtime <= 0:
        raise PDFError("parse_timeout")
    return [
        SYSTEMD_RUN, "--user", "--quiet", "--service-type=exec", "--pipe", "--wait", "--collect",
        f"--unit={unit}", "-p", f"RuntimeDirectory={unit.removesuffix('.service')}",
        "-p", "RuntimeDirectoryMode=0700", "-p", "WorkingDirectory=/",
        "-p", "UnsetEnvironment=OPENAI_API_KEY OPENALEX_API_KEY LD_PRELOAD LD_LIBRARY_PATH LD_AUDIT",
        "-p", f"MemoryMax={MEMORY}", "-p", "MemorySwapMax=0",
        "-p", f"LimitAS={MEMORY}", "-p", "LimitCORE=0",
        "-p", f"TasksMax={TASKS}", "-p", "CPUQuota=100%", "-p", "CPUQuotaPeriodSec=100ms",
        "-p", "NoNewPrivileges=yes", "-p", "OOMPolicy=kill", "-p", "KillMode=control-group",
        "-p", f"TimeoutStopSec={STOP_SECONDS}s",
        "-p", f"RuntimeMaxSec={runtime:.6f}s",
        "/usr/bin/env", "-i", *(f"{name}={value}" for name, value in WORKER_ENV.items()),
        PYTHON, "-I", "-S", "-B", str(BOOTSTRAP), unit, str(os.getuid()), str(os.getgid()), str(active_until), probe,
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


async def _reclaim(unit: str, launcher: asyncio.Task, tasks: list[asyncio.Task], deadline: float) -> None:
    async with asyncio.timeout_at(deadline):
        await asyncio.gather(*tasks, return_exceptions=True)
        process = await asyncio.shield(launcher)
        if process.stdin is not None:
            process.stdin.close()
        try:
            # Stop even when systemd-run has exited. The manager owns the unit independently of its client.
            await _manager("stop", unit)
            code, state = await _manager("show", "--property=ActiveState,ControlGroup", unit)
            root = Path(_control_env()["XDG_RUNTIME_DIR"]) / unit.removesuffix(".service")
            if code or set(state.splitlines()) != {b"ActiveState=inactive", b"ControlGroup="} or root.exists():
                raise PDFContainmentError("worker_cleanup_unverified")
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
            # The readers may be paused after an overflow. Drain the finite pipe tail after stopping.
            await asyncio.gather(_discard(process.stdout), _discard(process.stderr), process.wait())


async def _wait_for_success(process: asyncio.subprocess.Process) -> None:
    # asyncio's wait may also wait for pipe EOF. A unit can keep those pipes
    # open after its systemd-run client dies, so check the exit independently.
    while process.returncode is None:
        await asyncio.sleep(0.02)
    if process.returncode != 0:
        raise PDFError("worker_failed")


async def _run_worker(data: bytes, digest: str, limits: PDFLimits, deadline: float, *, probe: str = "") -> bytes:
    if sys.platform != "linux" or os.uname().machine != "x86_64" or os.getuid() == 0:
        raise PDFError("worker_isolation_unavailable")
    active_until = deadline - CLEANUP_SECONDS
    unit = f"researchpilot-pdf-{uuid4().hex}.service"
    command = _launch_args(unit, active_until, probe)
    header = HEADER.pack(VERSION, len(data), limits.pages, limits.characters,
                         int(active_until * 1_000_000_000), bytes.fromhex(digest))
    try:
        async with asyncio.timeout_at(active_until):
            code, _ = await _manager("show", "--property=Version")
        if code:
            raise PDFError("worker_isolation_unavailable")
    except OSError:
        raise PDFError("worker_isolation_unavailable") from None
    except TimeoutError:
        raise PDFError("parse_timeout") from None
    launcher = asyncio.create_task(asyncio.create_subprocess_exec(
        *command, env=_control_env(), close_fds=True, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    ))
    tasks = []
    cancellation = None
    try:
        async with asyncio.timeout_at(active_until):
            process = await asyncio.shield(launcher)
            tasks = [
                asyncio.create_task(_transmit(process.stdin, header, data)),
                asyncio.create_task(_capture(process.stdout, MAX_RESULT)),
                asyncio.create_task(_capture(process.stderr, 8192)),
                asyncio.create_task(_wait_for_success(process)),
            ]
            _, result, _, _ = await asyncio.gather(*tasks)
    except TimeoutError:
        raise PDFError("parse_timeout") from None
    except OSError:
        raise PDFError("worker_isolation_unavailable") from None
    finally:
        for task in tasks:
            task.cancel()
        cleanup = asyncio.create_task(_reclaim(unit, launcher, tasks, deadline))
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as exc:
                cancellation = exc
            except (OSError, TimeoutError):
                break
        try:
            cleanup.result()
        except OSError:
            if not launcher.done() or not isinstance(launcher.exception(), OSError):
                raise PDFContainmentError("worker_cleanup_unverified") from None
        except TimeoutError:
            raise PDFContainmentError("worker_cleanup_unverified") from None
        if cancellation is not None:
            raise cancellation
    return result


async def parse_isolated_pdf(
    directory: Path, filename: str, limits: PDFLimits = PDFLimits(), *, expected_sha256: str,
    deadline: float | None = None,
) -> ParsedPDF:
    """Read the approved bytes once and admit only a complete, bounded worker result."""
    latest = monotonic() + limits.seconds
    deadline = latest if deadline is None else min(latest, deadline)
    data = await local_work(_read_pdf, directory, filename, limits.bytes)
    digest = _pdf_identity(data, expected_sha256)
    result = _decode_result(await _run_worker(data, digest, limits, deadline), digest, limits)
    if monotonic() >= deadline:
        raise PDFError("parse_timeout")
    return result
