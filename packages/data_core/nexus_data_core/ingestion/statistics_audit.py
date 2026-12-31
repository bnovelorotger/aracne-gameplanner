from collections import Counter
from datetime import UTC, datetime, timedelta

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.catalog_source import (
    HISTORICAL_LABELS,
    HISTORICAL_WINDOWS,
    TOURNAMENT_LABELS,
    WINDOWS,
)
from nexus_data_core.ingestion.final_statistics import PLAYER_FIELDS, TEAM_FIELDS, fetch_final_statistics
from nexus_data_core.ingestion.grid_client import GridClient
from nexus_data_core.ingestion.grid_coverage import WindowCoverage, _read_scheduled_date, _scan_window
from nexus_data_core.ingestion.grid_discovery import Payload, _configuration_status, _object
from nexus_data_core.ingestion.historical_state import fetch_historical_state, transient_status
from nexus_data_core.ingestion.history import Competition, _paginate, _series_query, _tournaments


def _sample(rows: list[Payload], limit: int) -> list[Payload]:
    ranked = sorted(rows, key=lambda row: (row["startTimeScheduled"], row["id"]))
    chosen: list[int] = []
    stages: set[str] = set()
    for _ in range(min(limit, len(ranked))):
        index = max(
            (i for i in range(len(ranked)) if i not in chosen),
            key=lambda i: (
                _object(ranked[i].get("tournament")).get("id") not in stages,
                min((abs(i - picked) for picked in chosen), default=-i),
                -i,
            ),
        )
        chosen.append(index)
        stages.add(_object(ranked[index].get("tournament"))["id"])
    return [ranked[i] for i in sorted(chosen)]


async def _season_sample(
    client: GridClient, competition: Competition, season: int
) -> tuple[list[Payload], str]:
    ids, status = await _tournaments(client, competition, season)
    if status != "complete":
        return [], status
    end = datetime(season + 1, 1, 1, tzinfo=UTC) - timedelta(microseconds=1)
    through = min(end, datetime.now(UTC))
    rows, status = await _paginate(
        client.central,
        "allSeries",
        lambda cursor: _series_query(ids, f"{season}-01-01T00:00:00Z", through.isoformat(), cursor),
        prefer_total=True,
    )
    if status != "complete":
        return [], status
    if any(
        _object(row.get("tournament")).get("id") not in ids
        or (day := _read_scheduled_date(row)) is None
        or day.year != season
        for row in rows
    ):
        return [], "out_of_scope_series"
    if competition == "lec" and season == 2026:
        rows = [
            row
            for row in rows
            if not (
                _object(row.get("tournament")).get("name") in TOURNAMENT_LABELS["lec"]
                and "2026-09-18" <= row["startTimeScheduled"][:10] <= "2026-09-20"
            )
        ]
    return _sample(rows, 4), status


async def _window_sample(client: GridClient, block: str) -> tuple[list[Payload], str]:
    window, maximum, names = {
        "worlds_2024": (HISTORICAL_WINDOWS[0][0], 4, HISTORICAL_LABELS["worlds"]),
        "lec_season_finals_2024": (HISTORICAL_WINDOWS[1][0], 2, HISTORICAL_LABELS["lec"]),
        "lec_summer_finals_2026": (WINDOWS[1][0], 3, TOURNAMENT_LABELS["lec"]),
    }[block]
    query = WindowCoverage(window.label, window.start, window.end)
    rows = await _scan_window(client, window, query, page_size=20, pages=20, candidate_limit=None)
    if query.central_status != "complete":
        return [], query.central_status
    allowed = [row for row in rows if _object(row.get("tournament")).get("name") in names]
    return _sample(allowed, maximum), query.central_status


async def _audit_block(client: GridClient, candidates: list[Payload], inventory: str) -> dict[str, object]:
    outcomes: Counter[str] = Counter()
    metrics: dict[str, Counter[str]] = {f"player_{name}": Counter() for name in PLAYER_FIELDS}
    metrics.update({f"team_{name}": Counter() for name in (*TEAM_FIELDS, "towers", "dragons")})
    objectives: Counter[str] = Counter()
    valid_games = 0
    for candidate in candidates:
        state = await fetch_historical_state(client, candidate, allow_partial=True)
        if state.dataset is None:
            outcomes[state.status] += 1
            continue
        series = state.dataset.series[0]
        valid_games += len(series.games)
        stats = await fetch_final_statistics(client, state.dataset, audit=True)
        outcomes[stats.status] += 1
        objectives.update(stats.objectives)
        for game in series.games:
            rows: list[tuple[str, str, str | None, tuple[str, ...]]] = [
                ("team", team.team_external_id, None, (*TEAM_FIELDS, "towers", "dragons"))
                for team in game.teams
            ]
            rows += [
                ("player", player.team_external_id, player.player_external_id, tuple(PLAYER_FIELDS))
                for player in game.players
            ]
            for level, team_id, player_id, fields in rows:
                available = stats.values.get((game.external_id, team_id, player_id), {})
                for key in fields:
                    outcome = stats.status
                    if outcome == "verified":
                        outcome = (
                            "unavailable"
                            if key not in available
                            else ("null" if available[key] is None else "verified")
                        )
                    metrics[f"{level}_{key}"][outcome] += 1
    return {
        "complete": inventory == "complete"
        and outcomes["verified"] > 0
        and not any(transient_status(status) for status in outcomes),
        "inventory": inventory,
        "series_inspected": len(candidates),
        "final_games": valid_games,
        "series_status": dict(outcomes),
        "fields": {name: dict(count) for name, count in metrics.items()},
        "objective_types_with_counts": dict(sorted(objectives.items())),
    }


async def audit_final_statistics(settings: Settings) -> dict[str, object]:
    issue = _configuration_status(settings)
    if issue is not None:
        return {"configuration": issue, "attempts": 0, "complete": False}
    limited = settings.model_copy(update={"http_max_retries": min(settings.http_max_retries, 1)})
    reports = {}
    async with GridClient(limited, attempt_limit=260, retry_wait_limit=25) as client:
        competition_order: tuple[Competition, ...] = ("worlds", "msi", "lec")
        for season in (2025, 2026):
            for competition in competition_order:
                candidates, status = await _season_sample(client, competition, season)
                reports[f"{competition}_{season}"] = await _audit_block(client, candidates, status)
        for block in ("worlds_2024", "lec_season_finals_2024", "lec_summer_finals_2026"):
            candidates, status = await _window_sample(client, block)
            reports[block] = await _audit_block(client, candidates, status)
        return {
            "configuration": "ok",
            "attempts": client.attempts,
            "blocks": reports,
            "complete": all(block["complete"] for block in reports.values()),
        }
