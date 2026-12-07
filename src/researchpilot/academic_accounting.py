"""Bounded, credential-free accounting shared with the owned MCP child."""

from contextvars import ContextVar
from hashlib import sha256
from os import fstat, fsync
from pathlib import Path

ACADEMIC_HTTP_LIMIT = 49
ACADEMIC_DISPATCH = ContextVar("academic_dispatch", default=0)
REQUEST_KINDS = ("quota", "search_page", "singleton")
OUTCOMES = ("response", "failed", "cancelled", "unresolved")
_MAX_LOG_BYTES = 4096


def append_event(path: Path, dispatch: int, ordinal: int, kind: str, outcome: str, *, durable: bool = False) -> None:
    with path.open("a", encoding="ascii") as handle:
        handle.write(f"{dispatch} {ordinal} {kind} {outcome}\n")
        if durable:
            handle.flush()
            fsync(handle.fileno())


def read_accounting(path: Path, *, bind_file: bool = False) -> dict:
    requests = {}
    cache_hits = []
    try:
        with path.open("rb") as handle:
            info = fstat(handle.fileno()) if bind_file else None
            raw = handle.read(_MAX_LOG_BYTES + 1)
            if info is not None and any(
                (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
                != (info.st_dev, info.st_ino, len(raw), info.st_mtime_ns, info.st_ctime_ns)
                for item in (fstat(handle.fileno()), path.lstat())
            ):
                raise ValueError
        if len(raw) > _MAX_LOG_BYTES or (raw and not raw.endswith(b"\n")):
            raise ValueError
        for line in raw.decode("ascii").splitlines():
            dispatch, ordinal, kind, outcome = line.split()
            dispatch, ordinal = int(dispatch), int(ordinal)
            if not 0 <= dispatch <= 12:
                raise ValueError
            if kind == "cache_hit" and outcome == "hit" and ordinal == 0 and dispatch not in cache_hits:
                cache_hits.append(dispatch)
                continue
            if kind not in REQUEST_KINDS or not 1 <= ordinal <= ACADEMIC_HTTP_LIMIT:
                raise ValueError
            if outcome == "started" and ordinal == len(requests) + 1:
                requests[ordinal] = (dispatch, kind, "unresolved")
            elif outcome in OUTCOMES[:-1] and requests.get(ordinal) == (dispatch, kind, "unresolved"):
                requests[ordinal] = (dispatch, kind, outcome)
            else:
                raise ValueError
    except (OSError, ValueError):
        return {"status": "unavailable"}
    return {
        "status": "recorded" if raw else "no_events_recorded",
        "http_attempts": len(requests),
        **({"file": [sha256(raw).hexdigest(), len(raw), info.st_dev, info.st_ino, info.st_ctime_ns]}
           if info is not None else {}),
        **{kind: sum(row[1] == kind for row in requests.values()) for kind in REQUEST_KINDS},
        **{outcome: sum(row[2] == outcome for row in requests.values()) for outcome in OUTCOMES},
        "cache_hits": len(cache_hits),
        "cache_hit_dispatches": cache_hits,
        "requests": [
            {"ordinal": ordinal, "dispatch": dispatch, "kind": kind, "outcome": outcome}
            for ordinal, (dispatch, kind, outcome) in requests.items()
        ],
    }
