"""Private target paths and read-only serving checks for the selective pilot."""

import sqlite3
from pathlib import Path
from threading import Lock
from typing import Literal

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.pool import NullPool, QueuePool

from nexus_data_core.catalog_scopes import CatalogScope
from nexus_data_core.storage.catalog import (
    DATABASE,
    CatalogError,
    CatalogState,
    catalog_home,
    serving_catalog,
)

ENRICHMENT_MODE = "grid-enrichment-pilot"
HISTORICAL_MODE = "grid-historical-enrichment"
CANONICAL_MODE = "grid-canonical-history"
ENRICHMENT_MODES = (ENRICHMENT_MODE, HISTORICAL_MODE, CANONICAL_MODE)
PILOT_ROOT = catalog_home().parent / "enrichment-phase03d"
PILOT_DATABASE = PILOT_ROOT / "nexus_enrichment_phase03d.sqlite"
HISTORICAL_ROOT = catalog_home().parent / "historical-enrichment"
CANONICAL_ROOT = HISTORICAL_ROOT / "canonical"
CANONICAL_DATABASE = CANONICAL_ROOT / "nexus_enrichment_history.sqlite"
_pool_lock = Lock()
ReadLane = Literal["rank", "draft", "explorer", "filters", "roles", "browse"]
_canonical_pool: tuple[tuple[int, int, int], dict[ReadLane, Engine]] | None = None


def canonical_serving_pool(lane: ReadLane = "rank") -> Engine:
    """Keep a small loopback read pool for the current canonical file identity."""
    global _canonical_pool
    with _pool_lock:
        try:
            if CANONICAL_DATABASE.resolve() != CANONICAL_DATABASE.absolute():
                raise CatalogError("canonical_history_unavailable")
            stat = CANONICAL_DATABASE.stat()
            if not CANONICAL_DATABASE.is_file() or stat.st_nlink != 1:
                raise CatalogError("canonical_history_unavailable")
        except OSError:
            raise CatalogError("canonical_history_unavailable") from None
        signature = (stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime_ns", 0))
        if _canonical_pool is None or _canonical_pool[0] != signature:
            if _canonical_pool is not None:
                for engine in _canonical_pool[1].values():
                    engine.dispose()
            _canonical_pool = (signature, {})
        # Short ranking requests must not evict Explorer's snapshot intermediates.
        pools = _canonical_pool[1]
        if lane not in pools:
            pools[lane] = pilot_read_engine(
                CANONICAL_DATABASE, pooled=True, single_reader=lane in ("draft", "filters", "roles", "browse")
            )
        return pools[lane]


def serving_enrichment_engine(mode: str, campaign: str) -> Engine:
    if mode == ENRICHMENT_MODE:
        return pilot_read_engine()
    if mode == CANONICAL_MODE:
        if CANONICAL_DATABASE.resolve() != CANONICAL_DATABASE.absolute() or not CANONICAL_DATABASE.is_file():
            raise CatalogError("canonical_history_unavailable")
        return pilot_read_engine(CANONICAL_DATABASE)
    if (
        mode != HISTORICAL_MODE
        or not campaign
        or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in campaign)
    ):
        raise CatalogError("invalid_historical_campaign")
    root = HISTORICAL_ROOT / campaign
    builtin = root / "nexus_enrichment_phase03e.sqlite"
    target = builtin if campaign == "phase03e-2026" else root / "nexus_enrichment.sqlite"
    if target.resolve() != target.absolute() or not target.is_file():
        raise CatalogError("historical_campaign_unavailable")
    return pilot_read_engine(target)


def verify_pilot_source() -> CatalogState:
    root, state = serving_catalog(catalog_home())
    if state.scope != CatalogScope.INITIAL or state.phase != "active" or not state.retained:
        raise CatalogError("pilot_source_closed")
    if not (root / DATABASE).is_file():
        raise CatalogError("pilot_source_closed")
    try:
        with sqlite3.connect((root / DATABASE).as_uri() + "?mode=ro", uri=True) as conn:
            if conn.execute("SELECT COUNT(*) FROM catalog_suppressions").fetchone()[0]:
                raise CatalogError("pilot_source_withdrawal_requires_reconciliation")
    except sqlite3.Error:
        raise CatalogError("pilot_source_unavailable") from None
    return state


def pilot_read_engine(
    path: Path = PILOT_DATABASE, *, pooled: bool = False, single_reader: bool = False
) -> Engine:
    def connect() -> sqlite3.Connection:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
        conn.execute("PRAGMA query_only=ON")
        return conn

    if pooled:
        return create_engine(
            "sqlite://",
            creator=connect,
            poolclass=QueuePool,
            pool_size=1 if single_reader else 2,
            max_overflow=0 if single_reader else 2,
            hide_parameters=True,
        )
    return create_engine("sqlite://", creator=connect, poolclass=NullPool, hide_parameters=True)
