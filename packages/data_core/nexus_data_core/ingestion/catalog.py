import hashlib
import hmac
import json
import secrets
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, func, inspect, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_data_core.catalog_scopes import CATALOG_ORDER, CatalogScope
from nexus_data_core.config import Settings
from nexus_data_core.ingestion.catalog_source import PROVIDER, CatalogSelection, select_catalog
from nexus_data_core.ingestion.final_statistics import OBJECTIVES, PLAYER_FIELDS, TEAM_FIELDS, StatPatch
from nexus_data_core.ingestion.service import IngestionService, stable_id
from nexus_data_core.models import (
    CatalogSeries,
    CatalogSuppression,
    Champion,
    DataCoverage,
    Game,
    GamePlayer,
    GameTeam,
    IngestionRun,
    Player,
    Series,
    Team,
)
from nexus_data_core.providers.base import DataProvider
from nexus_data_core.storage.catalog import (
    CLOSURE_FILES,
    DATABASE,
    TTL,
    CatalogError,
    CatalogState,
    catalog_engine,
    public_state,
    read_approval,
    scope_for_dir,
    write_state,
    writer_lock,
)
from nexus_data_core.storage.targets import private_sqlite_target
from nexus_data_core.validation.schemas import FixtureDataset


class _CatalogProvider(DataProvider):
    name = PROVIDER
    data_origin = "real"

    async def fetch_dataset(self) -> FixtureDataset:
        raise CatalogError("catalog_requires_validated_selection")


SOURCE = _CatalogProvider()


def _digest(key: bytes, external_id: str) -> str:
    return hmac.digest(key, external_id.encode(), "sha256").hex()


def _suppression_key(root: Path, *, create: bool = False) -> bytes | None:
    path = root / "suppression.key"
    if create and not path.exists():
        with path.open("xb") as file:
            file.write(secrets.token_bytes(32))
    if not path.exists():
        return None
    key = path.read_bytes()
    if len(key) != 32:
        raise CatalogError("catalog_suppression_key_invalid")
    return key


def _suppress(session: Session, root: Path, dataset: FixtureDataset) -> None:
    suppressed = set(session.scalars(select(CatalogSuppression.player_digest)))
    if not suppressed:
        return
    key = _suppression_key(root)
    if key is None:
        raise CatalogError("catalog_suppression_key_missing")
    removed = {row.external_id for row in dataset.players if _digest(key, row.external_id) in suppressed}
    dataset.players = [row for row in dataset.players if row.external_id not in removed]
    for game in dataset.series[0].games:
        game.players = [row for row in game.players if row.player_external_id not in removed]
    used = {row.champion_external_id for game in dataset.series[0].games for row in game.players}
    dataset.champions = [row for row in dataset.champions if row.external_id in used]


def _snapshot_hash(dataset: FixtureDataset) -> str:
    normalized = dataset.model_dump(mode="json", exclude={"generated_at"})
    for name in ("tournaments", "teams", "players", "champions"):
        normalized[name].sort(key=lambda row: row["external_id"])
    for game in normalized["series"][0]["games"]:
        game["players"].sort(key=lambda row: row["player_external_id"])
        game["teams"].sort(key=lambda row: row["team_external_id"])
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _remove_orphans(session: Session) -> None:
    session.execute(
        delete(Player).where(Player.provider == PROVIDER, ~Player.id.in_(select(GamePlayer.player_id)))
    )
    session.execute(
        delete(Champion).where(
            Champion.provider == PROVIDER,
            ~Champion.id.in_(select(GamePlayer.champion_id).where(GamePlayer.champion_id.is_not(None))),
        )
    )


def _reconcile_games(session: Session, series_id: str, dataset: FixtureDataset) -> None:
    incoming = {item.external_id: item.sequence_number for item in dataset.series[0].games}
    matching = session.scalars(
        select(Game).where(Game.provider == PROVIDER, Game.external_id.in_(incoming))
    ).all()
    if any(item.series_id != series_id for item in matching):
        raise CatalogError("catalog_game_identity_conflict")
    current = session.scalars(select(Game).where(Game.series_id == series_id)).all()
    removed = [game.id for game in current if game.external_id not in incoming]
    if removed:
        session.execute(delete(GamePlayer).where(GamePlayer.game_id.in_(removed)))
        session.execute(delete(GameTeam).where(GameTeam.game_id.in_(removed)))
        session.execute(delete(Game).where(Game.id.in_(removed)))
    temporary_sequence = max((*incoming.values(), *(game.sequence_number for game in current)), default=0)
    for game in current:
        if game.external_id in incoming and game.sequence_number != incoming[game.external_id]:
            temporary_sequence += 1
            game.sequence_number = temporary_sequence
    session.flush()


def _existing_statistics(session: Session, series_id: str) -> StatPatch:
    teams = session.execute(
        select(Game.external_id, Team.external_id, GameTeam)
        .join(GameTeam, GameTeam.game_id == Game.id)
        .join(Team, Team.id == GameTeam.team_id)
        .where(Game.series_id == series_id)
    )
    existing: StatPatch = {
        (game, team, None): {name: getattr(row, name) for name in (*TEAM_FIELDS, *OBJECTIVES)}
        for game, team, row in teams
    }
    players = session.execute(
        select(Game.external_id, Team.external_id, Player.external_id, GamePlayer)
        .join(GamePlayer, GamePlayer.game_id == Game.id)
        .join(Team, Team.id == GamePlayer.team_id)
        .join(Player, Player.id == GamePlayer.player_id)
        .where(Game.series_id == series_id)
    )
    existing.update(
        {
            (game, team, player): {name: getattr(row, name) for name in PLAYER_FIELDS}
            for game, team, player, row in players
        }
    )
    return existing


def _apply_stat_patch(dataset: FixtureDataset, previous: StatPatch, incoming: StatPatch) -> None:
    address: tuple[str, str, str | None]
    for game in dataset.series[0].games:
        for team in game.teams:
            address = (game.external_id, team.team_external_id, None)
            for name, value in (previous.get(address, {}) | incoming.get(address, {})).items():
                setattr(team, name, value)
        for player in game.players:
            address = (game.external_id, player.team_external_id, player.player_external_id)
            for name, value in (previous.get(address, {}) | incoming.get(address, {})).items():
                setattr(player, name, value)


def _apply_series(
    session: Session,
    root: Path,
    competition: str,
    dataset: FixtureDataset,
    settings: Settings,
    statistics: StatPatch | None = None,
    *,
    prune_orphans: bool = True,
) -> tuple[str, int, int]:
    _suppress(session, root, dataset)
    item = dataset.series[0]
    series_id = stable_id(PROVIDER, Series.__tablename__, item.external_id)
    existing = session.get(CatalogSeries, series_id)
    if statistics is not None:
        previous = _existing_statistics(session, series_id) if existing else {}
        _apply_stat_patch(dataset, previous, statistics)
    content = _snapshot_hash(dataset)
    if existing is not None and existing.content_hash == content:
        return "unchanged", 0, 0
    _reconcile_games(session, series_id, dataset)
    service = IngestionService(session, settings)
    service._ingest_entities(SOURCE, dataset)
    if existing is None:
        session.add(CatalogSeries(series_id=series_id, competition=competition, content_hash=content))
    else:
        existing.content_hash = content
    session.flush()
    if prune_orphans:
        _remove_orphans(session)
    return ("added" if existing is None else "corrected"), service.created, service.updated


def _indexed(root: Path) -> dict[str, str]:
    if not (root / DATABASE).exists():
        return {}
    with Session(catalog_engine(root, readonly=True)) as session:
        return dict(
            session.execute(select(Series.external_id, CatalogSeries.competition).join(CatalogSeries)).all()
        )


def _migrate(root: Path, project: Path) -> None:
    target = private_sqlite_target(root / DATABASE, root / DATABASE)
    if target.exists():
        with catalog_engine(root, readonly=True).connect() as existing:
            version = inspect(existing).has_table("alembic_version")
            if version and existing.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).scalar_one() in {"4e4cc67b385e", "8c41d8a2f6b7"}:
                # Both revisions support the legacy catalog writer. Keep retained files sealed.
                return
    config = Config()
    config.set_main_option("script_location", str(project / "database/migrations").replace("%", "%%"))
    with catalog_engine(root).connect() as connection:
        config.attributes["connection"] = connection
        config.attributes["target_purpose"] = "catalog-build"
        config.attributes["target_path"] = target
        # The existing catalog lifecycle serves the pre-enrichment schema.
        command.upgrade(config, "8c41d8a2f6b7")


def _require_predecessors(root: Path, scope: CatalogScope) -> None:
    for predecessor in CATALOG_ORDER[: CATALOG_ORDER.index(scope)]:
        directory = root.parent / predecessor
        state = public_state(directory)
        if (
            state.phase != "expired"
            or state.purge_pending
            or any((directory / name).exists() for name in CLOSURE_FILES)
        ):
            raise CatalogError("catalog_predecessor_unclosed")


def _filter_coverage(session: Session) -> None:
    games = session.execute(select(Game.id, Game.started_at, Game.duration_seconds, Game.patch)).all()
    if not games:
        return
    participants: dict[str, Counter[str]] = defaultdict(Counter)
    champion_counts: Counter[str] = Counter()
    for game_id, team_id, champion_id in session.execute(
        select(GamePlayer.game_id, GamePlayer.team_id, GamePlayer.champion_id)
    ):
        participants[game_id][team_id] += 1
        champion_counts[game_id] += champion_id is not None
    full = {identity for identity, teams in participants.items() if sorted(teams.values()) == [5, 5]}
    counts = {
        "duration": sum(seconds is not None for _, _, seconds, _ in games),
        "patch": sum(patch is not None for _, _, _, patch in games),
        "players": len(full),
        "champions": sum(champion_counts[identity] == 10 for identity in full),
    }
    dates = [start for _, start, _, _ in games if start is not None]
    for field, count in counts.items():
        session.add(
            DataCoverage(
                provider=PROVIDER,
                data_origin="real",
                entity_type=field,
                record_count=len(games),
                completeness_ratio=count / len(games),
                earliest_at=min(dates, default=None),
                latest_at=max(dates, default=None),
                notes=f"{count} of {len(games)} games have verified {field} coverage.",
                calculated_at=datetime.now(UTC),
            )
        )


def _refresh_coverage(session: Session, settings: Settings, scope: CatalogScope) -> None:
    IngestionService(session, settings)._refresh_coverage(SOURCE)
    if scope != CatalogScope.INITIAL:
        _filter_coverage(session)


def _record_result(
    session: Session,
    settings: Settings,
    scope: CatalogScope,
    state: CatalogState,
    selection: CatalogSelection,
    counts: dict[str, int],
) -> None:
    _refresh_coverage(session, settings, scope)
    state.series = session.scalar(select(func.count(CatalogSeries.series_id))) or 0
    state.games = session.scalar(select(func.count(Game.id))) or 0
    state.last_result = (
        "partial" if counts["write_errors"] or any(row.rejected for row in selection.windows) else "completed"
    )
    completed_at = datetime.now(UTC)
    rejected = sum(sum(window.rejected.values()) for window in selection.windows)
    assert state.last_attempt is not None
    session.add(
        IngestionRun(
            provider=PROVIDER,
            data_origin="real",
            query_version=selection.datasets[0][1].query_version,
            started_at=state.last_attempt,
            completed_at=completed_at,
            status=state.last_result,
            record_grain="series_evaluation",
            records_seen=len(selection.datasets) + rejected,
            records_created=counts["added"],
            records_updated=counts["corrected"],
            records_unchanged=counts["unchanged"],
            records_skipped=rejected,
            records_failed=counts["write_errors"],
            duration_ms=max(0, int((completed_at - state.last_attempt).total_seconds() * 1000)),
        )
    )


async def sync_catalog(
    settings: Settings,
    root: Path,
    project: Path,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, object]:
    with writer_lock(root):
        read_approval(root)
        scope = scope_for_dir(root)
        _require_predecessors(root, scope)
        state = public_state(root)
        if state.phase not in ("inactive", "active"):
            raise CatalogError("catalog_closed")
        if state.retained:
            raise CatalogError("catalog_frozen")
        # Leave time for the scheduled deadline task to acquire the writer lock.
        if state.expires_at is not None and state.expires_at <= datetime.now(UTC) + timedelta(minutes=10):
            raise CatalogError("catalog_deadline_near")
        state.last_attempt = datetime.now(UTC)
        write_state(root, state)
        initializing = state.phase == "inactive"
        indexed = _indexed(root)
        selection = (
            await select_catalog(settings, indexed, transport)
            if scope == CatalogScope.INITIAL
            else await select_catalog(settings, indexed, transport, scope=scope)
        )
        if (
            selection.issue
            or not selection.datasets
            or (initializing and not all(row.accepted for row in selection.windows))
            or (initializing and scope == CatalogScope.EXPANDED and len(selection.datasets) != 49)
        ):
            state.last_result = "failed"
            write_state(root, state)
            return {**selection.report(), "result": "failed"}
        if (
            initializing
            and scope == CatalogScope.EXPANDED
            and sum(len(dataset.series[0].games) for _, dataset in selection.datasets) != 108
        ):
            confirmed = await select_catalog(settings, indexed, transport, scope=scope)
            if confirmed.issue or (
                [_snapshot_hash(dataset) for _, dataset in confirmed.datasets]
                != [_snapshot_hash(dataset) for _, dataset in selection.datasets]
            ):
                state.last_result = "failed"
                write_state(root, state)
                return {**selection.report(), "result": "failed", "issue": "unverified_count_drift"}
        if initializing and state.started_at is None:
            state.started_at = datetime.now(UTC)
            state.expires_at = state.started_at + TTL
            write_state(root, state)
        _migrate(root, project)
        counts = {"added": 0, "corrected": 0, "unchanged": 0, "write_errors": 0}
        with Session(catalog_engine(root)) as session:
            if initializing:
                with session.begin():
                    for competition, dataset in selection.datasets:
                        if public_state(root).phase != "inactive":
                            raise CatalogError("catalog_closed")
                        outcome, _, _ = _apply_series(
                            session,
                            root,
                            competition,
                            dataset,
                            settings,
                            selection.statistics.get(dataset.series[0].external_id, {})
                            if scope != CatalogScope.INITIAL
                            else None,
                        )
                        counts[outcome] += 1
                    _record_result(session, settings, scope, state, selection, counts)
                    if session.execute(
                        text("PRAGMA foreign_key_check")
                    ).first() is not None or session.execute(text("PRAGMA quick_check")).scalars().all() != [
                        "ok"
                    ]:
                        raise CatalogError("catalog_integrity_failed")
                state.phase = "active"
            else:
                for competition, dataset in selection.datasets:
                    if public_state(root).phase != "active":
                        raise CatalogError("catalog_closed")
                    try:
                        with session.begin():
                            outcome, _, _ = _apply_series(
                                session,
                                root,
                                competition,
                                dataset,
                                settings,
                                selection.statistics.get(dataset.series[0].external_id, {})
                                if scope != CatalogScope.INITIAL
                                else None,
                            )
                    except (SQLAlchemyError, CatalogError):
                        counts["write_errors"] += 1
                    else:
                        counts[outcome] += 1
                with session.begin():
                    _record_result(session, settings, scope, state, selection, counts)
        if state.last_result == "completed":
            state.last_success = datetime.now(UTC)
            state.successful_runs += 1
        if counts["added"] or counts["corrected"]:
            state.revision += 1
        write_state(root, state)
        return {
            **selection.report(),
            **counts,
            "result": state.last_result,
            "series": state.series,
            "games": state.games,
            "expected_expanded_games": 108 if scope == CatalogScope.EXPANDED else None,
        }


def remove_catalog_player(root: Path, external_id: str) -> int:
    if not external_id.strip() or len(external_id) > 255:
        raise CatalogError("invalid_player_id")
    with writer_lock(root):
        state = public_state(root)
        if state.phase != "active" or not (root / DATABASE).is_file():
            raise CatalogError("catalog_inactive")
        key = _suppression_key(root, create=True)
        assert key is not None
        digest = _digest(key, external_id)
        removed = 0
        with Session(catalog_engine(root), expire_on_commit=False) as session, session.begin():
            if session.get(CatalogSuppression, digest) is None:
                session.add(CatalogSuppression(player_digest=digest))
            player_id = stable_id(PROVIDER, Player.__tablename__, external_id)
            removed = (
                session.scalar(
                    select(func.count()).select_from(GamePlayer).where(GamePlayer.player_id == player_id)
                )
                or 0
            )
            affected = select(Game.series_id).join(GamePlayer).where(GamePlayer.player_id == player_id)
            session.execute(
                update(CatalogSeries).where(CatalogSeries.series_id.in_(affected)).values(content_hash="")
            )
            session.execute(delete(GamePlayer).where(GamePlayer.player_id == player_id))
            session.execute(delete(Player).where(Player.id == player_id))
            _remove_orphans(session)
            if state.scope != CatalogScope.INITIAL:
                _refresh_coverage(session, Settings(_env_file=None), state.scope)
        state.revision += 1
        write_state(root, state)
        return removed
