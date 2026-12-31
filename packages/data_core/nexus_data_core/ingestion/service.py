import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from nexus_data_core.config import Settings, get_settings
from nexus_data_core.models import (
    Champion,
    DataCoverage,
    Game,
    GamePlayer,
    GameTeam,
    IngestionRun,
    Player,
    Series,
    SeriesTeam,
    Team,
    Tournament,
)
from nexus_data_core.providers.base import DataProvider
from nexus_data_core.validation.schemas import FixtureDataset

logger = structlog.get_logger()


def stable_id(provider: str, entity: str, external_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"nexus:{provider}:{entity}:{external_id}"))


def utc_now() -> datetime:
    return datetime.now(UTC)


def equivalent(current: object, incoming: object) -> bool:
    if isinstance(current, datetime) and isinstance(incoming, datetime) and current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return current == incoming


class IngestionService:
    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.created = 0
        self.updated = 0
        self.unchanged = 0

    def _upsert(self, model: type[Any], provider: str, external_id: str, values: dict[str, Any]) -> Any:
        entity = self.session.scalar(
            select(model).where(model.provider == provider, model.external_id == external_id)
        )
        now = utc_now()
        if entity is None:
            entity = model(
                id=stable_id(provider, model.__tablename__, external_id),
                provider=provider,
                external_id=external_id,
                created_at=now,
                updated_at=now,
                **values,
            )
            self.session.add(entity)
            self.created += 1
        elif any(not equivalent(getattr(entity, key), value) for key, value in values.items()):
            for key, value in values.items():
                setattr(entity, key, value)
            entity.updated_at = now
            self.updated += 1
        else:
            self.unchanged += 1
        return entity

    def _store_bronze(self, provider: DataProvider, dataset: FixtureDataset, content_hash: str) -> None:
        if provider.data_origin == "real" and not self.settings.allow_real_bronze_storage:
            logger.info("bronze_storage_skipped", reason="real_storage_not_authorized")
            return
        path = Path("data/bronze") / provider.name
        path.mkdir(parents=True, exist_ok=True)
        envelope = {
            "source": provider.name,
            "data_origin": provider.data_origin,
            "extracted_at": utc_now().isoformat(),
            "query_version": dataset.query_version,
            "content_hash": content_hash,
            "retention_days": self.settings.bronze_retention_days,
            "payload": dataset.model_dump(mode="json"),
        }
        target = path / f"{content_hash}.json"
        if not target.exists():
            target.write_text(json.dumps(envelope, indent=2, sort_keys=True), encoding="utf-8")

    async def ingest(self, provider: DataProvider) -> IngestionRun:
        if provider.data_origin == "real":
            raise PermissionError("Real data ingestion requires the approved provider integration")
        dataset = await provider.fetch_dataset()
        return self._persist_dataset(provider, dataset, store_bronze=True)

    def _persist_dataset(
        self, provider: DataProvider, dataset: FixtureDataset, *, store_bronze: bool
    ) -> IngestionRun:
        self.created = 0
        self.updated = 0
        self.unchanged = 0
        seen = sum(
            len(group)
            for group in (
                dataset.tournaments,
                dataset.teams,
                dataset.players,
                dataset.champions,
                dataset.series,
            )
        ) + sum(len(item.games) for item in dataset.series)
        canonical = dataset.model_dump_json(exclude={"generated_at"}, exclude_none=False)
        content_hash = hashlib.sha256(canonical.encode()).hexdigest()
        started_at = utc_now()
        run = IngestionRun(
            provider=provider.name,
            data_origin=provider.data_origin,
            query_version=dataset.query_version,
            started_at=started_at,
            status="running",
            content_hash=content_hash,
            records_seen=seen,
            record_grain="provider_entity",
        )
        self.session.add(run)
        self.session.flush()
        try:
            if store_bronze:
                self._store_bronze(provider, dataset, content_hash)
            self._ingest_entities(provider, dataset)
            self.session.flush()
            if self.created or self.updated:
                self._refresh_coverage(provider)
            run.records_created = self.created
            run.records_updated = self.updated
            run.records_unchanged = self.unchanged
            run.status = "completed"
            completed_at = utc_now()
            run.completed_at = completed_at
            run.duration_ms = max(0, int((completed_at - started_at).total_seconds() * 1000))
            self.session.commit()
            logger.info(
                "ingestion_completed",
                created=self.created,
                updated=self.updated,
                unchanged=self.unchanged,
            )
            return run
        except Exception:
            self.session.rollback()
            completed_at = utc_now()
            run = IngestionRun(
                provider=provider.name,
                data_origin=provider.data_origin,
                query_version=dataset.query_version,
                started_at=started_at,
                completed_at=completed_at,
                status="failed",
                content_hash=content_hash,
                records_seen=seen,
                record_grain="provider_entity",
                records_failed=seen,
                duration_ms=max(0, int((completed_at - started_at).total_seconds() * 1000)),
                error_message="pilot_persistence_failed"
                if provider.data_origin == "real"
                else "persistence_failed",
            )
            self.session.add(run)
            self.session.commit()
            raise

    def _ingest_entities(self, provider: DataProvider, dataset: FixtureDataset) -> None:
        origin = provider.data_origin
        tournaments = {
            item.external_id: self._upsert(
                Tournament,
                provider.name,
                item.external_id,
                {"name": item.name, "region": item.region, "data_origin": origin},
            )
            for item in dataset.tournaments
        }
        teams = {
            item.external_id: self._upsert(
                Team,
                provider.name,
                item.external_id,
                {"name": item.name, "acronym": item.acronym, "data_origin": origin},
            )
            for item in dataset.teams
        }
        players = {
            item.external_id: self._upsert(
                Player,
                provider.name,
                item.external_id,
                {"handle": item.handle, "role": item.role, "data_origin": origin},
            )
            for item in dataset.players
        }
        champions = {
            item.external_id: self._upsert(
                Champion, provider.name, item.external_id, {"name": item.name, "data_origin": origin}
            )
            for item in dataset.champions
        }
        self.session.flush()
        for item in dataset.series:
            unchanged_before = self.unchanged
            series = self._upsert(
                Series,
                provider.name,
                item.external_id,
                {
                    "tournament_id": tournaments[item.tournament_external_id].id,
                    "start_time": item.start_time,
                    "best_of": item.best_of,
                    "status": item.status,
                    "winner_team_id": teams[item.winner_team_external_id].id
                    if item.winner_team_external_id
                    else None,
                    "team_one_score": item.team_scores[0],
                    "team_two_score": item.team_scores[1],
                    "data_origin": origin,
                },
            )
            self.session.flush()
            revised_series_teams = [
                SeriesTeam(
                    series_id=series.id,
                    team_id=teams[team_external_id].id,
                    slot=slot,
                    score=item.team_scores[slot - 1],
                    won=None
                    if series.winner_team_id is None
                    else series.winner_team_id == teams[team_external_id].id,
                )
                for slot, team_external_id in enumerate(item.team_external_ids, start=1)
            ]
            if self._relations_changed(SeriesTeam, SeriesTeam.series_id == series.id, revised_series_teams):
                self.session.execute(delete(SeriesTeam).where(SeriesTeam.series_id == series.id))
                self.session.add_all(revised_series_teams)
                self._mark_parent_changed(series, unchanged_before)
            for game_input in item.games:
                unchanged_before = self.unchanged
                game = self._upsert(
                    Game,
                    provider.name,
                    game_input.external_id,
                    {
                        "series_id": series.id,
                        "sequence_number": game_input.sequence_number,
                        "started_at": game_input.started_at,
                        "ended_at": game_input.ended_at,
                        "duration_seconds": game_input.duration_seconds,
                        "patch": game_input.patch,
                        "winner_team_id": teams[game_input.winner_team_external_id].id
                        if game_input.winner_team_external_id
                        else None,
                        "status": game_input.status,
                        "data_origin": origin,
                    },
                )
                self.session.flush()
                revised_game_teams = [
                    GameTeam(
                        game_id=game.id,
                        team_id=teams[team_stats.team_external_id].id,
                        side=team_stats.side,
                        won=team_stats.won,
                        kills=team_stats.kills,
                        deaths=team_stats.deaths,
                        gold=team_stats.gold,
                        towers=team_stats.towers,
                        dragons=team_stats.dragons,
                    )
                    for team_stats in game_input.teams
                ]
                revised_game_players = [
                    GamePlayer(
                        game_id=game.id,
                        player_id=players[player_stats.player_external_id].id,
                        team_id=teams[player_stats.team_external_id].id,
                        champion_id=champions[player_stats.champion_external_id].id
                        if player_stats.champion_external_id
                        else None,
                        kills=player_stats.kills,
                        deaths=player_stats.deaths,
                        assists=player_stats.assists,
                    )
                    for player_stats in game_input.players
                ]
                teams_changed = self._relations_changed(
                    GameTeam, GameTeam.game_id == game.id, revised_game_teams
                )
                players_changed = self._relations_changed(
                    GamePlayer, GamePlayer.game_id == game.id, revised_game_players
                )
                if teams_changed or players_changed:
                    self.session.execute(delete(GamePlayer).where(GamePlayer.game_id == game.id))
                    if teams_changed:
                        self.session.execute(delete(GameTeam).where(GameTeam.game_id == game.id))
                        self.session.add_all(revised_game_teams)
                        self.session.flush()
                    self.session.add_all(revised_game_players)
                    self._mark_parent_changed(game, unchanged_before)

    def _relations_changed(self, model: type[Any], predicate: Any, proposed: list[Any]) -> bool:
        columns = tuple(model.__table__.columns.keys())
        current = {
            tuple(row) for row in self.session.execute(select(*model.__table__.columns).where(predicate))
        }
        return current != {tuple(getattr(row, column) for column in columns) for row in proposed}

    def _mark_parent_changed(self, parent: Game | Series, unchanged_before: int) -> None:
        if self.unchanged > unchanged_before:
            parent.updated_at = utc_now()
            self.unchanged -= 1
            self.updated += 1

    def _refresh_coverage(self, provider: DataProvider) -> None:
        self.session.execute(
            delete(DataCoverage).where(
                DataCoverage.provider == provider.name, DataCoverage.data_origin == provider.data_origin
            )
        )
        game_count, earliest, latest = self.session.execute(
            select(func.count(Game.id), func.min(Game.started_at), func.max(Game.started_at)).where(
                Game.provider == provider.name
            )
        ).one()
        known_patch = (
            self.session.scalar(
                select(func.count(Game.id)).where(Game.provider == provider.name, Game.patch.is_not(None))
            )
            or 0
        )
        self.session.add(
            DataCoverage(
                provider=provider.name,
                data_origin=provider.data_origin,
                entity_type="games",
                record_count=game_count,
                earliest_at=earliest,
                latest_at=latest,
                completeness_ratio=(known_patch / game_count) if game_count else None,
                notes="Completeness ratio measures known patch values only.",
                calculated_at=utc_now(),
            )
        )
