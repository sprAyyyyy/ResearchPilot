"""One cross-process parser lease, with an fsynced fail-closed dispatch record."""

import json
import os
import re
import stat
from pathlib import Path
from uuid import UUID


class PDFContainmentError(RuntimeError):
    """An acquisition or parser execution has no verified terminal disposition."""


def state_directory() -> Path:
    import pwd

    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "state" / "researchpilot-pdf"


_RECORD_LIMIT = 512


def _boot_id() -> str:
    with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as handle:
        return handle.read(38).removesuffix("\n")


def _valid_boot(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 36:
        return False
    try:
        boot = UUID(value)
    except ValueError:
        return False
    return bool(boot.int) and str(boot) == value


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate ownership field")
    return fields


class Execution:
    def __init__(self, unit: str):
        import fcntl

        self.unit = unit
        self.directory = state_directory()
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PDFContainmentError("worker_ownership_unavailable")
        self.fd = os.open(self.directory / "lock", os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_RDWR, 0o600)
        self.record = self.directory / "unresolved.json"
        try:
            if not stat.S_ISREG(os.fstat(self.fd).st_mode):
                raise PDFContainmentError("worker_ownership_unavailable")
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PDFContainmentError("worker_ownership_busy") from None
            boot = _boot_id()
            if not _valid_boot(boot):
                raise PDFContainmentError("worker_ownership_unavailable")
            try:
                fd = os.open(self.record, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            except FileNotFoundError:
                pass
            else:
                with os.fdopen(fd, "rb") as handle:
                    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                        raise PDFContainmentError("worker_ownership_unavailable")
                    raw = handle.read(_RECORD_LIMIT + 1)
                try:
                    if len(raw) > _RECORD_LIMIT:
                        raise ValueError("ownership record too large")
                    previous = json.loads(raw.decode("ascii"), object_pairs_hook=_unique_fields)
                    if (
                        type(previous) is not dict or set(previous) != {"boot", "unit"}
                        or not _valid_boot(previous["boot"])
                        or not isinstance(previous["unit"], str)
                        or not re.fullmatch(r"researchpilot-pdf-[0-9a-f]{32}\.service", previous["unit"])
                    ):
                        raise ValueError("invalid ownership record")
                except (ValueError, RecursionError):
                    raise PDFContainmentError("worker_ownership_invalid") from None
                # The private directory is trusted state. Even a canonical different
                # boot UUID alone does not authenticate the previous disposition.
                raise PDFContainmentError("worker_cleanup_unverified")
            # Never dispatch before the record and its directory entry are durable.
            import tempfile

            with tempfile.NamedTemporaryFile(dir=self.directory, prefix="dispatch-", delete=False) as pending:
                staging = Path(pending.name)
                try:
                    pending.write(json.dumps({"boot": boot, "unit": unit}).encode("ascii"))
                    pending.flush()
                    os.fsync(pending.fileno())
                    staging.replace(self.record)
                    self._sync_directory()
                finally:
                    staging.unlink(missing_ok=True)
        except BaseException:
            self.close()
            raise

    def _sync_directory(self) -> None:
        fd = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def settle(self) -> None:
        self.record.unlink()
        self._sync_directory()

    def close(self) -> None:
        os.close(self.fd)
