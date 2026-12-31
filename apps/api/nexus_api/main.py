from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from math import ceil
from pathlib import Path
from typing import Annotated, Any, Literal

import structlog
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from nexus_data_core.config import get_settings
from nexus_data_core.gold_enrichment import permit_scope
from nexus_data_core.ingestion.grid_match_pilot import MATCH_PILOT_ENVIRONMENT, verify_match_pilot_read_scope
from nexus_data_core.ingestion.grid_pilot import PilotStorageError
from nexus_data_core.match_queries import game_metric, participation_predicate, team_metric_predicates
from nexus_data_core.models import (
    Champion,
    DataCoverage,
    Game,
    GamePlayer,
    GameTeam,
    Player,
    Series,
    SeriesTeam,
    Team,
    Tournament,
)
from nexus_data_core.storage.catalog import (
    CATALOG_MODE,
    CatalogError,
    CatalogState,
    catalog_engine,
    catalog_home,
    public_state,
    read_approval,
    serving_catalog,
)
from nexus_data_core.storage.catalog import (
    DATABASE as CATALOG_DATABASE,
)
from nexus_data_core.storage.catalog_demo import (
    CATALOG_DEMO_MODE,
    DEMO_GAME_COUNT,
    DEMO_SAMPLE_METHOD,
    seed_fingerprint,
)
from nexus_data_core.storage.database import catalog_read_demo, catalog_read_root, get_session
from nexus_data_core.storage.enrichment_pilot import (
    CANONICAL_MODE,
    ENRICHMENT_MODES,
    serving_enrichment_engine,
    verify_pilot_source,
)
from nexus_data_core.validation.timestamps import UtcDatetime
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased, selectinload

from nexus_api.draft_routes import router as draft_router
from nexus_api.enrichment_routes import router as enrichment_router
from nexus_api.filter_coverage import Predicate, complete_lineup, count_filter_coverage
from nexus_api.schemas import (
    CoverageResponse,
    DataOrigin,
    HealthResponse,
    MatchDetail,
    MatchSummary,
    PaginatedMatches,
    PlayerSummary,
    Provenance,
    SeriesDetail,
    TeamSummary,
)

logger = structlog.get_logger()
settings = get_settings()
MAX_STAT = 2_147_483_647


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    structlog.configure(
        processors=[structlog.processors.TimeStamper(fmt="iso"), structlog.processors.JSONRenderer()]
    )
    logger.info("api_started", environment=settings.environment)
    yield


app = FastAPI(
    title="Nexus Intelligence API",
    version="0.1.0",
    description="Internal API backed by Nexus Data Core. GRID is never called from request handlers.",
    lifespan=lifespan,
)
app.include_router(enrichment_router)
app.include_router(draft_router)
DbSession = Annotated[Session, Depends(get_session)]


@app.middleware("http")
async def protect_match_pilot(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    demo_sample = settings.environment == CATALOG_DEMO_MODE
    catalog_mode = demo_sample or settings.environment == CATALOG_MODE
    if settings.environment in ENRICHMENT_MODES:
        headers = {"Cache-Control": "no-store"}
        if (
            request.client is None
            or request.client.host not in ("127.0.0.1", "::1")
            or request.url.hostname not in ("127.0.0.1", "::1", "localhost")
        ):
            return JSONResponse({"detail": "Pilot access is limited to loopback."}, 403, headers=headers)
        if not request.url.path.startswith("/enrichment/"):
            return JSONResponse({"detail": "Use the dedicated enrichment pilot."}, 404, headers=headers)
        try:
            request.state.frozen_games = verify_pilot_source().games
            response = await call_next(request)
            verify_pilot_source()
            pilot = serving_enrichment_engine(settings.environment, settings.historical_campaign)
            try:
                with pilot.connect() as conn:
                    if not permit_scope(conn, permanent=settings.environment == CANONICAL_MODE):
                        return JSONResponse({"detail": "Enrichment grant has closed."}, 410, headers=headers)
            finally:
                pilot.dispose()
        except (CatalogError, OSError, SQLAlchemyError):
            return JSONResponse({"detail": "Pilot source is unavailable."}, 403, headers=headers)
        response.headers.update(headers)
        return response
    if not catalog_mode and settings.environment != MATCH_PILOT_ENVIRONMENT:
        return await call_next(request)
    no_cache = {"Cache-Control": "no-store"}
    root: Path | None = None
    state: CatalogState | None = None
    if (
        request.client is None
        or request.client.host not in ("127.0.0.1", "::1")
        or request.url.hostname not in ("127.0.0.1", "::1", "localhost")
    ):
        return JSONResponse({"detail": "Pilot access is limited to loopback."}, 403, headers=no_cache)
    try:
        if catalog_mode:
            root, state = serving_catalog(catalog_home())
            if demo_sample and state.phase == "active":
                if not state.retained:
                    return JSONResponse(
                        {"detail": "Private demo source is unavailable."}, 503, headers=no_cache
                    )
                if request.url.path == "/catalog/status" and request.method == "GET":
                    with catalog_engine(
                        root, demo_sample=True, demo_seed=settings.catalog_demo_seed
                    ).connect() as connection:
                        games = connection.scalar(select(func.count(Game.id)))
                        series = connection.scalar(select(func.count(Series.id)))
                    if public_state(root) != state:
                        raise CatalogError("catalog_state_changed")
                    state = state.model_copy(update={"games": games, "series": series})
            if request.url.path == "/catalog/status" and request.method == "GET":
                if state.phase == "active":
                    read_approval(root)
                report = state.report()
                if demo_sample:
                    report["demo_sample"] = {
                        "method": DEMO_SAMPLE_METHOD,
                        "seed_fingerprint": seed_fingerprint(settings.catalog_demo_seed),
                        "sample_size": DEMO_GAME_COUNT,
                        "scope": "private-sample",
                    }
                return JSONResponse(report, headers=no_cache)
            if state.phase in ("expired", "closed"):
                return JSONResponse({"detail": "Catalog has closed."}, 410, headers=no_cache)
            if state.phase == "revoked":
                return JSONResponse({"detail": "Catalog access was revoked."}, 403, headers=no_cache)
            if state.phase != "active" or not state.series or not (root / CATALOG_DATABASE).is_file():
                return JSONResponse({"detail": "Catalog is unavailable."}, 503, headers=no_cache)
            read_approval(root)
        else:
            verify_match_pilot_read_scope(settings, Path.cwd())
    except (CatalogError, PilotStorageError, OSError):
        return JSONResponse({"detail": "Private GRID data is unavailable."}, 403, headers=no_cache)
    token = catalog_read_root.set(root)
    demo_token = catalog_read_demo.set(demo_sample)
    try:
        response = await call_next(request)
        if root is not None:
            latest = public_state(root)
            if latest.phase != "active":
                return JSONResponse({"detail": "Catalog has closed."}, 410, headers=no_cache)
            if demo_sample and latest != state:
                return JSONResponse({"detail": "Catalog changed. Try again."}, 503, headers=no_cache)
    except (CatalogError, OSError):
        return JSONResponse({"detail": "Private GRID data is unavailable."}, 403, headers=no_cache)
    finally:
        catalog_read_demo.reset(demo_token)
        catalog_read_root.reset(token)
    response.headers.update(no_cache)
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/catalog/status", response_model=CatalogState)
def catalog_status() -> CatalogState:
    if settings.environment != CATALOG_MODE:
        raise HTTPException(404, "catalog is unavailable")
    return serving_catalog(catalog_home())[1]


def game_options() -> tuple[Any, ...]:
    return (
        selectinload(Game.series).selectinload(Series.tournament),
        selectinload(Game.series).selectinload(Series.teams).selectinload(SeriesTeam.team),
        selectinload(Game.teams).selectinload(GameTeam.team),
        selectinload(Game.players).selectinload(GamePlayer.player),
        selectinload(Game.players).selectinload(GamePlayer.champion),
    )


def match_summary(game: Game) -> MatchSummary:
    teams = [
        TeamSummary(
            id=item.team.id,
            name=item.team.name,
            acronym=item.team.acronym,
            won=item.won,
            side=item.side,
            stats={
                "kills": item.kills,
                "deaths": item.deaths,
                "gold": item.gold,
                "towers": item.towers,
                "dragons": item.dragons,
            },
        )
        for item in sorted(game.teams, key=lambda row: row.side or "")
    ]
    return MatchSummary(
        id=game.id,
        external_id=game.external_id,
        sequence_number=game.sequence_number,
        started_at=game.started_at,
        duration_seconds=game.duration_seconds,
        patch=game.patch,
        status=game.status,
        data_origin=game.data_origin,
        tournament={
            "id": game.series.tournament.id,
            "name": game.series.tournament.name,
            "region": game.series.tournament.region,
        },
        series={
            "id": game.series.id,
            "external_id": game.series.external_id,
            "best_of": game.series.best_of,
            "score": [game.series.team_one_score, game.series.team_two_score],
        },
        teams=teams,
        winner_team_id=game.winner_team_id,
    )


@app.get("/health", response_model=HealthResponse)
def health(session: DbSession) -> HealthResponse:
    session.execute(text("SELECT 1"))
    return HealthResponse(status="ok", database="connected", mode=settings.environment)


@app.get("/matches", response_model=PaginatedMatches)
def list_matches(
    session: DbSession,
    q: str | None = Query(default=None, max_length=100),
    team: str | None = Query(default=None, max_length=100),
    opponent: str | None = Query(default=None, max_length=100),
    player: str | None = Query(default=None, max_length=100),
    participant_scope: Literal["any", "team", "opponent", "winner", "loser"] = "any",
    competition: str | None = Query(default=None, max_length=100),
    date_from: UtcDatetime | None = None,
    date_to: UtcDatetime | None = None,
    winner: str | None = Query(default=None, max_length=100),
    loser: str | None = Query(default=None, max_length=100),
    game_number: int | None = Query(default=None, ge=1, le=MAX_STAT),
    min_duration: int | None = Query(default=None, ge=0, le=MAX_STAT),
    max_duration: int | None = Query(default=None, ge=0, le=MAX_STAT),
    min_gold_difference: int | None = Query(default=None, ge=-MAX_STAT, le=MAX_STAT),
    max_gold_difference: int | None = Query(default=None, ge=-MAX_STAT, le=MAX_STAT),
    min_towers: int | None = Query(default=None, ge=0, le=MAX_STAT),
    max_towers: int | None = Query(default=None, ge=0, le=MAX_STAT),
    min_dragons: int | None = Query(default=None, ge=0, le=MAX_STAT),
    max_dragons: int | None = Query(default=None, ge=0, le=MAX_STAT),
    min_total_kills: int | None = Query(default=None, ge=0, le=MAX_STAT),
    max_total_kills: int | None = Query(default=None, ge=0, le=MAX_STAT),
    min_absolute_gold_difference: int | None = Query(default=None, ge=0, le=MAX_STAT),
    max_absolute_gold_difference: int | None = Query(default=None, ge=0, le=MAX_STAT),
    final_condition: Literal["winner_less_gold", "winner_fewer_kills", "winner_fewer_dragons"] | None = None,
    champion: str | None = Query(default=None, max_length=100),
    patch: str | None = Query(default=None, max_length=32),
    series_result: str | None = Query(default=None, pattern=r"^[0-9]{1,9}-[0-9]{1,9}$"),
    data_origin: DataOrigin | None = None,
    sort: Literal["date", "duration", "competition", "total_kills", "absolute_gold_difference"] = "date",
    order: Literal["asc", "desc"] = "desc",
    page: int = Query(default=1, ge=1, le=999_999_999),
    page_size: int = Query(default=20, ge=1, le=100),
) -> PaginatedMatches:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "date_from must be before or equal to date_to")
    if min_duration is not None and max_duration is not None and min_duration > max_duration:
        raise HTTPException(422, "min_duration must be less than or equal to max_duration")
    ranges = (
        ("gold_difference", min_gold_difference, max_gold_difference),
        ("towers", min_towers, max_towers),
        ("dragons", min_dragons, max_dragons),
    )
    game_ranges = (
        ("total_kills", min_total_kills, max_total_kills),
        ("absolute_gold_difference", min_absolute_gold_difference, max_absolute_gold_difference),
    )
    if any(low is not None and high is not None and low > high for _, low, high in (*ranges, *game_ranges)):
        raise HTTPException(422, "metric minimums must be less than or equal to maximums")
    if any(minimum is not None or maximum is not None for _, minimum, maximum in ranges) and not team:
        raise HTTPException(422, "team is required for team-relative metric filters")
    filters: list[Predicate] = []
    optional: list[tuple[Predicate, Predicate]] = []
    if q:
        term = f"%{q}%"
        filters.append(
            or_(
                Game.series.has(Series.tournament.has(Tournament.name.ilike(term))),
                Game.teams.any(GameTeam.team.has(Team.name.ilike(term))),
                Game.players.any(GamePlayer.player.has(Player.handle.ilike(term))),
            )
        )
    if team and opponent:
        other = aliased(GameTeam)
        other_team = aliased(Team)
        filters.append(
            select(1)
            .select_from(GameTeam)
            .join(Team, Team.id == GameTeam.team_id)
            .join(other, and_(other.game_id == GameTeam.game_id, other.team_id != GameTeam.team_id))
            .join(other_team, other_team.id == other.team_id)
            .where(
                GameTeam.game_id == Game.id,
                Team.name.ilike(f"%{team}%"),
                other_team.name.ilike(f"%{opponent}%"),
            )
            .exists()
        )
    elif team or opponent:
        filters.append(Game.teams.any(GameTeam.team.has(Team.name.ilike(f"%{team or opponent}%"))))
    if participant_scope != "any" and not (player or champion):
        raise HTTPException(422, "participant_scope requires a player or champion")
    if (participant_scope == "team" and not team) or (participant_scope == "opponent" and not opponent):
        raise HTTPException(422, "participant_scope requires its team or opponent filter")
    if player or champion:
        matches = participation_predicate(player, champion, participant_scope, team, opponent)
        coverage = complete_lineup(champions=bool(champion))
        if participant_scope in ("winner", "loser"):
            coverage = and_(coverage, Game.winner_team_id.is_not(None))
        optional.append((matches, or_(matches, coverage)))
    if competition:
        filters.append(Game.series.has(Series.tournament.has(Tournament.name.ilike(f"%{competition}%"))))
    if date_from:
        filters.append(Game.started_at >= date_from)
    if date_to:
        filters.append(Game.started_at <= date_to)
    if winner:
        filters.append(Game.winner_team_id.in_(select(Team.id).where(Team.name.ilike(f"%{winner}%"))))
    if loser:
        losing_match = Game.teams.any(
            and_(
                GameTeam.team_id != Game.winner_team_id,
                GameTeam.team.has(Team.name.icontains(loser, autoescape=True)),
            )
        )
        optional.append((losing_match, Game.winner_team_id.is_not(None)))
    if game_number is not None:
        filters.append(Game.sequence_number == game_number)
    if min_duration is not None:
        optional.append((Game.duration_seconds >= min_duration, Game.duration_seconds.is_not(None)))
    if max_duration is not None:
        optional.append((Game.duration_seconds <= max_duration, Game.duration_seconds.is_not(None)))
    if team:
        active_ranges = [
            (field, low, high) for field, low, high in ranges if low is not None or high is not None
        ]
        if active_ranges:
            optional.append(team_metric_predicates(team, opponent, active_ranges))
    for field, low, high in game_ranges:
        if low is not None or high is not None:
            metric = game_metric(field)
            bounds = [metric >= low] if low is not None else []
            if high is not None:
                bounds.append(metric <= high)
            optional.append((and_(*bounds), metric.is_not(None)))
    if final_condition:
        field = {
            "winner_less_gold": "winner_gold_difference",
            "winner_fewer_kills": "winner_kill_difference",
            "winner_fewer_dragons": "winner_dragon_difference",
        }[final_condition]
        metric = game_metric(field)
        optional.append((metric < 0, metric.is_not(None)))
    if patch:
        optional.append((Game.patch == patch, Game.patch.is_not(None)))
    if series_result:
        first, second = (int(value) for value in series_result.split("-"))
        filters.append(
            Game.series.has(
                or_(
                    and_(Series.team_one_score == first, Series.team_two_score == second),
                    and_(Series.team_one_score == second, Series.team_two_score == first),
                )
            )
        )
    if data_origin:
        filters.append(Game.data_origin == data_origin)
    base = select(Game).where(*filters, *(matches for matches, _ in optional))
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    sort_column: Any
    if sort == "date":
        sort_column = Game.started_at
    elif sort == "duration":
        sort_column = Game.duration_seconds
    elif sort in ("total_kills", "absolute_gold_difference"):
        sort_column = game_metric(sort)
    else:
        sort_column = (
            select(Tournament.name)
            .join(Series, Series.tournament_id == Tournament.id)
            .where(Series.id == Game.series_id)
            .scalar_subquery()
        )
    ordering = sort_column.asc().nulls_last() if order == "asc" else sort_column.desc().nulls_last()
    games = session.scalars(
        base.options(*game_options())
        .order_by(ordering, Game.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return PaginatedMatches(
        items=[match_summary(game) for game in games],
        page=page,
        page_size=page_size,
        total=total,
        total_pages=ceil(total / page_size) if total else 0,
        filter_coverage=count_filter_coverage(session, filters, optional) if optional else None,
    )


@app.get("/matches/{match_id}", response_model=MatchDetail)
def get_match(match_id: str, session: DbSession) -> MatchDetail:
    game = session.scalar(select(Game).where(Game.id == match_id).options(*game_options()))
    if game is None:
        raise HTTPException(404, "match not found")
    summary = match_summary(game)
    players = [
        PlayerSummary(
            id=item.player.id,
            team_id=item.team_id,
            handle=item.player.handle,
            role=item.player.role,
            champion=item.champion.name if item.champion else None,
            kills=item.kills,
            deaths=item.deaths,
            assists=item.assists,
        )
        for item in game.players
    ]
    return MatchDetail(
        **summary.model_dump(),
        ended_at=game.ended_at,
        players=players,
        provenance=Provenance.model_validate(
            {
                "provider": game.provider,
                "external_id": game.external_id,
                "data_origin": game.data_origin,
                "updated_at": game.updated_at,
                "notice": "Synthetic demo data" if game.data_origin == "synthetic" else "Provider data",
            }
        ),
    )


@app.get("/series/{series_id}", response_model=SeriesDetail)
def get_series(series_id: str, session: DbSession) -> SeriesDetail:
    series = session.scalar(
        select(Series)
        .where(Series.id == series_id)
        .options(
            selectinload(Series.tournament),
            selectinload(Series.teams).selectinload(SeriesTeam.team),
            selectinload(Series.games).options(*game_options()),
        )
    )
    if series is None:
        raise HTTPException(404, "series not found")
    teams = [
        TeamSummary(
            id=row.team.id, name=row.team.name, acronym=row.team.acronym, score=row.score, won=row.won
        )
        for row in sorted(series.teams, key=lambda item: item.slot)
    ]
    return SeriesDetail(
        id=series.id,
        external_id=series.external_id,
        start_time=series.start_time,
        best_of=series.best_of,
        status=series.status,
        data_origin=series.data_origin,
        tournament={
            "id": series.tournament.id,
            "name": series.tournament.name,
            "region": series.tournament.region,
        },
        teams=teams,
        games=[match_summary(game) for game in sorted(series.games, key=lambda item: item.sequence_number)],
    )


@app.get("/filters")
def filters(session: DbSession, data_origin: DataOrigin | None = None) -> dict[str, list[str]]:
    def options(
        field: InstrumentedAttribute[str] | InstrumentedAttribute[str | None],
        origin: InstrumentedAttribute[str],
    ) -> list[str]:
        statement = select(field).where(field.is_not(None)).distinct().order_by(field)
        if data_origin is not None:
            statement = statement.where(origin == data_origin)
        return [value for value in session.scalars(statement) if value is not None]

    scores = (
        select(Series.team_one_score, Series.team_two_score)
        .where(Series.team_one_score.is_not(None), Series.team_two_score.is_not(None))
        .distinct()
    )
    if data_origin is not None:
        scores = scores.where(Series.data_origin == data_origin)
    results = {
        (max(first, second), min(first, second))
        for first, second in session.execute(scores)
        if first is not None and second is not None
    }
    return {
        "teams": options(Team.name, Team.data_origin),
        "players": options(Player.handle, Player.data_origin),
        "competitions": options(Tournament.name, Tournament.data_origin),
        "champions": options(Champion.name, Champion.data_origin),
        "patches": options(Game.patch, Game.data_origin),
        "data_origins": options(Game.data_origin, Game.data_origin),
        "series_results": [f"{first}-{second}" for first, second in sorted(results, reverse=True)],
    }


@app.get("/coverage", response_model=list[CoverageResponse])
def coverage(session: DbSession) -> list[DataCoverage]:
    return list(
        session.scalars(select(DataCoverage).order_by(DataCoverage.provider, DataCoverage.entity_type)).all()
    )
