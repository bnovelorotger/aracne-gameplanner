import asyncio
from collections import Counter
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

import httpx
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_data_core.catalog_scopes import CatalogScope
from nexus_data_core.config import Settings
from nexus_data_core.ingestion.catalog import PROVIDER, _apply_series, _indexed, _migrate, _refresh_coverage
from nexus_data_core.ingestion.final_statistics import StatPatch, match_final_statistics
from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_coverage import _read_scheduled_date
from nexus_data_core.ingestion.grid_discovery import (
    DiscoveryReport,
    Payload,
    StateReader,
    _central_query,
    _configuration_status,
    _external_id,
    _object,
    _observe,
    _series_query,
)
from nexus_data_core.ingestion.historical_state import CORE_FIELDS, fetch_historical_state, transient_status
from nexus_data_core.ingestion.history import _paginate
from nexus_data_core.models import CatalogSeries, Game, IngestionRun
from nexus_data_core.providers.grid_match_explorer import map_grid_match_explorer
from nexus_data_core.providers.grid_pilot import GridPilotMappingError, map_grid_pilot
from nexus_data_core.storage.catalog import (
    DATABASE,
    CatalogError,
    CatalogState,
    catalog_engine,
    public_state,
    read_approval,
    write_state,
    writer_lock,
)
from nexus_data_core.validation.schemas import FixtureDataset

START = datetime(2026, 1, 1, tzinfo=UTC)
END = datetime(2027, 1, 1, tzinfo=UTC) - timedelta(microseconds=1)
PAGE_SIZE = 50
BATCH_SIZE = 120
QUERY_VERSION = "grid-calendar-2026-v1"
Progress = Callable[[dict[str, object]], None]


class CentralReader(Protocol):
    async def central(self, query: str) -> Payload: ...


async def _read_series(
    client: StateReader, candidate: Payload
) -> tuple[FixtureDataset | None, str, StatPatch]:
    identity = _external_id(candidate.get("id"))
    if identity is None:
        return None, "invalid_id", {}

    async def request(query: str) -> Payload:
        return await client.series_state(identity, query, use_series_id_variable=False)

    diagnostic = DiscoveryReport()
    query = _series_query(
        identity,
        (*CORE_FIELDS, "duration"),
        match_filters=True,
        player_statistics="kills deaths killAssistsGiven",
        team_statistics="... on GameTeamStateLol { totalMoneyEarned } objectives { type completionCount }",
    )
    response = await _observe(request, query, diagnostic, "year_final")
    if response is None:
        status = diagnostic.status["year_final"]
        if status != "graphql_error":
            return None, status, {}
        fallback = await fetch_historical_state(client, candidate, allow_partial=True)
        if fallback.dataset is not None:
            return fallback.dataset, "verified_without_stat_group", {}
        return None, fallback.status, {}
    source = _object(response.get("seriesState"))
    if not source:
        return None, "not_returned", {}
    try:
        dataset = map_grid_match_explorer(candidate, source, extracted_at=datetime.now(UTC))
    except (GridPilotMappingError, ValidationError):
        try:
            dataset = map_grid_pilot(candidate, source, extracted_at=datetime.now(UTC))
        except GridPilotMappingError as error:
            return None, str(error), {}
        except ValidationError:
            return None, "invalid_canonical_dataset", {}
        return dataset, "verified_base_only", {}
    statistics = match_final_statistics(dataset, source)
    return dataset, "verified", statistics.values


async def _calendar_rows(client: CentralReader, start: datetime, end: datetime) -> tuple[list[Payload], str]:
    candidates, status = await _paginate(
        client.central,
        "allSeries",
        lambda cursor: _central_query(
            cursor,
            start=start.isoformat(),
            end=end.isoformat(),
            page_size=PAGE_SIZE,
            operation="NexusCalendar2026",
            include_total=True,
        ),
        prefer_total=True,
    )
    if status in {"inconsistent_total", "invalid_or_duplicate_id", "page_limit"} and end - start > timedelta(
        days=1
    ):
        middle = start + (end - start) / 2
        first, first_status = await _calendar_rows(client, start, middle)
        if first_status != "complete":
            return [], first_status
        rest, rest_status = await _calendar_rows(client, middle + timedelta(microseconds=1), end)
        if rest_status != "complete":
            return [], rest_status
        return [*first, *rest], "complete"
    if status == "complete" and any(
        (day := _read_scheduled_date(row)) is None or not start.date() <= day <= end.date()
        for row in candidates
    ):
        return [], "out_of_scope"
    return candidates, status


async def _calendar_inventory(
    client: GridClient, cutoff: datetime
) -> AsyncGenerator[tuple[list[Payload], str], None]:
    starts = [datetime(2026, month, 1, tzinfo=UTC) for month in range(1, cutoff.month + 1)]
    ends = [*starts[1:], cutoff + timedelta(microseconds=1)]
    slots = asyncio.Semaphore(2)

    async def read_month(start: datetime, end: datetime) -> tuple[list[Payload], str]:
        async with slots:
            return await _calendar_rows(client, start, end - timedelta(microseconds=1))

    async with asyncio.TaskGroup() as tasks:
        months = [tasks.create_task(read_month(start, end)) for start, end in zip(starts, ends, strict=True)]
        for month in months:
            yield await month


def _validate_target(root: Path) -> CatalogState:
    state = public_state(root)
    if state.retained:
        raise CatalogError("catalog_frozen")
    approval = read_approval(root)
    if (
        approval.scope != CatalogScope.INITIAL
        or not (approval.calendar_2026_reference or "").strip()
        or state.phase != "active"
        or not (root / DATABASE).is_file()
    ):
        raise CatalogError("active_calendar_2026_approval_required")
    if state.expires_at is None or state.expires_at <= datetime.now(UTC) + timedelta(minutes=10):
        raise CatalogError("catalog_deadline_near")
    return state


async def add_calendar_2026(
    settings: Settings,
    root: Path,
    progress: Progress,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, object]:
    """Append validated 2026 series to the approved live scope within its original expiry."""
    issue = _configuration_status(settings)
    if issue is not None:
        raise CatalogError(issue)
    with writer_lock(root):
        state = _validate_target(root)
        _migrate(root, Path.cwd())
        start = datetime.now(UTC)
        cutoff = min(start, END)
        indexed = _indexed(root)
        outcomes: Counter[str] = Counter()
        counts: Counter[str] = Counter()
        limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
        async with GridClient(limited, transport, attempt_limit=5200, retry_wait_limit=25) as client:
            report: dict[str, object] = {
                "cutoff_utc": cutoff.isoformat(),
                "catalog_series_before": state.series,
                "catalog_games_before": state.games,
            }
            seen: set[str] = set()
            already_indexed = 0
            inventory_issues: Counter[str] = Counter()
            semaphore = asyncio.Semaphore(12)

            async def fetch(row: Payload) -> tuple[FixtureDataset | None, str, StatPatch]:
                async with semaphore:
                    return await _read_series(client, row)

            async with aclosing(_calendar_inventory(client, cutoff)) as months:
                with Session(catalog_engine(root)) as session:
                    async for candidates, inventory in months:
                        if inventory != "complete":
                            inventory_issues[inventory] += 1
                            continue
                        work = []
                        for row in candidates:
                            identity = _external_id(row.get("id"))
                            if identity is None or identity in seen:
                                inventory_issues["duplicate_or_invalid_series_id"] += 1
                                continue
                            seen.add(identity)
                            if identity in indexed:
                                already_indexed += 1
                            else:
                                work.append(row)
                        if outcomes["budget_exhausted"]:
                            continue
                        for offset in range(0, len(work), BATCH_SIZE):
                            _validate_target(root)
                            batch = await asyncio.gather(
                                *(fetch(row) for row in work[offset : offset + BATCH_SIZE])
                            )
                            _validate_target(root)
                            added_in_batch = 0
                            with session.begin():
                                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                                for dataset, status, statistics in batch:
                                    outcomes[status] += 1
                                    if dataset is None:
                                        continue
                                    try:
                                        with session.begin_nested():
                                            result, created, updated = _apply_series(
                                                session,
                                                root,
                                                "calendar-2026",
                                                dataset,
                                                settings,
                                                statistics,
                                                prune_orphans=False,
                                            )
                                    except (SQLAlchemyError, CatalogError):
                                        counts["write_errors"] += 1
                                        continue
                                    counts[result] += 1
                                    counts["entities_created"] += created
                                    counts["entities_updated"] += updated
                                    if result == "added":
                                        added_in_batch += 1
                                        counts["games_added"] += len(dataset.series[0].games)
                                if added_in_batch:
                                    _refresh_coverage(session, settings, state.scope)
                                    state.series = (
                                        session.scalar(select(func.count(CatalogSeries.series_id))) or 0
                                    )
                                    state.games = session.scalar(select(func.count(Game.id))) or 0
                            if added_in_batch:
                                state.calendar_2026 = True
                                state.revision += 1
                                write_state(root, state)
                            progress(
                                {
                                    "status": "loading",
                                    "inspected": sum(outcomes.values()),
                                    "central_series_listed": len(seen),
                                    "series": state.series,
                                    "games": state.games,
                                    "attempts": client.attempts,
                                    "outcomes": dict(outcomes),
                                }
                            )
                    _validate_target(root)
                    partial = bool(inventory_issues or counts["write_errors"]) or any(
                        transient_status(status) for status in outcomes
                    )
                    with session.begin():
                        if (
                            session.execute(text("PRAGMA quick_check")).scalars().all() != ["ok"]
                            or session.execute(text("PRAGMA foreign_key_check")).first() is not None
                        ):
                            raise CatalogError("catalog_integrity_failed")
                        completed = datetime.now(UTC)
                        failed = counts["write_errors"] + sum(
                            count for status, count in outcomes.items() if transient_status(status)
                        )
                        unchanged = already_indexed + counts["unchanged"]
                        seen_count = len(seen)
                        session.add(
                            IngestionRun(
                                provider=PROVIDER,
                                data_origin="real",
                                query_version=QUERY_VERSION,
                                started_at=start,
                                completed_at=completed,
                                status="partial" if partial else "completed",
                                record_grain="series_evaluation",
                                records_seen=seen_count,
                                records_created=counts["added"],
                                records_updated=counts["corrected"],
                                records_unchanged=unchanged,
                                records_skipped=seen_count
                                - counts["added"]
                                - counts["corrected"]
                                - unchanged
                                - failed,
                                records_failed=failed,
                                duration_ms=max(0, int((completed - start).total_seconds() * 1000)),
                            )
                        )
                    if not partial:
                        state.last_attempt = start
                        state.last_success = datetime.now(UTC)
                        state.last_result = "completed"
                        state.successful_runs += 1
                        write_state(root, state)
            return {
                **report,
                **counts,
                "result": "partial" if partial else "completed",
                "central_series": len(seen),
                "already_indexed": already_indexed,
                "inventory_issues": dict(inventory_issues),
                "series": state.series,
                "games": state.games,
                "attempts": client.attempts,
                "outcomes": dict(outcomes),
                "expires_at": state.expires_at.isoformat() if state.expires_at else None,
            }
