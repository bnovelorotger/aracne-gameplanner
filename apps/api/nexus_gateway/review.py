"""Separate, time-bounded reviewer credentials. No owner credential or catalog access."""

import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from nexus_gateway.store import Clock, digest, new_token

REVIEW_COOKIE = "__Host-aracne_review"
IDLE = 30 * 60
LIFETIME = 4 * 3600


class ReviewStore:
    def __init__(self, home: Path, origin: str, clock: Clock = time.time) -> None:
        self.path = home / "review.sqlite3"
        self.origin = origin
        self.clock = clock
        home.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS passes (
                    id TEXT PRIMARY KEY, origin TEXT NOT NULL, code BLOB UNIQUE NOT NULL,
                    expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS visits (
                    token BLOB PRIMARY KEY, pass_id TEXT NOT NULL REFERENCES passes(id) ON DELETE CASCADE,
                    expires REAL NOT NULL, seen REAL NOT NULL
                );
            """)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            with db:
                yield db
        finally:
            db.close()

    def issue(self, expires: float) -> tuple[str, str]:
        now = self.clock()
        if not now < expires <= now + 60 * 86400:
            raise ValueError("Choose a future expiry within 60 days.")
        label, code = secrets.token_hex(6), secrets.token_urlsafe(24)
        with self.connect() as db:
            db.execute("DELETE FROM passes WHERE expires <= ?", (now,))
            db.execute("INSERT INTO passes VALUES (?, ?, ?, ?)", (label, self.origin, digest(code), expires))
        return label, code

    def active(self) -> list[tuple[str, float]]:
        with self.connect() as db:
            return db.execute(
                "SELECT id, expires FROM passes WHERE origin=? AND expires>? ORDER BY expires",
                (self.origin, self.clock()),
            ).fetchall()

    def revoke(self, label: str) -> bool:
        with self.connect() as db:
            return db.execute("DELETE FROM passes WHERE id=? AND origin=?", (label, self.origin)).rowcount > 0

    def sign_in(self, code: object, previous: str | None) -> str | None:
        if not isinstance(code, str) or not code.isascii() or len(code) != 32:
            return None
        token, now = new_token(), self.clock()
        with self.connect() as db:
            db.execute("DELETE FROM visits WHERE expires<=? OR seen<=?", (now, now - IDLE))
            found = db.execute(
                "SELECT id, expires FROM passes WHERE code=? AND origin=? AND expires>?",
                (digest(code), self.origin, now),
            ).fetchone()
            if not found:
                return None
            if previous:
                db.execute("DELETE FROM visits WHERE token=?", (digest(previous),))
            db.execute(
                "INSERT INTO visits VALUES (?, ?, ?, ?)",
                (digest(token), found[0], min(now + LIFETIME, found[1]), now),
            )
        return token

    def valid(self, token: str) -> bool:
        now = self.clock()
        with self.connect() as db:
            key = digest(token)
            row = db.execute(
                "SELECT seen FROM visits WHERE token=? AND seen>? AND expires>? "
                "AND pass_id IN (SELECT id FROM passes WHERE origin=? AND expires>?)",
                (key, now - IDLE, now, self.origin, now),
            ).fetchone()
            if not row:
                return False
            if now - row[0] >= 30:
                db.execute("UPDATE visits SET seen=? WHERE token=?", (now, key))
            return True

    def sign_out(self, token: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM visits WHERE token=?", (digest(token),))
