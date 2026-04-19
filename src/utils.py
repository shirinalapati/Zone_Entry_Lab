"""
Shared configuration, HTTP helpers, and small utilities for the NHL zone-entry pipeline.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, FrozenSet, Optional, Tuple

import requests

from team_labels import TEAM_FULL_NAMES, split_team_select_label, team_full_name, team_select_label

# --- Season scope (authoritative filter) ---
# NHL 8-digit season ids: 20242025 = 2024–25 league year, 20252026 = 2025–26 league year.
# This project ingests **regular season only** for both seasons below.
SEASON_IDS: Tuple[int, ...] = (20242025, 20252026)
SEASON_IDS_SET: FrozenSet[int] = frozenset(SEASON_IDS)
GAME_TYPE_REGULAR: int = 2  # NHL gameType for regular season

# Default ingestion window (inclusive): spans both regular seasons in `SEASON_IDS`.
DEFAULT_SCHEDULE_START: str = "2024-10-01"
DEFAULT_SCHEDULE_END: str = "2026-04-19"

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_RAW = PROJECT_ROOT / "data" / "raw"
DATA_PROCESSED = PROJECT_ROOT / "data" / "processed"
SQL_DIR = PROJECT_ROOT / "sql"

DEFAULT_DB_PATH = DATA_PROCESSED / "nhl_zone_entries.sqlite3"

# NHL web API blocks many default user agents; use a normal browser UA.
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/123.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


@dataclass(frozen=True)
class NHLAPI:
    base_url: str = "https://api-web.nhle.com/v1"

    def schedule_url(self, date_yyyy_mm_dd: str) -> str:
        return f"{self.base_url}/schedule/{date_yyyy_mm_dd}"

    def play_by_play_url(self, game_id: int) -> str:
        return f"{self.base_url}/gamecenter/{game_id}/play-by-play"


def get_json(url: str, *, timeout_s: float = 30.0, max_retries: int = 4) -> Dict[str, Any]:
    """
    GET JSON with retries and a browser-like User-Agent.
    """
    last_err: Optional[Exception] = None
    for attempt in range(max_retries):
        try:
            resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout_s)
            if resp.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        except Exception as e:  # noqa: BLE001 - pipeline script; keep broad for robustness
            last_err = e
            time.sleep(0.75 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch JSON from {url}") from last_err


def write_json(path: Path, payload: Dict[str, Any], *, compact: bool = True) -> None:
    """
    Write JSON to disk. Default is compact (no indentation) for faster I/O on large play-by-play files.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        txt = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        txt = json.dumps(payload, ensure_ascii=False, indent=2)
    path.write_text(txt, encoding="utf-8")


def read_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_clock_to_seconds(clock_str: str) -> int:
    """
    Convert an NHL clock string like '19:38' into seconds from the start of that segment.
    """
    parts = clock_str.split(":")
    if len(parts) != 2:
        raise ValueError(f"Unexpected clock string: {clock_str!r}")
    mm, ss = int(parts[0]), int(parts[1])
    return mm * 60 + ss


def period_clock_length_seconds(period: int) -> int:
    """
    Regulation periods are 20:00. Overtime segments are 5:00 in the regular season.
    """
    return 20 * 60 if period <= 3 else 5 * 60


def game_seconds_from_play(play: Dict[str, Any]) -> int:
    """
    Convert a play's period + timeRemaining into absolute game seconds (monotonic within a game).
    """
    pd = play.get("periodDescriptor") or {}
    period = int(pd.get("number") or 1)
    tr = str(play.get("timeRemaining") or "00:00")
    seg_len = period_clock_length_seconds(period)
    elapsed_in_seg = seg_len - parse_clock_to_seconds(tr)
    prior = sum(period_clock_length_seconds(p) for p in range(1, period))
    return prior + max(0, min(seg_len, elapsed_in_seg))


def ensure_dirs() -> None:
    DATA_RAW.mkdir(parents=True, exist_ok=True)
    DATA_PROCESSED.mkdir(parents=True, exist_ok=True)
    SQL_DIR.mkdir(parents=True, exist_ok=True)


__all__ = [
    "DEFAULT_DB_PATH",
    "DEFAULT_HEADERS",
    "DATA_PROCESSED",
    "DATA_RAW",
    "GAME_TYPE_REGULAR",
    "NHLAPI",
    "PROJECT_ROOT",
    "SEASON_IDS",
    "SEASON_IDS_SET",
    "SQL_DIR",
    "TEAM_FULL_NAMES",
    "ensure_dirs",
    "game_seconds_from_play",
    "get_json",
    "parse_clock_to_seconds",
    "period_clock_length_seconds",
    "read_json",
    "split_team_select_label",
    "team_full_name",
    "team_select_label",
    "write_json",
]
