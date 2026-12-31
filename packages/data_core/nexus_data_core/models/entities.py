from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_id() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class ProviderEntityMixin:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(32), default="synthetic", index=True)
    external_id: Mapped[str] = mapped_column(String(255))
    data_origin: Mapped[str] = mapped_column(String(16), default="synthetic", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Tournament(ProviderEntityMixin, Base):
    __tablename__ = "tournaments"
    __table_args__ = (UniqueConstraint("provider", "external_id"),)
    name: Mapped[str] = mapped_column(String(255))
    region: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Team(ProviderEntityMixin, Base):
    __tablename__ = "teams"
    __table_args__ = (UniqueConstraint("provider", "external_id"),)
    name: Mapped[str] = mapped_column(String(255), index=True)
    acronym: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Player(ProviderEntityMixin, Base):
    __tablename__ = "players"
    __table_args__ = (UniqueConstraint("provider", "external_id"),)
    handle: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Champion(ProviderEntityMixin, Base):
    __tablename__ = "champions"
    __table_args__ = (UniqueConstraint("provider", "external_id"),)
    name: Mapped[str] = mapped_column(String(128), index=True)


class Series(ProviderEntityMixin, Base):
    __tablename__ = "series"
    __table_args__ = (
        UniqueConstraint("provider", "external_id"),
        CheckConstraint("best_of IS NULL OR best_of >= 1", name="ck_series_best_of_positive"),
        CheckConstraint(
            "team_one_score IS NULL OR team_one_score >= 0", name="ck_series_team_one_score_nonnegative"
        ),
        CheckConstraint(
            "team_two_score IS NULL OR team_two_score >= 0", name="ck_series_team_two_score_nonnegative"
        ),
        Index("ix_series_tournament_start", "tournament_id", "start_time"),
    )
    tournament_id: Mapped[str] = mapped_column(ForeignKey("tournaments.id"))
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    best_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    winner_team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    team_one_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    team_two_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tournament: Mapped[Tournament] = relationship()
    teams: Mapped[list["SeriesTeam"]] = relationship(back_populates="series")
    games: Mapped[list["Game"]] = relationship(back_populates="series")


class SeriesTeam(Base):
    __tablename__ = "series_teams"
    __table_args__ = (
        UniqueConstraint("series_id", "slot", name="uq_series_teams_series_slot"),
        CheckConstraint("slot IN (1, 2)", name="ck_series_teams_slot"),
        CheckConstraint("score IS NULL OR score >= 0", name="ck_series_teams_score_nonnegative"),
        Index("ix_series_teams_team_series", "team_id", "series_id"),
    )
    series_id: Mapped[str] = mapped_column(ForeignKey("series.id"), primary_key=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"), primary_key=True)
    slot: Mapped[int] = mapped_column(Integer)
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    won: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    series: Mapped[Series] = relationship(back_populates="teams")
    team: Mapped[Team] = relationship()


class Game(ProviderEntityMixin, Base):
    __tablename__ = "games"
    __table_args__ = (
        UniqueConstraint("provider", "external_id"),
        UniqueConstraint("series_id", "sequence_number"),
        CheckConstraint("sequence_number >= 1", name="ck_games_sequence_positive"),
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0", name="ck_games_duration_nonnegative"
        ),
        CheckConstraint(
            "ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at",
            name="ck_games_timestamp_order",
        ),
        Index("ix_games_started_duration", "started_at", "duration_seconds"),
        Index("ix_games_patch_started", "patch", "started_at"),
        Index("ix_games_winner_team", "winner_team_id"),
    )
    series_id: Mapped[str] = mapped_column(ForeignKey("series.id"), index=True)
    sequence_number: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    patch: Mapped[str | None] = mapped_column(String(32), nullable=True)
    winner_team_id: Mapped[str | None] = mapped_column(ForeignKey("teams.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    series: Mapped[Series] = relationship(back_populates="games")
    teams: Mapped[list["GameTeam"]] = relationship(back_populates="game")
    players: Mapped[list["GamePlayer"]] = relationship(back_populates="game")


class GameTeam(Base):
    __tablename__ = "game_teams"
    __table_args__ = (
        CheckConstraint("kills IS NULL OR kills >= 0", name="ck_game_teams_kills_nonnegative"),
        CheckConstraint("deaths IS NULL OR deaths >= 0", name="ck_game_teams_deaths_nonnegative"),
        CheckConstraint("gold IS NULL OR gold >= 0", name="ck_game_teams_gold_nonnegative"),
        CheckConstraint("towers IS NULL OR towers >= 0", name="ck_game_teams_towers_nonnegative"),
        CheckConstraint("dragons IS NULL OR dragons >= 0", name="ck_game_teams_dragons_nonnegative"),
        Index("ix_game_teams_team_game", "team_id", "game_id"),
    )
    game_id: Mapped[str] = mapped_column(ForeignKey("games.id"), primary_key=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"), primary_key=True)
    side: Mapped[str | None] = mapped_column(String(16), nullable=True)
    won: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    kills: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deaths: Mapped[int | None] = mapped_column(Integer, nullable=True)
    gold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    towers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dragons: Mapped[int | None] = mapped_column(Integer, nullable=True)
    game: Mapped[Game] = relationship(back_populates="teams")
    team: Mapped[Team] = relationship()


class GamePlayer(Base):
    __tablename__ = "game_players"
    __table_args__ = (
        ForeignKeyConstraint(
            ("game_id", "team_id"),
            ("game_teams.game_id", "game_teams.team_id"),
            name="fk_game_players_game_team",
        ),
        CheckConstraint("kills IS NULL OR kills >= 0", name="ck_game_players_kills_nonnegative"),
        CheckConstraint("deaths IS NULL OR deaths >= 0", name="ck_game_players_deaths_nonnegative"),
        CheckConstraint("assists IS NULL OR assists >= 0", name="ck_game_players_assists_nonnegative"),
        Index("ix_game_players_player_game", "player_id", "game_id"),
        Index("ix_game_players_team_game", "team_id", "game_id"),
        Index("ix_game_players_champion_game", "champion_id", "game_id"),
    )
    game_id: Mapped[str] = mapped_column(ForeignKey("games.id"), primary_key=True)
    player_id: Mapped[str] = mapped_column(ForeignKey("players.id"), primary_key=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"))
    champion_id: Mapped[str | None] = mapped_column(ForeignKey("champions.id"), nullable=True)
    kills: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deaths: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assists: Mapped[int | None] = mapped_column(Integer, nullable=True)
    game: Mapped[Game] = relationship(back_populates="players")
    player: Mapped[Player] = relationship()
    champion: Mapped[Champion | None] = relationship()
    team: Mapped[Team] = relationship()


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    __table_args__ = (
        CheckConstraint("records_seen >= 0", name="ck_ingestion_runs_seen_nonnegative"),
        CheckConstraint("records_created >= 0", name="ck_ingestion_runs_created_nonnegative"),
        CheckConstraint("records_updated >= 0", name="ck_ingestion_runs_updated_nonnegative"),
        CheckConstraint("records_unchanged >= 0", name="ck_ingestion_runs_unchanged_nonnegative"),
        CheckConstraint("records_skipped >= 0", name="ck_ingestion_runs_skipped_nonnegative"),
        CheckConstraint("records_failed >= 0", name="ck_ingestion_runs_failed_nonnegative"),
        CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="ck_ingestion_runs_duration_nonnegative"
        ),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(32), index=True)
    data_origin: Mapped[str] = mapped_column(String(16), index=True)
    query_version: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(24))
    records_seen: Mapped[int] = mapped_column(Integer, default=0)
    records_created: Mapped[int] = mapped_column(Integer, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, default=0)
    records_skipped: Mapped[int] = mapped_column(Integer, default=0)
    records_failed: Mapped[int] = mapped_column(Integer, default=0)
    record_grain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class DataCoverage(Base):
    __tablename__ = "data_coverage"
    __table_args__ = (
        UniqueConstraint("provider", "data_origin", "entity_type", name="uq_data_coverage_metric"),
        CheckConstraint("record_count >= 0", name="ck_data_coverage_count_nonnegative"),
        CheckConstraint(
            "completeness_ratio IS NULL OR (completeness_ratio >= 0 AND completeness_ratio <= 1)",
            name="ck_data_coverage_ratio",
        ),
        Index("ix_data_coverage_provider_entity", "provider", "entity_type"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(32))
    data_origin: Mapped[str] = mapped_column(String(16))
    entity_type: Mapped[str] = mapped_column(String(64))
    record_count: Mapped[int] = mapped_column(Integer)
    earliest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latest_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completeness_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
