"""Shared retrospective draft metrics and their exact supporting game sets."""

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from itertools import combinations
from math import sqrt
from typing import Any

from nexus_data_core.draft_contract import (
    BanHistory,
    Context,
    DraftTurn,
    Evidence,
    EvidenceRequest,
    Example,
    LineupChoice,
    LineupFilter,
    MatchResult,
    Metric,
    Name,
    Origin,
    Partners,
    Record,
    Replay,
    Report,
    Row,
    Support,
    Table,
    TurnCounts,
    Window,
    roster_keys,
)
from nexus_data_core.draft_profiles import axes
from nexus_data_core.draft_source import TURN_ORDER, Action, InvalidSelection, Observation, Seat
from nexus_data_core.models.roles import COMPLETE


def digest(*values: Any) -> str:
    return sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()


def support(games: Iterable[Observation]) -> Support:
    ids = {g.game: g.series for g in games}
    return Support(games=len(ids), series=len(set(ids.values())))


def actor(g: Observation, champion: str | None) -> Seat | None:
    matches = [s for s in g.seats if champion and s.champion == champion]
    return matches[0] if len(matches) == 1 else None


def roster(g: Observation) -> list[str]:
    ids = {seat.player for seat in g.seats}
    return sorted(ids) if len(ids) == len(g.seats) == 5 else []


def layout(g: Observation) -> bool:
    if (
        len(g.actions) != 20
        or len({a.key for a in g.actions if a.key}) != 20
        or len({a.champion for a in g.actions if a.champion}) != 20
    ):
        return False
    first = g.actions[6].team
    if first not in (g.team, g.opponent):
        return False
    second = g.opponent if first == g.team else g.team
    return all(
        (a.kind, a.team, a.order) == (kind, first if letter == "A" else second, i)
        for i, (a, (kind, letter)) in enumerate(zip(g.actions, TURN_ORDER, strict=True), 1)
    )


def action_list(g: Observation, metric: Metric) -> tuple[list[Action], bool]:
    team = g.opponent if metric in ("ban_faced", "against") else g.team
    kind = "pick" if metric in ("pick", "against") else "ban"
    part = [a for a in g.actions if a.team == team and a.kind == kind]
    champions = Counter(a.champion for a in g.actions)
    orders = Counter(a.order for a in g.actions)
    keys = Counter(a.key for a in g.actions)
    valid = len(part) == 5 and all(
        a.key
        and a.champion
        and a.order is not None
        and champions[a.champion] == orders[a.order] == keys[a.key] == 1
        for a in part
    )
    return part, valid


@dataclass
class Entry:
    label: str
    champion: str | None = None
    role: str | None = None
    player: str | None = None
    lineup: list[str] = field(default_factory=list)
    positive: dict[str, Observation] = field(default_factory=dict)
    partial: dict[str, Observation] = field(default_factory=dict)
    members: list[str] = field(default_factory=list)
    splits: dict[str, list[Observation]] = field(default_factory=dict)
    slots: Counter[int] = field(default_factory=Counter)
    players: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)


@dataclass
class Bucket:
    metric: Metric
    group: str | None = None
    identity: str | None = None
    response_turns: list[int] = field(default_factory=list)
    opposing_turns: list[int] = field(default_factory=list)
    before: bool = False
    eligible: dict[str, Observation] = field(default_factory=dict)
    entries: dict[str, Entry] = field(default_factory=dict)

    def add(
        self,
        g: Observation,
        key: str,
        label: str,
        *,
        champion: str | None = None,
        partial: bool = False,
        seat: Seat | None = None,
        slot: int | None = None,
        role: str | None = None,
        player: str | None = None,
        lineup: list[str] | None = None,
    ) -> None:
        row = self.entries.setdefault(key, Entry(label, champion, role, player, lineup or []))
        if partial:
            row.partial[g.game] = g
            return
        self.eligible[g.game] = g
        row.positive[g.game] = g
        if slot is not None:
            row.slots[slot] += 1
        if seat:
            row.players.add(seat.handle)
            if seat.assigned and seat.consistency not in (
                "conflict",
                "unresolved",
                "additional",
                "nonconventional",
            ):
                row.roles.add(seat.assigned)


@dataclass
class Drilldown:
    bucket: Bucket
    entry: Entry


def _tables(games: list[Observation], other: str | None, direct: list[Observation]) -> list[Bucket]:
    buckets: dict[tuple[Metric, str | None], Bucket] = {}

    def bucket(metric: Metric, group: str | None = None, identity: str | None = None) -> Bucket:
        identity = identity or group
        return buckets.setdefault((metric, identity), Bucket(metric, group, identity))

    metrics: tuple[Metric, ...] = ("pick", "ban_made", "ban_faced")
    for metric in metrics:
        bucket(metric)
    for base in ("first_team_pick", "first_global_pick", "lineup", "composition"):
        bucket(base)
    if other:
        for game in direct:
            bucket("head_to_head").add(game, other, "Direct meetings")
    for extra in ("duo", "trio", "against"):
        bucket(extra)
    for g in games:
        ordered = layout(g)
        position = "First pick" if ordered and g.actions[6].team == g.team else "Second pick"
        groups: list[str | None] = [None, g.side.title() if g.side else "Unknown side"]
        if ordered:
            groups.append(position)
        opponents, complete = action_list(g, "against")
        if complete:
            for group in groups:
                against = bucket("against", group)
                against.eligible[g.game] = g
                for slot, pick in enumerate(opponents, 1):
                    if not pick.champion or not pick.name:
                        continue
                    against.add(
                        g, pick.champion, pick.name, champion=pick.champion, slot=slot if ordered else None
                    )
                    matches = [s for s in g.opposing_seats if s.champion == pick.champion]
                    if len(matches) == 1 and matches[0].assigned and matches[0].consistency in COMPLETE:
                        against.entries[pick.champion].roles.add(matches[0].assigned)
        for metric in metrics:
            actions, valid = action_list(g, metric)
            for group in groups:
                table = bucket(metric, group)
                if valid:
                    table.eligible[g.game] = g
                for index, a in enumerate(actions, 1):
                    if a.champion and a.name:
                        is_pick = metric == "pick"
                        table.add(
                            g,
                            a.champion,
                            a.name,
                            champion=a.champion,
                            partial=not valid,
                            seat=actor(g, a.champion) if is_pick else None,
                            slot=index if ordered else None,
                        )
        picks, valid = action_list(g, "pick")
        if ordered:
            opening = picks[0]
            for metric in ("first_team_pick", "first_global_pick"):
                if metric == "first_global_pick" and position != "First pick":
                    continue
                if opening.champion and opening.name:
                    bucket(metric).add(
                        g,
                        opening.champion,
                        opening.name,
                        champion=opening.champion,
                        seat=actor(g, opening.champion),
                    )
            # Each adjacent pair of pick blocks inside one phase. No causal inference.
            for start, stop, end in ((6, 7, 9), (7, 9, 11), (9, 11, 12), (16, 17, 19), (17, 19, 20)):
                before = g.actions[start].team == g.team
                left, right = (start, stop), (stop, end)
                own_range, rival_range = (left, right) if before else (right, left)
                block = g.actions[slice(*rival_range)]
                response = g.actions[slice(*own_range)]
                direction = "Before" if before else "After"
                names = " + ".join(a.name or "?" for a in block)
                description = f"Picked {direction} {names} · turns {own_range[0] + 1}–{own_range[1]}"
                table = bucket("response", description, digest(before, start, [a.champion for a in block]))
                table.before = before
                table.response_turns = list(range(own_range[0] + 1, own_range[1] + 1))
                table.opposing_turns = list(range(rival_range[0] + 1, rival_range[1] + 1))
                for answer in response:
                    if answer.champion and answer.name:
                        table.add(g, answer.champion, answer.name, champion=answer.champion)
        ids = roster(g)
        if ids:
            bucket("lineup").add(g, digest(ids), " · ".join(sorted(s.handle for s in g.seats)), lineup=ids)
        if valid:
            for size, metric in ((2, "duo"), (3, "trio")):
                table = bucket(metric)
                table.eligible[g.game] = g
                for part in combinations(sorted(picks, key=lambda a: a.champion or ""), size):
                    members = [a.champion for a in part if a.champion]
                    key = digest(members)
                    table.add(g, key, " + ".join(a.name or "Unknown" for a in part))
                    item = table.entries[key]
                    item.members = members
                    roles = [
                        s.assigned
                        for c in members
                        if (s := actor(g, c)) and s.assigned and s.consistency in COMPLETE
                    ]
                    split = " / ".join(roles) if len(set(roles)) == size else "Unresolved"
                    item.splits.setdefault(split, []).append(g)
            for a in picks:
                seat = actor(g, a.champion)
                if not seat or not a.champion or not a.name:
                    continue
                bucket("player_use", seat.player).add(
                    g,
                    a.champion,
                    f"{seat.handle} · {a.name}",
                    champion=a.champion,
                    player=seat.player,
                    seat=seat,
                )
                if seat.assigned and seat.consistency not in (
                    "conflict",
                    "unresolved",
                    "additional",
                    "nonconventional",
                ):
                    bucket("role_player", seat.assigned, digest(seat.assigned, seat.player)).add(
                        g,
                        a.champion,
                        a.name,
                        champion=a.champion,
                        role=seat.assigned,
                        player=seat.player,
                        seat=seat,
                    )
                    bucket("role_pool", seat.assigned).add(
                        g, a.champion, a.name, champion=a.champion, role=seat.assigned, seat=seat
                    )
            if (
                ids
                and len({s.assigned for s in g.seats if s.assigned and s.consistency in COMPLETE}) == 5
                and {a.champion for a in picks} == {s.champion for s in g.seats}
            ):
                by_champ = {a.champion: a.name for a in picks}
                pairs = sorted((s.assigned, s.champion) for s in g.seats)
                composition = bucket("composition")
                key = digest(pairs)
                composition.add(g, key, " · ".join(f"{r} {by_champ[c]}" for r, c in pairs))
                composition.entries[key].members = [c for _, c in pairs if c]
    return list(buckets.values())


def record(games: Iterable[Observation]) -> Record:
    sample = list(games)
    n = sum(g.won is not None for g in sample)
    if not n:
        return Record(games=len(sample), outcomes=0, wins=None)
    wins = sum(g.won is True for g in sample)
    p = wins / n
    z = 1.96
    center = p + z * z / (2 * n)
    radius = z * sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    scale = 1 + z * z / n
    return Record(
        games=len(sample),
        outcomes=n,
        wins=wins,
        lower=max(0, (center - radius) / scale),
        upper=min(1, (center + radius) / scale),
    )


def _dated_start(game: Observation) -> datetime:
    assert game.start is not None
    return game.start


def replay(bucket: Bucket) -> Replay | None:
    """Compare top-three occurrence counts on later, disjoint series."""
    dated = sorted((g for g in bucket.eligible.values() if g.start), key=_dated_start)
    order = list(dict.fromkeys(g.series for g in dated))
    if len(order) < 10:
        return None
    hold = set(order[-max(3, len(order) // 4) :])
    future = [g for g in dated if g.series in hold]
    prior = [g for g in dated if g.series not in hold and _dated_start(g) < _dated_start(future[0])]
    if len({g.series for g in prior}) < 5:
        return None
    patch = next((g.patch for g in reversed(prior) if g.patch), None)
    bonus = min(1, len({g.series for g in prior if g.patch == patch and patch}) / 5)
    weights = {
        g.game: 1
        + (1 + (bonus if g.patch == patch else 0))
        * 2 ** (-((_dated_start(prior[-1]) - _dated_start(g)).days / 60))
        for g in prior
    }
    results = []
    for key, entry in bucket.entries.items():
        seen = [g for g in prior if g.game in entry.positive]
        if len({g.series for g in seen}) >= 2:
            results.append(
                (
                    key,
                    len(seen),
                    sum(weights[g.game] for g in seen),
                    sum(g.game in entry.positive for g in future),
                )
            )
    if len(results) < 4:
        return None

    def hits(i: int) -> int:
        ranked = sorted(results, key=lambda row: (-(row[1] if i == 1 else row[2]), row[0]))
        return sum(row[3] for row in ranked[:3])

    baseline, recent = hits(1), hits(2)
    return Replay(series=len(hold), baseline_hits=baseline, recent_hits=recent, use_recent=recent >= baseline)


def _strip(g: Observation) -> list[DraftTurn]:
    side = g.side if g.side in ("blue", "red") else None
    opposite = {"blue": "red", "red": "blue"}.get(side or "")
    return [
        DraftTurn(champion=a.name, kind=a.kind, side=side if a.team == g.team else opposite)
        for a in g.actions
    ]


def _partners(entry: Entry) -> list[Partners]:
    counts: Counter[tuple[str, ...]] = Counter()
    latest: dict[tuple[str, ...], float] = {}
    labels: dict[str, str] = {}
    for g in entry.positive.values():
        picks, complete = action_list(g, "pick")
        if not complete:
            continue
        others = {a.champion: a.name for a in picks if a.champion and a.name and a.champion != entry.champion}
        labels.update(others)
        for size in (1, 2):
            for ids in combinations(sorted(others), size):
                counts[ids] += 1
                latest[ids] = max(latest.get(ids, -1), g.start.timestamp() if g.start else -1)
    result = []
    for size in (1, 2):
        keys = [ids for ids in counts if len(ids) == size]
        if keys:
            best = min(keys, key=lambda ids: (-counts[ids], -latest[ids], ids))
            result.append(Partners(names=[labels[k] for k in best], games=counts[best]))
    return result


def ban_history(games: list[Observation], team: str) -> BanHistory:
    signals = BanHistory(games=len(games))
    for game in games:
        for action in game.actions:
            if not action.champion or not action.order:
                continue
            if action.kind == "ban":
                signals.add("made" if action.team == team else "faced", action.champion, action.order)
            elif action.team == team and action.kind == "pick":
                signals.add("pick", action.champion, action.order)
    return signals


def lineup_choices(ctx: Context, cohort: Iterable[Observation]) -> list[LineupChoice]:
    rosters: dict[tuple[str, ...], list[Observation]] = {}
    for g in cohort:
        ids = tuple(roster(g))
        if (
            (ctx.patches is None or g.patch in ctx.patches)
            and ids
            and in_context(g, ctx, None)
            and (not ctx.history_side or g.side == ctx.history_side)
        ):
            rosters.setdefault(ids, []).append(g)
    return [
        LineupChoice(
            lineup_ids=list(ids),
            label=" · ".join(sorted(s.handle for s in sample[0].seats)),
            positive=support(sample),
            latest_game=max((g.start for g in sample if g.start), default=None),
        )
        for ids, sample in rosters.items()
    ]


def _window(
    ctx: Context,
    team: str,
    patch: str | None,
    history: list[Observation],
    direct: list[Observation],
    index: dict[str, Drilldown],
    combined: bool = False,
) -> Window:
    scope = [g for g in history if g.team == team]
    selected = ctx.rival_lineup if team == ctx.rival_id else ctx.own_lineup
    if selected and not roster_keys(selected) <= {tuple(roster(g)) for g in scope}:
        raise InvalidSelection("Lineup unavailable for this team")
    cohort = [
        g for g in scope if ctx.patches is None or g.patch == patch or (combined and g.patch in ctx.patches)
    ]
    excluded = {"other_patch": len(scope) - len(cohort), "undated": sum(g.start is None for g in cohort)}
    filtered = [g for g in cohort if in_context(g, ctx, selected)]
    games = [g for g in filtered if not ctx.history_side or g.side == ctx.history_side]
    excluded.update(
        context=len(cohort) - len(filtered),
        side=len(filtered) - len(games),
        unknown_side=sum(g.side is None for g in filtered),
        unknown_patch=sum(g.patch is None for g in scope),
        unmatched_layout=sum(not layout(g) for g in games),
    )
    times = [g.start for g in games if g.start]
    other = ctx.own_id if team == ctx.rival_id else ctx.rival_id
    reference = ctx.reference_patch or patch
    latest = max(times, default=None)
    ref_series = {g.series for g in games if g.patch == reference and reference}

    def weight(g: Observation) -> float:
        if not latest or not g.start:
            return 1.0
        bonus = min(1, len(ref_series) / 5) if reference and g.patch == reference else 0
        return 1 + (1 + bonus) * 2 ** (-((latest - g.start).days / 60))

    # Keep alternatives available after the current lineup filters the report.
    choices = lineup_choices(ctx, cohort)
    weights = {g.game: weight(g) for g in games}
    tables = []
    buckets = _tables(games, other, direct)
    faced = next(b for b in buckets if b.metric == "ban_faced" and b.group is None)
    banned = {key: set(entry.positive) for key, entry in faced.entries.items()}
    pick_order = {
        g.game: {a.champion: i for i, a in enumerate(action_list(g, "pick")[0])} for g in games if layout(g)
    }

    verified = sorted(
        (g for g in games if g.game in pick_order),
        key=lambda g: (g.start is None, -g.start.timestamp() if g.start else 0, g.game),
    )
    draft_index = {g.game: i for i, g in enumerate(verified)}

    def member_slots(entry: Entry) -> list[list[int]] | None:
        if not entry.members:
            return None
        orders = [pick_order[game] for game in entry.positive if game in pick_order]
        if not orders:
            return None
        result = [[0] * 5 for _ in entry.members]
        for order in orders:
            for i, champion in enumerate(entry.members):
                result[i][order[champion]] += 1
        return result

    for bucket in buckets:
        rows = []
        scored = bucket.group is None and bucket.metric in (
            "pick",
            "against",
            "duo",
            "trio",
            "composition",
            "ban_made",
            "ban_faced",
        )
        check = replay(bucket) if scored and bucket.metric in ("pick", "ban_made") else None
        effective = weights if not check or check.use_recent else dict.fromkeys(weights, 1.0)
        total = sum(effective[k] for k in bucket.eligible) if scored else 0
        for key, entry in bucket.entries.items():
            token = digest(team, combined, patch, bucket.metric, bucket.identity, key)[:32]
            index[token] = Drilldown(bucket, entry)
            rows.append(
                Row(
                    selector=token,
                    latest_game=max((g.start for g in entry.positive.values() if g.start), default=None),
                    member_slots=member_slots(entry),
                    partners=_partners(entry) if bucket.metric in ("role_pool", "role_player") else None,
                    record=record(entry.positive.values())
                    if scored
                    or bucket.metric in ("pick", "ban_made", "ban_faced", "role_pool", "role_player")
                    else None,
                    weighted_rate=sum(effective[k] for k in entry.positive) / total if total else None,
                    members=entry.members,
                    member_ban_games=(
                        len(set().union(*(banned.get(member, set()) for member in entry.members)))
                        if entry.members and faced.eligible
                        else None
                    ),
                    splits={k: record(v) for k, v in entry.splits.items()},
                    label=entry.label,
                    champion_id=entry.champion,
                    role=entry.role,
                    player_id=entry.player,
                    positive=support(entry.positive.values()),
                    partial=support(entry.partial.values()),
                    slots=[entry.slots[i] for i in range(1, 6)] if entry.slots else None,
                    players=sorted(entry.players),
                    roles=sorted(entry.roles),
                    lineup_ids=entry.lineup,
                )
            )
        rows.sort(
            key=lambda r: (
                -r.positive.games,
                -r.positive.series,
                r.label.casefold(),
                r.champion_id or r.selector,
            )
        )
        comparable = support(bucket.eligible.values())
        denominator = len(games)
        if bucket.group in ("Blue", "Red", "Unknown side"):
            denominator = sum((g.side.title() if g.side else "Unknown side") == bucket.group for g in games)
        elif bucket.group in ("First pick", "Second pick"):
            denominator = sum(
                layout(g) and (g.actions[6].team == g.team) == (bucket.group == "First pick") for g in games
            )
        tables.append(
            Table(
                draft_indices=sorted(draft_index[k] for k in bucket.eligible)
                if bucket.metric == "response"
                else [],
                response_turns=bucket.response_turns,
                opposing_turns=bucket.opposing_turns,
                before=bucket.before,
                replay=check,
                metric=bucket.metric,
                group=bucket.group,
                comparable=comparable,
                rows=rows,
                small_sample=comparable.games < 10 or comparable.series < 3,
                partial_coverage=comparable.games < denominator,
            )
        )
    return Window(
        ban_history=ban_history(games, team),
        drafts=[_strip(g) for g in verified],
        draft_results=[
            MatchResult(
                opponent=Name(id=g.opponent, name=g.opponent_name),
                won=g.won,
                side=g.side if g.side in ("red", "blue") else None,
            )
            for g in verified
        ],
        lineup_choices=choices,
        axes=axes(games),
        record=record(games),
        combined=combined,
        reference_patch=reference,
        team=Name(id=team, name=scope[0].name),
        patch=patch,
        all_patches=ctx.patches is None,
        candidate=support(games),
        earliest=min(times, default=None),
        latest=max(times, default=None),
        tables=tables,
        exclusions=excluded,
    )


def in_context(g: Observation, ctx: Context, lineup: LineupFilter | None) -> bool:
    return bool(
        (not ctx.date_from or (g.start and g.start.date() >= ctx.date_from))
        and (not ctx.date_to or (g.start and g.start.date() <= ctx.date_to))
        and (not ctx.format_label or ctx.format_label == g.format)
        and (not lineup or tuple(roster(g)) in roster_keys(lineup))
    )


def prepare(ctx: Context, history: list[Observation], origin: Origin) -> tuple[Report, dict[str, Drilldown]]:
    history = list({(g.team, g.game): g for g in history}.values())
    if not ctx.reference_patch:
        dated = [
            g
            for g in history
            if g.team == ctx.rival_id
            and g.start
            and g.patch
            and (not ctx.patches or g.patch in ctx.patches)
            and in_context(g, ctx, ctx.rival_lineup)
            and (not ctx.history_side or g.side == ctx.history_side)
        ]
        if dated:
            ctx = ctx.model_copy(update={"reference_patch": max(dated, key=_dated_start).patch})
    stamp = digest("draft-scout-v2", origin, ctx.model_dump(mode="json"), history)
    windows = []
    index: dict[str, Drilldown] = {}
    for patch in ctx.patches or [None]:
        meetings = [
            g
            for g in history
            if (ctx.patches is None or g.patch == patch)
            and g.opponent in (ctx.rival_id, ctx.own_id)
            and in_context(g, ctx, ctx.rival_lineup if g.team == ctx.rival_id else ctx.own_lineup)
        ]
        shared = Counter(g.game for g in meetings)
        for team in (ctx.rival_id, ctx.own_id):
            if team:
                direct = [g for g in meetings if g.team == team and shared[g.game] == 2]
                windows.append(_window(ctx, team, patch, history, direct, index))
    combined = []
    if ctx.patches and len(ctx.patches) > 1:
        meetings = [
            g
            for g in history
            if g.patch in ctx.patches
            and g.opponent in (ctx.rival_id, ctx.own_id)
            and in_context(g, ctx, ctx.rival_lineup if g.team == ctx.rival_id else ctx.own_lineup)
        ]
        shared = Counter(g.game for g in meetings)
        for team in (ctx.rival_id, ctx.own_id):
            if team:
                combined.append(
                    _window(
                        ctx,
                        team,
                        None,
                        history,
                        [g for g in meetings if g.team == team and shared[g.game] == 2],
                        index,
                        True,
                    )
                )
    return Report(origin=origin, context=ctx, stamp=stamp, windows=windows, combined=combined), index


class StaleEvidence(ValueError):
    pass


def evidence(req: EvidenceRequest, report: Report, index: dict[str, Drilldown]) -> Evidence:
    if req.stamp != report.stamp:
        raise StaleEvidence("The evidence changed. Refresh preparation.")
    if req.selector not in index:
        raise InvalidSelection("Unknown evidence selector")
    bucket, entry = index[req.selector].bucket, index[req.selector].entry
    complete = req.subset == "complete"
    matches = entry.positive
    if complete:
        matches = {key: g for key, g in matches.items() if layout(g)}
    elif req.subset == "partial":
        matches = entry.partial
    elif req.subset == "comparable":
        matches = bucket.eligible
    ordered = sorted(
        matches.values(), key=lambda g: (g.start is None, -g.start.timestamp() if g.start else 0, g.game)
    )
    kind = "ban" if bucket.metric in ("ban_made", "ban_faced") else "pick"
    opposing = bucket.metric in ("ban_faced", "against")
    targets = set(entry.members)
    if entry.champion:
        targets.add(entry.champion)
    counts: dict[str, TurnCounts] = {}
    highlights: dict[str, list[int]] = {}
    if complete and targets:
        for game in ordered:
            owner_id = game.opponent if opposing else game.team
            slot = 0
            for turn, action in enumerate(game.actions, 1):
                if action.team != owner_id or action.kind != kind:
                    continue
                slot += 1
                if action.champion and action.champion in targets:
                    highlights.setdefault(game.game, []).append(turn)
                    if action.champion not in counts:
                        counts[action.champion] = TurnCounts(
                            champion=action.name or "Unknown", counts=[0] * 5
                        )
                    counts[action.champion].counts[slot - 1] += 1
    offset = (req.page - 1) * req.page_size
    items = []
    for g in ordered[offset : offset + req.page_size]:
        pick = bucket.metric not in ("ban_made", "ban_faced")
        owner = g.opponent if bucket.metric in ("ban_faced", "against") else g.team
        target = entry.champion if g.game in entry.positive or g.game in entry.partial else None
        actions = [
            a
            for a in g.actions
            if target and a.team == owner and a.champion == target and a.kind == ("pick" if pick else "ban")
        ]
        seat = actor(g, target) if pick else None
        items.append(
            Example(
                opponent_id=g.opponent,
                draft=_strip(g) if complete else [],
                highlights=highlights.get(g.game, []),
                game_id=g.game,
                won=g.won,
                competition=g.competition,
                season=g.season,
                patch=g.patch,
                series_id=g.series,
                sequence_number=g.number,
                started_at=g.start,
                opponent=g.opponent_name,
                side=g.side if g.side in ("blue", "red") else None,
                format_label=g.format,
                order=actions[0].order if len(actions) == 1 else None,
                player=seat.handle if seat else None,
                assigned_role=seat.assigned if seat else None,
                played_role=seat.played if seat else None,
                assignment_method=seat.method if seat else None,
                lineup_consistency=seat.consistency if seat else None,
            )
        )
    return Evidence(
        turn_counts=sorted(counts.values(), key=lambda row: sum(i * n for i, n in enumerate(row.counts))),
        origin=report.origin,
        stamp=report.stamp,
        selector=req.selector,
        total=support(ordered),
        page=req.page,
        page_size=req.page_size,
        items=items,
    )
