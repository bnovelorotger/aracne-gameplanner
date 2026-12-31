"""Versioned Gold expressions over the current Silver fact tables."""

from typing import Any

from sqlalchemy import and_, case, func, select

from nexus_data_core.models import Game, GamePlayer, GameTeam

METHOD_VERSION = "final-state-v1"
ENRICHED_METHOD_VERSION = "enriched-final-v1"


def ratio(numerator: Any, denominator: Any, scale: float = 1.0) -> Any:
    """Preserve unknown inputs and return NULL for nonpositive denominators."""
    return case((denominator > 0, scale * numerator / func.nullif(denominator, 0)))


def enriched_player_metrics(player: Any, team: Any, duration: Any) -> dict[str, Any]:
    """Derive deterministic ratios from the same observation group and represented team."""
    credited = player.kills + player.assists_given
    return {
        "kda": ratio(credited, player.deaths),
        "kill_participation_pct": ratio(credited, team.kills, 100),
        "damage_share_pct": ratio(player.damage_dealt, team.damage_dealt, 100),
        "gold_share_pct": ratio(player.total_money_earned, team.total_money_earned, 100),
        "gold_per_minute": ratio(player.total_money_earned, duration, 60),
        "damage_per_minute": ratio(player.damage_dealt, duration, 60),
        "vision_per_minute": ratio(player.vision_score, duration, 60),
        "damage_per_money": ratio(player.damage_dealt, player.total_money_earned),
    }


def team_pair_metrics(team: Any, opponent: Any, duration: Any) -> dict[str, Any]:
    gold_difference = team.gold - opponent.gold
    return {
        "total_kills": team.kills + opponent.kills,
        "kill_difference": team.kills - opponent.kills,
        "gold_difference": gold_difference,
        "absolute_gold_difference": func.abs(gold_difference),
        "relative_gold_advantage_pct": ratio(gold_difference, team.gold + opponent.gold, 100),
        "tower_difference": team.towers - opponent.towers,
        "dragon_difference": team.dragons - opponent.dragons,
        "towers": team.towers,
        "dragons": team.dragons,
        "gold_per_minute": ratio(team.gold, duration, 60),
        "kills_per_minute": ratio(team.kills, duration, 60),
        "deaths_per_minute": ratio(team.deaths, duration, 60),
        "kill_share": ratio(team.kills, team.kills + opponent.kills),
        "gold_share": ratio(team.gold, team.gold + opponent.gold),
    }


def game_feature_select() -> Any:
    """One row per exactly two-team game, including unresolved winners."""
    a = GameTeam.__table__.alias("a")
    b = GameTeam.__table__.alias("b")
    metrics = team_pair_metrics(a.c, b.c, Game.duration_seconds)
    a_won = Game.winner_team_id == a.c.team_id
    b_won = Game.winner_team_id == b.c.team_id
    differences = ("kill_difference", "gold_difference", "tower_difference", "dragon_difference")
    return (
        select(
            Game.id.label("game_id"),
            Game.duration_seconds,
            metrics["total_kills"].label("total_kills"),
            metrics["absolute_gold_difference"].label("absolute_gold_difference"),
            func.abs(metrics["relative_gold_advantage_pct"]).label("absolute_gold_difference_pct"),
            *(
                func.abs(metrics[key]).label(f"absolute_{key}")
                for key in differences
                if key != "gold_difference"
            ),
            *(
                case((a_won, metrics[key]), (b_won, -metrics[key])).label(f"winner_{key}")
                for key in differences
            ),
        )
        .join(a, a.c.game_id == Game.id)
        .join(b, and_(b.c.game_id == Game.id, a.c.team_id < b.c.team_id))
        .where(
            ~select(1)
            .where(
                GameTeam.game_id == Game.id,
                GameTeam.team_id.not_in((a.c.team_id, b.c.team_id)),
            )
            .exists()
        )
    )


def player_feature_select() -> Any:
    """One row per observed player-game and its represented team."""
    return (
        select(
            GamePlayer.game_id,
            GamePlayer.player_id,
            GamePlayer.team_id,
            ratio(GamePlayer.kills + GamePlayer.assists, GamePlayer.deaths).label("kda"),
            ratio(GamePlayer.kills, Game.duration_seconds, 60).label("kills_per_minute"),
            ratio(GamePlayer.deaths, Game.duration_seconds, 60).label("deaths_per_minute"),
            ratio(GamePlayer.assists, Game.duration_seconds, 60).label("assists_per_minute"),
            ratio(GamePlayer.kills + GamePlayer.assists, GameTeam.kills).label("kill_participation"),
        )
        .join(Game, Game.id == GamePlayer.game_id)
        .outerjoin(
            GameTeam, and_(GameTeam.game_id == GamePlayer.game_id, GameTeam.team_id == GamePlayer.team_id)
        )
    )


def team_feature_select() -> Any:
    """Keep the team-game grain even if opponent evidence is incomplete."""
    team = GameTeam.__table__.alias("team")
    opponent = GameTeam.__table__.alias("opponent")
    other = GameTeam.__table__.alias("other")
    metrics = team_pair_metrics(team.c, opponent.c, Game.duration_seconds)
    return (
        select(
            team.c.game_id,
            team.c.team_id,
            opponent.c.team_id.label("opponent_team_id"),
            case((Game.winner_team_id.is_not(None), Game.winner_team_id == team.c.team_id)).label("won"),
            *(metric.label(key) for key, metric in metrics.items()),
        )
        .join(Game, Game.id == team.c.game_id)
        .outerjoin(
            opponent,
            and_(
                opponent.c.game_id == team.c.game_id,
                opponent.c.team_id != team.c.team_id,
                ~select(1)
                .where(
                    other.c.game_id == team.c.game_id,
                    other.c.team_id.not_in((team.c.team_id, opponent.c.team_id)),
                )
                .exists(),
            ),
        )
    )
