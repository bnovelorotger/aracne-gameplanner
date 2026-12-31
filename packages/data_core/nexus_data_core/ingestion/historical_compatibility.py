"""Exact independent GraphQL selections for variable historical facts."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from nexus_data_core.ingestion.enrichment_queries import (
    OBJECTIVES_PARTICIPATION,
    PROJECTIONS,
    TEAM_COMPATIBILITY,
)
from nexus_data_core.ingestion.grid_client import GridGraphQLError

CORE_TEAM = "id side kills deaths killAssistsGiven netWorth ... on GameTeamStateLol { experiencePoints }"
CORE_PLAYER = (
    "id kills deaths killAssistsGiven netWorth participationStatus "
    + "... on GamePlayerStateLol { experiencePoints }"
)
GOLD_TEAM = "id ... on GameTeamStateLol { totalMoneyEarned }"
GOLD_PLAYER = "id ... on GamePlayerStateLol { totalMoneyEarned }"
OBJECTIVE_COUNT = "id objectives { type completionCount }"
STATE = "id finished valid version"
AUTH_CODES = {"FORBIDDEN", "UNAUTHENTICATED", "UNAUTHORIZED", "ACCESS_DENIED", "PERMISSION_DENIED"}
RATE_CODES = {"RATE_LIMITED", "TOO_MANY_REQUESTS"}
AUTH_MESSAGES = ("forbidden", "unauthorized", "not authorized", "not entitled", "permission denied")
RATE_MESSAGES = ("rate limit", "too many requests", "quota exceeded")


def game_teams(team: str, player: str | None) -> str:
    players = f" players {{ {player} }}" if player else ""
    return f"games {{ id finished teams {{ {team}{players} }} }}"


@dataclass(frozen=True)
class Bundle:
    full: str
    reduced: str
    earned: str | None = None

    @property
    def query(self) -> str:
        fields = {"full": self.full, "reduced": self.reduced}
        if self.earned is not None:
            fields["earned"] = self.earned
        selection = " ".join(
            f"{alias}: seriesState(id: $seriesId) {{ {STATE} {value} }}" for alias, value in fields.items()
        )
        return f"query NexusHistoricalCompatibility($seriesId: ID!) {{ {selection} }}"

    @property
    def fingerprint(self) -> str:
        return sha256(self.query.encode()).hexdigest()


BUNDLES = {
    "performance": Bundle(
        PROJECTIONS["performance"].fields,
        game_teams(CORE_TEAM, CORE_PLAYER),
        game_teams(GOLD_TEAM, GOLD_PLAYER),
    ),
    "performance_team": Bundle(
        TEAM_COMPATIBILITY["performance"].fields, game_teams(CORE_TEAM, None), game_teams(GOLD_TEAM, None)
    ),
    "objectives": Bundle(
        OBJECTIVES_PARTICIPATION.fields, game_teams(OBJECTIVE_COUNT, f"{OBJECTIVE_COUNT} participationStatus")
    ),
    "objectives_team": Bundle(TEAM_COMPATIBILITY["objectives"].fields, game_teams(OBJECTIVE_COUNT, None)),
}


@dataclass(frozen=True)
class CompatibleSelection:
    root: dict[str, Any]
    fields: str
    variant: str
    incomplete: tuple[str, ...] = ()


def actor_values(root: dict[str, Any]) -> dict[tuple[str, ...], dict[str, Any]]:
    result: dict[tuple[str, ...], dict[str, Any]] = {}
    for game in root["games"]:
        if game.get("finished") is not True:
            raise ValueError("Historical game observation is not final")
        for team in game["teams"]:
            key = (game["id"], team["id"])
            if key in result:
                raise ValueError("Duplicate historical team observation")
            result[key] = team
            for player in team.get("players", []):
                actor = (*key, player["id"])
                if actor in result:
                    raise ValueError("Duplicate historical player observation")
                result[actor] = player
    return result


def merge_earned(root: dict[str, Any], other: object) -> bool:
    if not isinstance(other, dict) or root.get("valid") is not True or root.get("finished") is not True:
        return False
    if (
        other.get("id") != root.get("id")
        or not root.get("version")
        or other.get("version") != root["version"]
        or other.get("valid") is not True
        or other.get("finished") is not True
    ):
        return False
    try:
        base, earned = actor_values(root), actor_values(other)
    except (AttributeError, TypeError, KeyError, ValueError):
        return False
    if base.keys() != earned.keys():
        return False
    for actor, values in base.items():
        if "totalMoneyEarned" in earned[actor]:
            values["totalMoneyEarned"] = earned[actor]["totalMoneyEarned"]
    return True


def select_bundle(
    bundle: Bundle, data: dict[str, Any], error: GridGraphQLError | None = None
) -> CompatibleSelection:
    aliases = {"full", "reduced"} | ({"earned"} if bundle.earned else set())
    failed: set[str] = set()
    if error is not None:
        for item in error.errors:
            path = item.get("path")
            extensions = item.get("extensions")
            code = str(extensions.get("code", "")).upper() if isinstance(extensions, dict) else ""
            message = str(item.get("message", "")).lower()
            if (
                not isinstance(path, list)
                or not path
                or not isinstance(path[0], str)
                or path[0] not in aliases
                or code in AUTH_CODES | RATE_CODES
                or any(phrase in message for phrase in (*AUTH_MESSAGES, *RATE_MESSAGES))
            ):
                raise error
            failed.add(path[0])
    full = data.get("full")
    if "full" not in failed and isinstance(full, dict):
        return CompatibleSelection(full, bundle.full, "full")
    reduced = data.get("reduced")
    if "reduced" not in failed and isinstance(reduced, dict):
        if bundle.earned and "earned" not in failed and merge_earned(reduced, data.get("earned")):
            return CompatibleSelection(
                reduced, bundle.reduced + " totalMoneyEarned", "reduced-earned", ("full",)
            )
        return CompatibleSelection(reduced, bundle.reduced, "reduced", tuple(sorted(failed)))
    if error is not None:
        raise error
    raise GridGraphQLError([{"message": "Historical selection produced no bindable final response"}])
