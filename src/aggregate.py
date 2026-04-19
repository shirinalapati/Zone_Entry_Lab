"""
Aggregate `entry_outcomes` into player- and team-level tables using SQL.

All teams and players that appear in `entry_outcomes` are retained in the aggregate tables.
Use the Streamlit sidebar to filter by minimum entries for display.

Typical usage (from repo root):

  python src/aggregate.py --db data/processed/nhl_zone_entries.sqlite3
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from utils import DATA_PROCESSED, DEFAULT_DB_PATH, SQL_DIR, ensure_dirs


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate entry outcomes into leaderboards.")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite database path")
    parser.add_argument(
        "--min-entries",
        type=int,
        default=1,
        help="Deprecated: aggregates always include all teams/players. Filter in the Streamlit app.",
    )
    parser.add_argument(
        "--qa",
        action="store_true",
        help="Print entry_outcomes row counts, distinct teams/players, and sample quantiles.",
    )
    parser.add_argument(
        "--export-csv",
        action="store_true",
        help="Also write CSV snapshots into data/processed/",
    )
    parser.add_argument(
        "--export-entries-csv",
        action="store_true",
        help="Also write entry_outcomes.csv into data/processed/",
    )
    args = parser.parse_args()

    ensure_dirs()
    db_path = Path(args.db)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    agg_sql = SQL_DIR / "aggregate.sql"
    if not agg_sql.exists():
        raise FileNotFoundError(f"Missing SQL file: {agg_sql}")

    with sqlite3.connect(db_path) as conn:
        conn.execute("BEGIN;")
        conn.execute("DELETE FROM agg_team_entries;")
        conn.execute(
            """
            INSERT INTO agg_team_entries (
              team_abbr,
              entries,
              shots_within_5s,
              shots_within_10s,
              shot_rate_after_entry_5,
              shot_rate_after_entry_10,
              xg_within_5s,
              xg_within_10s,
              xg_per_entry,
              avg_time_to_first_shot_s,
              avg_sequence_length
            )
            SELECT
              e.team_abbr,
              COUNT(*) AS entries,
              SUM(e.shot_within_5s) AS shots_within_5s,
              SUM(e.shot_within_10s) AS shots_within_10s,
              AVG(e.shot_within_5s) AS shot_rate_after_entry_5,
              AVG(e.shot_within_10s) AS shot_rate_after_entry_10,
              SUM(e.xg_within_5s) AS xg_within_5s,
              SUM(e.xg_within_10s) AS xg_within_10s,
              SUM(e.xg_within_10s) / COUNT(*) AS xg_per_entry,
              AVG(e.first_shot_time_delta_s) AS avg_time_to_first_shot_s,
              AVG(e.sequence_length_events) AS avg_sequence_length
            FROM entry_outcomes e
            GROUP BY e.team_abbr;
            """,
        )

        conn.execute("DELETE FROM agg_player_entries;")
        conn.execute(
            """
            INSERT INTO agg_player_entries (
              player_id,
              team_abbr,
              entries,
              shots_within_5s,
              shots_within_10s,
              shot_rate_after_entry_5,
              shot_rate_after_entry_10,
              xg_within_5s,
              xg_within_10s,
              xg_per_entry,
              avg_time_to_first_shot_s,
              avg_sequence_length
            )
            SELECT
              e.player_id,
              e.team_abbr,
              COUNT(*) AS entries,
              SUM(e.shot_within_5s) AS shots_within_5s,
              SUM(e.shot_within_10s) AS shots_within_10s,
              AVG(e.shot_within_5s) AS shot_rate_after_entry_5,
              AVG(e.shot_within_10s) AS shot_rate_after_entry_10,
              SUM(e.xg_within_5s) AS xg_within_5s,
              SUM(e.xg_within_10s) AS xg_within_10s,
              SUM(e.xg_within_10s) / COUNT(*) AS xg_per_entry,
              AVG(e.first_shot_time_delta_s) AS avg_time_to_first_shot_s,
              AVG(e.sequence_length_events) AS avg_sequence_length
            FROM entry_outcomes e
            WHERE e.player_id IS NOT NULL
            GROUP BY e.player_id, e.team_abbr;
            """,
        )
        conn.execute("COMMIT;")

    if args.export_csv or args.export_entries_csv:
        import pandas as pd

        DATA_PROCESSED.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as conn:
            if args.export_csv:
                teams = pd.read_sql_query("SELECT * FROM agg_team_entries ORDER BY xg_within_10s DESC;", conn)
                players = pd.read_sql_query("SELECT * FROM agg_player_entries ORDER BY xg_within_10s DESC;", conn)
                teams.to_csv(DATA_PROCESSED / "agg_team_entries.csv", index=False)
                players.to_csv(DATA_PROCESSED / "agg_player_entries.csv", index=False)
            if args.export_entries_csv:
                entries = pd.read_sql_query("SELECT * FROM entry_outcomes;", conn)
                entries.to_csv(DATA_PROCESSED / "entry_outcomes.csv", index=False)
        print(f"Wrote CSV exports to {DATA_PROCESSED}")

    with sqlite3.connect(db_path) as conn:
        (nt,) = conn.execute("SELECT COUNT(*) FROM agg_team_entries;").fetchone()
        (np_rows,) = conn.execute("SELECT COUNT(*) FROM agg_player_entries;").fetchone()
    print(f"Aggregates written: teams={nt} players={np_rows}")

    if args.qa:
        import pandas as pd

        with sqlite3.connect(db_path) as conn:
            (n_ent,) = conn.execute("SELECT COUNT(*) FROM entry_outcomes;").fetchone()
            (n_teams,) = conn.execute("SELECT COUNT(DISTINCT team_abbr) FROM entry_outcomes;").fetchone()
            (n_players,) = conn.execute(
                "SELECT COUNT(DISTINCT player_id) FROM entry_outcomes WHERE player_id IS NOT NULL;"
            ).fetchone()
            per_player = pd.read_sql_query(
                """
                SELECT player_id, COUNT(*) AS entries
                FROM entry_outcomes
                WHERE player_id IS NOT NULL
                GROUP BY player_id;
                """,
                conn,
            )
        print("--- QA: entry_outcomes ---")
        print(f"rows={n_ent:,} distinct_teams={n_teams} distinct_players={n_players}")
        if not per_player.empty:
            desc = per_player["entries"].describe(percentiles=[0.25, 0.5, 0.75, 0.9])
            print("entries per player (attributed rows only):")
            print(desc.to_string())


if __name__ == "__main__":
    main()
