"""SQLite persistence for successful, normalized academic responses."""

import hashlib
import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from .schemas import Paper

SCHEMA_VERSION = 2


class PaperCache:
    def __init__(
        self, path: Path, ttl_seconds: int, *, clock: Callable[[], float] = time.time,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("Cache TTL must be nonnegative")
        self._path = path
        self._ttl = ttl_seconds
        self._clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS paper_cache (
                    provider TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    request_key TEXT NOT NULL,
                    retrieved_at REAL NOT NULL,
                    papers TEXT NOT NULL,
                    PRIMARY KEY (provider, version, request_key)
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path, timeout=0.1)

    @staticmethod
    def _key(identity: tuple) -> str:
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def get(self, provider: str, identity: tuple) -> tuple[Paper, ...] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT retrieved_at, papers FROM paper_cache "
                "WHERE provider = ? AND version = ? AND request_key = ?",
                (provider, SCHEMA_VERSION, self._key(identity)),
            ).fetchone()
        if row is None or not 0 <= self._clock() - row[0] < self._ttl:
            return None
        try:
            return tuple(Paper(**(entry | {"authors": tuple(entry["authors"])}))
                         for entry in json.loads(row[1]))
        except (ValueError, TypeError, KeyError):
            return None

    def put(self, provider: str, identity: tuple, papers: tuple[Paper, ...]) -> None:
        payload = json.dumps([asdict(paper) for paper in papers])
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO paper_cache VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(provider, version, request_key) DO UPDATE SET "
                "retrieved_at = excluded.retrieved_at, papers = excluded.papers",
                (provider, SCHEMA_VERSION, self._key(identity), self._clock(), payload),
            )
