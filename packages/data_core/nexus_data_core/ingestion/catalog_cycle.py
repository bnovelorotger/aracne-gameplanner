from pathlib import Path

from sqlalchemy import func, select, text

from nexus_data_core.catalog_scopes import CATALOG_ORDER, CatalogScope
from nexus_data_core.config import Settings
from nexus_data_core.ingestion.catalog import sync_catalog
from nexus_data_core.models import Game, Series
from nexus_data_core.storage.catalog import (
    CLOSURE_FILES,
    CatalogError,
    catalog_engine,
    public_state,
    purge_catalog,
    read_approval,
    writer_lock,
)


def verify_catalog_cycle(home: Path) -> dict[str, object]:
    """Check retention and the active database using only local aggregate evidence."""
    roots = [home / scope for scope in CATALOG_ORDER]
    states = [public_state(root) for root in roots]
    active = [state.scope for state in states if state.phase == "active"]
    reports = []
    issues = ["catalog_overlap"] if len(active) > 1 else []
    predecessors_purged = True
    for root, state in zip(roots, states, strict=True):
        issues_for_scope: list[str] = []
        retained = any((root / name).exists() for name in CLOSURE_FILES)
        database_checked = False
        try:
            read_approval(root)
        except CatalogError:
            issues_for_scope.append("catalog_approval_missing")
        if state.phase == "active" and len(active) == 1 and not issues_for_scope:
            if not predecessors_purged:
                issues_for_scope.append("catalog_predecessor_unclosed")
            else:
                with catalog_engine(root, readonly=True).connect() as connection:
                    connection.exec_driver_sql("BEGIN")
                    actual = (
                        connection.scalar(select(func.count()).select_from(Series)),
                        connection.scalar(select(func.count()).select_from(Game)),
                    )
                    integrity_ok = (
                        connection.execute(text("PRAGMA quick_check")).scalars().all() == ["ok"]
                        and connection.execute(text("PRAGMA foreign_key_check")).first() is None
                    )
                database_checked = True
                if actual != (state.series, state.games) or min(state.series, state.games) < 1:
                    issues_for_scope.append("catalog_count_mismatch")
                if not integrity_ok:
                    issues_for_scope.append("catalog_integrity_failed")
                if state.last_result != "completed":
                    issues_for_scope.append("catalog_last_sync_incomplete")
        elif state.phase != "active" and (retained or state.purge_pending):
            issues_for_scope.append("catalog_cleanup_incomplete")
        predecessors_purged &= state.phase == "expired" and not retained and not state.purge_pending
        reports.append(
            {
                "scope": state.scope,
                "phase": state.phase,
                "expires_at": state.report()["expires_at"],
                "retained": state.retained,
                "last_success": state.last_success.isoformat() if state.last_success else None,
                "successful_runs": state.successful_runs,
                "revision": state.revision,
                "series": state.series,
                "games": state.games,
                "retained_files_present": retained,
                "database_checked": database_checked,
                "issues": issues_for_scope,
            }
        )
    if states != [public_state(root) for root in roots]:
        raise CatalogError("catalog_state_changed")
    return {
        "healthy": not issues and not any(report["issues"] for report in reports),
        "active_scope": active[0] if len(active) == 1 else None,
        "issues": issues,
        "scopes": reports,
    }


async def run_catalog_cycle(
    settings: Settings, home: Path, project: Path, *, refresh: bool = False
) -> dict[str, object]:
    """Advance the explicitly approved sequence only after natural expiry and cleanup."""
    with writer_lock(home / ".provider-gate"):
        for scope in CATALOG_ORDER:
            root = home / scope
            state = public_state(root)
            if state.phase == "expired":
                cleaned = purge_catalog(root)
                if cleaned.purge_pending:
                    raise CatalogError("catalog_cleanup_incomplete")
                continue
            if state.phase in ("closed", "revoked"):
                return {"result": state.phase, "scope": scope, "expires_at": None}
            if state.phase == "active":
                if state.retained:
                    return {"result": "waiting", "scope": scope, "expires_at": None}
                report = (
                    await sync_catalog(settings, root, project)
                    if refresh and scope != CatalogScope.INITIAL
                    else {}
                )
                return {
                    "result": report.get("result", "waiting"),
                    "scope": scope,
                    "expires_at": state.expires_at.isoformat() if state.expires_at else None,
                    "sync": report,
                }
            if scope == CatalogScope.INITIAL:
                return {"result": "waiting_for_initial", "scope": scope, "expires_at": None}
            if not (root / "approval.json").exists():
                return {"result": "waiting_for_scope", "scope": scope, "expires_at": None}
            first = await sync_catalog(settings, root, project)
            state = public_state(root)
            if state.phase != "active":
                return {"result": "activation_failed", "scope": scope, "expires_at": None, "sync": first}
            return {
                "result": "activated",
                "scope": scope,
                "expires_at": state.expires_at.isoformat() if state.expires_at else None,
                "sync": first,
            }
    return {"result": "sequence_complete", "expires_at": None}
