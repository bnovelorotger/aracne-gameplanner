import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool

from nexus_data_core.catalog_scopes import CATALOG_ORDER, CatalogScope
from nexus_data_core.storage.catalog_demo import copy_demo_sample

CATALOG_MODE = "grid-catalog"
SCOPE = CatalogScope.INITIAL
TTL = timedelta(days=7)
DATABASE = "catalog.sqlite"
CLOSURE_FILES = (DATABASE, DATABASE + "-journal", DATABASE + "-shm", DATABASE + "-wal", "suppression.key")
RunStatus = Literal["completed", "partial", "failed"]


class CatalogError(RuntimeError):
    """Redacted operational error."""


class CatalogState(BaseModel):
    scope: CatalogScope = SCOPE
    phase: Literal["inactive", "active", "expired", "revoked", "closed"] = "inactive"
    started_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    last_attempt: AwareDatetime | None = None
    last_success: AwareDatetime | None = None
    last_result: RunStatus | None = None
    successful_runs: int = 0
    revision: int = 0
    series: int = 0
    games: int = 0
    calendar_2026: bool = False
    purge_pending: bool = False
    retained: bool = False

    def report(self) -> dict[str, object]:
        return self.model_dump(mode="json", exclude={"expires_at"}) | {
            "expires_at": None if self.retained or self.expires_at is None else self.expires_at.isoformat()
        }


class CatalogRetention(BaseModel):
    granted_at: AwareDatetime
    reference: str


class CatalogApproval(BaseModel):
    model_config = ConfigDict(extra="allow")

    scope: CatalogScope
    reference: str
    calendar_2026_reference: str | None = None
    retention: CatalogRetention | None = None


def catalog_home() -> Path:
    base = (
        Path(os.environ["LOCALAPPDATA"]) if os.environ.get("LOCALAPPDATA") else Path.home() / ".local/share"
    )
    return base / "NexusIntelligence" / "grid-catalog"


def default_catalog_dir(scope: CatalogScope = SCOPE) -> Path:
    return catalog_home() / scope


def scope_for_dir(root: Path) -> CatalogScope:
    try:
        return CatalogScope(root.name)
    except ValueError:
        return SCOPE


def serving_catalog(home: Path) -> tuple[Path, CatalogState]:
    states = [(home / scope, public_state(home / scope)) for scope in CATALOG_ORDER]
    open_catalogs = [(root, state) for root, state in states if state.phase == "active"]
    if len(open_catalogs) > 1:
        raise CatalogError("catalog_overlap")
    if open_catalogs:
        return open_catalogs[0]
    return next(
        ((root, state) for root, state in reversed(states) if state.phase != "inactive"),
        states[0],
    )


def check_path(root: Path) -> None:
    if root.absolute() != root.resolve():
        raise CatalogError("catalog_directory_redirected")
    for name in (*CLOSURE_FILES, "state.json", "approval.json", "writer.lock"):
        path = root / name
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise CatalogError("catalog_file_unsafe")


def read_approval(root: Path) -> CatalogApproval:
    try:
        approval = CatalogApproval.model_validate_json((root / "approval.json").read_bytes())
    except (OSError, ValidationError):
        raise CatalogError("catalog_approval_missing") from None
    if approval.scope != scope_for_dir(root) or not approval.reference.strip():
        raise CatalogError("catalog_approval_missing")
    return approval


def read_state(root: Path) -> CatalogState:
    check_path(root)
    try:
        state = CatalogState.model_validate_json((root / "state.json").read_bytes())
    except FileNotFoundError:
        if (root / DATABASE).exists():
            raise CatalogError("catalog_state_missing") from None
        return CatalogState(scope=scope_for_dir(root))
    except ValidationError:
        raise CatalogError("catalog_state_invalid") from None
    if state.scope != scope_for_dir(root):
        raise CatalogError("catalog_scope_mismatch")
    return state.model_copy(update={"retained": False})


def write_state(root: Path, state: CatalogState) -> None:
    _write_catalog_record(root / "state.json", state.model_dump_json(exclude={"retained"}))


def _write_catalog_record(path: Path, payload: str) -> None:
    temporary = path.with_name(f"{path.stem}-{uuid4().hex}.tmp")
    try:
        temporary.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                from time import sleep

                sleep(0.02)
    finally:
        temporary.unlink(missing_ok=True)


def public_state(root: Path, now: datetime | None = None) -> CatalogState:
    state = read_state(root)
    if (state.phase == "active" or state.started_at is not None) and (
        state.started_at is None or state.expires_at is None or state.expires_at > state.started_at + TTL
    ):
        raise CatalogError("catalog_state_invalid")
    current_time = now or datetime.now(UTC)
    if (
        state.scope == SCOPE
        and state.phase == "active"
        and state.calendar_2026
        and (root / "approval.json").exists()
    ):
        retention = read_approval(root).retention
        if retention is not None:
            if (
                state.started_at is None
                or state.expires_at is None
                or not retention.reference.strip()
                or not state.started_at <= retention.granted_at < state.expires_at
            ):
                raise CatalogError("catalog_retention_invalid")
            if current_time >= retention.granted_at:
                return state.model_copy(update={"retained": True})
    if (
        state.phase in ("active", "inactive")
        and state.started_at is not None
        and (state.expires_at is None or state.expires_at <= current_time)
    ):
        return state.model_copy(update={"phase": "expired", "series": 0, "games": 0, "purge_pending": True})
    return state


def freeze_catalog(root: Path, reference: str) -> CatalogState:
    """Record an owner's retention extension for the existing expanded initial scope."""
    if not reference.strip() or scope_for_dir(root) != SCOPE:
        raise CatalogError("catalog_retention_approval_required")
    with writer_lock(root):
        granted_at = datetime.now(UTC)
        state = public_state(root, now=granted_at)
        approval = read_approval(root)
        if (
            state.phase != "active" or not state.calendar_2026 or not (root / DATABASE).is_file()
            or not approval.calendar_2026_reference
        ):
            raise CatalogError("active_calendar_2026_approval_required")
        if state.retained:
            return state
        approval.retention = CatalogRetention(reference=reference.strip(), granted_at=granted_at)
        _write_catalog_record(root / "approval.json", approval.model_dump_json())
        return public_state(root, now=granted_at)


@contextmanager
def writer_lock(root: Path) -> Iterator[None]:
    check_path(root)
    root.mkdir(exist_ok=True, parents=True)
    with (root / "writer.lock").open("a+b") as lock:
        try:
            if sys.platform == "win32":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise CatalogError("catalog_writer_busy") from None
        yield


def catalog_engine(
    root: Path, *, readonly: bool = False, demo_sample: bool = False, demo_seed: str | None = None
) -> Engine:
    mode = "ro" if readonly or demo_sample else "rwc"

    def connect() -> sqlite3.Connection:
        return sqlite3.connect(
            (root / DATABASE).as_uri() + f"?mode={mode}", uri=True, check_same_thread=False
        )

    engine = create_engine("sqlite://", creator=connect, poolclass=NullPool, hide_parameters=True)

    @event.listens_for(engine, "connect")
    def configure(connection: sqlite3.Connection, _: object) -> None:
        if demo_sample:
            if demo_seed is None:
                raise CatalogError("catalog_demo_seed_missing")
            copy_demo_sample(connection, demo_seed)
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA query_only=ON" if mode == "ro" else "PRAGMA secure_delete=ON")

    return engine


def purge_catalog(root: Path, *, revoke: bool = False, close: bool = False) -> CatalogState:
    with writer_lock(root):
        state = public_state(root)
        if revoke:
            state.phase = "revoked"
        elif close and state.phase in ("active", "inactive"):
            state.phase = "closed"
        if state.phase in ("inactive", "active"):
            return state
        state.series = state.games = 0
        state.last_attempt = state.last_success = None
        state.last_result = None
        state.successful_runs = 0
        state.retained = False
        state.purge_pending = True
        write_state(root, state)
        for name in CLOSURE_FILES:
            (root / name).unlink(missing_ok=True)
        state.purge_pending = False
        write_state(root, state)
        return state
