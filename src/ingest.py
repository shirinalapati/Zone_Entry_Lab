"""
Download **2024–25 and 2025–26** NHL regular-season schedules and play-by-play JSON into /data/raw.

Filtering rules (strict):
- `season` ∈ {20242025, 20252026}
- `gameType == 2` (regular season)

Performance:
- **Club mode** issues **32 × number of seasons** schedule calls (64 for two seasons), parallelized, then
  **parallel** play-by-play downloads and **compact JSON** writes.

Notes:
- The public NHL web API requires a realistic User-Agent (see utils.DEFAULT_HEADERS).
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from team_labels import TEAM_FULL_NAMES

from utils import (
    DATA_RAW,
    DEFAULT_SCHEDULE_END,
    DEFAULT_SCHEDULE_START,
    GAME_TYPE_REGULAR,
    NHLAPI,
    SEASON_IDS,
    ensure_dirs,
    get_json,
    write_json,
)

try:
    from tqdm import tqdm
except ImportError:  # pragma: no cover

    def tqdm(it, **kwargs):  # type: ignore[misc, no-redef]
        return it


def daterange(start: date, end: date) -> Iterable[date]:
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def parse_ymd(s: str) -> date:
    y, m, d = (int(x) for x in s.split("-"))
    return date(y, m, d)


def collect_regular_season_game_ids_daily(start: str, end: str) -> List[int]:
    """
    Walk the daily schedule endpoints and collect unique regular-season game IDs for any `SEASON_IDS`.
    """
    api = NHLAPI()
    ids: Set[int] = set()
    for d in daterange(parse_ymd(start), parse_ymd(end)):
        url = api.schedule_url(d.isoformat())
        payload = get_json(url)
        for day in payload.get("gameWeek", []) or []:
            for g in day.get("games", []) or []:
                if int(g.get("season") or 0) not in SEASON_IDS:
                    continue
                if int(g.get("gameType") or 0) != GAME_TYPE_REGULAR:
                    continue
                ids.add(int(g["id"]))
    return sorted(ids)


def _club_schedule_url(abbr: str, season_id: int) -> str:
    return f"{NHLAPI().base_url}/club-schedule-season/{abbr}/{season_id}"


def _fetch_club_game_ids(abbr: str, season_id: int, start: str, end: str) -> Set[int]:
    payload = get_json(_club_schedule_url(abbr, season_id))
    out: Set[int] = set()
    for g in payload.get("games", []) or []:
        if int(g.get("season") or 0) != int(season_id):
            continue
        if int(g.get("gameType") or 0) != GAME_TYPE_REGULAR:
            continue
        gd = str(g.get("gameDate") or "")
        if gd and (gd < start or gd > end):
            continue
        out.add(int(g["id"]))
    return out


def collect_regular_season_game_ids_club(start: str, end: str, *, workers: int) -> List[int]:
    """
    Discover regular-season game IDs via `club-schedule-season` for each team and each `SEASON_IDS` value.
    """
    abbrevs = sorted(TEAM_FULL_NAMES.keys())
    merged: Set[int] = set()
    tasks = [(abbr, sid, start, end) for sid in SEASON_IDS for abbr in abbrevs]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = {
            ex.submit(_fetch_club_game_ids, abbr, sid, s0, e0): (abbr, sid)
            for abbr, sid, s0, e0 in tasks
        }
        for fut in as_completed(futures):
            merged |= fut.result()
    return sorted(merged)


def _download_pbp_worker(gid: int, *, overwrite: bool) -> Tuple[str, int]:
    """Returns ('downloaded'|'skipped'|'failed', game_id)."""
    api = NHLAPI()
    out_path = DATA_RAW / f"pbp_{gid}.json"
    if out_path.exists() and not overwrite:
        return "skipped", gid
    try:
        payload = get_json(api.play_by_play_url(int(gid)))
        write_json(out_path, payload, compact=True)
        return "downloaded", gid
    except Exception:
        return "failed", gid


def ingest_play_by_play(game_ids: List[int], *, overwrite: bool, workers: int) -> Tuple[int, int, int]:
    """
    Fetch and write raw play-by-play JSON for each game_id (parallel).

    Returns: (downloaded_count, skipped_existing_count, failed_count)
    """
    ensure_dirs()
    to_do = [gid for gid in game_ids if overwrite or not (DATA_RAW / f"pbp_{gid}.json").exists()]
    skipped = len(game_ids) - len(to_do)
    downloaded = 0
    failed = 0
    failed_ids: List[int] = []
    if not to_do:
        return 0, skipped, 0

    w = max(1, min(workers, 32))
    with ThreadPoolExecutor(max_workers=w) as ex:
        futures = {ex.submit(_download_pbp_worker, gid, overwrite=overwrite): gid for gid in to_do}
        for fut in tqdm(as_completed(futures), total=len(futures), desc="Play-by-play", unit="game"):
            status, gid = fut.result()
            if status == "downloaded":
                downloaded += 1
            elif status == "failed":
                failed += 1
                failed_ids.append(int(gid))
    if failed_ids:
        failed_ids.sort()
        sample = failed_ids[:25]
        print(f"Failed downloads (showing up to 25 of {len(failed_ids)}): {sample}")
    return downloaded, skipped, failed


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest NHL 2024–25 and 2025–26 regular-season play-by-play JSON (see utils.SEASON_IDS)."
    )
    parser.add_argument("--start", default=DEFAULT_SCHEDULE_START, help="Schedule start date (YYYY-MM-DD)")
    parser.add_argument("--end", default=DEFAULT_SCHEDULE_END, help="Schedule end date (YYYY-MM-DD)")
    parser.add_argument("--overwrite", action="store_true", help="Re-download even if raw JSON exists")
    parser.add_argument(
        "--schedule-mode",
        choices=("club", "daily"),
        default="club",
        help="club=32×N schedule calls per season in SEASON_IDS (fast). daily=one request per calendar day in range.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=12,
        help="Parallel threads for play-by-play downloads (try 8–16; lower if you see HTTP 429 errors).",
    )
    parser.add_argument(
        "--schedule-workers",
        type=int,
        default=12,
        help="Parallel threads when using --schedule-mode club (32 teams × len(SEASON_IDS) tasks).",
    )
    parser.add_argument(
        "--game-id",
        type=int,
        nargs="*",
        default=None,
        help="Optional explicit game id list (skips schedule scan if provided)",
    )
    args = parser.parse_args()

    if args.game_id:
        game_ids = sorted(set(int(x) for x in args.game_id))
    elif args.schedule_mode == "daily":
        game_ids = collect_regular_season_game_ids_daily(args.start, args.end)
    else:
        game_ids = collect_regular_season_game_ids_club(args.start, args.end, workers=int(args.schedule_workers))

    dl, sk, fl = ingest_play_by_play(game_ids, overwrite=args.overwrite, workers=int(args.workers))
    print(f"Seasons={SEASON_IDS} gameType={GAME_TYPE_REGULAR} games={len(game_ids)}")
    print(f"Downloaded={dl} skipped_existing={sk} failed={fl} raw_dir={DATA_RAW}")


if __name__ == "__main__":
    main()
