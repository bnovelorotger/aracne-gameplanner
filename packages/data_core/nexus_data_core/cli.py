import asyncio
import json
import sys
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from nexus_data_core.catalog_scopes import CatalogScope
from nexus_data_core.config import get_settings
from nexus_data_core.ingestion.catalog import remove_catalog_player, sync_catalog
from nexus_data_core.ingestion.catalog_cycle import run_catalog_cycle, verify_catalog_cycle
from nexus_data_core.ingestion.catalog_source import select_catalog
from nexus_data_core.ingestion.catalog_year import add_calendar_2026
from nexus_data_core.ingestion.grid_coverage import audit_grid_coverage
from nexus_data_core.ingestion.grid_discovery import GridPilotFetchError, discover_grid
from nexus_data_core.ingestion.grid_match_pilot import MATCH_PILOT_DIRECTORY, ingest_grid_match_pilot
from nexus_data_core.ingestion.grid_pilot import PilotStorageError, ingest_grid_pilot, purge_grid_pilot
from nexus_data_core.ingestion.history import audit_history
from nexus_data_core.ingestion.service import IngestionService
from nexus_data_core.ingestion.statistics_audit import audit_final_statistics
from nexus_data_core.models import Game, Series
from nexus_data_core.providers.synthetic import SyntheticProvider
from nexus_data_core.storage.catalog import (
    CatalogError,
    catalog_home,
    default_catalog_dir,
    freeze_catalog,
    public_state,
    purge_catalog,
    writer_lock,
)
from nexus_data_core.storage.database import SessionLocal, get_engine

app = typer.Typer(help="Nexus Intelligence data operations", pretty_exceptions_show_locals=False)


@app.command("grid-discover")
def grid_discover(
    validate_pilot: bool = typer.Option(False, help="Validate the normalized pilot in memory."),
) -> None:
    """Run a read-only Open Access audit and emit only a redacted report."""
    report = asyncio.run(discover_grid(get_settings(), validate_pilot=validate_pilot))
    typer.echo(json.dumps(asdict(report), indent=2))
    if report.attempts == 0 or (validate_pilot and report.status["pilot_mapping"] != "validated_in_memory"):
        raise typer.Exit(code=1)


@app.command("grid-audit-final-statistics")
def grid_audit_final_statistics() -> None:
    """Audit a bounded sample of final-state statistics without retaining real records."""
    try:
        with writer_lock(catalog_home() / ".provider-gate"):
            report = asyncio.run(asyncio.wait_for(audit_final_statistics(get_settings()), timeout=480))
    except (CatalogError, OSError, TimeoutError):
        typer.echo("catalog_statistics_audit_failed", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(report, indent=2))
    if not report["complete"]:
        raise typer.Exit(1)


@app.command("grid-audit-coverage")
def grid_audit_coverage(
    verify_filters: bool = typer.Option(False, help="Verify duration, patch, player and champion fields."),
) -> None:
    """Audit fixed LoL windows and emit aggregate counts without persisting payloads."""
    report = asyncio.run(audit_grid_coverage(get_settings(), verify_filters=verify_filters))
    typer.echo(json.dumps(asdict(report), indent=2))
    if report.configuration != "ok" or any(window.central_status != "complete" for window in report.windows):
        raise typer.Exit(code=1)
    if not report.windows or not report.windows[0].final_states_verified:
        raise typer.Exit(code=1)
    if verify_filters and any(row.final_states_verified != row.states_requested for row in report.windows):
        raise typer.Exit(code=1)


@app.command("grid-pilot-ingest")
def grid_pilot_ingest() -> None:
    """Load one GRID series into the locally approved normalized-only store."""
    try:
        result = asyncio.run(ingest_grid_pilot(get_settings(), Path.cwd()))
    except (PilotStorageError, GridPilotFetchError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None
    except OSError:
        typer.echo("pilot_filesystem_error", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(json.dumps(asdict(result)))


@app.command("grid-pilot-purge")
def grid_pilot_purge() -> None:
    """Delete the isolated pilot database and its files from this checkout."""
    try:
        removed = purge_grid_pilot(Path.cwd())
    except PilotStorageError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None
    except OSError:
        typer.echo("pilot_filesystem_error", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(json.dumps({"pilot_files_removed": removed}))


@app.command("grid-match-pilot-ingest")
def grid_match_pilot_ingest() -> None:
    """Load the approved two-series Match Explorer pilot into its own local store."""
    try:
        result = asyncio.run(ingest_grid_match_pilot(get_settings(), Path.cwd()))
    except (PilotStorageError, GridPilotFetchError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None
    except OSError:
        typer.echo("pilot_filesystem_error", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(json.dumps(asdict(result)))


@app.command("grid-match-pilot-purge")
def grid_match_pilot_purge() -> None:
    """Delete the isolated Match Explorer pilot database and its files."""
    try:
        removed = purge_grid_pilot(Path.cwd(), MATCH_PILOT_DIRECTORY)
    except PilotStorageError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from None
    except OSError:
        typer.echo("pilot_filesystem_error", err=True)
        raise typer.Exit(code=1) from None
    typer.echo(json.dumps({"pilot_files_removed": removed}))


@app.command("grid-catalog-sync")
def grid_catalog_sync(
    dry_run: bool = typer.Option(False, "--dry-run"),
    apply: bool = typer.Option(False, "--apply"),
    scope: CatalogScope = CatalogScope.INITIAL,
) -> None:
    """Audit the fixed scope or update its authorized local store."""
    if dry_run == apply:
        raise typer.BadParameter("Select exactly one of --dry-run or --apply.")
    try:
        settings = get_settings()
        if dry_run:
            with writer_lock(catalog_home() / ".provider-gate"):
                selection = asyncio.run(
                    asyncio.wait_for(select_catalog(settings, {}, scope=scope), timeout=480)
                )
            typer.echo(json.dumps(selection.report()))
            if selection.issue or not all(row.accepted for row in selection.windows):
                raise typer.Exit(1)
            return
        root = default_catalog_dir(scope)
        if public_state(root).phase in ("expired", "closed", "revoked"):
            state = purge_catalog(root)
            typer.echo(json.dumps({"result": state.phase, "purge_pending": state.purge_pending}))
            return
        with writer_lock(catalog_home() / ".provider-gate"):
            report = asyncio.run(
                asyncio.wait_for(sync_catalog(settings, root, Path.cwd().resolve()), timeout=480)
            )
        typer.echo(json.dumps(report))
        if report["result"] != "completed":
            raise typer.Exit(1)
    except CatalogError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None
    except (OSError, TimeoutError, SQLAlchemyError):
        typer.echo("catalog_operation_failed", err=True)
        raise typer.Exit(1) from None


@app.command("grid-catalog-add-2026")
def grid_catalog_add_2026() -> None:
    """Load finished 2026 LoL games into the approved currently active catalog."""
    try:
        root = default_catalog_dir()
        with writer_lock(catalog_home() / ".provider-gate"):
            report = asyncio.run(
                add_calendar_2026(get_settings(), root, lambda event: typer.echo(json.dumps(event)))
            )
    except CatalogError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None
    except (OSError, SQLAlchemyError):
        typer.echo("calendar_2026_load_failed", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(report))
    if report["result"] != "completed":
        raise typer.Exit(1)


@app.command("grid-catalog-status")
def grid_catalog_status(scope: CatalogScope = CatalogScope.INITIAL) -> None:
    """Report the local catalog state without contacting GRID."""
    try:
        typer.echo(json.dumps(public_state(default_catalog_dir(scope)).report()))
    except (CatalogError, OSError):
        typer.echo("catalog_state_unavailable", err=True)
        raise typer.Exit(1) from None


@app.command("grid-catalog-verify")
def grid_catalog_verify() -> None:
    """Verify local retention, active aggregate counts, and database integrity."""
    try:
        report = verify_catalog_cycle(catalog_home())
    except CatalogError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None
    except (OSError, SQLAlchemyError):
        typer.echo("catalog_verification_failed", err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(report, indent=2))
    if not report["healthy"]:
        raise typer.Exit(1)


@app.command("grid-catalog-freeze")
def grid_catalog_freeze(approval_ref: str) -> None:
    """Keep the active 2026 snapshot under a recorded retention extension."""
    try:
        typer.echo(json.dumps(freeze_catalog(default_catalog_dir(), approval_ref).report()))
    except (CatalogError, OSError):
        typer.echo("catalog_freeze_failed", err=True)
        raise typer.Exit(1) from None


@app.command("grid-catalog-purge")
def grid_catalog_purge(
    close: bool = typer.Option(False, "--close"),
    revoke: bool = typer.Option(False, "--revoke"),
    scope: CatalogScope = CatalogScope.INITIAL,
) -> None:
    """Purge an expired scope, or close and purge it explicitly."""
    try:
        typer.echo(purge_catalog(default_catalog_dir(scope), revoke=revoke, close=close).model_dump_json())
    except (CatalogError, OSError):
        typer.echo("catalog_cleanup_incomplete", err=True)
        raise typer.Exit(1) from None


@app.command("grid-catalog-remove-player")
def grid_catalog_remove_player(scope: CatalogScope = CatalogScope.INITIAL) -> None:
    """Read an exact GRID player ID from standard input and withdraw its data."""
    try:
        external_id = sys.stdin.readline(258).rstrip("\r\n")
        removed = remove_catalog_player(default_catalog_dir(scope), external_id)
        typer.echo(json.dumps({"associations_removed": removed}))
    except CatalogError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None
    except (OSError, SQLAlchemyError):
        typer.echo("catalog_removal_failed", err=True)
        raise typer.Exit(1) from None


class HistoryCompetition(StrEnum):
    WORLDS = "worlds"
    LEC = "lec"
    MSI = "msi"


@app.command("grid-audit-history")
def grid_audit_history(
    season: Annotated[int, typer.Option(min=2025, max=2026)],
    competition: Annotated[HistoryCompetition, typer.Option()],
) -> None:
    """Read one competition-season and emit only aggregate historical coverage."""
    try:
        with writer_lock(catalog_home() / ".provider-gate"):
            match competition:
                case HistoryCompetition.WORLDS:
                    report = asyncio.run(audit_history(get_settings(), season, "worlds"))
                case HistoryCompetition.LEC:
                    report = asyncio.run(audit_history(get_settings(), season, "lec"))
                case HistoryCompetition.MSI:
                    report = asyncio.run(audit_history(get_settings(), season, "msi"))
        typer.echo(json.dumps(report.report(), indent=2))
        if not report.finished:
            raise typer.Exit(1)
    except CatalogError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from None
    except OSError:
        typer.echo("catalog_history_io_failed", err=True)
        raise typer.Exit(1) from None


@app.command("grid-catalog-cycle")
def grid_catalog_cycle(refresh: bool = typer.Option(False, "--refresh")) -> None:
    """Purge expired scopes and activate the next scope only after a verified closure."""
    try:
        report = asyncio.run(
            asyncio.wait_for(
                run_catalog_cycle(get_settings(), catalog_home(), Path.cwd().resolve(), refresh=refresh),
                timeout=480,
            )
        )
        typer.echo(json.dumps(report))
        if report["result"] in ("failed", "partial", "activation_failed"):
            raise typer.Exit(1)
    except (CatalogError, OSError, SQLAlchemyError, TimeoutError) as error:
        reason = str(error) if isinstance(error, CatalogError) else "catalog_cycle_failed"
        typer.echo(reason, err=True)
        raise typer.Exit(1) from None


@app.command("ingest-synthetic")
def ingest_synthetic(fixture: Path = Path("data/fixtures/synthetic_matches.json")) -> None:
    with SessionLocal(bind=get_engine()) as session:
        run = asyncio.run(IngestionService(session).ingest(SyntheticProvider(fixture)))
    typer.echo(
        f"run={run.id} status={run.status} created={run.records_created} updated={run.records_updated} "
        f"unchanged={run.records_unchanged} skipped={run.records_skipped} failed={run.records_failed}"
    )


@app.command("verify-idempotency")
def verify_idempotency(fixture: Path = Path("data/fixtures/synthetic_matches.json")) -> None:
    with SessionLocal(bind=get_engine()) as session:
        service = IngestionService(session)
        asyncio.run(service.ingest(SyntheticProvider(fixture)))
        before = (session.scalar(select(func.count(Series.id))), session.scalar(select(func.count(Game.id))))
    with SessionLocal(bind=get_engine()) as session:
        service = IngestionService(session)
        asyncio.run(service.ingest(SyntheticProvider(fixture)))
        after = (session.scalar(select(func.count(Series.id))), session.scalar(select(func.count(Game.id))))
    if before != after:
        raise typer.Exit(code=1)
    typer.echo(f"idempotent=true series={after[0]} games={after[1]}")


if __name__ == "__main__":
    app()
