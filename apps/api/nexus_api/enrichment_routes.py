"""Loopback Match Explorer slice using only serving revisions."""

import asyncio
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from nexus_data_core.competitive_taxonomy import DIMENSIONS
from nexus_data_core.config import get_settings
from nexus_data_core.gold_assigned_roles import streamed_role_coverage
from nexus_data_core.gold_enrichment import (
    GAME_RANGES,
    PLAYER_CORE_RANGES,
    PLAYER_DERIVED_RANGES,
    TEAM_CORE_RANGES,
    TEAM_ENRICHED_RANGES,
    MetricRange,
    canonical_coverage_by_year,
    canonical_game_coverage,
    enrichment_options,
    match_enrichment,
    permit_scope,
    search_enriched,
    series_enrichment,
    snapshot_cache,
)
from nexus_data_core.gold_roles import role_coverage
from nexus_data_core.storage.catalog import CatalogError
from nexus_data_core.storage.enrichment_pilot import (
    CANONICAL_MODE,
    ENRICHMENT_MODES,
    HISTORICAL_MODE,
    ReadLane,
    canonical_serving_pool,
    serving_enrichment_engine,
)
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

router = APIRouter(prefix="/enrichment", tags=["private enrichment"])


def connection() -> Iterator[Connection]:
    yield from scoped_connection(lane="explorer")


def scoped_connection(*, lane: ReadLane) -> Iterator[Connection]:
    settings = get_settings()
    if settings.environment not in ENRICHMENT_MODES:
        raise HTTPException(404, "Enrichment pilot is unavailable")
    canonical = settings.environment == CANONICAL_MODE
    try:
        engine = (
            canonical_serving_pool(lane)
            if canonical
            else serving_enrichment_engine(settings.environment, settings.historical_campaign)
        )
    except CatalogError:
        raise HTTPException(503, "Enrichment storage is unavailable") from None
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            if not permit_scope(conn, permanent=canonical):
                conn.info.pop("draft_memo", None)
                conn.info.pop("snapshot_cache", None)
                conn.info.pop("snapshot_cache_version", None)
                raise HTTPException(410, "Enrichment grant has closed")
            if canonical:
                conn.info["canonical_read_snapshot"] = True
            yield conn
    except SQLAlchemyError:
        raise HTTPException(503, "Enrichment pilot storage is unavailable") from None
    finally:
        if not canonical:
            engine.dispose()


PilotConnection = Annotated[Connection, Depends(connection)]
Identifier = Annotated[str | None, Query(min_length=1, max_length=36)]
MetricName = Annotated[str | None, Query(min_length=1, max_length=48)]
Bound = Annotated[float | None, Query(ge=0, le=2_147_483_647)]
PlayedRole = Literal["TOP", "JUNGLE", "MID", "BOTTOM", "SUPPORT"]
RoleEvidence = Literal["provider_observed", "external_verified", "inferred_validated"]
AssignmentMethod = Literal["GRID_PROFILE_PROPAGATION", "LINEUP_REMAINING_ROLE"]
LineupConsistency = Literal[
    "complete",
    "complete_distinct_roles",
    "complete_with_remaining_role",
    "conflict",
    "incomplete",
    "additional",
    "nonconventional",
    "unresolved",
]


def requested_range(
    field: str | None, minimum: float | None, maximum: float | None, allowed: tuple[str, ...]
) -> MetricRange | None:
    if field is None and minimum is None and maximum is None:
        return None
    if field is None or field not in allowed or (minimum is None and maximum is None):
        raise HTTPException(422, "A metric range requires a supported metric and at least one bound")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise HTTPException(422, "A metric range minimum must be on or below its maximum")
    return field, minimum, maximum


def taxonomy_selected() -> bool:
    return get_settings().environment in (HISTORICAL_MODE, CANONICAL_MODE)


def canonical_selected() -> bool:
    return get_settings().environment == CANONICAL_MODE


def requested_facets(request: Request) -> dict[str, list[str]]:
    result = {}
    for key in DIMENSIONS:
        key_name = f"ctx_{key}"
        values = list(dict.fromkeys(request.query_params.getlist(key_name)))
        if len(values) > 24 or any(not value or len(value) > 128 for value in values):
            raise HTTPException(422, "Invalid competitive facet")
        if key == "calendar_year" and any(
            not value.isascii() or not value.isdecimal() or len(value) != 4 for value in values
        ):
            raise HTTPException(422, "Invalid calendar year")
        if values:
            result[key] = values
    return result


def _browse_request(request: Request) -> bool:
    # Keep arbitrary participant, draft and metric searches off the startup queue.
    return len(request.scope["query_string"]) <= 4096 and all(
        key in {"page", "page_size", "sort", "order", "patch", "date_from", "date_to"}
        or (key.startswith("ctx_") and key[4:] in DIMENSIONS)
        for key in request.query_params
    )


def _lookup_reader(lane: Literal["filters", "roles", "browse"]) -> Callable[..., Iterator[Connection]]:
    """Each expensive lookup has its own queue and checked SQLite snapshot."""

    async def slot(request: Request) -> AsyncIterator[None]:
        if not canonical_selected() or (lane == "browse" and not _browse_request(request)):
            yield
            return
        state = request.app.state
        key = f"{lane}_lock"
        if not hasattr(state, key):
            setattr(state, key, asyncio.Lock())
        lock = getattr(state, key)
        try:
            await asyncio.wait_for(lock.acquire(), timeout=65)
        except TimeoutError:
            raise HTTPException(503, "Explorer reader busy. Retry shortly.") from None
        try:
            if await request.is_disconnected():
                raise HTTPException(499, "Request cancelled")
            yield
        finally:
            lock.release()

    def reader(request: Request, _: Annotated[None, Depends(slot, scope="function")]) -> Iterator[Connection]:
        if lane == "browse" and not _browse_request(request):
            yield from connection()
            return
        with contextmanager(scoped_connection)(lane=lane) as conn:
            canonical = canonical_selected()
            version = conn.exec_driver_sql("PRAGMA data_version").scalar_one() if canonical else None
            yield conn
            if canonical:
                conn.rollback()
                if (
                    conn.engine is not canonical_serving_pool(lane)
                    or version != conn.exec_driver_sql("PRAGMA data_version").scalar_one()
                ):
                    raise HTTPException(409, "Catalog changed. Refresh Explorer.")

    return reader


# Function scope checks for drift before FastAPI sends the response.
LookupConnection = Annotated[Connection, Depends(_lookup_reader("filters"), scope="function")]
RoleConnection = Annotated[Connection, Depends(_lookup_reader("roles"), scope="function")]
BrowseConnection = Annotated[Connection, Depends(_lookup_reader("browse"), scope="function")]


@router.get("/filters")
def filters(conn: LookupConnection, request: Request) -> dict[str, Any]:
    return enrichment_options(
        conn, taxonomy=taxonomy_selected(), permanent=canonical_selected(), filters=requested_facets(request)
    )


@router.get("/role-coverage")
def historical_role_coverage(conn: RoleConnection) -> list[dict]:
    if not canonical_selected():
        raise HTTPException(404, "Historical roles require canonical history")
    state = snapshot_cache(conn)
    if "annual_role_coverage" not in state:
        assigned = streamed_role_coverage(conn)
        state["annual_role_coverage"] = [
            dict(row) | assigned.get(row["calendar_year"], {}) for row in role_coverage(conn)
        ]
    return [dict(row) for row in state["annual_role_coverage"]]


@router.get("/matches")
def matches(
    conn: BrowseConnection,
    request: Request,
    team_id: Identifier = None,
    pick: Identifier = None,
    ban: Identifier = None,
    opponent_ban: Identifier = None,
    opponent_pick: Identifier = None,
    opponent_id: Identifier = None,
    player_id: Identifier = None,
    champion_id: Identifier = None,
    played_role: PlayedRole | None = None,
    opponent_role: PlayedRole | None = None,
    role_evidence: RoleEvidence | None = None,
    role_available: bool | None = None,
    assigned_role: PlayedRole | None = None,
    assigned_opponent_role: PlayedRole | None = None,
    assignment_method: AssignmentMethod | None = None,
    lineup_consistency: LineupConsistency | None = None,
    assignment_available: bool | None = None,
    pick_more: Annotated[list[str] | None, Query(max_length=5)] = None,
    ban_more: Annotated[list[str] | None, Query(max_length=5)] = None,
    composition: Annotated[list[str] | None, Query(max_length=5)] = None,
    draft_order: Annotated[int | None, Query(ge=0, le=999)] = None,
    ban_order: Annotated[int | None, Query(ge=0, le=999)] = None,
    winner_only: bool = False,
    loser_only: bool = False,
    side: Literal["blue", "red"] | None = None,
    min_team_damage: Annotated[int | None, Query(ge=0, le=2_147_483_647)] = None,
    min_player_gold: Annotated[int | None, Query(ge=0, le=2_147_483_647)] = None,
    min_player_dpm: Annotated[float | None, Query(ge=0, le=2_147_483_647)] = None,
    min_vision: Annotated[float | None, Query(ge=0, le=2_147_483_647)] = None,
    format_label: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    patch: Annotated[str | None, Query(min_length=1, max_length=32)] = None,
    date_from: date | None = None,
    date_to: date | None = None,
    objective: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    min_objective: Annotated[int | None, Query(ge=0, le=100_000)] = None,
    result_condition: Literal["winner_less_gold", "loser_more_towers"] | None = None,
    game_metric: MetricName = None,
    game_min: Bound = None,
    game_max: Bound = None,
    team_metric: MetricName = None,
    team_min: Bound = None,
    team_max: Bound = None,
    player_metric: MetricName = None,
    player_min: Bound = None,
    player_max: Bound = None,
    sort: Literal["date", "duration", "competition"] = "date",
    order: Literal["asc", "desc"] = "desc",
    page: Annotated[int, Query(ge=1, le=100_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "Start date must be on or before end date")
    if winner_only and loser_only:
        raise HTTPException(422, "Choose one result role")
    if draft_order is not None and (not pick or pick_more):
        raise HTTPException(422, "Draft order requires one selected pick")
    if ban_order is not None and (not ban or ban_more):
        raise HTTPException(422, "Draft ban order requires one selected ban")
    if min_objective is not None and not objective:
        raise HTTPException(422, "A minimum objective count requires an objective type")
    if any(value is not None for value in (played_role, opponent_role, role_evidence, role_available)):
        if not canonical_selected():
            raise HTTPException(422, "Historical role filters require canonical history")
        if role_available is False and (played_role is not None or role_evidence is not None):
            raise HTTPException(422, "Unknown role evidence cannot select a played role or evidence type")
    if any(
        value is not None
        for value in (
            assigned_role,
            assigned_opponent_role,
            assignment_method,
            lineup_consistency,
            assignment_available,
        )
    ):
        if not canonical_selected():
            raise HTTPException(422, "Assigned role filters require canonical history")
        if assignment_available is False and (assigned_role is not None or assignment_method is not None):
            raise HTTPException(422, "An unknown assigned role cannot select a role or assignment method")
    champions = (*tuple(pick_more or []), *tuple(ban_more or []), *tuple(composition or []))
    if any(not value or len(value) > 36 for value in champions):
        raise HTTPException(422, "Invalid champion ID")
    facets = requested_facets(request)
    pages = None
    if canonical_selected() and _browse_request(request):
        pages = snapshot_cache(conn).setdefault("browse_pages", {})
        key = (
            page,
            page_size,
            sort,
            order,
            patch,
            date_from,
            date_to,
            tuple((name, tuple(values)) for name, values in facets.items()),
        )
        if key in pages:
            pages[key] = pages.pop(key)
            return pages[key] | {"catalog_games": request.state.frozen_games}
    result = search_enriched(
        conn,
        team_id=team_id,
        pick=pick,
        ban=ban,
        opponent_ban=opponent_ban,
        opponent_pick=opponent_pick,
        opponent_id=opponent_id,
        player_id=player_id,
        champion_id=champion_id,
        played_role=played_role,
        opponent_role=opponent_role,
        role_evidence=role_evidence,
        role_available=role_available,
        assigned_role=assigned_role,
        assigned_opponent_role=assigned_opponent_role,
        assignment_method=assignment_method,
        lineup_consistency=lineup_consistency,
        assignment_available=assignment_available,
        additional_picks=tuple(pick_more or []),
        additional_bans=tuple(ban_more or []),
        composition=tuple(dict.fromkeys(composition or [])),
        draft_order=draft_order,
        ban_order=ban_order,
        loser_only=loser_only,
        side=side,
        winner_only=winner_only,
        min_team_damage=min_team_damage,
        min_player_gold=min_player_gold,
        min_player_dpm=min_player_dpm,
        min_vision=min_vision,
        format_label=format_label,
        taxonomy=taxonomy_selected(),
        permanent=canonical_selected(),
        facets=facets,
        patch=patch,
        date_from=date_from,
        date_to=date_to,
        objective=objective,
        min_objective=min_objective,
        result_condition=result_condition,
        game_range=requested_range(game_metric, game_min, game_max, GAME_RANGES),
        team_range=requested_range(team_metric, team_min, team_max, TEAM_CORE_RANGES + TEAM_ENRICHED_RANGES),
        player_range=requested_range(
            player_metric, player_min, player_max, PLAYER_CORE_RANGES + PLAYER_DERIVED_RANGES
        ),
        sort=sort,
        order=order,
        page=page,
        page_size=page_size,
    )
    if canonical_selected():
        result["games_by_enrichment_group"] = canonical_game_coverage(conn)
        result["coverage_by_calendar_year"] = canonical_coverage_by_year(
            conn, facets=facets, patch=patch, date_from=date_from, date_to=date_to
        )
    if pages is not None:
        if len(pages) >= 8:
            del pages[next(iter(pages))]
        pages[key] = result
    if taxonomy_selected():
        return result | {"catalog_games": request.state.frozen_games}
    return result


@router.get("/matches/{game_id}")
def detail(game_id: str, conn: LookupConnection) -> dict[str, Any]:
    result = match_enrichment(conn, game_id, taxonomy=taxonomy_selected(), permanent=canonical_selected())
    if result is None:
        raise HTTPException(404, "Enriched match is unavailable")
    return result


@router.get("/series/{series_id}")
def series(series_id: str, conn: PilotConnection) -> dict[str, Any]:
    if (
        not taxonomy_selected()
        or (result := series_enrichment(conn, series_id, permanent=canonical_selected())) is None
    ):
        raise HTTPException(404, "Enriched series is unavailable")
    return result
