"""Gold search expressions that also work against legacy and temporary Silver tables."""

from collections.abc import Sequence

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql import ColumnElement

from nexus_data_core.feature_engine import game_feature_select, team_pair_metrics
from nexus_data_core.models import Champion, Game, GamePlayer, GameTeam, Player, Team


def game_metric(field: str) -> ColumnElement[int]:
    features = game_feature_select().subquery()
    return select(features.c[field]).where(features.c.game_id == Game.id).scalar_subquery()


def participation_predicate(
    player: str | None,
    champion: str | None,
    scope: str,
    selected: str | None,
    rival: str | None,
) -> ColumnElement[bool]:
    if scope == "winner":
        scope_filter = GamePlayer.team_id == Game.winner_team_id
    elif scope == "loser":
        scope_filter = GamePlayer.team_id != Game.winner_team_id
    elif scope in ("team", "opponent"):
        label = selected if scope == "team" else rival
        scope_filter = GamePlayer.team.has(Team.name.icontains(label or "", autoescape=True))
    else:
        scope_filter = GamePlayer.team_id.is_not(None)
    criteria = [scope_filter]
    if player:
        criteria.append(GamePlayer.player.has(Player.handle.icontains(player, autoescape=True)))
    if champion:
        criteria.append(GamePlayer.champion.has(Champion.name.icontains(champion, autoescape=True)))
    return Game.players.any(and_(*criteria))


def team_metric_predicates(
    team_name: str,
    opponent_name: str | None,
    ranges: Sequence[tuple[str, int | None, int | None]],
) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    target, opponent = aliased(GameTeam), aliased(GameTeam)
    other = aliased(GameTeam)
    target_team, opponent_team = aliased(Team), aliased(Team)
    participants = (
        select(1)
        .select_from(target)
        .join(target_team, target_team.id == target.team_id)
        .outerjoin(
            opponent,
            and_(
                opponent.game_id == target.game_id,
                opponent.team_id != target.team_id,
                ~select(1)
                .where(
                    other.game_id == target.game_id, other.team_id.not_in((target.team_id, opponent.team_id))
                )
                .exists(),
            ),
        )
        .outerjoin(opponent_team, opponent_team.id == opponent.team_id)
        .where(target.game_id == Game.id, target_team.name.ilike(f"%{team_name}%"))
    )
    if opponent_name:
        participants = participants.where(opponent_team.name.ilike(f"%{opponent_name}%"))
    fields = team_pair_metrics(target, opponent, Game.duration_seconds)
    matches = []
    known_false = []
    for field, minimum, maximum in ranges:
        metric = fields[field]
        bounds = [metric >= minimum] if minimum is not None else []
        if maximum is not None:
            bounds.append(metric <= maximum)
        confirmed = func.coalesce(and_(*bounds), false())
        matches.append(confirmed)
        known_false.append(and_(metric.is_not(None), ~confirmed))
    confirmed_match = participants.where(*matches).exists()
    possible_match = participants.where(~or_(*known_false)).exists()
    return confirmed_match, or_(confirmed_match, ~possible_match)
