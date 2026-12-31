"""Evaluate retrospective role heuristics on separately authorized labels."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from math import isfinite
from random import Random
from statistics import median
from typing import Any, Literal

from nexus_data_core.role_resolution import ROLES, Assignment, provisional_lineup

METHODS = ("M0", "M1", "M2", "M3")
FEATURES = ("profiles", "player_history", "champion_history", "team_context", "final_statistics", "joint")
FINAL_METRICS = ("earned_gold_share", "damage_share", "experience_share", "vision_share")
Method = Literal["M0", "M1", "M2", "M3"]


@dataclass(frozen=True)
class RoleActor:
    player: str
    champion: str
    profile_roles: frozenset[str] = frozenset()
    profile_observed_at: datetime | None = None
    active: bool | None = None
    final_statistics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class RoleRoster:
    game: str
    series: str
    team: str
    played_at: datetime
    actors: tuple[RoleActor, ...]
    competition: str | None = None
    patch: str | None = None
    # Verified constraints from a different observation than the benchmark targets.
    anchors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RoleReference:
    roster: RoleRoster
    labels: Mapping[str, str]


def _validate_references(rows: Sequence[RoleReference]) -> None:
    keys: set[tuple[str, str]] = set()
    for row in rows:
        roster = row.roster
        players = {actor.player for actor in roster.actors}
        key = roster.game, roster.team
        if (
            key in keys
            or roster.played_at.utcoffset() is None
            or len(players) != len(roster.actors)
            or not row.labels.keys() <= players
            or not roster.anchors.keys() <= players
            or any(role not in ROLES for role in (*row.labels.values(), *roster.anchors.values()))
        ):
            raise ValueError("Invalid, duplicated or unbound role reference")
        keys.add(key)


def _add_distribution(scores: Counter[str], counts: Counter[str], influence: int) -> None:
    total = sum(counts.values())
    for role, count in counts.items():
        scores[role] += round(influence * count / total)


def _share(actor: RoleActor, metric: str) -> float | None:
    value = actor.final_statistics.get(metric)
    return value if value is not None and isfinite(value) and 0 <= value <= 1 else None


def predict_roster(
    target: RoleRoster,
    development: Sequence[RoleReference],
    method: Method,
    *,
    omitted: frozenset[str] = frozenset(),
    retrospective_profiles: bool = False,
    postgame_features: bool = False,
    minimum_margin: int = 1,
) -> dict[str, Assignment]:
    """Produce provisional candidates from earlier, different-series references."""
    if method not in METHODS or omitted - set(FEATURES) or minimum_margin < 1:
        raise ValueError("Invalid role benchmark configuration")
    if target.played_at.utcoffset() is None:
        raise ValueError("Role benchmark requires a timezone-aware clock")
    dated = (
        [
            row
            for row in development
            if row.roster.series != target.series and row.roster.played_at < target.played_at
        ]
        if method != "M0"
        else []
    )
    scores: dict[str, Counter[str]] = {}
    for actor in target.actors:
        if actor.active is False:
            continue
        score: Counter[str] = Counter()
        scores[actor.player] = score
        dated_profile = (
            actor.profile_observed_at is not None
            and actor.profile_observed_at.utcoffset() is not None
            and actor.profile_observed_at <= target.played_at
        )
        profile_roles = actor.profile_roles.intersection(ROLES)
        if "profiles" not in omitted and (retrospective_profiles or dated_profile):
            score.update({role: 4 for role in profile_roles})
        player_prior: Counter[str] = Counter()
        team_prior: Counter[str] = Counter()
        champion_prior: Counter[str] = Counter()
        actor_champion_prior: Counter[str] = Counter()
        prototypes: dict[tuple[str, str], list[float]] = defaultdict(list)
        teammates = {member.player for member in target.actors}
        for sample in dated:
            other_roster = sample.roster
            familiar = len(teammates & {member.player for member in other_roster.actors}) >= 3
            for other in other_roster.actors:
                role = sample.labels.get(other.player)
                if role is None or other.active is False:
                    continue
                if other.player == actor.player:
                    player_prior[role] += 1
                    if other_roster.team == target.team and familiar:
                        team_prior[role] += 1
                if method in {"M2", "M3"} and other.champion == actor.champion:
                    compatible = (
                        target.competition is not None and other_roster.competition == target.competition
                    ) or (target.patch is not None and other_roster.patch == target.patch)
                    champion_prior[role] += 2 if compatible else 1
                    if other.player == actor.player:
                        actor_champion_prior[role] += 1
                if method == "M3" and postgame_features and "final_statistics" not in omitted:
                    for metric in FINAL_METRICS:
                        value = _share(other, metric)
                        if value is not None:
                            prototypes[role, metric].append(value)
        if "player_history" not in omitted:
            _add_distribution(score, player_prior, 6)
        if "team_context" not in omitted:
            _add_distribution(score, team_prior, 3)
        if "champion_history" not in omitted and score:
            _add_distribution(score, champion_prior, 2)
            _add_distribution(score, actor_champion_prior, 3)
        if score and prototypes:
            for role in ROLES:
                distances = [
                    abs(value - median(reference))
                    for metric in FINAL_METRICS
                    if (value := _share(actor, metric)) is not None
                    and len(reference := prototypes.get((role, metric), [])) >= 5
                ]
                if distances:
                    score[role] += max(0, round(2 - 5 * sum(distances) / len(distances)))
    predictions: dict[str, Assignment] = dict.fromkeys(
        (actor.player for actor in target.actors), Assignment()
    )
    if method == "M3" and "joint" not in omitted and len(scores) == len(target.actors) == 5:
        return provisional_lineup(
            tuple(scores), scores, minimum_margin=minimum_margin, fixed_roles=target.anchors
        )
    for player, score in scores.items():
        ranked = score.most_common(2)
        if ranked and ranked[0][1] > 0:
            if len(ranked) == 2 and ranked[0][1] - ranked[1][1] < minimum_margin:
                predictions[player] = Assignment(status="ambiguous")
            else:
                predictions[player] = Assignment(ranked[0][0], "provisional", "inferred_provisional")
    return predictions


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def evaluate_roles(
    development: Sequence[RoleReference],
    evaluation: Sequence[RoleReference],
    method: Method,
    **configuration: Any,
) -> dict[str, Any]:
    _validate_references(development)
    _validate_references(evaluation)
    if {r.roster.series for r in development} & {r.roster.series for r in evaluation}:
        raise ValueError("Development and evaluation must be split by complete series")
    counts: Counter = Counter()
    clustered: dict[str, Counter[str]] = defaultdict(Counter)
    complete_lineups = correct_lineups = 0
    for reference in evaluation:
        roster = reference.roster
        predictions = predict_roster(roster, development, method, **configuration)
        actual = {player: role for player, role in reference.labels.items() if player not in roster.anchors}
        outcomes = [predictions[player].role == role for player, role in actual.items()]
        if len(actual) == len(roster.actors) == 5:
            complete_lineups += 1
            correct_lineups += all(outcomes)
        series = clustered[roster.series]
        for player, expected in actual.items():
            predicted = predictions[player]
            counts[expected, predicted.role or predicted.status] += 1
            series["accepted"] += int(predicted.role is not None)
            series["correct"] += int(predicted.role == expected)
    size = sum(counts.values())
    accepted = sum(row["accepted"] for row in clustered.values())
    correct = sum(row["correct"] for row in clustered.values())
    confusion = [{"actual": a, "predicted": p, "count": n} for (a, p), n in sorted(counts.items())]
    roles: list[dict[str, Any]] = []
    for role in ROLES:
        tp = counts[role, role]
        actual_count = sum(n for (actual, _), n in counts.items() if actual == role)
        predicted_count = sum(n for (_, predicted), n in counts.items() if predicted == role)
        roles.append(
            {
                "role": role,
                "actual": actual_count,
                "predicted": predicted_count,
                "precision": _ratio(tp, predicted_count),
                "recall": _ratio(tp, actual_count),
                "f1": _ratio(2 * tp, actual_count + predicted_count),
            }
        )
    f1 = [row["f1"] for row in roles if row["f1"] is not None]
    return {
        "labels": size,
        "series": len(clustered),
        "accepted": accepted,
        "coverage": _ratio(accepted, size),
        "accuracy": _ratio(correct, size),
        "accepted_accuracy": _ratio(correct, accepted),
        "accepted_accuracy_ci": _cluster_interval(clustered),
        "abstention_rate": _ratio(size - accepted, size),
        "conflict_rate": _ratio(sum(n for (_, p), n in counts.items() if p == "ambiguous"), size),
        "accepted_error_rate": _ratio(accepted - correct, accepted),
        "full_lineup_accuracy": _ratio(correct_lineups, complete_lineups),
        "evaluable_lineups": complete_lineups,
        "role_metrics": roles,
        "macro_f1": sum(f1) / len(f1) if f1 else None,
        "confusion": confusion,
    }


def _cluster_interval(clustered: Mapping[str, Counter[str]]) -> tuple[float, float] | None:
    if len(clustered) < 2 or sum(row["accepted"] > 0 for row in clustered.values()) < 2:
        return None
    rng = Random(260212)
    groups = [clustered[key] for key in sorted(clustered)]
    values = []
    for _ in range(1000):
        draw = rng.choices(groups, k=len(groups))
        value = _ratio(sum(row["correct"] for row in draw), sum(row["accepted"] for row in draw))
        if value is not None:
            values.append(value)
    values.sort()
    return values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]
