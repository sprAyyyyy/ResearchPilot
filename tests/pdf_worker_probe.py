"""Harmless confinement probes loaded only for explicit local worker verification."""

import errno
import json
import mmap
import os
import socket
import sys
from pathlib import Path
from time import monotonic, sleep


def _errno(operation) -> int:
    try:
        operation()
    except OSError as exc:
        return exc.errno
    return 0


def _connect(family: int, address, kind: int) -> int:
    with socket.socket(family, kind) as sock:
        sock.settimeout(0.3)
        return _errno(lambda: sock.connect(address))


def _view(data: bytes) -> dict:
    args = json.loads(data)
    exe = Path("/usr/bin/pdftotext")
    lib = next(Path("/lib/x86_64-linux-gnu").glob("libpoppler.so.*"))
    temp = Path("/tmp/probe")
    with temp.open("wb") as handle:
        allocation = _errno(lambda: os.posix_fallocate(handle.fileno(), 0, 17 * 1024 * 1024))
    return {
        "sentinel": Path(args["sentinel"]).exists(),
        "root": os.getcwd(), "pid": os.getpid(),
        "runtime_readonly": all(os.statvfs(path).f_flag & os.ST_RDONLY for path in (exe, lib)),
        "exe_write": _errno(lambda: os.close(os.open(exe, os.O_WRONLY))),
        "lib_write": _errno(lambda: os.close(os.open(lib, os.O_WRONLY))),
        "temp": os.statvfs("/tmp").f_blocks * os.statvfs("/tmp").f_frsize,
        "temp_overflow": allocation, "secret": "RESEARCHPILOT_SYNTHETIC_SECRET" in os.environ,
        "fd": _errno(lambda: os.fstat(args["fd"])),
        "socket_fd": _errno(lambda: os.fstat(args["socket_fd"])),
        "unix_path": _connect(socket.AF_UNIX, args["socket_path"], socket.SOCK_STREAM),
        "unix_abstract": _connect(socket.AF_UNIX, "\0" + args["socket_abstract"], socket.SOCK_STREAM),
        # UDP connect performs a routing lookup and sends no packets.
        "ipv4": _connect(socket.AF_INET, ("192.0.2.1", 1), socket.SOCK_DGRAM),
        "ipv6": _connect(socket.AF_INET6, ("2001:db8::1", 1), socket.SOCK_DGRAM),
    }


def _detached() -> None:
    reader, writer = os.pipe()
    if os.fork() == 0:
        os.close(reader)
        os.setsid()
        os.write(writer, b"1")
        os.close(writer)
        sleep(25)
        os._exit(0)
    os.close(writer)
    assert os.read(reader, 1) == b"1"
    os.close(reader)
    print("detached", flush=True)


def _spawn_until_limited() -> None:
    for i in range(9):
        try:
            child = os.fork()
        except OSError as exc:
            assert exc.errno == errno.EAGAIN
            print(i, flush=True)
            return
        if child == 0:
            sleep(25)
            os._exit(0)
    raise AssertionError("worker task limit was not enforced")


def _allocate(size: int) -> mmap.mmap:
    # Touch every page to charge physical memory to the unit.
    area = mmap.mmap(-1, size)
    for address in range(0, size, 4096):
        area[address] = 1
    return area


def _exhaust_memory() -> None:
    reader, writer = os.pipe()
    if os.fork() == 0:
        os.close(reader)
        with _allocate(300 * 1024 * 1024):
            os.write(writer, b"1")
            os.close(writer)
            sleep(20)
        os._exit(0)
    os.close(writer)
    assert os.read(reader, 1) == b"1"
    os.close(reader)
    print("resident", flush=True)
    sleep(0.4)
    with _allocate(300 * 1024 * 1024):
        sleep(20)


def _burn_cpu() -> None:
    for _ in range(3):
        if os.fork() == 0:
            end = monotonic() + 0.75
            while monotonic() < end:
                pass
            os._exit(0)
    for _ in range(3):
        os.wait()
    print("burned", flush=True)


def run(probe: str, data: bytes) -> None:
    if probe == "view":
        print(json.dumps(_view(data)))
    elif probe == "tasks":
        _spawn_until_limited()
    elif probe == "memory":
        _exhaust_memory()
    elif probe == "cpu":
        print("burning", flush=True)
        _burn_cpu()
    elif probe == "malformed":
        _detached()
        sleep(0.4)
        sys.stdout.buffer.write(b'[1, "truncated"')
    elif probe == "overflow":
        _detached()
        sleep(0.4)
        sys.stdout.buffer.write(b"x" * (700 * 1024))
    elif probe == "failed":
        _detached()
        sleep(0.4)
        sys.stdout.buffer.write(b'[1, "incomplete"')
        sys.stdout.buffer.flush()
        os._exit(17)
    elif probe in ("detached-normal", "detached-wait"):
        _detached()
        sleep(0.6 if probe == "detached-normal" else 25)
    else:
        raise ValueError("Unknown probe")
