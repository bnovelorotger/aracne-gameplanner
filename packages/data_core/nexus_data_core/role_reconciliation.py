"""Conservative matching of role reference observations within an authorized scope."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta


@dataclass(frozen=True)
class ReferenceGame:
    identity: str
    stage: str
    played_at: datetime | None
    sequence: int
    winner: str | None
    # Canonicalized with a separately verified identity crosswalk before comparison.
    roster: frozenset[tuple[str, str, str]]
    sides: frozenset[tuple[str, str]] = frozenset()
    remake: bool = False
    # A scheduled day can corroborate an otherwise complete identity without supplying a game clock.
    scheduled_series_day: date | None = None
    series_score: frozenset[tuple[str, int]] = frozenset()
    comparable_duration_seconds: int | None = None


def reconcile_game(
    observation: ReferenceGame,
    candidates: Sequence[ReferenceGame],
    *,
    exact_identity: str | None = None,
    admit_scheduled_day: bool = False,
) -> tuple[str, str | None]:
    teams = {team for team, _, _ in observation.roster}
    if (
        len(observation.roster) != 10
        or len({player for _, player, _ in observation.roster}) != 10
        or len(teams) != 2
        or not observation.stage
        or observation.sequence < 1
        or any(sum(team == row[0] for row in observation.roster) != 5 for team in teams)
        or observation.winner not in teams
    ):
        return ("conflict" if exact_identity else "unmatched"), None

    def corroborated(other: ReferenceGame) -> bool:
        observed_sides = dict(observation.sides)
        other_sides = dict(other.sides)
        comparable_durations = observation.comparable_duration_seconds, other.comparable_duration_seconds
        return (
            not other.remake
            and not observation.remake
            and other.stage == observation.stage
            and other.sequence == observation.sequence
            and other.roster == observation.roster
            and other.winner == observation.winner
            and len(observed_sides) == len(observation.sides)
            and len(other_sides) == len(other.sides)
            and all(
                observed_sides[team] == other_sides[team]
                for team in observed_sides.keys() & other_sides.keys()
            )
            and (
                not observation.series_score
                or not other.series_score
                or observation.series_score == other.series_score
            )
            and (
                comparable_durations[0] is None
                or comparable_durations[1] is None
                or abs(comparable_durations[0] - comparable_durations[1]) <= 60
            )
        )

    if exact_identity is not None:
        identified = [game for game in candidates if game.identity == exact_identity]
        if len(identified) > 1:
            return "ambiguous", None
        if identified:
            return (
                ("exact_provider_identity", exact_identity)
                if corroborated(identified[0])
                else ("conflict", None)
            )
        return "unmatched", None

    def time_basis(other: ReferenceGame) -> str | None:
        observed_at, other_at = observation.played_at, other.played_at
        if observed_at is not None and observed_at.utcoffset() is None:
            return None
        if other_at is not None and other_at.utcoffset() is None:
            return None
        if observed_at is not None and other_at is not None:
            return "effective_clock" if abs(other_at - observed_at) <= timedelta(hours=3) else None
        if (
            not admit_scheduled_day
            or not observation.series_score
            or observation.series_score != other.series_score
        ):
            return None
        observed_day = _candidate_day(observation)
        return "scheduled_series_day" if observed_day and observed_day == _candidate_day(other) else None

    matches = [
        (game, basis) for game in candidates if corroborated(game) and (basis := time_basis(game)) is not None
    ]
    if len(matches) == 1:
        match, basis = matches[0]
        if basis == "scheduled_series_day":
            return "verified_date_only_composite_match", match.identity
        return "verified_composite_match", match.identity
    return ("ambiguous" if matches else "unmatched"), None


def _candidate_day(game: ReferenceGame) -> date | None:
    if game.played_at is not None:
        return game.played_at.astimezone(UTC).date()
    return game.scheduled_series_day
