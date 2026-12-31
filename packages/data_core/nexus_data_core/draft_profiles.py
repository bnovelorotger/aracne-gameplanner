"""Descriptive, cohort-wide stability screens. No model fitting or cached facts."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, time
from statistics import median
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from nexus_data_core import gold_enrichment as gold
from nexus_data_core.draft_contract import Axis, Context
from nexus_data_core.models import enrichment as m


def profiles(
    conn: Connection, games: Any, filters: list[Any], ids: list[str], ctx: Context, active: Any
) -> dict[tuple[str, str], tuple[tuple[str, float], ...]]:
    stats = gold.active_facts(m.team_performance, active, "performance").c
    g = games.c
    q = (
        sa.select(
            g.id,
            g.series_id,
            g.started_at,
            g.winner_team_id,
            stats.team_id,
            60.0 * stats.total_money_earned / g.duration_seconds,
            60.0 * stats.kills / g.duration_seconds,
            60.0 * stats.damage_dealt / g.duration_seconds,
            1.0 * stats.damage_dealt / sa.func.nullif(stats.total_money_earned, 0),
            60.0 * stats.vision_score / g.duration_seconds,
        )
        .select_from(games)
        .join(stats.game_id.table, stats.game_id == g.id)
        .where(*filters, g.duration_seconds > 0, g.started_at.is_not(None))
    )
    if ctx.date_to:
        q = q.where(g.started_at <= datetime.combine(ctx.date_to, time.max, tzinfo=UTC))
    rows = conn.execute(q.order_by(g.started_at, g.id, stats.team_id)).all()
    return score_cohort(rows, set(ids))


def score_cohort(rows: Sequence[Any], ids: set[str]) -> dict[tuple[str, str], tuple[tuple[str, float], ...]]:
    # Keep whole series together, in order of first observation.
    sequence = list(dict.fromkeys(r[1] for r in rows))
    if len(sequence) < 12:
        return {}
    late = set(sequence[len(sequence) * 2 // 3 :])
    scores: dict[tuple[str, str], list[tuple[str, float]]] = defaultdict(list)
    accepted: list[dict[Any, float]] = []
    for i, name in enumerate(("Economy", "Combat", "Damage", "Efficiency", "Vision"), 5):
        values = {(r[0], r[4]): float(r[i]) for r in rows if r[i] is not None}
        if len(values) < max(30, 0.8 * len(rows)):
            continue
        groups: dict[tuple[bool, str, bool], list[float]] = defaultdict(list)
        for r in rows:
            if r[i] is not None and r[3] is not None:
                groups[r[1] in late, r[4], r[3] == r[4]].append(float(r[i]))

        def stable(period: bool, groups: dict[tuple[bool, str, bool], list[float]] = groups) -> bool:
            signs = []
            for split, team, won in groups:
                if split == period and won:
                    a, b = groups[split, team, True], groups.get((split, team, False), [])
                    if min(len(a), len(b)) >= 3:
                        signs.append(median(a) > median(b))
            return len(signs) >= 4 and sum(signs) >= 0.65 * len(signs)

        if not stable(False) or not stable(True):
            continue
        ref = sorted(values.values())
        ranks = {k: 50 * (bisect_left(ref, v) + bisect_right(ref, v)) / len(ref) for k, v in values.items()}
        if any(median(abs(ranks[k] - prev[k]) for k in ranks.keys() & prev.keys()) < 5 for prev in accepted):
            continue
        accepted.append(ranks)
        for key, v in ranks.items():
            if key[0] in ids:
                scores[key].append((name, round(v, 2)))
    return {k: tuple(v) for k, v in scores.items()}


def axes(games: list[Any]) -> list[Axis]:
    result = []
    for name in dict.fromkeys(k for g in games for k, _ in g.percentiles):
        samples = [(g.series, g.won, v) for g in games for k, v in g.percentiles if k == name]
        wins = [v for _, won, v in samples if won]
        losses = [v for _, won, v in samples if won is False]
        # Check the sign of the contrast after leaving out each complete series.
        series = {s for s, _, _ in samples}
        strong = len(series) >= 6 and min(len(wins), len(losses)) >= 10
        if strong:
            for omit in series:
                a = [v for s, w, v in samples if w and s != omit]
                b = [v for s, w, v in samples if w is False and s != omit]
                if not a or not b or median(a) - median(b) < 10:
                    strong = False
                    break
        result.append(
            Axis(
                name=name,
                games=len(samples),
                wins=len(wins),
                overall=round(median(v for _, _, v in samples), 1) if len(samples) >= 10 else None,
                victories=round(median(wins), 1) if len(wins) >= 10 else None,
                highlighted=strong,
            )
        )
    return result
