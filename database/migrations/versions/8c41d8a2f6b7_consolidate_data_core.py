"""Consolidate Data Core integrity, run metrics, indexes, and Gold views.

Revision ID: 8c41d8a2f6b7
Revises: 4e4cc67b385e
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c41d8a2f6b7"
down_revision: str | Sequence[str] | None = "4e4cc67b385e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


GOLD_VIEWS = {
    "gold_match": """
        SELECT g.id AS match_id, g.external_id, g.series_id, g.sequence_number,
               g.started_at, g.ended_at, g.duration_seconds, g.patch,
               g.winner_team_id, g.status, g.provider, g.data_origin, g.updated_at,
               s.external_id AS series_external_id, s.tournament_id, s.best_of,
               s.status AS series_status, s.winner_team_id AS series_winner_team_id,
               s.team_one_score, s.team_two_score,
               t.name AS competition_stage, t.region
        FROM games g
        JOIN series s ON s.id = g.series_id
        JOIN tournaments t ON t.id = s.tournament_id
    """,
    "gold_match_explorer": "SELECT * FROM gold_match",
    "gold_game_team": """
        SELECT gt.game_id, gt.team_id, team.name AS team_name, gt.side, gt.won,
               gt.kills, gt.deaths, gt.gold, gt.towers, gt.dragons,
               opponent.team_id AS opponent_team_id, opponent_team.name AS opponent_team_name,
               CASE WHEN gt.gold IS NOT NULL AND opponent.gold IS NOT NULL
                    THEN gt.gold - opponent.gold ELSE NULL END AS final_gold_difference
        FROM game_teams gt
        JOIN teams team ON team.id = gt.team_id
        LEFT JOIN game_teams opponent
          ON opponent.game_id = gt.game_id AND opponent.team_id <> gt.team_id
         AND NOT EXISTS (
            SELECT 1 FROM game_teams other
            WHERE other.game_id = gt.game_id AND other.team_id NOT IN (gt.team_id, opponent.team_id)
         )
        LEFT JOIN teams opponent_team ON opponent_team.id = opponent.team_id
    """,
    "gold_game_player": """
        SELECT gp.game_id, gp.player_id, gp.team_id, p.handle,
               p.role AS profile_role, CAST(NULL AS VARCHAR(32)) AS game_role,
               gp.champion_id, c.name AS champion_name,
               gp.kills, gp.deaths, gp.assists
        FROM game_players gp
        JOIN players p ON p.id = gp.player_id
        LEFT JOIN champions c ON c.id = gp.champion_id
    """,
    "gold_series": """
        SELECT s.id AS series_id, s.external_id, s.tournament_id,
               t.name AS competition_stage, t.region, s.start_time, s.best_of,
               s.status, s.winner_team_id, s.team_one_score, s.team_two_score,
               first_team.team_id AS team_one_id, first_name.name AS team_one_name,
               second_team.team_id AS team_two_id, second_name.name AS team_two_name,
               COUNT(g.id) AS sampled_or_stored_game_count
        FROM series s
        JOIN tournaments t ON t.id = s.tournament_id
        LEFT JOIN series_teams first_team ON first_team.series_id = s.id AND first_team.slot = 1
        LEFT JOIN teams first_name ON first_name.id = first_team.team_id
        LEFT JOIN series_teams second_team ON second_team.series_id = s.id AND second_team.slot = 2
        LEFT JOIN teams second_name ON second_name.id = second_team.team_id
        LEFT JOIN games g ON g.series_id = s.id
        GROUP BY s.id, s.external_id, s.tournament_id, t.name, t.region, s.start_time,
                 s.best_of, s.status, s.winner_team_id, s.team_one_score, s.team_two_score,
                 first_team.team_id, first_name.name, second_team.team_id, second_name.name
    """,
    "gold_coverage": """
        SELECT provider, data_origin, entity_type, record_count, earliest_at, latest_at,
               completeness_ratio, notes, calculated_at
        FROM data_coverage
    """,
}


def _create_gold_views() -> None:
    for name, query in GOLD_VIEWS.items():
        op.execute(sa.text(f"CREATE VIEW {name} AS {query}"))


def _drop_gold_views() -> None:
    for name in reversed(GOLD_VIEWS):
        op.execute(sa.text(f"DROP VIEW IF EXISTS {name}"))


def upgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS gold_match_explorer"))
    op.add_column(
        "ingestion_runs",
        sa.Column("records_unchanged", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "ingestion_runs", sa.Column("records_skipped", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "ingestion_runs", sa.Column("records_failed", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("ingestion_runs", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.add_column("ingestion_runs", sa.Column("record_grain", sa.String(32), nullable=True))

    with op.batch_alter_table("series") as batch:
        batch.create_check_constraint("ck_series_best_of_positive", "best_of IS NULL OR best_of >= 1")
        batch.create_check_constraint(
            "ck_series_team_one_score_nonnegative", "team_one_score IS NULL OR team_one_score >= 0"
        )
        batch.create_check_constraint(
            "ck_series_team_two_score_nonnegative", "team_two_score IS NULL OR team_two_score >= 0"
        )
    with op.batch_alter_table("series_teams") as batch:
        batch.create_unique_constraint("uq_series_teams_series_slot", ["series_id", "slot"])
        batch.create_check_constraint("ck_series_teams_slot", "slot IN (1, 2)")
        batch.create_check_constraint("ck_series_teams_score_nonnegative", "score IS NULL OR score >= 0")
        batch.create_index("ix_series_teams_team_series", ["team_id", "series_id"])
    with op.batch_alter_table("games") as batch:
        batch.create_check_constraint("ck_games_sequence_positive", "sequence_number >= 1")
        batch.create_check_constraint(
            "ck_games_duration_nonnegative", "duration_seconds IS NULL OR duration_seconds >= 0"
        )
        batch.create_check_constraint(
            "ck_games_timestamp_order",
            "ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at",
        )
        batch.create_index("ix_games_patch_started", ["patch", "started_at"])
        batch.create_index("ix_games_winner_team", ["winner_team_id"])
    with op.batch_alter_table("game_teams") as batch:
        for field in ("kills", "deaths", "gold", "towers", "dragons"):
            batch.create_check_constraint(
                f"ck_game_teams_{field}_nonnegative", f"{field} IS NULL OR {field} >= 0"
            )
        batch.create_index("ix_game_teams_team_game", ["team_id", "game_id"])
    with op.batch_alter_table("game_players") as batch:
        batch.create_foreign_key(
            "fk_game_players_game_team",
            "game_teams",
            ["game_id", "team_id"],
            ["game_id", "team_id"],
        )
        for field in ("kills", "deaths", "assists"):
            batch.create_check_constraint(
                f"ck_game_players_{field}_nonnegative", f"{field} IS NULL OR {field} >= 0"
            )
        batch.create_index("ix_game_players_player_game", ["player_id", "game_id"])
        batch.create_index("ix_game_players_team_game", ["team_id", "game_id"])
        batch.create_index("ix_game_players_champion_game", ["champion_id", "game_id"])
    with op.batch_alter_table("ingestion_runs") as batch:
        for field in (
            "records_seen",
            "records_created",
            "records_updated",
            "records_unchanged",
            "records_skipped",
            "records_failed",
        ):
            batch.create_check_constraint(f"ck_ingestion_runs_{field}_nonnegative", f"{field} >= 0")
        batch.create_check_constraint(
            "ck_ingestion_runs_duration_nonnegative", "duration_ms IS NULL OR duration_ms >= 0"
        )
    with op.batch_alter_table("data_coverage") as batch:
        batch.create_unique_constraint("uq_data_coverage_metric", ["provider", "data_origin", "entity_type"])
        batch.create_check_constraint("ck_data_coverage_count_nonnegative", "record_count >= 0")
        batch.create_check_constraint(
            "ck_data_coverage_ratio",
            "completeness_ratio IS NULL OR (completeness_ratio >= 0 AND completeness_ratio <= 1)",
        )
        batch.create_index("ix_data_coverage_provider_entity", ["provider", "entity_type"])
    _create_gold_views()


def downgrade() -> None:
    _drop_gold_views()
    with op.batch_alter_table("data_coverage") as batch:
        batch.drop_index("ix_data_coverage_provider_entity")
        batch.drop_constraint("ck_data_coverage_ratio", type_="check")
        batch.drop_constraint("ck_data_coverage_count_nonnegative", type_="check")
        batch.drop_constraint("uq_data_coverage_metric", type_="unique")
    with op.batch_alter_table("ingestion_runs") as batch:
        batch.drop_constraint("ck_ingestion_runs_duration_nonnegative", type_="check")
        for field in reversed(
            (
                "records_seen",
                "records_created",
                "records_updated",
                "records_unchanged",
                "records_skipped",
                "records_failed",
            )
        ):
            batch.drop_constraint(f"ck_ingestion_runs_{field}_nonnegative", type_="check")
    with op.batch_alter_table("game_players") as batch:
        for name in (
            "ix_game_players_champion_game",
            "ix_game_players_team_game",
            "ix_game_players_player_game",
        ):
            batch.drop_index(name)
        for field in ("assists", "deaths", "kills"):
            batch.drop_constraint(f"ck_game_players_{field}_nonnegative", type_="check")
        batch.drop_constraint("fk_game_players_game_team", type_="foreignkey")
    with op.batch_alter_table("game_teams") as batch:
        batch.drop_index("ix_game_teams_team_game")
        for field in ("dragons", "towers", "gold", "deaths", "kills"):
            batch.drop_constraint(f"ck_game_teams_{field}_nonnegative", type_="check")
    with op.batch_alter_table("games") as batch:
        batch.drop_index("ix_games_winner_team")
        batch.drop_index("ix_games_patch_started")
        batch.drop_constraint("ck_games_timestamp_order", type_="check")
        batch.drop_constraint("ck_games_duration_nonnegative", type_="check")
        batch.drop_constraint("ck_games_sequence_positive", type_="check")
    with op.batch_alter_table("series_teams") as batch:
        batch.drop_index("ix_series_teams_team_series")
        batch.drop_constraint("ck_series_teams_score_nonnegative", type_="check")
        batch.drop_constraint("ck_series_teams_slot", type_="check")
        batch.drop_constraint("uq_series_teams_series_slot", type_="unique")
    with op.batch_alter_table("series") as batch:
        batch.drop_constraint("ck_series_team_two_score_nonnegative", type_="check")
        batch.drop_constraint("ck_series_team_one_score_nonnegative", type_="check")
        batch.drop_constraint("ck_series_best_of_positive", type_="check")
    op.drop_column("ingestion_runs", "duration_ms")
    op.drop_column("ingestion_runs", "record_grain")
    op.drop_column("ingestion_runs", "records_failed")
    op.drop_column("ingestion_runs", "records_skipped")
    op.drop_column("ingestion_runs", "records_unchanged")
