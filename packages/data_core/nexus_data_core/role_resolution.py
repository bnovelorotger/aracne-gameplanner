"""Deterministic, abstaining resolution of played roles from scoped evidence."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import permutations

ROLES = ("TOP", "JUNGLE", "MID", "BOTTOM", "SUPPORT")
AUTHORITATIVE = {"provider_observed", "external_verified", "inferred_validated"}


def canonical_role(label: object) -> str | None:
    # This vocabulary is admitted only after the caller verifies the source's LoL role semantics.
    if not isinstance(label, str):
        return None
    token = label.strip().upper()
    return (
        token
        if token in ROLES
        else {"JG": "JUNGLE", "JGL": "JUNGLE", "MIDDLE": "MID", "BOT": "BOTTOM", "SUP": "SUPPORT"}.get(token)
    )


def collection(value: Mapping, field: str, *, selected: bool = True) -> tuple[str, tuple[str, ...]]:
    if not selected:
        return "not_selected", ()
    if field not in value:
        return "missing", ()
    rows = value[field]
    if rows is None:
        return "null", ()
    if not isinstance(rows, list):
        return "invalid", ()
    if not rows:
        return "empty", ()
    if any(not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"] for row in rows):
        return "invalid", ()
    ids = tuple(row["id"] for row in rows)
    return ("observed", ids) if len(set(ids)) == len(ids) else ("invalid", ())


@dataclass(frozen=True)
class Assignment:
    role: str | None = None
    status: str = "unknown"
    evidence: str | None = None


def resolve_assertions(assertions: Sequence[tuple[str, str]]) -> Assignment:
    admitted = [(role, kind) for role, kind in assertions if role in ROLES and kind in AUTHORITATIVE]
    if len({role for role, _ in admitted}) > 1:
        return Assignment(status="ambiguous")
    for kind in ("provider_observed", "external_verified", "inferred_validated"):
        for role, evidence in admitted:
            if evidence == kind:
                return Assignment(role, "resolved", kind)
    return Assignment()


def provisional_lineup(
    players: Sequence[str],
    scores: Mapping[str, Mapping[str, int]],
    *,
    minimum_margin: int = 1,
    fixed_roles: Mapping[str, str] | None = None,
) -> dict[str, Assignment]:
    """Score all 120 permutations for a verified five-person roster, keeping ties unknown."""
    unknown = dict.fromkeys(players, Assignment())
    if len(players) != 5 or len(unknown) != 5 or minimum_margin < 1:
        return unknown
    constraints = fixed_roles or {}
    if (
        not constraints.keys() <= unknown.keys()
        or any(role not in ROLES for role in constraints.values())
        or len(set(constraints.values())) != len(constraints)
    ):
        return dict.fromkeys(players, Assignment(status="ambiguous"))
    candidates = sorted(
        (
            (
                sum(
                    scores.get(player, {}).get(role, 0) for player, role in zip(players, lineup, strict=True)
                ),
                lineup,
            )
            for lineup in permutations(ROLES)
            if all(
                constraints.get(player, role) == role for player, role in zip(players, lineup, strict=True)
            )
        ),
        reverse=True,
    )
    best, lineup = candidates[0]
    if best == 0 and not constraints:
        return unknown
    return {
        player: (
            Assignment(role, "provisional", "inferred_provisional")
            if player in constraints
            or (
                scores.get(player, {}).get(role, 0) > 0
                and best
                - max(
                    (value for value, alternative in candidates if alternative[index] != role),
                    default=best - minimum_margin,
                )
                >= minimum_margin
            )
            else Assignment(status="ambiguous")
        )
        for index, (player, role) in enumerate(zip(players, lineup, strict=True))
    }


def lineup_conflicts(assignments: Mapping[str, Assignment]) -> set[str]:
    counts = Counter(value.role for value in assignments.values() if value.status == "resolved")
    return {player for player, value in assignments.items() if value.role and counts[value.role] > 1}
