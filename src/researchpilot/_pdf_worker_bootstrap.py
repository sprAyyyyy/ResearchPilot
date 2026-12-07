"""Trusted setup for the Linux PDF worker. No document bytes are read before confinement."""

import ctypes as C
import importlib.util
import json
import os
import re
import resource
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from researchpilot.full_text import (  # noqa: E402
    MAX_BYTES, PDFLimits, _extract_pdf, _pdf_identity, _PDFINFO, _PDFTOTEXT, _PRLIMIT,
)
from researchpilot.pdf_worker import HEADER, MAX_RESULT, MEMORY, PYTHON, TASKS, TEMP_BYTES, VERSION, WORKER_ENV  # noqa: E402

_NAMESPACES = ("user", "mnt", "pid", "ipc", "net")
_PROGRAMS = (_PDFINFO, _PDFTOTEXT, _PRLIMIT)
_LIBC = C.CDLL(None, use_errno=True)
_MOUNT_RO, _NOSUID, _NODEV, _NOEXEC, _REMOUNT, _BIND = 1, 2, 4, 8, 32, 4096
_LIBC.mount.argtypes = (C.c_char_p, C.c_char_p, C.c_char_p, C.c_ulong, C.c_char_p)
_LIBC.prctl.argtypes = (C.c_int, C.c_ulong, C.c_ulong, C.c_ulong, C.c_ulong)


class _CapHeader(C.Structure):
    _fields_ = [("version", C.c_uint32), ("pid", C.c_int)]


class _CapData(C.Structure):
    _fields_ = [("effective", C.c_uint32), ("permitted", C.c_uint32), ("inheritable", C.c_uint32)]


class _Comparison(C.Structure):
    _fields_ = [("arg", C.c_uint), ("op", C.c_int), ("mask", C.c_uint64), ("value", C.c_uint64)]


def _require(condition: bool) -> None:
    if not condition:
        raise RuntimeError("isolation invariant failed")


def _prctl(op: int, value: int = 0) -> int:
    result = _LIBC.prctl(op, value, 0, 0, 0)
    if result < 0:
        raise OSError(C.get_errno(), "prctl")
    return result


def _mount(source: str | None, path: Path, flags: int, fs: bytes | None = None, options: bytes | None = None) -> None:
    if _LIBC.mount(None if source is None else os.fsencode(source), os.fsencode(path), fs, flags, options):
        raise OSError(C.get_errno(), "mount")


def _readonly(path: Path) -> bool:
    return bool(os.statvfs(path).f_flag & os.ST_RDONLY)


def _namespaces() -> list[str]:
    return [os.readlink(f"/proc/self/ns/{kind}") for kind in _NAMESPACES]


def _check_cgroup(unit: str) -> None:
    text = Path("/proc/self/cgroup").read_text()
    path = Path("/sys/fs/cgroup") / text.removeprefix("0::/").strip()
    _require(text.startswith("0::/") and path.name == unit)
    expected = {
        "memory.max": str(MEMORY), "memory.swap.max": "0", "memory.oom.group": "1",
        "cpu.max": "100000 100000", "cpu.max.burst": "0", "pids.max": str(TASKS),
    }
    for field, value in expected.items():
        _require((path / field).read_text().strip() == value)


def _libraries(deadline: float) -> set[str]:
    files = set()
    for program in _PROGRAMS:
        listing = subprocess.check_output(
            ["/usr/bin/ldd", program], env=WORKER_ENV, timeout=max(0, deadline - monotonic()),
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).decode("ascii")
        for row in listing.splitlines():
            if row.strip().startswith("linux-vdso.so.1 "):
                continue
            match = re.fullmatch(r"\s*(?:\S+ => )?(/(?:usr/)?lib(?:64)?/[\w./+-]+) \(0x[0-9a-f]+\)", row)
            _require(match is not None)
            source = Path(match[1])
            _require(source.resolve(strict=True).is_relative_to("/usr/lib") and source.is_file())
            files.add(str(source))
    _require(0 < len(files) <= 128)
    return files


def _root(root: Path, libraries: set[str]) -> None:
    _mount("tmpfs", root, _NOSUID | _NODEV, b"tmpfs", b"size=1048576,nr_inodes=1024,mode=0755")
    for name in sorted({*_PROGRAMS, *libraries}):
        target = root / name.removeprefix("/")
        target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        target.touch(exist_ok=False)
        _mount(name, target, _BIND)
        _mount(None, target, _BIND | _REMOUNT | _MOUNT_RO | _NOSUID | _NODEV)
        _require(_readonly(target))
    cmaps = Path("/usr/share/poppler")
    if cmaps.is_dir():
        target = root / cmaps.relative_to("/")
        target.mkdir(mode=0o755, parents=True)
        _mount(str(cmaps), target, _BIND)
        _mount(None, target, _BIND | _REMOUNT | _MOUNT_RO | _NOSUID | _NODEV | _NOEXEC)
        _require(_readonly(target))
    tmp = root / "tmp"
    tmp.mkdir(mode=0o700)
    _mount("tmpfs", tmp, _NOSUID | _NODEV | _NOEXEC, b"tmpfs", f"size={TEMP_BYTES},nr_inodes=256,mode=0700".encode())
    _mount("tmpfs", root, _REMOUNT | _MOUNT_RO | _NOSUID | _NODEV, b"tmpfs")
    capacity = os.statvfs(tmp)
    _require(_readonly(root) and capacity.f_blocks * capacity.f_frsize == TEMP_BYTES and capacity.f_files == 256)


def _filter_syscalls() -> None:
    # Keep ordinary fork/exec available for Poppler. Force glibc's clone3 fallback so
    # clone flags are visible to the filter. Existing namespaces remain locked.
    import errno

    lib = C.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = (C.c_uint32,)
    lib.seccomp_init.restype = C.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = (C.c_char_p,)
    lib.seccomp_rule_add_array.argtypes = (C.c_void_p, C.c_uint32, C.c_int, C.c_uint, C.POINTER(_Comparison))
    lib.seccomp_load.argtypes = (C.c_void_p,)
    lib.seccomp_release.argtypes = (C.c_void_p,)
    state = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    _require(bool(state))
    try:
        for name, error in (
            (b"unshare", errno.EPERM), (b"setns", errno.EPERM),
            (b"io_uring_setup", errno.EPERM), (b"clone3", errno.ENOSYS),
        ):
            call = lib.seccomp_syscall_resolve_name(name)
            _require(call >= 0 and lib.seccomp_rule_add_array(state, 0x00050000 | error, call, 0, None) == 0)
        call = lib.seccomp_syscall_resolve_name(b"clone")
        _require(call >= 0)
        for flag in (0x80, 0x20000, 0x02000000, 0x04000000, 0x08000000, 0x10000000, 0x20000000, 0x40000000):
            comparison = _Comparison(0, 7, flag, flag)  # SCMP_CMP_MASKED_EQ
            _require(lib.seccomp_rule_add_array(state, 0x00050000 | errno.EPERM, call, 1, C.byref(comparison)) == 0)
        # Allow only namespace-scoped Unix, IPv4 and IPv6 sockets.
        for name in (b"socket", b"socketpair"):
            call = lib.seccomp_syscall_resolve_name(name)
            _require(call >= 0)
            for family in (0, *range(3, 10)):
                comparison = _Comparison(0, 4, family, 0)  # SCMP_CMP_EQ
                _require(lib.seccomp_rule_add_array(state, 0x00050000 | errno.EPERM, call, 1, C.byref(comparison)) == 0)
            comparison = _Comparison(0, 5, 11, 0)  # SCMP_CMP_GE
            _require(lib.seccomp_rule_add_array(state, 0x00050000 | errno.EPERM, call, 1, C.byref(comparison)) == 0)
        _require(lib.seccomp_load(state) == 0)
    finally:
        lib.seccomp_release(state)


def _enter(root: Path) -> None:
    _require(set(os.environ) == set(WORKER_ENV) and dict(os.environ) == WORKER_ENV)
    descriptors = {int(fd) for fd in os.listdir("/proc/self/fd") if Path(f"/proc/self/fd/{fd}").exists()}
    _require(descriptors == {0, 1, 2} and all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in descriptors))
    last_cap = int(Path("/proc/sys/kernel/cap_last_cap").read_text())
    _require(0 <= last_cap < 64 and _prctl(39) == 1)  # PR_GET_NO_NEW_PRIVS
    _filter_syscalls()
    root_identity = root.stat()
    with open("/proc/self/status", encoding="ascii") as status:
        os.chroot(root)
        os.chdir("/")
        _prctl(4, 0)  # PR_SET_DUMPABLE
        _prctl(28, 0xCF)  # Lock NOROOT, NO_SETUID_FIXUP and NO_CAP_AMBIENT_RAISE.
        for cap in range(last_cap + 1):
            _prctl(24, cap)  # PR_CAPBSET_DROP
        _require(_LIBC.capset(C.byref(_CapHeader(0x20080522, 0)), (_CapData * 2)()) == 0)
        capabilities = dict(line.split(":\t", 1) for line in status.read().splitlines() if ":\t" in line)
        _require(all(int(capabilities[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")))
        _require(capabilities["NoNewPrivs"] == "1" and capabilities["Seccomp"] == "2")
    _require(os.getcwd() == "/" and os.path.samestat(root_identity, os.stat("/")))
    _require(not Path("/proc").exists() and not Path("/run").exists() and _readonly(Path("/")))
    tempfile.tempdir = "/tmp"


def _payload(active_until: float) -> tuple[bytes, str, PDFLimits, float]:
    version, size, pages, characters, deadline_ns, expected = HEADER.unpack(sys.stdin.buffer.read(HEADER.size))
    deadline = deadline_ns / 1_000_000_000
    _require(version == VERSION and 1 <= size <= MAX_BYTES and abs(deadline - active_until) < 1e-6)
    limits = PDFLimits(bytes=size, pages=pages, characters=characters)
    data = sys.stdin.buffer.read(size + 1)
    _require(len(data) == size)
    return data, _pdf_identity(data, expected.hex()), limits, deadline


def _main(unit: str, uid: str, gid: str, expires: str, probe: str, *parent: str) -> None:
    deadline = float(expires)
    _require(monotonic() < deadline and re.fullmatch(r"researchpilot-pdf-[a-f0-9]{32}\.service", unit) is not None)
    if not parent:
        _require(os.getuid() == int(uid) != 0 and os.getgid() == int(gid))
        _check_cgroup(unit)
        parent_namespaces = _namespaces()
        remaining = deadline - monotonic()
        _require(remaining > 0)
        os.execve("/usr/bin/timeout", [
            "/usr/bin/timeout", "--foreground", "--signal=KILL", f"{remaining:.6f}s",
            "/usr/bin/unshare", "--map-root-user", "--mount", "--propagation", "private", "--pid",
            "--ipc", "--net", "--fork", "--kill-child=KILL", PYTHON, "-I", "-S", "-B", __file__,
            unit, uid, gid, expires, probe, *parent_namespaces,
        ], WORKER_ENV)
    _require(len(parent) == len(_NAMESPACES) and all(old != new for old, new in zip(parent, _namespaces(), strict=True)))
    _require(os.getuid() == 0 and os.getpid() == 1 and _prctl(39) == 1)
    _require(resource.getrlimit(resource.RLIMIT_AS) == (MEMORY, MEMORY))
    _require(resource.getrlimit(resource.RLIMIT_CORE) == (0, 0))
    devices = Path("/proc/self/net/dev").read_text().splitlines()[2:]
    _require([line.split(":")[0].strip() for line in devices] == ["lo"])
    for field, outer_id in (("uid", uid), ("gid", gid)):
        _require(Path(f"/proc/self/{field}_map").read_text().split() == ["0", outer_id, "1"])
    _require(all("shared:" not in line and "master:" not in line for line in Path("/proc/self/mountinfo").read_text().splitlines()))
    root = Path(f"/run/user/{uid}/{unit.removesuffix('.service')}")
    _root(root, _libraries(deadline))
    callback = None
    if probe:
        path = Path(__file__).resolve().parents[2] / "tests" / "pdf_worker_probe.py"
        spec = importlib.util.spec_from_file_location("pdf_worker_probe", path)
        callback = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(callback)
    _enter(root)
    data, digest, limits, deadline = _payload(deadline)
    if callback:
        callback.run(probe, data)
        return
    _require(data.startswith(b"%PDF-"))
    parsed = _extract_pdf(data, digest, limits, deadline)
    raw = json.dumps([VERSION, digest, parsed.parser_version, len(parsed.pages),
                      [[page.number, page.text] for page in parsed.pages]], ensure_ascii=False).encode("utf-8")
    _require(len(raw) <= MAX_RESULT and monotonic() < deadline)
    sys.stdout.buffer.write(raw)


if __name__ == "__main__":
    try:
        _main(*sys.argv[1:])
    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError, struct.error):
        sys.exit(1)
