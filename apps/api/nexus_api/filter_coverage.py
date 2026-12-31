from nexus_data_core.models import Game, GamePlayer, GameTeam
from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from nexus_api.schemas import FilterCoverage

Predicate = ColumnElement[bool]


def complete_lineup(*, champions: bool = False) -> Predicate:
    groups = (
        select(
            GamePlayer.game_id,
            GamePlayer.team_id,
            func.count().label("players"),
            func.count(GamePlayer.champion_id).label("champions"),
        )
        .group_by(GamePlayer.game_id, GamePlayer.team_id)
        .subquery()
    )
    complete = (
        select(groups.c.game_id)
        .outerjoin(GameTeam, and_(GameTeam.game_id == groups.c.game_id, GameTeam.team_id == groups.c.team_id))
        .group_by(groups.c.game_id)
        .having(
            func.count() == 2,
            func.count(GameTeam.team_id) == 2,
            func.min(groups.c.players) == 5,
            func.max(groups.c.players) == 5,
        )
    )
    if champions:
        complete = complete.having(func.min(groups.c.champions) == 5)
    two_teams = select(GameTeam.game_id).group_by(GameTeam.game_id).having(func.count() == 2)
    return and_(Game.status == "completed", Game.id.in_(two_teams), Game.id.in_(complete))


def count_filter_coverage(
    session: Session, baseline: list[Predicate], filters: list[tuple[Predicate, Predicate]]
) -> FilterCoverage:
    # A known false predicate settles the conjunction even when another predicate is unknown.
    known_false = or_(*(and_(known, ~func.coalesce(matches, false())) for matches, known in filters))
    unknown = and_(~known_false, or_(*(~known for _, known in filters)))
    candidates, unassessable = session.execute(
        select(func.count(), func.count().filter(unknown)).select_from(Game).where(*baseline)
    ).one()
    return FilterCoverage(
        candidate_games=candidates, evaluable_games=candidates - unassessable, unknown_games=unassessable
    )
