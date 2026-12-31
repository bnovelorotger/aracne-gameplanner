"""Normalized, local point observations for a bounded Series State pilot."""

import math
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from nexus_data_core.ingestion.enrichment import EnrichmentError, content_digest

TEMPORAL_QUERY = """query NexusTemporalPilot($seriesId: ID!) {
  seriesState(id: $seriesId) {
    id started finished valid updatedAt
    games { id sequenceNumber started finished paused clock { currentSeconds ticking ticksBackwards }
      teams { id money netWorth kills ... on GameTeamStateLol { totalMoneyEarned }
        objectives { type completionCount }
        players { id money netWorth position { x y } participationStatus
          inventory { items { id quantity } }
          ... on GamePlayerStateLol { totalMoneyEarned experiencePoints currentHealth alive }
        }
      }
    }
  }
}"""
VERSION = "series-state-observation-v2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS capture_scope (
  id INTEGER PRIMARY KEY CHECK(id=1), origin TEXT NOT NULL CHECK(origin IN ('fixture','loopfeed','real')),
  campaign_id TEXT NOT NULL, projection TEXT NOT NULL, source_series TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS game_snapshots (
  id INTEGER PRIMARY KEY, game_id TEXT NOT NULL, sequence_number INTEGER, epoch INTEGER NOT NULL,
  captured_at TEXT NOT NULL, provider_updated_at TEXT, game_seconds REAL, ticking INTEGER,
  ticks_backwards INTEGER, paused INTEGER, finished INTEGER, digest TEXT NOT NULL,
  transition TEXT NOT NULL, gap_seconds REAL, UNIQUE(game_id,epoch,digest)
);
CREATE TABLE IF NOT EXISTS team_snapshots (
  snapshot_id INTEGER NOT NULL REFERENCES game_snapshots(id) ON DELETE CASCADE,
  team_id TEXT NOT NULL, money REAL, net_worth REAL, earned_gold REAL, kills INTEGER,
  objective_state TEXT NOT NULL, PRIMARY KEY(snapshot_id,team_id)
);
CREATE TABLE IF NOT EXISTS player_snapshots (
  snapshot_id INTEGER NOT NULL, team_id TEXT NOT NULL, player_id TEXT NOT NULL,
  money REAL, net_worth REAL, earned_gold REAL, experience REAL, health REAL, alive INTEGER,
  x REAL, y REAL, participation_status TEXT, inventory_state TEXT NOT NULL,
  PRIMARY KEY(snapshot_id,team_id,player_id),
  FOREIGN KEY(snapshot_id,team_id) REFERENCES team_snapshots(snapshot_id,team_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS objective_snapshots (
  snapshot_id INTEGER NOT NULL, team_id TEXT NOT NULL, entry_number INTEGER NOT NULL,
  provider_type TEXT NOT NULL, completion_count INTEGER,
  PRIMARY KEY(snapshot_id,team_id,entry_number),
  FOREIGN KEY(snapshot_id,team_id) REFERENCES team_snapshots(snapshot_id,team_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS inventory_snapshots (
  snapshot_id INTEGER NOT NULL, team_id TEXT NOT NULL, player_id TEXT NOT NULL,
  entry_number INTEGER NOT NULL, stack_id TEXT, item_id TEXT, quantity INTEGER,
  PRIMARY KEY(snapshot_id,team_id,player_id,entry_number),
  FOREIGN KEY(snapshot_id,team_id,player_id)
    REFERENCES player_snapshots(snapshot_id,team_id,player_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS capture_polls (
  id INTEGER PRIMARY KEY, received_at TEXT NOT NULL, status TEXT NOT NULL,
  normalized_games INTEGER NOT NULL, duplicates INTEGER NOT NULL
);
"""


def identify(value: Any) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= 255 else None


def number(value: Any, *, signed: bool = False) -> int | float | None:
    if type(value) not in (int, float) or abs(value) > 10**12 or not math.isfinite(value):
        return None
    return value if signed or value >= 0 else None


def integer(value: Any) -> int | None:
    return value if type(value) is int and number(value) is not None else None


def flag(value: Any) -> bool | None:
    return value if type(value) is bool else None


def label(value: Any) -> str | None:
    return identify(value)


def obj(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def collection(row: dict, key: str) -> tuple[str, list[dict]]:
    if key not in row:
        return "absent", []
    selection = row[key]
    if selection is None:
        return "null", []
    if not isinstance(selection, list) or not all(isinstance(item, dict) for item in selection):
        return "invalid", []
    return ("observed" if selection else "empty"), selection


def game_state(game: dict) -> dict:
    clock = obj(game.get("clock"))
    teams = []
    for team in collection(game, "teams")[1]:
        team_id = identify(team.get("id"))
        if team_id is None:
            raise EnrichmentError("temporal_unbound_team")
        status, objectives = collection(team, "objectives")
        typed = [
            (kind, integer(item.get("completionCount")))
            for item in objectives
            if (kind := label(item.get("type"))) is not None
        ]
        players = []
        for player in collection(team, "players")[1]:
            player_id = identify(player.get("id"))
            if player_id is None:
                raise EnrichmentError("temporal_unbound_player")
            position = obj(player.get("position"))
            inventory_state, content = collection(obj(player.get("inventory")), "items")
            if player.get("inventory") is None and "inventory" in player:
                inventory_state = "null"
            items = [
                (
                    identify(item.get("id")),
                    identify(obj(item.get("item")).get("id")),
                    integer(item.get("quantity")),
                )
                for item in content
            ]
            row = (
                team_id,
                player_id,
                number(player.get("money")),
                number(player.get("netWorth")),
                number(player.get("totalMoneyEarned")),
                number(player.get("experiencePoints")),
                number(player.get("currentHealth")),
                flag(player.get("alive")),
                number(position.get("x"), signed=True),
                number(position.get("y"), signed=True),
                label(player.get("participationStatus")),
                inventory_state,
            )
            players.append((row, items))
        properties = (
            team_id,
            number(team.get("money")),
            number(team.get("netWorth")),
            number(team.get("totalMoneyEarned")),
            integer(team.get("kills")),
            status,
        )
        teams.append((properties, typed, sorted(players, key=lambda item: item[0][1])))
    if len({item[0][0] for item in teams}) != len(teams):
        raise EnrichmentError("temporal_duplicate_team")
    participant_ids = [player[0][1] for team in teams for player in team[2]]
    if len(set(participant_ids)) != len(participant_ids):
        raise EnrichmentError("temporal_duplicate_participant")
    return {
        "sequence": integer(game.get("sequenceNumber")),
        "seconds": number(clock.get("currentSeconds")),
        "ticking": flag(clock.get("ticking")),
        "backs": flag(clock.get("ticksBackwards")),
        "paused": flag(game.get("paused")),
        "finished": flag(game.get("finished")),
        "teams": sorted(teams, key=lambda item: item[0][0]),
    }


def provider_time(value: Any) -> str | None:
    if isinstance(value, str) and 0 < len(value) <= 40:
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is not None:
                return parsed.isoformat()
        except ValueError:
            pass
    return None


class TemporalStore:
    def __init__(self, path: Path, origin: str, campaign: str, source_series: str) -> None:
        self.path = path
        self.source = source_series
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(SCHEMA)
            key = (origin, campaign, VERSION, source_series)
            scope = db.execute(
                "SELECT origin,campaign_id,projection,source_series FROM capture_scope"
            ).fetchone()
            if scope is not None and scope != key:
                compatible_empty = (
                    scope == (origin, campaign, "series-state-observation-v1", source_series)
                    and db.execute("SELECT COUNT(*) FROM game_snapshots").fetchone()[0] == 0
                )
                if not compatible_empty:
                    raise EnrichmentError("temporal_origin_or_scope_mismatch")
                db.execute("UPDATE capture_scope SET projection=? WHERE id=1", (VERSION,))
            if scope is None:
                db.execute("INSERT INTO capture_scope VALUES (1,?,?,?,?)", key)

    def withdraw_player(self, player_external_id: str) -> int:
        """Retire the affected observation stream, including its derived child rows."""
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            result = db.execute(
                """
                DELETE FROM game_snapshots WHERE game_id IN (
                  SELECT s.game_id FROM game_snapshots s
                  JOIN player_snapshots p ON p.snapshot_id=s.id
                  WHERE p.player_id=?
                )
            """,
                (player_external_id,),
            )
            return result.rowcount

    def record(self, payload: dict | None, received: datetime, status: str, cadence: float) -> Counter:
        counts: Counter = Counter()
        root = obj(obj(payload).get("seriesState"))
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            if status == "accepted" and identify(root.get("id")) != self.source:
                status = "identity_unavailable"
            if status == "accepted":
                counters = self._snapshots(db, root, received, cadence)
                counts.update(counters)
            db.execute(
                "INSERT INTO capture_polls(received_at,status,normalized_games,duplicates) VALUES (?,?,?,?)",
                (received.isoformat(), status, counts["snapshots"], counts["duplicates"]),
            )
            counts[status] += 1
        return counts

    def _snapshots(self, db: sqlite3.Connection, root: dict, received: datetime, cadence: float) -> Counter:
        counts: Counter = Counter()
        seen = {row[0] for row in db.execute("SELECT DISTINCT game_id FROM game_snapshots")}
        games = collection(root, "games")[1]
        for game in sorted(games, key=lambda item: integer(item.get("sequenceNumber")) or 0):
            game_id = identify(game.get("id"))
            if not game_id or game.get("started") is not True:
                continue
            if game_id not in seen and (game.get("finished") is True or len(seen) >= 2):
                continue
            state = game_state(game)
            seconds = state["seconds"]
            previous = db.execute(
                """
                SELECT epoch,game_seconds,digest,captured_at,finished,ticks_backwards FROM game_snapshots
                WHERE game_id=? ORDER BY id DESC LIMIT 1
            """,
                (game_id,),
            ).fetchone()
            signature = content_digest(state)
            epoch, transition, gap = 0, "started", None
            if previous:
                epoch, before, previous_digest, timestamp, ended, counted_down = previous
                if signature == previous_digest:
                    counts["duplicates"] += 1
                    continue
                if (
                    ended
                    and not state["finished"]
                    or (
                        before is not None
                        and seconds is not None
                        and seconds < before
                        and not state["backs"]
                        and not counted_down
                    )
                ):
                    epoch += 1
                    transition = "clock_reset_or_replay"
                elif state["finished"]:
                    transition = "finished_or_revised"
                elif state["paused"] is True:
                    transition = "paused"
                elif seconds is not None and seconds == before:
                    transition = "same_clock_changed_state"
                else:
                    transition = "advanced_or_unknown"
                interval = (received - datetime.fromisoformat(timestamp)).total_seconds()
                gap = interval if interval > 2.25 * cadence else None
            if db.execute(
                "SELECT 1 FROM game_snapshots WHERE game_id=? AND epoch=? AND digest=?",
                (game_id, epoch, signature),
            ).fetchone():
                counts["duplicates"] += 1
                continue
            snap = db.execute(
                """
                INSERT INTO game_snapshots (game_id,sequence_number,epoch,captured_at,provider_updated_at,
                  game_seconds,ticking,ticks_backwards,paused,finished,digest,transition,gap_seconds)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
                (
                    game_id,
                    state["sequence"],
                    epoch,
                    received.isoformat(),
                    provider_time(root.get("updatedAt")),
                    seconds,
                    state["ticking"],
                    state["backs"],
                    state["paused"],
                    state["finished"],
                    signature,
                    transition,
                    gap,
                ),
            ).lastrowid
            seen.add(game_id)
            counts.update({"snapshots": 1, transition: 1, "possible_gap": int(gap is not None)})
            for team, objectives, players in state["teams"]:
                db.execute("INSERT INTO team_snapshots VALUES (?,?,?,?,?,?,?)", (snap, *team))
                counts["team_rows"] += 1
                for index, (kind, quantity) in enumerate(objectives):
                    db.execute(
                        "INSERT INTO objective_snapshots VALUES (?,?,?,?,?)",
                        (snap, team[0], index, kind, quantity),
                    )
                    counts["objectives"] += 1
                for player, items in players:
                    db.execute(
                        "INSERT INTO player_snapshots VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (snap, *player)
                    )
                    counts["player_rows"] += 1
                    counts["positions"] += player[8] is not None and player[9] is not None
                    counts["earnings"] += player[4] is not None
                    for index, item in enumerate(items):
                        db.execute(
                            "INSERT INTO inventory_snapshots VALUES (?,?,?,?,?,?,?)",
                            (snap, team[0], player[1], index, *item),
                        )
                        counts["inventory_entries"] += 1
        return counts
