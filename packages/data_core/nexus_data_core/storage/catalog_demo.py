from hashlib import blake2b, sha256
from sqlite3 import Connection

CATALOG_DEMO_MODE = "grid-catalog-demo"
DEMO_GAME_COUNT = 10
DEMO_SAMPLE_METHOD = "keyed-blake2b-without-replacement-v1"


def seed_fingerprint(seed: str) -> str:
    return sha256(seed.encode()).hexdigest()[:12]


def copy_demo_sample(connection: Connection, seed: str) -> None:
    """Materialize one process-stable sample in connection-local memory."""
    key = sha256(seed.encode()).digest()

    def sample_order(game_id: str) -> bytes:
        return blake2b(game_id.encode(), key=key, digest_size=16).digest()

    connection.execute("PRAGMA temp_store=MEMORY")
    connection.create_function("demo_sample_order", 1, sample_order, deterministic=True)
    connection.execute("BEGIN")
    connection.execute(
        """CREATE TEMP TABLE games AS
           SELECT * FROM main.games WHERE data_origin = 'real' AND status = 'completed'
           ORDER BY demo_sample_order(id), id LIMIT ?""",
        (DEMO_GAME_COUNT,),
    )
    for sql in (
        """CREATE TEMP TABLE series AS SELECT * FROM main.series
           WHERE id IN (SELECT series_id FROM temp.games)""",
        """CREATE TEMP TABLE game_teams AS SELECT * FROM main.game_teams
           WHERE game_id IN (SELECT id FROM temp.games)""",
        """CREATE TEMP TABLE game_players AS SELECT * FROM main.game_players
           WHERE game_id IN (SELECT id FROM temp.games)""",
        """CREATE TEMP TABLE series_teams AS SELECT * FROM main.series_teams
           WHERE series_id IN (SELECT id FROM temp.series)""",
        """CREATE TEMP TABLE tournaments AS SELECT * FROM main.tournaments
           WHERE id IN (SELECT tournament_id FROM temp.series)""",
        """CREATE TEMP TABLE teams AS SELECT * FROM main.teams WHERE id IN (
               SELECT team_id FROM temp.game_teams UNION SELECT team_id FROM temp.series_teams
               UNION SELECT team_id FROM temp.game_players UNION SELECT winner_team_id FROM temp.games
               UNION SELECT winner_team_id FROM temp.series)""",
        """CREATE TEMP TABLE players AS SELECT * FROM main.players
           WHERE id IN (SELECT player_id FROM temp.game_players)""",
        """CREATE TEMP TABLE champions AS SELECT * FROM main.champions
           WHERE id IN (SELECT champion_id FROM temp.game_players)""",
        """CREATE TEMP TABLE data_coverage AS SELECT
               'private-demo-games' AS id, 'grid' AS provider, 'real' AS data_origin, 'games' AS entity_type,
               COUNT(*) AS record_count, MIN(started_at) AS earliest_at, MAX(started_at) AS latest_at,
               1.0 * COUNT(patch) / NULLIF(COUNT(*), 0) AS completeness_ratio,
               'Private demo sample. Counts apply to the sampled games.' AS notes,
               COALESCE(MAX(updated_at), CURRENT_TIMESTAMP) AS calculated_at
           FROM temp.games""",
    ):
        connection.execute(sql)
    connection.commit()
