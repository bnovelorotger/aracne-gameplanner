"""Owner credential, invite, ceremony and session store.

The store is separate from every catalog database. It keeps public keys and token digests only.
Raw invite and session tokens never reach disk or logs.
"""

import hashlib
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Clock = Callable[[], float]

SCHEMA = """
CREATE TABLE IF NOT EXISTS owner (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  user_handle BLOB NOT NULL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS credentials (
  credential_id BLOB PRIMARY KEY,
  public_key BLOB NOT NULL,
  sign_count INTEGER NOT NULL,
  label TEXT NOT NULL,
  rp_id TEXT NOT NULL,
  device_type TEXT NOT NULL,
  backed_up INTEGER NOT NULL,
  created_at REAL NOT NULL,
  last_used_at REAL,
  revoked_at REAL
);
CREATE TABLE IF NOT EXISTS invites (
  token_hash BLOB PRIMARY KEY,
  label TEXT NOT NULL,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  used_at REAL,
  revoked_at REAL
);
CREATE TABLE IF NOT EXISTS ceremonies (
  id_hash BLOB PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('register', 'login')),
  challenge BLOB NOT NULL,
  invite_hash BLOB,
  expires_at REAL NOT NULL,
  used_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash BLOB PRIMARY KEY,
  credential_id BLOB NOT NULL REFERENCES credentials(credential_id),
  created_at REAL NOT NULL,
  last_seen_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  revoked_at REAL
);
CREATE TABLE IF NOT EXISTS pin_login (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  pin_hash BLOB NOT NULL,
  salt BLOB NOT NULL,
  created_at REAL NOT NULL,
  failures INTEGER NOT NULL DEFAULT 0,
  locked_at REAL
);
"""
TOUCH_INTERVAL = 60.0
PIN_CREDENTIAL_ID = hashlib.sha256(b"nexus_gateway_pin_login_v1").digest()
PIN_FAILURE_LIMIT = 10
PIN_SCRYPT_N = 1 << 14


class StoreError(Exception):
    """A rejected authentication state. The message is safe to log but not shown to clients."""


def digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


@dataclass(frozen=True)
class Credential:
    credential_id: bytes
    public_key: bytes
    sign_count: int
    label: str
    rp_id: str
    device_type: str
    backed_up: bool
    created_at: float
    last_used_at: float | None
    revoked_at: float | None


@dataclass(frozen=True)
class Ceremony:
    challenge: bytes
    invite_hash: bytes | None


class AuthStore:
    def __init__(self, path: Path, clock: Clock = time.time) -> None:
        self.path = path
        self.clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA secure_delete = ON")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    # Owner and credentials

    def owner_handle(self) -> bytes:
        with self._transaction() as conn:
            row = conn.execute("SELECT user_handle FROM owner WHERE id = 1").fetchone()
            if row:
                return bytes(row[0])
            handle = secrets.token_bytes(32)
            conn.execute(
                "INSERT INTO owner (id, user_handle, created_at) VALUES (1, ?, ?)", (handle, self.clock())
            )
            return handle

    def credentials(self, include_revoked: bool = True) -> list[Credential]:
        query = "SELECT * FROM credentials WHERE device_type != 'pin'"
        if not include_revoked:
            query += " AND revoked_at IS NULL"
        with self._connect() as conn:
            rows = conn.execute(query + " ORDER BY created_at").fetchall()
        return [_credential(row) for row in rows]

    def active_credential(self, credential_id: bytes, rp_id: str) -> Credential | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM credentials WHERE credential_id = ? AND rp_id = ?"
                " AND revoked_at IS NULL AND device_type != 'pin'",
                (credential_id, rp_id),
            ).fetchone()
        return _credential(row) if row else None

    def set_pin(self, pin: str, rp_id: str) -> None:
        if not isinstance(pin, str) or not 4 <= len(pin) <= 12 or not pin.isascii() or not pin.isdigit():
            raise StoreError("invalid_pin")
        salt = secrets.token_bytes(16)
        pin_hash = hashlib.scrypt(pin.encode("ascii"), salt=salt, n=PIN_SCRYPT_N, r=8, p=1, dklen=32)
        now = self.clock()
        with self._transaction() as conn:
            conn.execute(
                "INSERT INTO credentials (credential_id, public_key, sign_count, label, rp_id, device_type,"
                " backed_up, created_at) VALUES (?, ?, 0, 'PIN login', ?, 'pin', 0, ?)"
                " ON CONFLICT(credential_id) DO UPDATE SET public_key = X'', sign_count = 0,"
                " label = 'PIN login', rp_id = excluded.rp_id, device_type = 'pin', backed_up = 0,"
                " created_at = excluded.created_at, last_used_at = NULL, revoked_at = NULL",
                (PIN_CREDENTIAL_ID, b"", rp_id, now),
            )
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE credential_id = ? AND revoked_at IS NULL",
                (now, PIN_CREDENTIAL_ID),
            )
            conn.execute(
                "INSERT INTO pin_login (id, pin_hash, salt, created_at, failures, locked_at)"
                " VALUES (1, ?, ?, ?, 0, NULL) ON CONFLICT(id) DO UPDATE SET"
                " pin_hash = excluded.pin_hash, salt = excluded.salt, created_at = excluded.created_at,"
                " failures = 0, locked_at = NULL",
                (pin_hash, salt, now),
            )

    def verify_pin(self, pin: object, rp_id: str) -> bytes:
        if not isinstance(pin, str) or not 4 <= len(pin) <= 12 or not pin.isascii() or not pin.isdigit():
            raise StoreError("invalid_pin")
        reason: str | None = None
        credential_id: bytes | None = None
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT pin_hash, salt, failures, locked_at FROM pin_login WHERE id = 1"
            ).fetchone()
            if not row:
                reason = "pin_disabled"
            elif row[3] is not None:
                reason = "pin_locked"
            else:
                candidate = hashlib.scrypt(
                    pin.encode("ascii"), salt=bytes(row[1]), n=PIN_SCRYPT_N, r=8, p=1, dklen=32
                )
                credential = conn.execute(
                    "SELECT revoked_at, rp_id FROM credentials WHERE credential_id = ?"
                    " AND device_type = 'pin'",
                    (PIN_CREDENTIAL_ID,),
                ).fetchone()
                if not secrets.compare_digest(candidate, bytes(row[0])):
                    failures = int(row[2]) + 1
                    locked_at = self.clock() if failures >= PIN_FAILURE_LIMIT else None
                    conn.execute(
                        "UPDATE pin_login SET failures = ?, locked_at = ? WHERE id = 1",
                        (failures, locked_at),
                    )
                    reason = "pin_locked" if locked_at is not None else "pin_invalid"
                elif not credential or credential[0] is not None or credential[1] != rp_id:
                    reason = "pin_disabled"
                else:
                    now = self.clock()
                    conn.execute("UPDATE pin_login SET failures = 0 WHERE id = 1")
                    conn.execute(
                        "UPDATE credentials SET last_used_at = ? WHERE credential_id = ?"
                        " AND revoked_at IS NULL",
                        (now, PIN_CREDENTIAL_ID),
                    )
                    credential_id = PIN_CREDENTIAL_ID
        if reason:
            raise StoreError(reason)
        assert credential_id is not None
        return credential_id

    def disable_pin(self) -> bool:
        now = self.clock()
        with self._transaction() as conn:
            existed = conn.execute("DELETE FROM pin_login WHERE id = 1").rowcount == 1
            conn.execute(
                "UPDATE credentials SET revoked_at = ? WHERE credential_id = ? AND revoked_at IS NULL",
                (now, PIN_CREDENTIAL_ID),
            )
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE credential_id = ? AND revoked_at IS NULL",
                (now, PIN_CREDENTIAL_ID),
            )
        return existed

    def pin_state(self) -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT locked_at FROM pin_login WHERE id = 1").fetchone()
        if not row:
            return "disabled"
        return "locked" if row[0] is not None else "enabled"

    def add_credential(
        self,
        *,
        invite_hash: bytes,
        credential_id: bytes,
        public_key: bytes,
        sign_count: int,
        rp_id: str,
        device_type: str,
        backed_up: bool,
    ) -> str:
        now = self.clock()
        with self._transaction() as conn:
            invite = conn.execute(
                "SELECT label FROM invites WHERE token_hash = ? AND used_at IS NULL AND revoked_at IS NULL"
                " AND expires_at > ?",
                (invite_hash, now),
            ).fetchone()
            if not invite:
                raise StoreError("invite_unavailable")
            if conn.execute("SELECT 1 FROM credentials WHERE credential_id = ?", (credential_id,)).fetchone():
                raise StoreError("duplicate_credential")
            conn.execute("UPDATE invites SET used_at = ? WHERE token_hash = ?", (now, invite_hash))
            conn.execute(
                "INSERT INTO credentials (credential_id, public_key, sign_count, label, rp_id, device_type,"
                " backed_up, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (credential_id, public_key, sign_count, invite[0], rp_id, device_type, int(backed_up), now),
            )
            return str(invite[0])

    def record_use(self, credential_id: bytes, sign_count: int, backed_up: bool) -> None:
        with self._transaction() as conn:
            updated = conn.execute(
                "UPDATE credentials SET sign_count = ?, backed_up = ?, last_used_at = ?"
                " WHERE credential_id = ? AND revoked_at IS NULL",
                (sign_count, int(backed_up), self.clock(), credential_id),
            ).rowcount
            if updated != 1:
                raise StoreError("credential_revoked")

    def revoke_credential(self, prefix: str) -> int:
        """Revoke credentials whose hex identifier starts with an unambiguous prefix of 8+ characters."""
        if len(prefix) < 8 or any(c not in "0123456789abcdef" for c in prefix.lower()):
            raise StoreError("invalid_prefix")
        now = self.clock()
        with self._transaction() as conn:
            matches = [
                bytes(row[0])
                for row in conn.execute(
                    "SELECT credential_id FROM credentials WHERE revoked_at IS NULL AND device_type != 'pin'"
                )
                if bytes(row[0]).hex().startswith(prefix.lower())
            ]
            if len(matches) > 1:
                raise StoreError("ambiguous_prefix")
            for credential_id in matches:
                conn.execute(
                    "UPDATE credentials SET revoked_at = ? WHERE credential_id = ?", (now, credential_id)
                )
                conn.execute(
                    "UPDATE sessions SET revoked_at = ? WHERE credential_id = ? AND revoked_at IS NULL",
                    (now, credential_id),
                )
            return len(matches)

    # Invites

    def create_invite(self, label: str, lifetime: float) -> str:
        label = " ".join(label.split())[:40]
        if not label:
            raise StoreError("invalid_label")
        token = new_token()
        now = self.clock()
        with self._transaction() as conn:
            conn.execute(
                "UPDATE invites SET revoked_at = ? WHERE used_at IS NULL AND revoked_at IS NULL", (now,)
            )
            conn.execute(
                "INSERT INTO invites (token_hash, label, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (digest(token), label, now, now + lifetime),
            )
        return token

    def invite_open(self, invite_hash: bytes) -> bool:
        with self._connect() as conn:
            return bool(
                conn.execute(
                    "SELECT 1 FROM invites WHERE token_hash = ? AND used_at IS NULL AND revoked_at IS NULL"
                    " AND expires_at > ?",
                    (invite_hash, self.clock()),
                ).fetchone()
            )

    def revoke_invites(self) -> int:
        with self._transaction() as conn:
            return conn.execute(
                "UPDATE invites SET revoked_at = ? WHERE used_at IS NULL AND revoked_at IS NULL",
                (self.clock(),),
            ).rowcount

    # Ceremonies

    def start_ceremony(
        self, kind: str, challenge: bytes, lifetime: float, invite_hash: bytes | None = None
    ) -> str:
        ceremony = new_token()
        now = self.clock()
        with self._transaction() as conn:
            conn.execute("DELETE FROM ceremonies WHERE expires_at <= ? OR used_at IS NOT NULL", (now,))
            if conn.execute("SELECT COUNT(*) FROM ceremonies").fetchone()[0] >= 200:
                raise StoreError("too_many_ceremonies")
            conn.execute(
                "INSERT INTO ceremonies (id_hash, kind, challenge, invite_hash, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (digest(ceremony), kind, challenge, invite_hash, now + lifetime),
            )
        return ceremony

    def consume_ceremony(self, ceremony: str, kind: str) -> Ceremony:
        """Mark a ceremony used before verification, so that a challenge can never be replayed."""
        now = self.clock()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT challenge, invite_hash FROM ceremonies WHERE id_hash = ? AND kind = ?"
                " AND used_at IS NULL AND expires_at > ?",
                (digest(ceremony), kind, now),
            ).fetchone()
            if not row:
                raise StoreError("ceremony_unavailable")
            conn.execute("UPDATE ceremonies SET used_at = ? WHERE id_hash = ?", (now, digest(ceremony)))
        return Ceremony(bytes(row[0]), bytes(row[1]) if row[1] is not None else None)

    # Sessions

    def create_session(self, credential_id: bytes, absolute: float, replaces: str | None = None) -> str:
        token = new_token()
        now = self.clock()
        with self._transaction() as conn:
            if replaces:
                conn.execute(
                    "UPDATE sessions SET revoked_at = ? WHERE token_hash = ?", (now, digest(replaces))
                )
            conn.execute("DELETE FROM sessions WHERE expires_at <= ? OR revoked_at <= ?", (now, now - 86400))
            conn.execute(
                "INSERT INTO sessions (token_hash, credential_id, created_at, last_seen_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (digest(token), credential_id, now, now, now + absolute),
            )
        return token

    def validate_session(self, token: str, idle: float, rp_id: str) -> bool:
        now = self.clock()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT s.last_seen_at FROM sessions s"
                " JOIN credentials c ON c.credential_id = s.credential_id"
                " WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ?"
                " AND c.revoked_at IS NULL AND c.rp_id = ?",
                (digest(token), now, rp_id),
            ).fetchone()
            if not row or now - row[0] >= idle:
                return False
            if now - row[0] >= TOUCH_INTERVAL:
                conn.execute(
                    "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, digest(token))
                )
        return True

    def revoke_session(self, token: str) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                (self.clock(), digest(token)),
            )

    def revoke_sessions(self) -> int:
        with self._transaction() as conn:
            return conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE revoked_at IS NULL", (self.clock(),)
            ).rowcount

    def active_sessions(self, idle: float) -> int:
        now = self.clock()
        with self._connect() as conn:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM sessions s JOIN credentials c ON c.credential_id = s.credential_id"
                    " WHERE s.revoked_at IS NULL AND s.expires_at > ? AND s.last_seen_at > ?"
                    " AND c.revoked_at IS NULL",
                    (now, now - idle),
                ).fetchone()[0]
            )


def _credential(row: Any) -> Credential:
    (credential_id, public_key, sign_count, label, rp_id, device_type, backed_up, created, used, revoked) = (
        row
    )
    return Credential(
        credential_id=bytes(credential_id),
        public_key=bytes(public_key),
        sign_count=int(sign_count),
        label=str(label),
        rp_id=str(rp_id),
        device_type=str(device_type),
        backed_up=bool(backed_up),
        created_at=float(created),
        last_used_at=float(used) if used is not None else None,
        revoked_at=float(revoked) if revoked is not None else None,
    )
