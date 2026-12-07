"""Trusted host input acquisition. This subprocess never interprets PDF content."""

import json
import os
import resource
import signal
import sys
from pathlib import Path
from time import monotonic

if __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from researchpilot.full_text import PDFError, PDFLimits, _pdf_identity, _read_pdf  # noqa: E402

from researchpilot.pdf_worker import INPUT_MEMORY, INPUT_REQUEST_LIMIT  # noqa: E402


def _check_policy(unit: str) -> None:
    membership = Path("/proc/self/cgroup").read_text().strip()
    if not membership.startswith("0::/") or membership.rsplit("/", 1)[-1] != unit:
        raise RuntimeError("input isolation unavailable")
    group = Path("/sys/fs/cgroup") / membership.removeprefix("0::/")
    expected_limits = {
        "memory.max": str(INPUT_MEMORY), "memory.swap.max": "0", "pids.max": "1", "cpu.max": "100000 100000",
    }
    for name, expected in expected_limits.items():
        if (group / name).read_text().strip() != expected:
            raise RuntimeError("input isolation unavailable")
    if (resource.getrlimit(resource.RLIMIT_AS) != (INPUT_MEMORY, INPUT_MEMORY)
            or resource.getrlimit(resource.RLIMIT_NOFILE) != (32, 32)):
        raise RuntimeError("input isolation unavailable")


def main(unit: str, until: str) -> None:
    deadline = float(until)
    try:
        if monotonic() >= deadline:
            raise PDFError("parse_timeout")
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.setitimer(signal.ITIMER_REAL, max(0.000001, deadline - monotonic()))
        _check_policy(unit)
        request = sys.stdin.buffer.read(INPUT_REQUEST_LIMIT + 1)
        if len(request) > INPUT_REQUEST_LIMIT:
            raise PDFError("invalid_path")
        directory, filename, size, expected = json.loads(request)
        data = _read_pdf(Path(directory), filename, PDFLimits(bytes=size).bytes)
        digest = _pdf_identity(data, expected)
        if monotonic() >= deadline:
            raise PDFError("parse_timeout")
    except PDFError as err:
        sys.stdout.buffer.write(b"E" + str(err).encode("ascii"))
    else:
        sys.stdout.buffer.write(b"D" + bytes.fromhex(digest))
        sys.stdout.buffer.write(data)


if __name__ == "__main__":
    if os.getuid() == 0:
        sys.exit(1)
    main(*sys.argv[1:])
