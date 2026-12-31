"""Dated Nexus reference data kept separate from GRID facts."""

import re
from datetime import date
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

from nexus_data_core.models.entities import Base, Series, Tournament

HANDBOOK = "https://lolesports.com/es-ES/season/115547545029543948/handbook"
ERL = "https://lolesports.com/de-DE/news/2026-erl-season-dates-leagues-and-key-updates"
ERL_TERRITORIES = "https://lolesports.com/en-GB/news/2025-emea-masters-format-explainer"
AMERICAS_T2 = "https://lolesports.com/es-MX/news/lcs-promotion-tournament-wsci"
LEC = "https://lolesports.com/en-GB/news/lec-2026-format-update"
WORLDS = "https://lolesports.com/en-GB/news/worlds-2026-primer"
PROMOTION = "https://lolesports.com/en-PH/news/lcp-2026-promotion-series-everything-you-need-to-know"
LES = "https://static.lesesports.es/docs/SPLIT2-2026/Reglamento_LES_2026_Primavera_1.3.pdf"

# Public competition labels and official 2026 edition references. Stage IDs are bound locally.
PREMIER = {
    "CBLOL": ("CBLOL", "Americas", "Brazil"),
    "LCS": ("League Championship Series", "Americas", "North America"),
    "LEC": ("League of Legends EMEA Championship", "EMEA", None),
    "LCK": ("League of Legends Champions Korea", "Korea", None),
    "LPL": ("League of Legends Pro League", "China", None),
    "LCP": ("League of Legends Championship Pacific", "Asia-Pacific", None),
}
ERLS = {
    "Esports Balkan League": ("Esports Balkan League", "EBL", "Balkans"),
    "Hellenic Legends League": ("Hellenic Legends League", "HLL", "Greece and Cyprus"),
    "Hitpoint Masters": ("Hitpoint Masters", "HM", "Czechia and Slovakia"),
    "La Ligue Française": ("La Ligue Française", "LFL", "France"),
    "Liga Portuguesa": ("Liga Portuguesa de LoL", "LPLOL", "Portugal"),
    "LoL Italian Tournament": ("LoL Italian Tournament", "LIT", "Italy"),
    "NLC": ("Northern League of Legends Championship", "NLC", "Northern Europe"),
    "Prime League": ("Prime League", "PRM", "DACH"),
    "Rift Legends": ("Rift Legends", "RL", "Poland and Baltics"),
    "Road of Legends": ("Road of Legends", "ROL", "Benelux"),
    "TCL": ("Turkish Championship League", "TCL", "Türkiye"),
    "LES": ("Liga Española de League of Legends", "LES", "Spain"),
}
GLOBAL = {
    "Worlds": ("World Championship", "WORLDS"),
    "MSI": ("Mid-Season Invitational", "MSI"),
    "First Stand": ("First Stand", "FST"),
}
HISTORICAL_HANDBOOK = {
    2024: "https://lolesports.com/en-US/news/the-state-of-the-game-lol-esports-in-2024",
    2025: "https://lolesports.com/en-GB/season/113470241010388072/handbook/113470241010912362",
}
LTA_LAUNCH = "https://lolesports.com/en-US/news/introducing-league-of-legends-championship-of-the-americas"
HISTORICAL_PREMIER = PREMIER | {
    "LLA": ("Liga Latinoamérica", "Americas", "Latin America"),
    "PCS": ("Pacific Championship Series", "Asia-Pacific", None),
    "VCS": ("Vietnam Championship Series", "Asia-Pacific", "Vietnam"),
}
DATED_PREMIER = {
    2024: frozenset(("CBLOL", "LCS", "LEC", "LCK", "LPL", "LLA", "PCS", "VCS")),
    2025: frozenset(("LEC", "LCK", "LPL", "LCP")),
}
DATED_INTERNATIONAL = {
    (2024, "Worlds"): "https://lolesports.com/en-US/news/worlds-2024",
    (2024, "MSI"): "https://lolesports.com/en-US/news/msi-2024-primer",
    (2025, "Worlds"): "https://lolesports.com/en-PH/news/fearless-draft-takes-over-2025",
    (2025, "MSI"): "https://lolesports.com/en-PH/news/fearless-draft-takes-over-2025",
    (2025, "First Stand"): "https://lolesports.com/en-US/news/fst-2025-primer",
}
DATED_EMEA = {
    2024: "https://lolesports.com/en-US/news/emea-masters-returns-for-2024-",
    2025: ERL_TERRITORIES,
}
ERL_2024 = "https://lolesports.com/en-GB/news/erls-in-2024---all-you-need-to-know"
NACL_SPRING_2024 = "https://lolesports.com/en-US/news/introducing-the-2024-north-american-challengers-league"
NACL_SUMMER_2024 = "https://lolesports.com/en-US/news/nacl-2024-summer-primer"
LCO_2024 = (
    "https://lolesports.com/en-PH/news/pacific-championship-series-2024-spring-split-kicks-off-on-19-jan"
)
KESPA_2024 = "https://e-sports.or.kr/info/history"
AMERICAS_T2_2025 = "https://lolesports.com/en-US/news/americas-tier-2-primer"
HLL_FINALS_2025 = "https://hll.gr/team/wlg/"
KESPA_2025 = "https://www.a-esc.com/site_data/file/bidding/2025/09/1757774351_k9XRVNHP_28EC9EACEA.pdf"
DATED_ERL_2024 = {
    **{
        key: (ERLS[key][0], ERLS[key][1], None)
        for key in (
            "La Ligue Française",
            "Prime League",
            "TCL",
            "Hitpoint Masters",
            "NLC",
            "Liga Portuguesa",
            "LoL Italian Tournament",
            "Esports Balkan League",
        )
    },
    "SuperLiga": ("Superliga", "SL", None),
    "Ultraliga": ("Ultraliga", "UL", None),
    "Greek Legends League": ("Greek Legends League", "GLL", None),
    "Elite Series": ("Elite Series", "ESLOL", None),
    "Arabian League": ("Arabian League", "AL", None),
}
DATED_ERL_2025 = {
    **{key: value for key, value in ERLS.items() if key != "LES"},
    "SuperLiga": ("Superliga", "SL", "Spain"),
    "NLC": ("Northern League of Legends Championship", "NLC", "UK and Nordics"),
    "Arabian League": ("Arabian League", "AL", "Middle East and North Africa"),
}
NACL_IDENTITY = ("North American Challengers League", "NACL", "North America", "Academy / Development")
DATED_AMERICAS_T2_2025 = {
    "NACL": NACL_IDENTITY,
    "Circuito Desafiante": ("Circuito Desafiante", "CD", "Brazil", "Regional League"),
    "LRN": ("Liga Regional Norte", "LRN", "Latin America North", "Regional League"),
    "LRS": ("Liga Regional Sur", "LRS", "Latin America South", "Regional League"),
}
OTHER = {
    "NACL": (
        "North American Challengers League",
        "NACL",
        "Americas",
        "North America",
        "Tier 2",
        "Academy / Development",
        "regional",
        "https://lolesports.com/news/2026-nacl-spring-split-primer",
    ),
    "Circuito Desafiante": (
        "Circuito Desafiante",
        "CD",
        "Americas",
        "Brazil",
        "Tier 2",
        "Regional League",
        "regional",
        AMERICAS_T2,
    ),
    "LRN": (
        "Liga Regional Norte",
        "LRN",
        "Americas",
        "Latin America North",
        "Tier 2",
        "Regional League",
        "regional",
        AMERICAS_T2,
    ),
    "LRS": (
        "Liga Regional Sur",
        "LRS",
        "Americas",
        "Latin America South",
        "Tier 2",
        "Regional League",
        "regional",
        AMERICAS_T2,
    ),
    "LJL": (
        "League of Legends Japan League",
        "LJL",
        "Asia-Pacific",
        "Japan",
        "Tier 2",
        "Regional Championship",
        "regional",
        "https://ljl.gg/en/ljl2026/about/summer-championship",
    ),
    "LCP P&R": (
        "LCP Promotion Series",
        "LCP-PROMOTION",
        "Asia-Pacific",
        None,
        None,
        "Qualifier",
        "regional",
        PROMOTION,
    ),
    "Americas Cup": (
        "Americas Cup",
        "AMERICAS-CUP",
        "Americas",
        None,
        None,
        "Invitational",
        "international",
        "https://lolesports.com/es-MX/news/americas-cup-primer",
    ),
    "DCGI": (
        "Demacia Cup Global Invitational",
        "DCGI",
        None,
        None,
        None,
        "Invitational",
        "international",
        "https://www.beijing.gov.cn/ywdt/gzdt/202608/t20260828_4841877.html",
    ),
    "KeSPA Cup": (
        "LoL KeSPA Cup",
        "KESPA",
        None,
        None,
        None,
        "Other",
        None,
        "https://e-sports.or.kr/news/media_view?brd_id=3BTO40NX0001",
    ),
    "EMEA Masters": ("EMEA Masters", "EM", "EMEA", None, "Tier 2", "Regional Championship", "regional", ERL),
}

DIMENSIONS = (
    "scope",
    "region",
    "subregion",
    "tier",
    "category",
    "competition_code",
    "calendar_year",
    "season",
    "split",
    "edition",
    "phase",
    "stage_group",
    "round",
)
TEXT_FIELDS = (
    "competition_name",
    "competition_code",
    "scope",
    "region",
    "region_status",
    "subregion",
    "tier",
    "category",
    "split",
    "edition",
    "phase",
    "stage_group",
    "group_status",
    "round",
    "source_url",
    "territory_source_url",
    "status",
    "confidence",
    "method",
)

competition_context = sa.Table(
    "competition_context",
    Base.metadata,
    sa.Column("provider", sa.String(32), primary_key=True),
    sa.Column("stage_external_id", sa.String(255), primary_key=True),
    sa.Column("valid_from", sa.Date, primary_key=True),
    sa.Column("valid_to", sa.Date, nullable=False),
    sa.Column("verified_at", sa.Date, nullable=False),
    sa.Column("competition_id", sa.String(36)),
    sa.Column("season", sa.Integer),
    *(sa.Column(field, sa.String(255)) for field in TEXT_FIELDS),
    sa.CheckConstraint("valid_from < valid_to", name="ck_competition_context_interval"),
)


def parse_stage(name: str) -> dict[str, Any]:
    label, divider, suffix = name.partition(" - ")
    if not divider:
        return {"label": label}
    edition, _, marker = suffix.partition(" (")
    text = marker.removesuffix(")")
    tokens = text.split(": ")
    if len(tokens) % 2 == 0 and tokens[: len(tokens) // 2] == tokens[len(tokens) // 2 :]:
        tokens = tokens[: len(tokens) // 2]
    phase = tokens[0] or None
    details = ": ".join(tokens[1:])
    group = details if re.fullmatch(r"(?:Group [\w-]+|[\w-]+ Group)", details) else None
    round_label = phase if phase and re.fullmatch(r"Round [0-9]+", phase) else None
    if round_label:
        phase = None
    elif len(tokens) > 1 and not group:
        phase = ": ".join(tokens)
    season = re.search(r"20[0-9]{2}", edition)
    split = re.fullmatch(r"(Winter|Spring|Summer|Split [123]) 20[0-9]{2}", edition)
    return {
        "label": label,
        "season": int(season[0]) if season else None,
        "edition": None if edition.isdecimal() else edition,
        "split": split[1] if split else None,
        "phase": phase,
        "stage_group": group,
        "group_status": "observed_label"
        if group
        else ("not_applicable" if phase in {"Playoffs", "Knockouts"} else "unknown"),
        "round": round_label,
    }


def classify(provider: str, stage_id: str, name: str, year: int | None, checked: date) -> dict[str, Any]:
    parts = parse_stage(name)
    label = parts.pop("label")
    if year == 2025 and name == "Hellenic Legends League 2025 Season Finals":
        label = "Hellenic Legends League"
        parts.update(season=2025, edition="Season Finals 2025", phase="Season Finals")
    if year in {2024, 2025} and name == f"KeSPA Cup {year}":
        label = "KeSPA Cup"
        parts.update(season=year, edition=name)
    if (
        parts.get("season") is None
        and year == 2026
        and parts.get("edition") in {"COPA CBLOL", "LFL INVITATIONAL"}
    ):
        parts["season"] = year
    row: dict[str, Any] = dict.fromkeys(TEXT_FIELDS)
    row.update(parts)
    row.update(
        provider=provider,
        stage_external_id=stage_id,
        verified_at=checked,
        competition_id=None,
        valid_from=date(year or 2026, 1, 1),
        valid_to=date((year or 2026) + 1, 1, 1),
        region_status="unknown",
        status="pending",
        confidence="pending",
        method="grid_name_tokens",
    )
    if parts.get("season") != year:
        return row
    territory: str | None = None
    subregion: str | None
    region: str | None
    tier: str | None
    scope: str | None
    if year in DATED_PREMIER:
        if label in DATED_PREMIER[year]:
            canonical, region, subregion = HISTORICAL_PREMIER[label]
            code, tier, category, scope, source = (
                label,
                "Tier 1",
                "Premier Regional League",
                "regional",
                (HISTORICAL_HANDBOOK[year]),
            )
        elif year == 2025 and label in {"LTA", "LTA North", "LTA South", "LTA Cross-Conference"}:
            canonical, code, region = "League of Legends Championship of the Americas", "LTA", "Americas"
            subregion = {"LTA North": "North Conference", "LTA South": "South Conference"}.get(label)
            tier, category, scope, source = "Tier 1", "Premier Regional League", "regional", LTA_LAUNCH
        elif (year, label) in DATED_INTERNATIONAL:
            canonical, code = GLOBAL[label]
            region, subregion = None, None
            tier, category, scope, source = (
                "Tier 1",
                "International Championship",
                "international",
                (DATED_INTERNATIONAL[year, label]),
            )
        elif label == "EMEA Masters":
            canonical, code, region, subregion = "EMEA Masters", "EM", "EMEA", None
            tier, category, scope, source = "Tier 2", "Regional Championship", "regional", DATED_EMEA[year]
        elif year == 2025 and label in DATED_ERL_2025:
            canonical, code, subregion = DATED_ERL_2025[label]
            region, tier, category, scope = "EMEA", "Tier 2", "European Regional League", "regional"
            source = (
                HLL_FINALS_2025 if name == "Hellenic Legends League 2025 Season Finals" else ERL_TERRITORIES
            )
            territory = ERL_TERRITORIES
        elif year == 2024 and label in DATED_ERL_2024:
            canonical, code, subregion = DATED_ERL_2024[label]
            region, tier, category, scope = "EMEA", "Tier 2", "European Regional League", "regional"
            source = ERL_2024
        elif year == 2024 and label in {"LCS Challengers", "NACL"}:
            canonical, code, subregion, category = NACL_IDENTITY
            region, tier, scope = "Americas", "Tier 2", "regional"
            source = NACL_SPRING_2024 if parts.get("split") == "Spring" else NACL_SUMMER_2024
        elif year == 2024 and label == "LCO":
            canonical, code = "League of Legends Circuit Oceania", "LCO"
            region, subregion, tier = "Asia-Pacific", "Oceania", "Tier 2"
            category, scope, source = "Regional League", "regional", LCO_2024
        elif year == 2025 and label in DATED_AMERICAS_T2_2025:
            canonical, code, subregion, category = DATED_AMERICAS_T2_2025[label]
            region, tier, scope, source = "Americas", "Tier 2", "regional", AMERICAS_T2_2025
        elif label == "KeSPA Cup":
            canonical, code = "LoL KeSPA Cup", "KESPA"
            region, subregion, tier, scope = None, None, None, None
            category, source = "Other", KESPA_2024 if year == 2024 else KESPA_2025
        else:
            return row
    elif year != 2026:
        return row
    elif label in PREMIER:
        canonical, region, subregion = PREMIER[label]
        code, tier, category, scope, source = label, "Tier 1", "Premier Regional League", "regional", HANDBOOK
        if label == "LEC":
            source = LEC
            if parts.get("edition") == "LEC Versus 2026":
                category = "Invitational"
        if parts.get("edition") == "Promotion 2026" and label in {"LCS", "CBLOL"}:
            category, tier, source = "Qualifier", None, AMERICAS_T2
        if label == "CBLOL" and parts.get("edition") == "COPA CBLOL":
            category, tier = "Other", None
    elif label in ERLS:
        canonical, code, subregion = ERLS[label]
        region, tier, category, scope, source = "EMEA", "Tier 2", "European Regional League", "regional", ERL
        territory = LES if label == "LES" else ERL_TERRITORIES
        if label == "La Ligue Française" and parts.get("edition") == "LFL INVITATIONAL":
            category = "Invitational"
    elif label in GLOBAL:
        canonical, code = GLOBAL[label]
        region, subregion, tier, category, scope, source = (
            None,
            None,
            "Tier 1",
            "International Championship",
            ("international"),
            WORLDS if label == "Worlds" else HANDBOOK,
        )
    elif label in OTHER:
        canonical, code, region, subregion, tier, category, scope, source = OTHER[label]
    else:
        return row
    row.update(
        competition_id=str(uuid5(NAMESPACE_URL, f"nexus-intelligence:competition:{code}")),
        competition_name=canonical,
        competition_code=code,
        scope=scope,
        region=region,
        subregion=subregion,
        tier=tier,
        category=category,
        source_url=source,
        territory_source_url=territory,
        region_status="verified" if region else "not_applicable" if scope == "international" else "unknown",
        status="partial" if label == "KeSPA Cup" else "verified",
        confidence="medium" if label == "KeSPA Cup" else "high",
        method="dated_exact_label_plus_official_reference",
    )
    return row


def stage_context_join(table: Any = competition_context) -> Any:
    """Choose one dated classification for each exact stage identity and series date."""
    candidate = table.alias("candidate_competition_date")
    return sa.and_(
        table.c.provider == Tournament.provider,
        table.c.stage_external_id == Tournament.external_id,
        table.c.valid_from
        == sa.select(sa.func.max(candidate.c.valid_from))
        .where(
            candidate.c.provider == Tournament.provider,
            candidate.c.stage_external_id == Tournament.external_id,
            candidate.c.valid_from <= sa.func.date(Series.start_time),
            candidate.c.valid_to > sa.func.date(Series.start_time),
        )
        .correlate(Tournament, Series)
        .scalar_subquery(),
    )


def facet_value(key: str) -> Any:
    if key == "calendar_year":
        return sa.cast(sa.cast(sa.extract("year", Series.start_time), sa.Integer), sa.String)
    column: ColumnElement[Any] = competition_context.c[key]
    if key in {"region", "stage_group"}:
        status = (
            competition_context.c.region_status if key == "region" else competition_context.c.group_status
        )
        column = sa.case((status == "not_applicable", "Not applicable"), else_=column)
    if key == "season":
        column = sa.cast(column, sa.String)
    return sa.func.coalesce(column, "Unknown")


def context_conditions(filters: dict[str, list[str]], *, omit: str | None = None) -> list:
    return [facet_value(key).in_(filters[key]) for key in DIMENSIONS if key != omit and filters.get(key)]
