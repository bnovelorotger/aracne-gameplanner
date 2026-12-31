"""Versioned read-only projections for one already allowlisted historical series."""

from dataclasses import dataclass
from typing import Final

from nexus_data_core.models.enrichment import COUNTS, ECONOMY, PLAYER_RATES, RATES, TEAM_RATES

QUERY_VERSION: Final = "historical-enrichment-v2-selective"


@dataclass(frozen=True)
class Projection:
    endpoint: str
    fields: str

    @property
    def query(self) -> str:
        root = "series" if self.endpoint == "central" else "seriesState"
        state = "finished valid version" if self.endpoint == "state" else ""
        selection = f"{root}(id: $seriesId) {{ id {state} {self.fields} }}"
        return f"query NexusEnrichment($seriesId: ID!) {{ {selection} }}"

    @property
    def fingerprint(self) -> str:
        from hashlib import sha256

        return sha256(self.query.encode()).hexdigest()


COUNTER_FIELDS = " ".join(COUNTS.keys() - {"damageDealt", "damageTaken", "experiencePoints"})
# Sort independently of Python's process-local hash ordering for reproducible query rights.
COUNTER_FIELDS = " ".join(sorted(COUNTER_FIELDS.split()))
ECONOMY_FIELDS = " ".join(key for key in ECONOMY if key != "totalMoneyEarned")
LOL_FIELDS = " ".join(("totalMoneyEarned", "damageDealt", "damageTaken", "experiencePoints", *RATES))
PERFORMANCE = f"{ECONOMY_FIELDS} {COUNTER_FIELDS}"
OBJECTIVE = "objectives { type completionCount completedFirst }"
GAME_BINDING = "id finished"
EXTENDED_PROJECTIONS: Final = {
    "competition": Projection(
        "central",
        "tournament { id parent { id name tournamentType parent { id name tournamentType } } "
        "tournamentType venueType updatedAt }",
    ),
    "profiles": Projection(
        "central",
        "teams { baseInfo { id nameShortened updatedAt organization { id } } } "
        "players { id updatedAt team { id } roles { id name title { id } } }",
    ),
    "series": Projection(
        "central",
        "format { id nameShortened } teams { baseInfo { id } scoreAdvantage } "
        "productServiceLevels { productName serviceLevel } updatedAt recreatedFrom recreatedAs",
    ),
    "draft": Projection(
        "state",
        f"games {{ {GAME_BINDING} draftActions {{ id type sequenceNumber drafter {{ id type }} "
        "draftable { id type } } }",
    ),
    "performance": Projection(
        "state",
        f"games {{ {GAME_BINDING} teams {{ id side {PERFORMANCE} "
        f"... on GameTeamStateLol {{ {LOL_FIELDS} {' '.join(TEAM_RATES)} moneyDifference }} "
        f"players {{ id participationStatus {PERFORMANCE} "
        f"... on GamePlayerStateLol {{ {LOL_FIELDS} {' '.join(PLAYER_RATES)} }} }} }} }}",
    ),
    "objectives": Projection(
        "state",
        f"games {{ {GAME_BINDING} teams {{ id {OBJECTIVE} "
        f"... on GameTeamStateLol {{ baronPowerPlays {{ value }} }} "
        f"players {{ id {OBJECTIVE} }} }} }}",
    ),
    "inventory": Projection(
        "state",
        f"games {{ {GAME_BINDING} teams {{ id players {{ id inventory {{ items {{ id quantity }} }} "
        "unitKills { unitName count } } } }",
    ),
}

PROJECTIONS: Final = EXTENDED_PROJECTIONS | {
    "profiles": Projection(
        "central",
        "teams { baseInfo { id } } players { id updatedAt team { id } roles { id name title { id } } }",
    ),
    "series": Projection(
        "central",
        "format { id nameShortened } teams { baseInfo { id } scoreAdvantage } "
        "updatedAt recreatedFrom recreatedAs",
    ),
    "performance": Projection(
        "state",
        "games { id finished teams { id side kills deaths killAssistsGiven netWorth "
        "... on GameTeamStateLol { totalMoneyEarned damageDealt damageTaken experiencePoints visionScore } "
        "players { id kills deaths killAssistsGiven netWorth participationStatus "
        "... on GamePlayerStateLol { totalMoneyEarned damageDealt damageTaken "
        "experiencePoints visionScore } } } }",
    ),
    "objectives": Projection(
        "state",
        f"games {{ {GAME_BINDING} teams {{ id {OBJECTIVE} players {{ id {OBJECTIVE} }} }} }}",
    ),
}

OBJECTIVES_PARTICIPATION = Projection(
    "state",
    f"games {{ {GAME_BINDING} teams {{ id {OBJECTIVE} players {{ id participationStatus {OBJECTIVE} }} }} }}",
)

# Historical fallbacks preserve bound team facts when no player roster can be
# independently established. The grant must pin these fingerprints separately.
TEAM_COMPATIBILITY: Final = {
    "performance": Projection(
        "state",
        "games { id finished teams { id side kills deaths killAssistsGiven netWorth "
        "... on GameTeamStateLol { totalMoneyEarned damageDealt damageTaken "
        "experiencePoints visionScore } } }",
    ),
    "objectives": Projection("state", f"games {{ {GAME_BINDING} teams {{ id {OBJECTIVE} }} }}"),
}

DIAGNOSTIC_PROJECTIONS: Final = {
    "metric_check": Projection(
        "state",
        "games { id duration teams { id kills "
        "... on GameTeamStateLol { damageDealt totalMoneyEarned } "
        "players { id kills deaths killAssistsGiven participationStatus ... on GamePlayerStateLol { "
        "kdaRatio killParticipation damagePercentage moneyPercentage damageDealt totalMoneyEarned "
        "moneyPerMinute damagePerMinute visionScore visionScorePerMinute damagePerMoney } } } }",
    ),
    "score_check": Projection("state", "teams { id score won } games { id teams { id won } }"),
    "advanced_check": Projection(
        "state",
        "games { id teams { id ... on GameTeamStateLol { "
        "majorMoneyLead majorMoneyDeficit forwardPercentage baronPowerPlays { value } } } }",
    ),
    "interaction_check": Projection(
        "state",
        "games { id teams { id players { id killAssistsReceivedFromPlayer { "
        "playerId killAssistsReceived } } } }",
    ),
    "unit_check": Projection(
        "state",
        "games { id teams { id players { id unitKills { unitName count } } } }",
    ),
}

# Deliberately separate discovery projections. They cannot be selected by the runner.
FUTURE_VALIDATION: Final = {
    "assist_attribution": Projection(
        "state",
        "games { id teams { id players { id "
        "killAssistsReceivedFromPlayer { playerId killAssistsReceived } } } }",
    ),
    "baron_semantics": Projection(
        "state", "games { id teams { id ... on GameTeamStateLol { baronPowerPlays { id value } } } }"
    ),
    "participation_and_units": Projection(
        "state",
        "games { id teams { id players { id participationStatus unitKills { id unitName count } } } }",
    ),
    "draft_taxonomy": Projection(
        "state",
        "games { id draftActions { id type sequenceNumber drafter { id type } draftable { id type } } }",
    ),
}
