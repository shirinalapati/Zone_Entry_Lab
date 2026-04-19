"""
Run SQL-driven sequence feature engineering to materialize `entry_outcomes`.

Typical usage (from repo root):

  python src/sequences.py --db data/processed/nhl_zone_entries.sqlite3
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from utils import DEFAULT_DB_PATH, SQL_DIR, ensure_dirs


def run_sql_file(conn: sqlite3.Connection, path: Path) -> None:
    conn.executescript(path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Materialize entry_outcomes using SQL.")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite database path")
    args = parser.parse_args()

    ensure_dirs()
    db_path = Path(args.db)
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path} (run src/clean.py first)")

    entry_sql = SQL_DIR / "entry_outcomes.sql"
    if not entry_sql.exists():
        raise FileNotFoundError(f"Missing SQL file: {entry_sql}")

    with sqlite3.connect(db_path) as conn:
        run_sql_file(conn, entry_sql)
        conn.commit()

    with sqlite3.connect(db_path) as conn:
        (n_entries,) = conn.execute("SELECT COUNT(*) FROM entry_outcomes;").fetchone()
    print(f"Materialized entry_outcomes rows={n_entries:,} in {db_path}")


if __name__ == "__main__":
    main()
