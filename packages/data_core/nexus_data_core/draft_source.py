"""One bounded read of the draft cohort. No cached responses or provider transport."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from nexus_data_core import gold_enrichment as gold
from nexus_data_core.draft_contract import (
    BanHistory,
    Context,
    Edition,
    Name,
    Options,
    PatchOption,
    TeamOption,
)
from nexus_data_core.gold_assigned_roles import assigned_participations
from nexus_data_core.models import Champion, Game, GamePlayer, GameTeam, Player, Series, Team, Tournament
from nexus_data_core.models import enrichment as m


class Action(NamedTuple):
    team: str
    kind: str
    order: int | None
    champion: str | None
    name: str | None
    key: str


class Seat(NamedTuple):
    player: str
    handle: str
    champion: str | None
    assigned: str | None
    played: str | None
    method: str | None
    consistency: str | None


class Observation(NamedTuple):
    game: str
    series: str
    number: int
    start: datetime | None
    patch: str | None
    format: str | None
    team: str
    name: str
    opponent: str
    opponent_name: str
    side: str | None
    actions: tuple[Action, ...]
    seats: tuple[Seat, ...]
    revisions: tuple[str, ...] = ()
    competition: str | None = None
    season: str | None = None
    won: bool | None = None
    percentiles: tuple[tuple[str, float], ...] = ()
    opposing_seats: tuple[Seat, ...] = ()


def utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _games(demo: bool, active: Any = None) -> Any:
    if demo:
        year = sa.cast(sa.extract("year", Series.start_time), sa.Integer)
        return (
            sa.select(
                Game.id,
                Game.series_id,
                Game.sequence_number,
                Game.started_at,
                Game.patch,
                Game.winner_team_id,
                Tournament.name.label("competition_code"),
                sa.case(
                    (Tournament.name == "Aurora Invitational", "Invitational"),
                    (Tournament.name == "Rift Masters", "Regional League"),
                    else_="Unknown",
                ).label("category"),
                sa.case(
                    (Tournament.name == "Aurora Invitational", "Tier 1"),
                    (Tournament.name == "Rift Masters", "Tier 2"),
                ).label("tier"),
                Tournament.name.label("edition"),
                year.label("calendar_year"),
                sa.cast(year, sa.String).label("season"),
                sa.case(
                    (Series.best_of.is_not(None), sa.literal("BO") + sa.cast(Series.best_of, sa.String))
                ).label("format_label"),
            )
            .join(Series, Series.id == Game.series_id)
            .join(Tournament, Tournament.id == Series.tournament_id)
            .where(
                Series.provider == "synthetic",
                Series.data_origin == "synthetic",
                Game.provider == "synthetic",
                Game.data_origin == "synthetic",
                Tournament.provider == "synthetic",
                Game.external_id.in_(DEMO_GAMES),
            )
        )
    if active is None:
        active = gold.active_enrichment_revisions(permanent=True)
    metadata = (
        sa.select(active.c.series_id, m.series_metadata.c.format_label)
        .join(m.series_metadata, m.series_metadata.c.revision_id == active.c.revision_id)
        .where(active.c.group_name == "series")
        .subquery()
    )
    return (
        gold.competitive_games(active, taxonomy=True, permanent=True)
        .outerjoin(metadata, metadata.c.series_id == Game.series_id)
        .add_columns(metadata.c.format_label)
    )


def ban_meta(conn: Connection, ctx: Context, history: list[Observation]) -> BanHistory | None:
    """Competition context at the selected reference patch, capped at the latest selected game."""
    from nexus_data_core.draft_preparation import in_context

    sample = [
        g
        for g in history
        if g.team == ctx.rival_id
        and g.start
        and g.patch == ctx.reference_patch
        and in_context(g, ctx, ctx.rival_lineup)
        and (not ctx.history_side or g.side == ctx.history_side)
    ]
    if not sample or not ctx.reference_patch:
        return None
    latest = max(sample, key=lambda g: (g.start, g.game))
    end = latest.start
    if not end or not latest.competition:
        return None
    active = gold.active_enrichment_revisions(permanent=True)
    games = _games(False, active).subquery()
    cohort = (
        sa.select(games.c.id)
        .where(
            games.c.competition_code == latest.competition,
            games.c.patch == ctx.reference_patch,
            games.c.started_at.between(end - timedelta(days=180), end),
        )
        .distinct()
        .cte("ban_context")
    )
    draft = gold.draft_with_champions(
        active, lookup=gold.snapshot_draft_crosswalk(conn, active, permanent=True), cohort=cohort
    )
    result = BanHistory(games=conn.execute(sa.select(sa.func.count()).select_from(cohort)).scalar_one())
    for kind, champion, order in conn.execute(
        sa.select(draft.c.action_type, draft.c.resolved_champion_id, draft.c.normalized_order)
    ):
        if champion and order and kind and kind.lower() in ("ban", "pick"):
            result.add(kind.lower(), champion, order)
    return result


def options(conn: Connection, *, demo: bool) -> Options:
    games = _games(demo).subquery()
    dimensions = (
        games.c.competition_code,
        games.c.calendar_year,
        games.c.season,
        games.c.category,
        games.c.tier,
        games.c.edition,
    )
    records = conn.execute(
        sa.select(
            *dimensions,
            Team.id,
            Team.name,
            Team.acronym,
            games.c.patch,
            games.c.format_label,
            sa.func.count(),
            sa.func.max(games.c.started_at),
        )
        .select_from(games)
        .join(GameTeam, GameTeam.game_id == games.c.id)
        .join(Team, Team.id == GameTeam.team_id)
        .group_by(*dimensions, Team.id, Team.name, Team.acronym, games.c.patch, games.c.format_label)
        .order_by(
            games.c.calendar_year.desc(),
            games.c.competition_code,
            games.c.season,
            Team.name,
            Team.id,
            sa.func.max(games.c.started_at).desc().nulls_last(),
            games.c.patch,
        )
    )
    grouped: dict[tuple[str, int, str, str, str | None, str], dict[str, TeamOption]] = {}
    formats: dict[tuple[str, int, str, str, str | None, str], set[str]] = defaultdict(set)
    for (
        code,
        year,
        season,
        category,
        tier,
        edition,
        team,
        name,
        acronym,
        patch,
        label,
        count,
        last,
    ) in records:
        key = (code, int(year), season, category, tier, edition)
        if label:
            formats[key].add(label)
        teams = grouped.setdefault(key, {})
        item = teams.setdefault(team, TeamOption(id=team, name=name, acronym=acronym, patches=[]))
        # Groups arrive newest first. A patch can span several series formats.
        existing = next((p for p in item.patches if p.patch == patch), None)
        if existing:
            existing.games += count
        else:
            item.patches.append(PatchOption(patch=patch, games=count, latest=utc(last)))
    editions = [
        Edition(
            competition=k[0],
            calendar_year=k[1],
            season=k[2],
            category=k[3],
            tier=k[4] if k[4] in ("Tier 1", "Tier 2", "Tier 3") else None,
            edition=k[5],
            teams=list(teams.values()),
            formats=sorted(formats[k]),
        )
        for k, teams in grouped.items()
    ]
    champions = dict(
        conn.execute(
            sa.select(Champion.id, Champion.name)
            .join(GamePlayer, GamePlayer.champion_id == Champion.id)
            .join(games, games.c.id == GamePlayer.game_id)
            .distinct()
        ).all()
    )
    if demo and editions:
        champions.update({demo_id(n): n for n in DEMO_EXTRA})
    return Options(
        origin="synthetic" if demo else "real",
        editions=editions,
        champions=[Name(id=k, name=v) for k, v in sorted(champions.items(), key=lambda x: (x[1], x[0]))],
    )


def _real(
    conn: Connection,
    ids: list[str],
    sides: dict[tuple[str, str], str | None],
    actions: dict[str, list[Action]],
    seats: dict[tuple[str, str], list[Seat]],
    revisions: dict[str, list[str]],
) -> None:
    active = gold.active_enrichment_revisions(permanent=True)
    eligible = sa.select(Game.id).where(Game.id.in_(ids))
    draft = gold.draft_with_champions(
        active,
        lookup=gold.snapshot_draft_crosswalk(conn, active, permanent=True),
        cohort=eligible.cte("prepared_games"),
    )
    for row in conn.execute(
        sa.select(
            draft.c.game_id,
            draft.c.team_id,
            sa.func.lower(draft.c.action_type),
            draft.c.normalized_order,
            Champion.id,
            Champion.name,
            draft.c.external_id,
        )
        .outerjoin(Champion, Champion.id == draft.c.resolved_champion_id)
        .order_by(draft.c.game_id, draft.c.normalized_order, draft.c.external_id)
    ):
        actions[row[0]].append(Action(*row[1:]))
    participants = assigned_participations(candidate_games=eligible)
    for row in conn.execute(
        sa.select(
            participants.c.game_id,
            participants.c.team_id,
            Player.id,
            Player.handle,
            participants.c.champion_id,
            participants.c.assigned_role,
            participants.c.played_role,
            participants.c.assignment_method,
            participants.c.lineup_consistency,
        )
        .join(Player, Player.id == participants.c.player_id)
        .order_by(Player.id)
    ):
        seats[row[0], row[1]].append(Seat(*row[2:]))
    stats = gold.active_facts(m.team_performance, active, "performance", game_ids=ids)
    for game, team, side in conn.execute(sa.select(stats.c.game_id, stats.c.team_id, stats.c.side)):
        sides[game, team] = side.lower() if side else None
    for series, revision in conn.execute(
        sa.select(active.c.series_id, active.c.revision_id)
        .where(active.c.series_id.in_(sa.select(Game.series_id).where(Game.id.in_(ids))))
        .order_by(active.c.revision_id)
    ):
        revisions[series].append(str(revision))


# Companion actions for the six shipped synthetic games only. Never infer historical picks from lineups.
DEMO_GAMES = {
    "demo-game-aurora-s1-g1",
    "demo-game-aurora-s1-g2",
    "demo-game-aurora-s1-g3",
    "demo-game-aurora-s2-g1",
    "demo-game-aurora-s2-g2",
    "demo-game-rift-s1-g1",
}
DEMO_EXTRA = (
    "Flint",
    "Moss",
    "Gale",
    "Quill",
    "Cove",
    "Wisp",
    "Pike",
    "Oriel",
    "Frost",
    "Vega",
    "Sol",
    "Kite",
    "Dune",
    "Fern",
    "Opal",
    "Ashen",
)
T1 = (("ban", "ABABAB"), ("pick", "ABBAAB"), ("ban", "BABA"), ("pick", "BAAB"))
TURN_ORDER = tuple((kind, actor) for kind, block in T1 for actor in block)


def demo_id(name: str) -> str:
    return "demo-slot-" + name.lower()


def _synthetic(
    conn: Connection,
    ids: list[str],
    sides: dict[tuple[str, str], str | None],
    actions: dict[str, list[Action]],
    seats: dict[tuple[str, str], list[Seat]],
) -> None:
    """The demo leaves final players unbound for the six supplemental pick slots."""
    names: dict[str, str] = {}
    for game, team, side in conn.execute(
        sa.select(GameTeam.game_id, GameTeam.team_id, GameTeam.side).where(GameTeam.game_id.in_(ids))
    ):
        sides[game, team] = side
    for game, team, player, handle, champ, name, role in conn.execute(
        sa.select(
            GamePlayer.game_id,
            GamePlayer.team_id,
            Player.id,
            Player.handle,
            Champion.id,
            Champion.name,
            Player.role,
        )
        .join(Player, Player.id == GamePlayer.player_id)
        .join(Champion, Champion.id == GamePlayer.champion_id)
        .where(GamePlayer.game_id.in_(ids), Player.provider == "synthetic", Champion.provider == "synthetic")
        .order_by(Player.handle)
    ):
        names[champ] = name
        seats[game, team].append(
            Seat(player, handle, champ, role.upper() if role else None, None, "fixture", "incomplete")
        )
    for game, num in conn.execute(sa.select(Game.id, Game.sequence_number).where(Game.id.in_(ids))):
        teams = {side: t for (gid, t), side in sides.items() if gid == game}
        if set(teams) != {"blue", "red"}:
            continue
        actors = {"A": teams["blue"], "B": teams["red"]}
        if any(len(seats[game, team]) != 2 for team in actors.values()):
            continue
        extra = list(DEMO_EXTRA[num:] + DEMO_EXTRA[:num])
        picks = {t: [seat.champion for seat in seats[game, t]] for t in actors.values()}
        for order, (kind, actor) in enumerate(TURN_ORDER, 1):
            team = actors[actor]
            bound = picks[team].pop(0) if kind == "pick" and picks[team] else None
            name = names[bound] if bound else extra.pop(0)
            if num == 3 and order == 16:
                continue
            actions[game].append(Action(team, kind, order, bound or demo_id(name), name, str(order)))


class InvalidSelection(ValueError):
    """The submitted cohort no longer exists or is inconsistent."""


def observations(conn: Connection, ctx: Context, *, demo: bool) -> list[Observation]:
    active = None if demo else gold.active_enrichment_revisions(permanent=True)
    games = _games(demo, active).subquery()
    requested = [ctx.rival_id] + ([ctx.own_id] if ctx.own_id else [])
    members = sa.select(GameTeam.game_id).where(GameTeam.team_id.in_(requested))
    filters = []
    if ctx.category is not None:
        filters.append(games.c.category == ctx.category)
    if ctx.competition is not None:
        filters.append(games.c.competition_code == ctx.competition)
    if ctx.calendar_year is not None:
        filters.append(games.c.calendar_year == (ctx.calendar_year if demo else str(ctx.calendar_year)))
    if ctx.season is not None:
        filters.append(games.c.season == ctx.season)
    # Keep both participants for draft reconstruction. Restrict each perspective separately.
    scopes = {ctx.rival_id: ctx.rival_scope}
    if ctx.own_id:
        scopes[ctx.own_id] = ctx.own_scope
    conditions = {}
    for team_id, scope in scopes.items():
        terms = [sa.true()]
        if scope:
            for field, value in scope.model_dump(exclude_none=True).items():
                if field == "competitions":
                    terms.append(games.c.competition_code.in_(value))
                    continue
                key = "competition_code" if field == "competition" else field
                if field == "calendar_year" and not demo:
                    value = str(value)
                terms.append(games.c[key] == value)
        conditions[team_id] = sa.and_(*terms)
    filters.append(sa.or_(*conditions.values()))
    eligible = sa.or_(*(sa.and_(Team.id == key, predicate) for key, predicate in conditions.items()))
    base = conn.execute(
        sa.select(
            games.c.id,
            games.c.series_id,
            games.c.sequence_number,
            games.c.winner_team_id,
            games.c.started_at,
            games.c.patch,
            games.c.format_label,
            games.c.competition_code,
            games.c.season,
            Team.id.label("team_id"),
            Team.name,
            eligible.label("included"),
        )
        .select_from(games)
        .join(GameTeam, GameTeam.game_id == games.c.id)
        .join(Team, Team.id == GameTeam.team_id)
        .where(*filters, games.c.id.in_(members))
        .order_by(games.c.id, Team.id)
    ).all()
    valid_games = {x.id for x in base if x.included}
    base = [x for x in base if x.id in valid_games]
    if not set(requested) <= {x.team_id for x in base if x.included}:
        raise InvalidSelection("Team unavailable for this competition and season")
    for team_id, scope in scopes.items():
        if scope and scope.competitions and not set(scope.competitions) <= {
            x.competition_code for x in base if x.included and x.team_id == team_id
        }:
            raise InvalidSelection("Competition unavailable for this team")
    if ctx.patches is not None and not set(ctx.patches) <= {
        x.patch for x in base if x.included and x.team_id == ctx.rival_id
    }:
        raise InvalidSelection("Patch unavailable for the selected opponent")
    if ctx.format_label and not any(x.format_label == ctx.format_label for x in base):
        raise InvalidSelection("Format unavailable for these teams")
    by_game: dict[str, list[Any]] = defaultdict(list)
    for item in base:
        by_game[item.id].append(item)
    ids = [gid for gid, rows in by_game.items() if ctx.patches is None or rows[0].patch in ctx.patches]
    sides: dict[tuple[str, str], str | None] = {}
    actions: dict[str, list[Action]] = defaultdict(list)
    seats: dict[tuple[str, str], list[Seat]] = defaultdict(list)
    revisions: dict[str, list[str]] = defaultdict(list)
    if demo:
        _synthetic(conn, ids, sides, actions, seats)
    else:
        _real(conn, ids, sides, actions, seats, revisions)
    from nexus_data_core.draft_profiles import profiles

    scores = profiles(conn, games, filters, ids, ctx, active) if not demo and len(ids) >= 10 else {}
    if ctx.reference_patch and not any(
        x.included and x.patch == ctx.reference_patch and x.team_id == ctx.rival_id for x in base
    ):
        raise InvalidSelection("Reference patch unavailable")
    result = []
    for gid, rows in by_game.items():
        if len(rows) != 2:
            raise InvalidSelection("Ambiguous game membership")
        for team, rival in (rows, rows[::-1]):
            if not team.included:
                continue
            side = sides.get((gid, team.team_id))
            if {side, sides.get((gid, rival.team_id))} != {"blue", "red"}:
                side = None
            result.append(
                Observation(
                    gid,
                    team.series_id,
                    team.sequence_number,
                    utc(team.started_at),
                    team.patch,
                    team.format_label,
                    team.team_id,
                    team.name,
                    rival.team_id,
                    rival.name,
                    side,
                    tuple(actions[gid]),
                    tuple(seats[gid, team.team_id]),
                    tuple(revisions[team.series_id]),
                    team.competition_code,
                    team.season,
                    team.winner_team_id == team.team_id
                    if team.winner_team_id in (team.team_id, rival.team_id)
                    else None,
                    scores.get((gid, team.team_id), ()),
                    tuple(seats[gid, rival.team_id]),
                )
            )
    return result
