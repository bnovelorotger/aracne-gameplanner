import sqlalchemy as sa
from nexus_data_core import gold_enrichment as gold
from nexus_data_core.storage.enrichment_pilot import pilot_read_engine


def test_cached_crosswalk_tracks_snapshot_corrections_and_removal(tmp_path, monkeypatch):
    path = tmp_path / "draft-snapshot.sqlite"
    writer = sa.create_engine(sa.URL.create("sqlite", database=str(path)))
    reader = pilot_read_engine(path, pooled=True)
    try:
        with writer.begin() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            conn.exec_driver_sql("CREATE TABLE anchors (kind TEXT, target TEXT, champion TEXT)")
            conn.exec_driver_sql("INSERT INTO anchors VALUES ('character', 'fixture-target', 'old')")
        monkeypatch.setattr(
            gold,
            "draft_crosswalk",
            lambda _: (
                sa.text("SELECT kind, target, champion FROM anchors")
                .columns(kind=sa.String, target=sa.String, champion=sa.String)
                .cte()
            ),
        )

        def resolved(conn):
            conn.info["canonical_read_snapshot"] = True
            conn.exec_driver_sql("SELECT COUNT(*) FROM anchors").scalar_one()
            gold.snapshot_draft_crosswalk(conn, None, permanent=True)
            return conn.exec_driver_sql(
                "SELECT nexus_draft_champion('character','fixture-target')"
            ).scalar_one()

        with reader.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            assert resolved(conn) == "old"
            with writer.begin() as update:
                update.exec_driver_sql("UPDATE anchors SET champion='corrected'")
            assert resolved(conn) == "old"
        with reader.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            assert resolved(conn) == "corrected"
        with writer.begin() as update:
            update.exec_driver_sql("DELETE FROM anchors")
        with reader.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            assert resolved(conn) is None
    finally:
        reader.dispose()
        writer.dispose()
