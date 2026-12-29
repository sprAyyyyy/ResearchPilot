"""Bounded local PDF extraction for the desktop preview, independent of the academic graph."""
from __future__ import annotations

import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext

MAX_BYTES = 12 * 1024 * 1024
MAX_PAGES = 80
MAX_CHARS = 500_000
_MEMORY = 512 * 1024 * 1024
_TIMEOUT = 25
_MAX_RESULT = 6 * MAX_CHARS + 4096
_ERRORS = {
    "size": "每份 PDF 不得超过 12 MiB。",
    "pages": "每份 PDF 须包含 1 至 80 页。",
    "chars": "PDF 可提取文字超过 50 万字符，请拆分文档。",
    "empty": "PDF 没有可提取的文字。扫描件请先做 OCR。",
    "encrypted": "无法读取加密 PDF，请使用有权读取的未加密版本。",
    "invalid": "无法读取这份 PDF，请检查文件是否完整或更换版本。",
    "timeout": "PDF 解析超时，请拆分文档后重试。",
    "worker": "PDF 解析进程不可用或达到资源限制，请尝试较小的文件。",
}


@contextmanager
def _windows_job(process):
    """Attach before sending a single byte. Failure to install a limit aborts the upload."""
    import ctypes as ct
    from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR

    class Basic(ct.Structure):
        _fields_ = [("process_time", ct.c_longlong), ("job_time", ct.c_longlong),
                    ("flags", DWORD), ("minimum", ct.c_size_t), ("maximum", ct.c_size_t),
                    ("active", DWORD), ("affinity", ct.c_size_t), ("priority", DWORD),
                    ("scheduling", DWORD)]

    class Extended(ct.Structure):
        _fields_ = [("basic", Basic), ("io", ct.c_uint64 * 6),
                    ("process_memory", ct.c_size_t), ("job_memory", ct.c_size_t),
                    ("peak_process", ct.c_size_t), ("peak_job", ct.c_size_t)]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes, create.restype = (ct.c_void_p, LPCWSTR), HANDLE
    configure = kernel.SetInformationJobObject
    configure.argtypes, configure.restype = (HANDLE, ct.c_int, ct.c_void_p, DWORD), BOOL
    attach = kernel.AssignProcessToJobObject
    attach.argtypes, attach.restype = (HANDLE, HANDLE), BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = (HANDLE,), BOOL
    job = create(None, None)
    if not job:
        raise ct.WinError(ct.get_last_error())
    try:
        limits = Extended()
        # KILL_ON_JOB_CLOSE | PROCESS_MEMORY | ACTIVE_PROCESS
        limits.basic.flags = 0x2000 | 0x100 | 0x08
        limits.basic.active = 1
        limits.process_memory = _MEMORY
        if not configure(job, 9, ct.byref(limits), ct.sizeof(limits)):
            raise ct.WinError(ct.get_last_error())
        if not attach(job, int(process._handle)):
            raise ct.WinError(ct.get_last_error())
        yield
    finally:
        close(job)


def _exchange(proc, data: bytes) -> bytes:
    """Bound both pipe directions, including the blocking write on Windows."""
    output = []

    def send():
        try:
            with proc.stdin:
                proc.stdin.write(data)
        except OSError:
            pass

    def receive():
        try:
            with proc.stdout:
                output.append(proc.stdout.read(_MAX_RESULT + 1))
        except OSError:
            pass

    deadline = time.monotonic() + _TIMEOUT
    threads = [threading.Thread(target=func, daemon=True) for func in (send, receive)]
    for thread in threads:
        thread.start()
    proc.wait(timeout=max(0, deadline - time.monotonic()))
    for thread in threads:
        thread.join(max(0, deadline - time.monotonic()))
        if thread.is_alive():
            raise subprocess.TimeoutExpired("PDF", _TIMEOUT)
    if proc.returncode or not output or len(output[0]) > _MAX_RESULT:
        raise OSError
    return output[0]


def _run(data: bytes) -> bytes:
    script = Path(__file__).resolve()
    # A Windows venv launcher spawns a second process, incompatible with a
    # single-process job. Bind the interpreter itself and load the project
    # dependency in the worker before accepting any untrusted bytes.
    exe = Path(sys._base_executable if os.name == "nt" else sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    command = [str(exe), "-I", "-B", "-X", "utf8", str(script), "--extract"]
    if os.name == "nt":
        command.insert(1, "-S")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, close_fds=True, env=env, cwd=script.parent,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        try:
            with _windows_job(proc) if os.name == "nt" else nullcontext():
                return _exchange(proc, data)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def parse_pdf(data: bytes) -> dict:
    """Return a byte-bound title and ordered physical pages. Empty pages keep their indexes."""
    if not isinstance(data, bytes) or not re.match(rb"%PDF-[12]\.[0-9]", data):
        raise ValueError(_ERRORS["invalid"])
    if len(data) > MAX_BYTES:
        raise ValueError(_ERRORS["size"])
    try:
        answer = json.loads(_run(data).decode("utf-8"))
        if isinstance(answer, str) and answer in _ERRORS:
            error = answer
        else:
            title, pages = answer["title"], answer["pages"]
            if (not isinstance(title, str) or not 1 <= len(title) <= 320
                    or not isinstance(pages, list) or not 1 <= len(pages) <= MAX_PAGES
                    or not all(isinstance(p, str) for p in pages)
                    or not 1 <= sum(map(len, pages)) <= MAX_CHARS):
                raise ValueError
            return {"sha256": hashlib.sha256(data).hexdigest(), "title": title, "pages": pages}
    except subprocess.TimeoutExpired:
        error = "timeout"
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        error = "worker"
    raise ValueError(_ERRORS[error])


def _clean(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]",
                  "", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _title(reader, pages: list[str]) -> str:
    try:
        raw = reader.metadata.title
    except Exception:
        raw = None
    title = " ".join(_clean(raw).split()) if isinstance(raw, str) else ""
    if (3 <= len(title) <= 320 and any(c.isalpha() for c in title)
            and not re.search(r"(?i)^(untitled|document\d*|microsoft |https?://|未命名|无标题)|"
                              r"\\|\.(docx?|pdf|pptx?)$", title)):
        return title
    return next((line.strip()[:320] for line in pages[0].splitlines()
                 if len(line.strip()) >= 5 and any(c.isalpha() for c in line)), "上传的 PDF 文献")


def _restrict(event, args):
    # Additional guard for normal Python APIs. The desktop worker is not an OS security sandbox.
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system", "ctypes.dlopen")):
        raise PermissionError
    if event == "open":
        path, _, flags = args
        if (not isinstance(path, str) or flags & (os.O_CREAT | os.O_RDWR | os.O_WRONLY | os.O_TRUNC)
                or not path.endswith((".py", ".pyc", ".pyd", ".so"))):
            raise PermissionError


def _extract():
    if os.name != "nt":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (_MEMORY, _MEMORY))
    root = Path(__file__).resolve().parents[1]
    packages = root / "packages"
    if os.name == "nt" and not packages.is_dir():
        packages = root / ".venv" / "Lib" / "site-packages"
    if packages.is_dir():
        sys.path.insert(0, str(packages))
    from pypdf import PdfReader

    sys.addaudithook(_restrict)
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        return "size"
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        return "encrypted"
    if not 1 <= len(reader.pages) <= MAX_PAGES:
        return "pages"
    pages, total = [], 0
    for page in reader.pages:
        text = _clean(page.extract_text() or "")
        total += len(text)
        if total > MAX_CHARS:
            return "chars"
        pages.append(text)
    if not any(any(c.isalnum() for c in p) for p in pages):
        return "empty"
    return {"title": _title(reader, pages), "pages": pages}


if __name__ == "__main__" and sys.argv[1:] == ["--extract"]:
    logging.disable(logging.CRITICAL)
    try:
        response = json.dumps(_extract(), ensure_ascii=False).encode("utf-8")
    except MemoryError:
        response = b'"worker"'
    except Exception:
        response = b'"invalid"'
    sys.stdout.buffer.write(response if len(response) <= _MAX_RESULT else b'"chars"')
