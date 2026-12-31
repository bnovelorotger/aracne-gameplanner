"""Aggregate experimental selectors in memory without storing provider values."""

from collections import Counter
from math import isclose, isfinite
from typing import Any, TypeGuard

from nexus_data_core.ingestion.enrichment_adapter import Bindings, EnrichmentInputError
from nexus_data_core.providers.grid_match_fields import parse_grid_duration


def objects(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def numeric(value: Any) -> TypeGuard[int | float]:
    return type(value) in {int, float} and abs(value) <= 1e308 and isfinite(value)


def compare(stats: Counter, label: str, supplied: Any, top: Any, bottom: Any, *, share: bool = False) -> None:
    if not all(numeric(value) for value in (supplied, top, bottom)):
        stats[f"{label}_unavailable"] += 1
        return
    if bottom <= 0:
        stats[f"{label}_zero_denominator"] += 1
        return
    candidate = top / bottom
    stats[f"{label}_compared"] += 1
    stats[f"{label}_matches_ratio"] += isclose(candidate, supplied, rel_tol=0.005, abs_tol=0.001)
    if share and candidate != 0:
        stats[f"{label}_matches_percent"] += isclose(100 * candidate, supplied, rel_tol=0.005, abs_tol=0.001)


def metrics(stats: Counter, game: dict) -> None:
    elapsed = parse_grid_duration(game.get("duration"))
    minutes = elapsed[0] / 60 if elapsed else None
    for team in objects(game.get("teams")):
        for player in objects(team.get("players")):
            kills, assists = player.get("kills"), player.get("killAssistsGiven")
            credited = kills + assists if numeric(kills) and numeric(assists) else None
            compare(stats, "kda", player.get("kdaRatio"), credited, player.get("deaths"))
            compare(
                stats,
                "kill_participation",
                player.get("killParticipation"),
                credited,
                team.get("kills"),
                share=True,
            )
            compare(
                stats,
                "damage_share",
                player.get("damagePercentage"),
                player.get("damageDealt"),
                team.get("damageDealt"),
                share=True,
            )
            compare(
                stats,
                "gold_share",
                player.get("moneyPercentage"),
                player.get("totalMoneyEarned"),
                team.get("totalMoneyEarned"),
                share=True,
            )
            compare(
                stats,
                "gold_per_minute",
                player.get("moneyPerMinute"),
                player.get("totalMoneyEarned"),
                minutes,
            )
            compare(
                stats, "damage_per_minute", player.get("damagePerMinute"), player.get("damageDealt"), minutes
            )
            compare(
                stats,
                "vision_per_minute",
                player.get("visionScorePerMinute"),
                player.get("visionScore"),
                minutes,
            )
            compare(
                stats,
                "damage_per_money",
                player.get("damagePerMoney"),
                player.get("damageDealt"),
                player.get("totalMoneyEarned"),
            )
            status = player.get("participationStatus")
            stats["metric_rows"] += 1
            stats["metric_rows_inactive"] += status == "inactive"


def analyze(group: str, root: dict[str, Any], bound: Bindings) -> dict[str, int]:
    if root.get("id") != bound.external_id or root.get("finished") is not True:
        raise EnrichmentInputError("diagnostic_identity_or_finality")
    stats: Counter = Counter()
    games = objects(root.get("games"))
    stats["games"] = len(games)
    winners: Counter = Counter()
    for game in games:
        if game.get("id") not in bound.games:
            stats["unbound_games"] += 1
            continue
        teams = objects(game.get("teams"))
        declared_players = {
            player.get("id"): team.get("id")
            for team in teams
            for player in objects(team.get("players"))
            if isinstance(player.get("id"), str)
        }
        if group == "metric_check":
            metrics(stats, game)
        if group == "score_check":
            won = [team.get("id") for team in teams if team.get("won") is True]
            if len(won) == 1 and won[0] in bound.series_teams:
                winners[won[0]] += 1
        for team in teams:
            if group == "advanced_check":
                for field in ("majorMoneyLead", "majorMoneyDeficit", "forwardPercentage"):
                    value = team.get(field)
                    if numeric(value):
                        stats[f"{field}_rows"] += 1
                        stats[f"{field}_gt_one"] += value > 1
                        stats[f"{field}_gt_100"] += value > 100
                plays = objects(team.get("baronPowerPlays"))
                stats["baron_entries"] += len(plays)
                stats["baron_numeric"] += sum(numeric(play.get("value")) for play in plays)
            for player in objects(team.get("players")):
                if group == "unit_check":
                    units = objects(player.get("unitKills"))
                    stats["players_with_unit_entries"] += bool(units)
                    stats["unit_entries"] += len(units)
                    stats["unit_entries_with_count"] += sum(numeric(unit.get("count")) for unit in units)
                    for unit in units:
                        label = str(unit.get("unitName", "")).lower()
                        kind = (
                            "minion_token"
                            if "minion" in label
                            else "monster_token"
                            if "monster" in label
                            else "other_token"
                        )
                        stats[kind] += 1
                if group == "interaction_check":
                    assists = objects(player.get("killAssistsReceivedFromPlayer"))
                    stats["players_evaluated"] += 1
                    stats["assist_entries"] += len(assists)
                    for item in assists:
                        owner = declared_players.get(item.get("playerId"))
                        key = (
                            "unbound_assist"
                            if owner is None
                            else ("same_team_assist" if owner == team.get("id") else "opponent_assist")
                        )
                        stats[key] += 1
    if group == "score_check":
        for team in objects(root.get("teams")):
            identity, score = team.get("id"), team.get("score")
            if identity in bound.series_teams and type(score) is int and sum(winners.values()) == len(games):
                stats["score_teams_comparable"] += 1
                stats["score_teams_differ"] += score != winners[identity]
    return dict(stats)
