from dataclasses import dataclass
from typing import Any

from nexus_data_core.providers.grid_match_fields import (
    grid_patch_label,
    grid_version_name,
    parse_grid_duration,
)


def _label(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


@dataclass
class MatchFilterCoverage:
    games: int = 0
    duration_non_null: int = 0
    duration_convertible: int = 0
    duration_fractional: int = 0
    title_version_named: int = 0
    patch_labels: int = 0
    player_rows: int = 0
    player_id_and_name: int = 0
    player_active: int = 0
    player_inactive: int = 0
    player_unknown_participation: int = 0
    lol_player_rows: int = 0
    champion_id_and_name: int = 0
    games_with_complete_active_lineups: int = 0
    games_with_complete_active_champions: int = 0

    def observe_game(self, game: dict[str, Any]) -> None:
        self.games += 1
        duration_value = game.get("duration")
        self.duration_non_null += duration_value is not None
        duration = parse_grid_duration(duration_value)
        if duration is not None:
            self.duration_convertible += 1
            self.duration_fractional += duration[1]

        label = grid_version_name(game.get("titleVersion"))
        if label is not None:
            self.title_version_named += 1
            self.patch_labels += grid_patch_label(label) is not None

        player_ids: list[str] = []
        complete_teams = 0
        active_champions = 0
        for team in game["teams"]:
            lineup = team.get("players")
            if not isinstance(lineup, list):
                continue
            active_ids = []
            for player in lineup:
                self.player_rows += 1
                if not isinstance(player, dict):
                    self.player_unknown_participation += 1
                    continue
                lol_player = player.get("__typename") == "GamePlayerStateLol"
                self.lol_player_rows += lol_player
                player_id = player.get("id")
                character = player.get("character")
                identified_champion = (
                    isinstance(character, dict)
                    and _label(character.get("id"))
                    and _label(character.get("name"))
                )
                self.champion_id_and_name += identified_champion
                status = player.get("participationStatus")
                self.player_active += status == "active"
                self.player_inactive += status == "inactive"
                self.player_unknown_participation += status not in ("active", "inactive")
                if isinstance(player_id, str) and player_id.strip() and _label(player.get("name")):
                    self.player_id_and_name += 1
                    if lol_player and status == "active":
                        active_ids.append(player_id)
                        active_champions += identified_champion
            if len(lineup) == len(active_ids) == 5:
                complete_teams += 1
                player_ids.extend(active_ids)
        if complete_teams == 2 and len(set(player_ids)) == 10:
            self.games_with_complete_active_lineups += 1
            self.games_with_complete_active_champions += active_champions == 10
