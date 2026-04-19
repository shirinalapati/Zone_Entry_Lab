"""
Parse raw NHL play-by-play JSON into a standardized event table and load it into SQLite.

This module also computes interpretable, reproducible fields needed for SQL sequence work:
- monotonic event ordering (`event_idx`)
- `prev_zone_same_team` for zone-transition heuristics
- a simple, explicit Shot Quality Index value for eligible shot events (stored as `xg_proxy` / `xg_within_*` downstream)

Season scope is enforced using the game header fields:
- season ∈ {20242025, 20252026} (see `utils.SEASON_IDS`)
- gameType == 2
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from utils import (
    DATA_PROCESSED,
    DATA_RAW,
    DEFAULT_DB_PATH,
    GAME_TYPE_REGULAR,
    SEASON_IDS_SET,
    ensure_dirs,
    game_seconds_from_play,
    read_json,
)


SHOT_EVENT_TYPES = {"shot-on-goal", "goal", "missed-shot"}


def _team_map_from_game(game: Dict[str, Any]) -> Dict[int, str]:
    home = game.get("homeTeam") or {}
    away = game.get("awayTeam") or {}
    return {
        int(home["id"]): str(home.get("abbrev") or ""),
        int(away["id"]): str(away.get("abbrev") or ""),
    }


def _home_defends_right_from_plays(plays: List[Dict[str, Any]]) -> Optional[bool]:
    for p in plays:
        side = p.get("homeTeamDefendingSide")
        if side in ("left", "right"):
            return side == "right"
    return None


def _primary_player_id(details: Dict[str, Any]) -> Optional[int]:
    """
    Pick a single player id for an event when multiple ids exist.
    Preference order is tuned for common NHL event shapes.
    """
    preferred_keys = [
        "playerId",
        "shootingPlayerId",
        "scoringPlayerId",
        "hittingPlayerId",
        "winningPlayerId",
        "losingPlayerId",
        "committedByPlayerId",
        "drawnByPlayerId",
        "hitteePlayerId",
        "blockingPlayerId",
    ]
    for k in preferred_keys:
        v = details.get(k)
        if isinstance(v, int):
            return v
    return None


def attacking_goal_x(team_abbr: str, home_abbr: str, away_abbr: str, home_defends_right: bool) -> float:
    """
    Return the x-coordinate of the net the given team is attacking (NHL rink coordinates).

    Assumption (documented in README):
    If the home team defends the +x side of the rink, home attacks toward -x (net near -89),
    and the away team attacks toward +x (net near +89). The opposite mapping applies if home
    defends the -x side.
    """
    is_home = team_abbr == home_abbr
    if home_defends_right:
        return -89.0 if is_home else 89.0
    return 89.0 if is_home else -89.0


def xg_proxy_for_shot(
    *,
    x_coord: float,
    y_coord: float,
    team_abbr: str,
    home_abbr: str,
    away_abbr: str,
    home_defends_right: bool,
) -> float:
    """
    Per-shot Shot Quality Index contribution (NOT a calibrated expected-goals model).

    Uses shot distance to the attacked net only. Output is bounded to keep aggregation stable.
    """
    gx = attacking_goal_x(team_abbr, home_abbr, away_abbr, home_defends_right)
    dist = float(np.hypot(x_coord - gx, y_coord))
    # Smooth decay: closer shots receive higher proxy weight.
    return float(1.0 / (1.0 + np.exp((dist - 30.0) / 8.0)) * 0.18)


def plays_to_events_df(game: Dict[str, Any]) -> pd.DataFrame:
    season_val = int(game.get("season") or 0)
    if season_val not in SEASON_IDS_SET:
        raise ValueError(f"Unexpected season in game payload: {game.get('season')} (allowed: {sorted(SEASON_IDS_SET)})")
    if int(game.get("gameType") or 0) != GAME_TYPE_REGULAR:
        raise ValueError(f"Unexpected gameType in game payload: {game.get('gameType')}")

    game_id = int(game["id"])
    game_date = str(game.get("gameDate") or "")
    home = game.get("homeTeam") or {}
    away = game.get("awayTeam") or {}
    home_abbr = str(home.get("abbrev") or "")
    away_abbr = str(away.get("abbrev") or "")
    team_by_id = _team_map_from_game(game)

    plays = list(game.get("plays") or [])
    home_defends_right = _home_defends_right_from_plays(plays)
    if home_defends_right is None:
        # Rare fallback; keep pipeline running with a conventional assumption.
        home_defends_right = True

    rows: List[Dict[str, Any]] = []
    for i, p in enumerate(sorted(plays, key=lambda x: int(x.get("sortOrder") or 0))):
        details = dict(p.get("details") or {})
        owner_id = details.get("eventOwnerTeamId")
        owner_id_int = int(owner_id) if isinstance(owner_id, int) else None

        team_abbr = team_by_id.get(owner_id_int, "") if owner_id_int is not None else ""
        opponent_abbr = ""
        if team_abbr == home_abbr:
            opponent_abbr = away_abbr
        elif team_abbr == away_abbr:
            opponent_abbr = home_abbr

        et = str(p.get("typeDescKey") or "")
        x_coord = float(details["xCoord"]) if isinstance(details.get("xCoord"), (int, float)) else np.nan
        y_coord = float(details["yCoord"]) if isinstance(details.get("yCoord"), (int, float)) else np.nan
        zone = str(details.get("zoneCode") or "") or None

        pid = _primary_player_id(details)
        gs = int(game_seconds_from_play(p))

        xg_proxy = np.nan
        if et in SHOT_EVENT_TYPES and team_abbr and np.isfinite(x_coord) and np.isfinite(y_coord):
            xg_proxy = xg_proxy_for_shot(
                x_coord=x_coord,
                y_coord=y_coord,
                team_abbr=team_abbr,
                home_abbr=home_abbr,
                away_abbr=away_abbr,
                home_defends_right=bool(home_defends_right),
            )

        rows.append(
            {
                "game_id": game_id,
                "season": season_val,
                "game_type": int(game.get("gameType") or GAME_TYPE_REGULAR),
                "game_date": game_date,
                "event_idx": int(p.get("sortOrder") or i),
                "period": int((p.get("periodDescriptor") or {}).get("number") or 1),
                "game_seconds": gs,
                "home_abbr": home_abbr,
                "away_abbr": away_abbr,
                "team_abbr": team_abbr,
                "opponent_abbr": opponent_abbr,
                "event_owner_team_id": owner_id_int,
                "player_id": pid,
                "event_type": et,
                "x_coord": x_coord,
                "y_coord": y_coord,
                "zone_code": zone,
                "strength_raw": str(p.get("situationCode") or ""),
                "xg_proxy": xg_proxy,
                "home_defends_right": int(bool(home_defends_right)),
            }
        )

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    df = df.sort_values(["game_id", "event_idx"], kind="mergesort").reset_index(drop=True)

    # Compute previous zone for the same team along the global timeline (state machine).
    prev_zone: List[Optional[str]] = []
    last_zone_by_team: Dict[str, str] = {}
    for _, r in df.iterrows():
        team = r["team_abbr"]
        if not isinstance(team, str) or team == "":
            prev_zone.append(None)
            continue
        prev_zone.append(last_zone_by_team.get(team))
        z = r["zone_code"]
        if isinstance(z, str) and z:
            last_zone_by_team[team] = z

    df["prev_zone_same_team"] = prev_zone
    return df


def build_events_table_from_raw_dir(raw_dir: Path) -> pd.DataFrame:
    paths = sorted(raw_dir.glob("pbp_*.json"))
    if not paths:
        raise FileNotFoundError(f"No raw play-by-play files found in {raw_dir} (expected pbp_<game_id>.json)")

    frames: List[pd.DataFrame] = []
    skipped: List[str] = []
    for path in paths:
        game = read_json(path)
        try:
            frames.append(plays_to_events_df(game))
        except ValueError as e:
            skipped.append(f"{path.name}: {e}")

    if skipped:
        # Keep going, but make skips visible.
        print("Skipped files:")
        for s in skipped[:25]:
            print(" -", s)
        if len(skipped) > 25:
            print(f" ... and {len(skipped) - 25} more")

    out = pd.concat(frames, ignore_index=True)
    return out


def write_sqlite_schema(conn: sqlite3.Connection) -> None:
    schema_path = Path(__file__).resolve().parents[1] / "sql" / "schema.sql"
    conn.executescript(schema_path.read_text(encoding="utf-8"))


def load_events(conn: sqlite3.Connection, df: pd.DataFrame) -> None:
    df.to_sql("events", conn, if_exists="replace", index=False)


def load_games(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM games;")
    conn.execute(
        """
        INSERT INTO games (game_id, season, game_type, game_date, home_abbr, away_abbr)
        SELECT DISTINCT
          game_id,
          season,
          game_type,
          game_date,
          home_abbr,
          away_abbr
        FROM events;
        """
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean raw NHL JSON into SQLite events table.")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite database path")
    parser.add_argument("--raw-dir", default=str(DATA_RAW), help="Directory containing pbp_<game_id>.json")
    args = parser.parse_args()

    ensure_dirs()
    raw_dir = Path(args.raw_dir)
    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    events = build_events_table_from_raw_dir(raw_dir)
    with sqlite3.connect(db_path) as conn:
        write_sqlite_schema(conn)
        load_events(conn, events)
        load_games(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_game_idx ON events(game_id, event_idx);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_game_team ON events(game_id, team_abbr);")
        conn.commit()

    print(f"Wrote events rows={len(events):,} to {db_path}")


if __name__ == "__main__":
    main()
