"""Adapt authorized field groups without retaining provider responses."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError
from sqlalchemy import Table

from nexus_data_core.models import enrichment as m

Object = dict[str, Any]
ABSENT = object()
MAX_INTEGER = 2**63 - 1


class EnrichmentInputError(ValueError):
    """Fixed diagnostic only; provider records are never included in the exception."""


class SeriesIdentity(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")
    id: Annotated[str, StringConstraints(min_length=1, max_length=255)]


def identity(row: Object) -> str:
    try:
        result = SeriesIdentity.model_validate(row).id
    except ValidationError:
        raise EnrichmentInputError("invalid_identity") from None
    if "\x00" in result:
        raise EnrichmentInputError("invalid_identity")
    return result


def required_object(value: Any) -> Object:
    if not isinstance(value, dict):
        raise EnrichmentInputError("invalid_object")
    return value


def required_rows(value: Any) -> list[Object]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise EnrichmentInputError("invalid_required_list")
    return value


def belongs(known: dict[str, str], external_id: str) -> str:
    if external_id not in known:
        raise EnrichmentInputError("unbound_identity")
    return known[external_id]


@dataclass(frozen=True)
class Bindings:
    series_id: str
    external_id: str
    stage_id: str
    stage_external_id: str
    games: dict[str, str]
    series_teams: dict[str, str]
    game_teams: dict[str, dict[str, str]]
    game_players: dict[tuple[str, str], dict[str, str]]
    players: dict[str, str]
    teams: dict[str, str]
    draft_targets: dict[tuple[str, str], str]


@dataclass
class Batch:
    rows: dict[Table, list[Object]] = field(default_factory=lambda: defaultdict(list))
    coverage: Counter[tuple[str, str]] = field(default_factory=Counter)
    selected: frozenset[str] | None = None

    def missing(self, key: str) -> str:
        return "absent" if self.selected is None or key in self.selected else "not_selected"

    def scalar(self, row: Object, key: str, prefix: str, kind: type = str, *, signed: bool = False) -> Any:
        value = row.get(key, ABSENT)
        if value is ABSENT:
            status, value = self.missing(key), None
        elif value is None:
            status = "null"
        elif kind is float and type(value) in {int, float} and abs(value) <= 1e308 and isfinite(value):
            status, value = "observed", float(value)
        elif (
            (kind is int and type(value) is int and (-MAX_INTEGER if signed else 0) <= value <= MAX_INTEGER)
            or (kind is str and type(value) is str and 0 < len(value) <= 255 and "\x00" not in value)
            or (kind is bool and type(value) is bool)
        ):
            status = "observed"
        else:
            status, value = "invalid", None
        self.coverage[f"{prefix}.{key}", status] += 1
        return value

    def object(self, row: Object, key: str, prefix: str) -> Object | None:
        value = row.get(key, ABSENT)
        status = (
            self.missing(key)
            if value is ABSENT
            else "null"
            if value is None
            else ("observed" if isinstance(value, dict) else "invalid")
        )
        self.coverage[f"{prefix}.{key}", status] += 1
        return value if status == "observed" else None

    def collection(self, row: Object, key: str, prefix: str) -> tuple[str, list[Object]]:
        value = row.get(key, ABSENT)
        if value is ABSENT:
            status = self.missing(key)
        elif value is None:
            status = "null"
        elif not isinstance(value, list):
            status = "invalid"
        elif not value:
            status = "empty"
        elif not all(isinstance(entry, dict) for entry in value):
            status = "invalid"
        else:
            status = "observed"
        self.coverage[f"{prefix}.{key}", status] += 1
        return status, value if status == "observed" else []

    def provider_date(self, row: Object, prefix: str) -> datetime | None:
        value = self.scalar(row, "updatedAt", prefix)
        if value is None:
            return None
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is not None:
                return parsed
        except ValueError:
            pass
        self.coverage[f"{prefix}.updatedAt", "observed"] -= 1
        self.coverage[f"{prefix}.updatedAt", "invalid"] += 1
        return None


def competition(batch: Batch, root: Object, bound: Bindings) -> None:
    stage = required_object(root.get("tournament"))
    if identity(stage) != bound.stage_external_id:
        raise EnrichmentInputError("unbound_stage")
    batch.rows[m.competition].append(
        {
            "stage_id": bound.stage_id,
            "tournament_type": batch.scalar(stage, "tournamentType", "stage"),
            "venue_type": batch.scalar(stage, "venueType", "stage"),
            "provider_updated_at": batch.provider_date(stage, "stage"),
        }
    )
    child = bound.stage_external_id
    seen = {child}
    for path in ("stage", "stage.parent"):
        parent = batch.object(stage, "parent", path)
        if parent is None:
            break
        external_id = identity(parent)
        if external_id in seen:
            raise EnrichmentInputError("competition_cycle")
        seen.add(external_id)
        batch.rows[m.competition_edges].append(
            {
                "child_external_id": child,
                "parent_external_id": external_id,
                "parent_name": batch.scalar(parent, "name", f"{path}.parent"),
                "parent_type": batch.scalar(parent, "tournamentType", f"{path}.parent"),
            }
        )
        child, stage = external_id, parent


def profiles(batch: Batch, root: Object, bound: Bindings) -> None:
    for item in required_rows(root.get("teams")):
        team = required_object(item.get("baseInfo"))
        team_id = belongs(bound.series_teams, identity(team))
        org = batch.object(team, "organization", "team")
        batch.rows[m.team_profiles].append(
            {
                "team_id": team_id,
                "organization_external_id": identity(org) if org is not None else None,
                "short_name": batch.scalar(team, "nameShortened", "team"),
                "provider_updated_at": batch.provider_date(team, "team"),
            }
        )
    _, players = batch.collection(root, "players", "series")
    for player in players:
        player_id = belongs(bound.players, identity(player))
        profile_team = batch.object(player, "team", "profile")
        team_external_id = identity(profile_team) if profile_team is not None else None
        profile_team_id = bound.teams.get(team_external_id) if team_external_id is not None else None
        if team_external_id is not None and profile_team_id is None:
            batch.coverage["profile.team.id", "unbound"] += 1
        batch.rows[m.profiles].append(
            {
                "player_id": player_id,
                "profile_team_id": profile_team_id,
                "provider_updated_at": batch.provider_date(player, "profile"),
            }
        )
        _, roles = batch.collection(player, "roles", "profile")
        for role in roles:
            title = batch.object(role, "title", "profile.role")
            batch.rows[m.roles].append(
                {
                    "player_id": player_id,
                    "role_external_id": identity(role),
                    "title_external_id": identity(title) if title is not None else None,
                    "role_name": batch.scalar(role, "name", "profile.role"),
                }
            )


def series_metadata(batch: Batch, root: Object, bound: Bindings) -> None:
    format_row = batch.object(root, "format", "series")
    batch.rows[m.series_metadata].append(
        {
            "format_external_id": identity(format_row) if format_row is not None else None,
            "format_label": batch.scalar(format_row, "nameShortened", "series.format")
            if format_row is not None
            else None,
            "recreated_from": batch.scalar(root, "recreatedFrom", "series"),
            "recreated_as": batch.scalar(root, "recreatedAs", "series"),
            "provider_updated_at": batch.provider_date(root, "series"),
        }
    )
    for row in required_rows(root.get("teams")):
        batch.rows[m.series_advantages].append(
            {
                "series_id": bound.series_id,
                "team_id": belongs(bound.series_teams, identity(required_object(row.get("baseInfo")))),
                "score_advantage": batch.scalar(row, "scoreAdvantage", "series.team", int),
            }
        )
    _, levels = batch.collection(root, "productServiceLevels", "series")
    for row in levels:
        product = batch.scalar(row, "productName", "series.product")
        if product is not None:
            batch.rows[m.service_levels].append(
                {
                    "product_name": product,
                    "service_level": batch.scalar(row, "serviceLevel", "series.product"),
                }
            )


def draft(batch: Batch, game: Object, game_id: str, actors: dict[str, str], bound: Bindings) -> None:
    _, actions = batch.collection(game, "draftActions", "game")
    for action in actions:
        actor = batch.object(action, "drafter", "draft")
        actor_id = actors.get(identity(actor)) if actor is not None else None
        if actor_id is None:
            batch.coverage["draft.drafter.id", "unbound"] += 1
            continue
        target = batch.object(action, "draftable", "draft")
        target_id = identity(target) if target is not None else None
        target_type = batch.scalar(target, "type", "draft.target") if target is not None else None
        champion_id = bound.draft_targets.get((target_type, target_id)) if target_type and target_id else None
        order = batch.scalar(action, "sequenceNumber", "draft")
        normalized = (
            int(order) if order and order.isascii() and order.isdecimal() and len(order) <= 18 else None
        )
        action_type = batch.scalar(action, "type", "draft")
        if action_type is None:
            raise EnrichmentInputError("invalid_draft_action_type")
        batch.rows[m.draft].append(
            {
                "game_id": game_id,
                "team_id": actor_id,
                "external_id": identity(action),
                "action_type": action_type,
                "target_external_id": target_id,
                "target_type": target_type,
                "champion_id": champion_id,
                "original_sequence": order,
                "normalized_order": normalized,
                "phase": None,
                "validation_status": "ordered" if normalized is not None else "sequence_unverified",
            }
        )


def performance(batch: Batch, row: Object, address: Object, kind: str) -> None:
    prefix = f"game.{kind}"
    values = {column: batch.scalar(row, key, prefix, int) for key, column in (m.ECONOMY | m.COUNTS).items()}
    rates = m.RATES | (m.PLAYER_RATES if kind == "player" else m.TEAM_RATES)
    values.update({column: batch.scalar(row, key, prefix, float) for key, column in rates.items()})
    if kind == "player":
        values["participation_status"] = batch.scalar(row, "participationStatus", prefix)
        target = m.player_performance
    else:
        values["money_difference"] = batch.scalar(row, "moneyDifference", prefix, int, signed=True)
        values["side"] = batch.scalar(row, "side", prefix)
        target = m.team_performance
    batch.rows[target].append(address | values)


def objectives(batch: Batch, row: Object, address: Object, kind: str) -> None:
    prefix = f"game.{kind}"
    status, entries = batch.collection(row, "objectives", prefix)
    coverage_table, values_table = (
        (m.player_objective_coverage, m.player_objectives)
        if kind == "player"
        else (m.team_objective_coverage, m.team_objectives)
    )
    batch.rows[coverage_table].append(address | {"status": status})
    for index, entry in enumerate(entries):
        original_type = batch.scalar(entry, "type", f"{prefix}.objectives")
        count = batch.scalar(entry, "completionCount", f"{prefix}.objectives", int)
        first = batch.scalar(entry, "completedFirst", f"{prefix}.objectives", bool)
        if original_type is None:
            continue
        raw_count = entry.get("completionCount", ABSENT)
        count_status = (
            "observed"
            if count is not None
            else ("absent" if raw_count is ABSENT else "null" if raw_count is None else "invalid")
        )
        batch.rows[values_table].append(
            address
            | {
                "entry_number": index,
                "provider_type": original_type,
                "completion_count": count,
                "count_status": count_status,
                "completed_first": first,
            }
        )
    if kind == "team":
        _, plays = batch.collection(row, "baronPowerPlays", prefix)
        for index, play in enumerate(plays):
            value = batch.scalar(play, "value", f"{prefix}.baronPowerPlays", int, signed=True)
            batch.rows[m.baron_plays].append(address | {"entry_number": index, "value": value})


def inventory(batch: Batch, row: Object, address: Object) -> None:
    inventory_row = batch.object(row, "inventory", "game.player")
    if inventory_row is not None:
        _, items = batch.collection(inventory_row, "items", "game.player.inventory")
        for index, item in enumerate(items):
            batch.rows[m.player_inventory].append(
                address
                | {
                    "entry_number": index,
                    "stack_external_id": batch.scalar(item, "id", "game.player.inventory.items"),
                    "quantity": batch.scalar(item, "quantity", "game.player.inventory.items", int),
                }
            )
    _, units = batch.collection(row, "unitKills", "game.player")
    for index, unit in enumerate(units):
        batch.rows[m.unit_kills].append(
            address
            | {
                "entry_number": index,
                "unit_name": batch.scalar(unit, "unitName", "game.player.unitKills"),
                "kill_count": batch.scalar(unit, "count", "game.player.unitKills", int),
            }
        )


def adapt(
    root: Object,
    group: str,
    bound: Bindings,
    selected: frozenset[str] | None = None,
    *,
    allow_inactive_unbound: bool = False,
    team_only: bool = False,
) -> Batch:
    if identity(root) != bound.external_id:
        raise EnrichmentInputError("unbound_series")
    batch = Batch(selected=selected)
    handlers = {"competition": competition, "series": series_metadata, "profiles": profiles}
    if group in handlers:
        handlers[group](batch, root, bound)
        return batch
    if root.get("finished") is not True or root.get("valid") is not True:
        raise EnrichmentInputError("series_not_valid_and_final")
    games = required_rows(root.get("games"))
    if len(games) != len(bound.games) or {identity(game) for game in games} != bound.games.keys():
        raise EnrichmentInputError("incomplete_or_unbound_games")
    for game in games:
        if game.get("finished") is not True:
            raise EnrichmentInputError("game_not_final")
        game_id = belongs(bound.games, identity(game))
        team_ids = bound.game_teams.get(game_id, {})
        if group == "draft":
            draft(batch, game, game_id, team_ids, bound)
            continue
        teams = required_rows(game.get("teams"))
        game_players = bound.game_players
        if (allow_inactive_unbound or team_only) and (
            len(teams) != len(team_ids) or {identity(team) for team in teams} != team_ids.keys()
        ):
            raise EnrichmentInputError("incomplete_or_unbound_teams")
        if allow_inactive_unbound:
            anyone_known = {
                external
                for team_id in team_ids.values()
                for external in game_players.get((game_id, team_id), {})
            }
        for team in teams:
            team_id = belongs(team_ids, identity(team))
            team_address = {"game_id": game_id, "team_id": team_id}
            if group == "performance":
                performance(batch, team, team_address, "team")
            if group == "objectives":
                objectives(batch, team, team_address, "team")
            if team_only:
                batch.coverage["game.team.players", "not_selected"] += 1
                continue
            submitted = required_rows(team.get("players"))
            known = game_players.get((game_id, team_id), {})
            if allow_inactive_unbound:
                returned = {identity(player) for player in submitted}
                if len(returned) != len(submitted) or not known.keys() <= returned:
                    raise EnrichmentInputError("incomplete_or_duplicate_players")
            for player in submitted:
                external = identity(player)
                if (
                    allow_inactive_unbound
                    and known
                    and external not in anyone_known
                    and player.get("participationStatus") == "inactive"
                ):
                    batch.coverage["game.player.id", "inactive_unbound"] += 1
                    continue
                player_id = belongs(known, external)
                address = {"game_id": game_id, "player_id": player_id}
                if group == "performance":
                    performance(batch, player, address, "player")
                elif group == "objectives":
                    objectives(batch, player, address, "player")
                elif group == "inventory":
                    inventory(batch, player, address)
    if group == "objectives":
        types = {
            row["provider_type"]
            for target in (m.team_objectives, m.player_objectives)
            for row in batch.rows[target]
        }
        batch.rows[m.objective_types].extend({"provider_type": kind} for kind in sorted(types))
    return batch
