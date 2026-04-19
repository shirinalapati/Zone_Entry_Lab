"""
Zone Entries and Shot Generation in the NHL — Streamlit front-end for 2024–25 and 2025–26 NHL regular-season entry sequencing.

Run from the repository root:

  streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path
from typing import Optional

import pandas as pd
import plotly.express as px
import requests
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from team_labels import team_full_name, team_select_label  # noqa: E402
from utils import DEFAULT_DB_PATH, DEFAULT_HEADERS, SEASON_IDS  # noqa: E402

import visuals  # noqa: E402


def _sqlite_download_url() -> Optional[str]:
    """HTTPS URL to fetch `nhl_zone_entries.sqlite3` when the file is not in the repo (e.g. Streamlit Cloud)."""
    for key in ("SQLITE_DOWNLOAD_URL", "NHL_ZONE_ENTRIES_SQLITE_URL"):
        v = os.environ.get(key, "").strip()
        if v:
            return v
    try:
        sec = st.secrets
        for key in ("SQLITE_DOWNLOAD_URL", "NHL_ZONE_ENTRIES_SQLITE_URL"):
            try:
                out = str(sec[key]).strip()
                if out:
                    return out
            except KeyError:
                continue
    except Exception:
        pass
    return None


def _ensure_sqlite_database() -> Path:
    """
    Ensure DEFAULT_DB_PATH exists. If missing and SQLITE_DOWNLOAD_URL is set (env or Streamlit secrets),
    download the file once (e.g. host the DB as a GitHub Release asset or other HTTPS URL).
    """
    from utils import ensure_dirs

    ensure_dirs()
    dest = Path(DEFAULT_DB_PATH)
    if dest.exists() and dest.stat().st_size > 4096:
        return dest
    url = _sqlite_download_url()
    if not url:
        return dest
    with st.spinner("Downloading database (first run only; large file — may take several minutes)..."):
        r = requests.get(url, headers=DEFAULT_HEADERS, timeout=900, stream=True)
        r.raise_for_status()
        part = dest.with_suffix(".sqlite3.part")
        try:
            with open(part, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            part.replace(dest)
        except Exception:
            if part.exists():
                part.unlink(missing_ok=True)
            raise
    return dest


@st.cache_data(ttl=60 * 60 * 24, show_spinner=False)
def fetch_player_name(player_id: int) -> str:
    url = f"https://api-web.nhle.com/v1/player/{int(player_id)}/landing"
    try:
        r = requests.get(url, headers=DEFAULT_HEADERS, timeout=20)
        if r.status_code != 200:
            return "Name unavailable"
        payload = r.json()
        first = (payload.get("firstName") or {}).get("default", "")
        last = (payload.get("lastName") or {}).get("default", "")
        name = f"{first} {last}".strip()
        return name or "Name unavailable"
    except Exception:
        return "Name unavailable"


def build_player_options_from_entries(
    entries_df: pd.DataFrame, team_abbr_scope: Optional[str]
) -> tuple[list[str], list[Optional[int]]]:
    """
    Return (display_labels, player_ids) for the player selectbox — **no numeric ids in labels**.

    Built from the **current** `entry_outcomes` slice (including season filter), not pre-aggregated SQL,
    so skaters who changed teams between seasons stay aligned with the selected year.
    """
    scope = str(team_abbr_scope).strip().upper() if team_abbr_scope else None
    d = entries_df.copy()
    if "player_id" not in d.columns:
        return ["All"], [None]
    d = d[d["player_id"].notna()].copy()
    if d.empty:
        return ["All"], [None]
    if scope:
        d = d[d["team_abbr"] == scope]
        if d.empty:
            return ["All"], [None]
        cnt = d.groupby("player_id", as_index=False).size().rename(columns={"size": "s"}).sort_values("s", ascending=False)
        labels = ["All"]
        pids: list[Optional[int]] = [None]
        used_name: dict[str, int] = {}
        for raw in cnt["player_id"].dropna().astype(int).tolist():
            pid = int(raw)
            name = fetch_player_name(pid)
            c = used_name.get(name, 0) + 1
            used_name[name] = c
            disp = name if c == 1 else f"{name} · {c}"
            labels.append(disp)
            pids.append(pid)
        return labels, pids

    cnt = (
        d.groupby(["player_id", "team_abbr"], as_index=False)
        .size()
        .rename(columns={"size": "s"})
        .sort_values("s", ascending=False)
    )
    labels = ["All"]
    pids: list[Optional[int]] = [None]
    used_lbl: dict[str, int] = {}
    for _, row in cnt.iterrows():
        pid = int(row["player_id"])
        abbr = str(row["team_abbr"])
        name = fetch_player_name(pid)
        base = f"{name} ({abbr})"
        c = used_lbl.get(base, 0) + 1
        used_lbl[base] = c
        disp = base if c == 1 else f"{base} · {c}"
        labels.append(disp)
        pids.append(pid)
    return labels, pids


@st.cache_data(show_spinner=False)
def load_frames(db_path: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    with sqlite3.connect(db_path) as conn:
        entries = pd.read_sql_query(
            """
            SELECT eo.*, g.season AS season
            FROM entry_outcomes eo
            INNER JOIN games g ON eo.game_id = g.game_id
            """,
            conn,
        )
        teams = pd.read_sql_query("SELECT * FROM agg_team_entries;", conn)
        players = pd.read_sql_query("SELECT * FROM agg_player_entries;", conn)

    def _with_team_full(df: pd.DataFrame) -> pd.DataFrame:
        if df.empty or "team_abbr" not in df.columns:
            return df
        out = df.copy()
        out["team_abbr"] = out["team_abbr"].fillna("").astype(str).str.strip().str.upper()
        out["team_full"] = out["team_abbr"].map(team_full_name)
        return out

    return _with_team_full(entries), _with_team_full(teams), _with_team_full(players)


# Raw `entry_type` values in SQLite → labels shown in the app (filter still stores the raw string).
ENTRY_TYPE_UI_LABELS: dict[str, str] = {
    "zone_transition_ND_to_O": "Neutral Zone Entries",
    "zone_transition_unknown_prior_to_O": "Untracked Entries",
    "zone_transition_other_to_O": "Other zone paths → O",
}

# Team Entry Explorer: no minimum-entries slider; include every club with ≥1 row after entry-type filter.
TEAM_EXPLORER_MIN_ENTRIES = 1


def _entry_type_ui_label(value: str) -> str:
    if value == "All":
        return "All"
    return ENTRY_TYPE_UI_LABELS.get(value, value)


# (radio label, underlying column on player aggregate `p`, ascending) — time-to-shot sorts faster = first.
LEADERBOARD_SORT_OPTIONS: list[tuple[str, str, bool]] = [
    ("Shot Quality Index (10s)", "xg_within_10s", False),
    ("Shot Quality Index (5s)", "xg_within_5s", False),
    ("Shot Quality per Entry", "xg_per_entry", False),
    ("Shot Within 10s (%)", "shot_rate_after_entry_10", False),
    ("Entries", "entries", False),
    ("Avg Time to First Shot (s)", "avg_time_to_first_shot_s", True),
    ("Avg sequence length (events)", "avg_sequence_length", False),
]
LEADERBOARD_SORT_LABELS: list[str] = [t[0] for t in LEADERBOARD_SORT_OPTIONS]


def _filter_entries(entries: pd.DataFrame, *, team: str, player_id: Optional[int], entry_type: str) -> pd.DataFrame:
    d = entries.copy()
    if team != "All":
        d = d[d["team_abbr"] == str(team).strip().upper()]
    if player_id is not None:
        d = d[d["player_id"] == int(player_id)]
    if entry_type != "All":
        d = d[d["entry_type"] == entry_type]
    return d


def _filter_counts(entries: pd.DataFrame, *, team: str, player_id: Optional[int], entry_type: str) -> dict:
    """Row counts after each filter step (for diagnostics)."""
    n0 = len(entries)
    d1 = entries.copy()
    if team != "All":
        d1 = d1[d1["team_abbr"] == str(team).strip().upper()]
    n1 = len(d1)
    d2 = d1.copy()
    if entry_type != "All":
        d2 = d2[d2["entry_type"] == entry_type]
    n2 = len(d2)
    d3 = d2.copy()
    if player_id is not None:
        d3 = d3[d3["player_id"] == int(player_id)]
    n3 = len(d3)
    return {
        "entries_total": n0,
        "after_team_abbr": n1,
        "after_entry_type": n2,
        "after_player_id": n3,
    }


def _entries_scope_player_leaderboard(entries: pd.DataFrame, *, team: str, entry_type: str) -> pd.DataFrame:
    """Attributed entry rows used for the Player Explorer leaderboard (no per-player pick yet)."""
    d = entries.copy()
    if team != "All":
        d = d[d["team_abbr"] == str(team).strip().upper()]
    if entry_type != "All":
        d = d[d["entry_type"] == entry_type]
    return d[d["player_id"].notna()]


def _agg_players_from_entries(entries_subset: pd.DataFrame) -> pd.DataFrame:
    """Mirror `agg_player_entries` SQL aggregates on a filtered slice of `entry_outcomes`."""
    cols = [
        "player_id",
        "team_abbr",
        "entries",
        "shots_within_5s",
        "shots_within_10s",
        "shot_rate_after_entry_5",
        "shot_rate_after_entry_10",
        "xg_within_5s",
        "xg_within_10s",
        "xg_per_entry",
        "avg_time_to_first_shot_s",
        "avg_sequence_length",
        "team_full",
    ]
    if entries_subset.empty:
        return pd.DataFrame(columns=cols)
    g = entries_subset.groupby(["player_id", "team_abbr"], as_index=False)
    out = g.agg(
        entries=("game_id", "count"),
        shots_within_5s=("shot_within_5s", "sum"),
        shots_within_10s=("shot_within_10s", "sum"),
        shot_rate_after_entry_5=("shot_within_5s", "mean"),
        shot_rate_after_entry_10=("shot_within_10s", "mean"),
        xg_within_5s=("xg_within_5s", "sum"),
        xg_within_10s=("xg_within_10s", "sum"),
        avg_time_to_first_shot_s=("first_shot_time_delta_s", "mean"),
        avg_sequence_length=("sequence_length_events", "mean"),
    )
    out["xg_per_entry"] = out["xg_within_10s"] / out["entries"].replace(0, float("nan"))
    out["team_full"] = out["team_abbr"].map(team_full_name)
    return out


def _agg_teams_from_entries(e: pd.DataFrame) -> pd.DataFrame:
    """Mirror `agg_team_entries` SQL aggregates on a filtered slice of `entry_outcomes`."""
    cols = [
        "team_abbr",
        "entries",
        "shots_within_5s",
        "shots_within_10s",
        "shot_rate_after_entry_5",
        "shot_rate_after_entry_10",
        "xg_within_5s",
        "xg_within_10s",
        "xg_per_entry",
        "avg_time_to_first_shot_s",
        "avg_sequence_length",
        "team_full",
    ]
    if e.empty:
        return pd.DataFrame(columns=cols)
    out = e.groupby("team_abbr", as_index=False).agg(
        entries=("game_id", "count"),
        shots_within_5s=("shot_within_5s", "sum"),
        shots_within_10s=("shot_within_10s", "sum"),
        shot_rate_after_entry_5=("shot_within_5s", "mean"),
        shot_rate_after_entry_10=("shot_within_10s", "mean"),
        xg_within_5s=("xg_within_5s", "sum"),
        xg_within_10s=("xg_within_10s", "sum"),
        avg_time_to_first_shot_s=("first_shot_time_delta_s", "mean"),
        avg_sequence_length=("sequence_length_events", "mean"),
    )
    out["xg_per_entry"] = out["xg_within_10s"] / out["entries"].replace(0, float("nan"))
    out["team_abbr"] = out["team_abbr"].fillna("").astype(str).str.strip().str.upper()
    out["team_full"] = out["team_abbr"].map(team_full_name)
    return out


KEY_INSIGHTS_MIN_ENTRIES = 50


def _key_insights_player_floor(entries: pd.DataFrame, *, min_entries: int) -> pd.DataFrame:
    """League-wide player–team aggregates for Key insights (no team / player / entry-type filter)."""
    e = _entries_scope_player_leaderboard(entries, team="All", entry_type="All")
    p = _agg_players_from_entries(e)
    if p.empty:
        return p
    return p[p["entries"] >= int(min_entries)].copy()


def _key_insights_name_players_slice(p: pd.DataFrame) -> pd.DataFrame:
    """Resolve API names only for the rows passed in (e.g. top-10 slices)."""
    if p.empty:
        return p
    out = p.copy()
    out["Player"] = out["player_id"].astype(int).map(fetch_player_name)
    return out


def _key_insights_player_display(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    return pd.DataFrame(
        {
            "Player": df["Player"],
            "Team": df["team_full"],
            "Entries": df["entries"],
            "Shot Quality / entry (10s)": df["xg_per_entry"].round(4),
            "Shot within 10s (%)": (df["shot_rate_after_entry_10"] * 100.0).round(1),
            "Avg time to 1st shot (s)": df["avg_time_to_first_shot_s"].round(2),
        }
    )


def _key_insights_team_display(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    return pd.DataFrame(
        {
            "Team": df["team_full"],
            "Abbr": df["team_abbr"],
            "Entries": df["entries"],
            "Shot Quality / entry (10s)": df["xg_per_entry"].round(4),
            "Shot within 10s (%)": (df["shot_rate_after_entry_10"] * 100.0).round(1),
            "Avg time to 1st shot (s)": df["avg_time_to_first_shot_s"].round(2),
        }
    )


def _ki_checklist_top10_sq_players_block(p_ki_base: pd.DataFrame) -> str:
    """Numbered markdown lines for top 10 player–team rows by Shot Quality / entry (10s); matches §6 Table 1."""
    if p_ki_base.empty:
        return f"*No player–team rows meet the ≥{KEY_INSIGHTS_MIN_ENTRIES} entry floor for this slice.*"
    top = p_ki_base.dropna(subset=["xg_per_entry"]).sort_values("xg_per_entry", ascending=False).head(10)
    top = _key_insights_name_players_slice(top)
    if top.empty:
        return "*No rows with Shot Quality / entry available.*"
    lines: list[str] = []
    for _, row in top.iterrows():
        pl = str(row.get("Player", "") or "").strip()
        if not pl:
            pid = row.get("player_id")
            pl = f"player {int(pid)}" if pd.notna(pid) else "?"
        tf = str(row.get("team_full", "") or "").strip()
        ab = str(row.get("team_abbr", "") or "").strip()
        team = tf or ab
        cell = f"**{pl}** ({team})" if team else f"**{pl}**"
        lines.append(cell)
    return "\n".join(f"    {i}. {ln}" for i, ln in enumerate(lines, start=1))


def _ki_checklist_top10_sq_teams_block(teams_agg: pd.DataFrame) -> str:
    """Numbered markdown lines for top 10 teams by Shot Quality / entry (10s); matches §7 first leaderboard."""
    if teams_agg.empty:
        return "*No team aggregates in this slice.*"
    t = teams_agg[teams_agg["entries"] >= KEY_INSIGHTS_MIN_ENTRIES].copy()
    if t.empty:
        return f"*No teams meet the ≥{KEY_INSIGHTS_MIN_ENTRIES} entry floor for this slice.*"
    top = t.dropna(subset=["xg_per_entry"]).sort_values("xg_per_entry", ascending=False).head(10)
    if top.empty:
        return "*No teams with Shot Quality / entry available.*"
    lines: list[str] = []
    for _, row in top.iterrows():
        tf = str(row.get("team_full", "") or "").strip()
        ab = str(row.get("team_abbr", "") or "").strip()
        name = tf or ab or "?"
        lines.append(f"**{name}**")
    return "\n".join(f"    {i}. {ln}" for i, ln in enumerate(lines, start=1))


def _ki_str(x: float | int, *, nd: int = 2) -> str:
    if isinstance(x, float) and x != x:
        return "n/a"
    if isinstance(x, int):
        return f"{x:,}"
    return f"{x:.{nd}f}"


def _ki_corr_str(x: float) -> str:
    if isinstance(x, float) and x != x:
        return "n/a"
    return f"{x:+.3f}"


def _ki_corr_blurb_tempo_xg(rho: float) -> str:
    """Interpret Pearson ρ between time-to-first-shot and Shot Quality (higher time = slower)."""
    if isinstance(rho, float) and rho != rho:
        return (
            "Linear correlation is **not available**—not enough timed first shots to stabilize an entry-level link "
            "between wait time and Shot Quality in the **10-second** window."
        )
    if rho < -0.06:
        return (
            f"**Measured answer:** among entries where the first shot has a time stamp, Pearson **ρ = {rho:+.3f}** "
            "between seconds to first shot and Shot Quality accumulated in the **10-second** window. "
            "Faster shots after zone entries tend to be associated with higher-quality chances for the last 2 regular seasons. "
            "Across both entry-level plays and player aggregates, shorter time to first shot correlates with greater "
            "shot quality generated within 10 seconds."
        )
    if rho > 0.06:
        return (
            f"**Measured answer:** among entries where the first shot has a time stamp, Pearson **ρ = {rho:+.3f}** "
            "between seconds to first shot and Shot Quality in the **10-second** window. A **positive** value means "
            "**longer** waits before the first try tend to pair with **larger** Shot Quality totals here."
        )
    return (
        f"**Measured answer:** among entries where the first shot has a time stamp, Pearson **ρ = {rho:+.3f}** "
        "between wait time and Shot Quality in the **10-second** window. That is only a **weak** linear link—tempo and "
        "danger are largely **unrelated** at this grain in this slice."
    )


def _ki_corr_blurb_player_tempo_xg(rho: float) -> str:
    """Player–team grain: avg time to first shot vs Shot Quality / entry (same floor as leaderboards)."""
    if isinstance(rho, float) and rho != rho:
        return (
            f"**Player–team view:** with **≥{KEY_INSIGHTS_MIN_ENTRIES}** credited entries per **player–team** row, "
            "Pearson correlation between **average time to first shot** and **Shot Quality per entry** is **not available** "
            "(too few rows to stabilize)."
        )
    return (
        f"**Player–team view:** among **player–team** rows with **≥{KEY_INSIGHTS_MIN_ENTRIES}** entries each, Pearson "
        f"correlation between **average time to first shot** and **Shot Quality per entry** is **{_ki_corr_str(rho)}**."
    )


def _ki_checklist_faster_better_line(rho_e: float, rho_p: float) -> str:
    """Key insights checklist bullet for tempo vs Shot Quality (entry vs player–team ρ)."""
    return (
        f"- **Faster = better?** Entry-level ρ **{_ki_corr_str(rho_e)}**; player–team ρ **{_ki_corr_str(rho_p)}**. "
        "Faster shots after zone entries are associated with higher-quality chances, with a modest negative "
        "relationship observed at both the entry and player level.  "
    )


def _key_insights_summary(
    entries: pd.DataFrame, teams_agg: pd.DataFrame, p_floor: pd.DataFrame
) -> dict[str, float | int]:
    """League-wide numbers for Key insights (same `entries` slice as sidebar Season)."""
    out: dict[str, float | int] = {}
    n = int(len(entries))
    out["n_entries"] = n
    if n == 0:
        return out
    out["pct_5"] = float(entries["shot_within_5s"].mean() * 100.0)
    out["pct_10"] = float(entries["shot_within_10s"].mean() * 100.0)
    out["pct_extra_5_to_10"] = float(out["pct_10"]) - float(out["pct_5"])
    fs = entries["first_shot_time_delta_s"]
    n_fs = int(fs.notna().sum())
    out["n_first_shot_known"] = n_fs
    out["n_no_first_shot"] = n - n_fs
    if n_fs > 0:
        fs_v = fs.dropna()
        out["mean_first_shot_s"] = float(fs_v.mean())
        out["median_first_shot_s"] = float(fs_v.median())
    else:
        out["mean_first_shot_s"] = float("nan")
        out["median_first_shot_s"] = float("nan")
    sq = entries["sequence_length_events"]
    if sq.notna().any():
        out["mean_seq_len"] = float(sq.dropna().mean())
    else:
        out["mean_seq_len"] = float("nan")
    out["mean_xg10_sum_per_entry"] = float(entries["xg_within_10s"].mean())
    out["mean_xg5_sum_per_entry"] = float(entries["xg_within_5s"].mean())
    out["total_xg10"] = float(entries["xg_within_10s"].sum())
    m = fs.notna()
    if int(m.sum()) > 25:
        sub = entries.loc[m, ["first_shot_time_delta_s", "xg_within_10s"]]
        c = float(sub["first_shot_time_delta_s"].corr(sub["xg_within_10s"]))
        out["corr_entry_time_xg"] = c if c == c else float("nan")
    else:
        out["corr_entry_time_xg"] = float("nan")
    pp = p_floor.dropna(subset=["avg_time_to_first_shot_s", "xg_per_entry"])
    if len(pp) > 15:
        c2 = float(pp["avg_time_to_first_shot_s"].corr(pp["xg_per_entry"]))
        out["corr_player_time_xg"] = c2 if c2 == c2 else float("nan")
    else:
        out["corr_player_time_xg"] = float("nan")
    tt = teams_agg[teams_agg["entries"] >= KEY_INSIGHTS_MIN_ENTRIES].copy()
    if len(tt) > 6:
        c3 = float(tt["entries"].astype(float).corr(tt["xg_per_entry"]))
        c4 = float(tt["entries"].astype(float).corr(tt["shot_rate_after_entry_10"]))
        out["corr_team_volume_xg"] = c3 if c3 == c3 else float("nan")
        out["corr_team_volume_shot10"] = c4 if c4 == c4 else float("nan")
    else:
        out["corr_team_volume_xg"] = float("nan")
        out["corr_team_volume_shot10"] = float("nan")
    pv = p_floor.copy()
    if len(pv) > 15:
        c5 = float(pv["entries"].astype(float).corr(pv["xg_per_entry"]))
        c6 = float(pv["entries"].astype(float).corr(pv["shot_rate_after_entry_10"]))
        out["corr_player_volume_xg"] = c5 if c5 == c5 else float("nan")
        out["corr_player_volume_shot10"] = c6 if c6 == c6 else float("nan")
    else:
        out["corr_player_volume_xg"] = float("nan")
        out["corr_player_volume_shot10"] = float("nan")
    return out


def _key_insights_entry_type_table(entries: pd.DataFrame) -> pd.DataFrame:
    if entries.empty:
        return pd.DataFrame()
    rows: list[dict[str, object]] = []
    for et, grp in entries.groupby("entry_type", dropna=False):
        m = int(len(grp))
        fs_mean = grp["first_shot_time_delta_s"].mean()
        rows.append(
            {
                "Entry type (UI)": ENTRY_TYPE_UI_LABELS.get(str(et), str(et)),
                "Entries": m,
                "Shot within 5s (%)": round(100.0 * float(grp["shot_within_5s"].mean()), 2),
                "Shot within 10s (%)": round(100.0 * float(grp["shot_within_10s"].mean()), 2),
                "Mean Shot Quality / entry (10s)": round(float(grp["xg_within_10s"].sum()) / max(m, 1), 4),
                "Mean time to 1st shot (s)": round(float(fs_mean), 2) if pd.notna(fs_mean) else None,
            }
        )
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    return df.sort_values("Entries", ascending=False)


def _player_peer_league_from_entries(entries_subset: pd.DataFrame) -> pd.DataFrame:
    """One row per player_id (all teams combined) for league-wide Overview ranks."""
    e = entries_subset[entries_subset["player_id"].notna()].copy()
    if e.empty:
        return pd.DataFrame(
            columns=[
                "player_id",
                "entries",
                "shot_rate_after_entry_5",
                "shot_rate_after_entry_10",
                "xg_within_10s",
                "avg_time_to_first_shot_s",
            ]
        )
    return e.groupby("player_id", as_index=False).agg(
        entries=("game_id", "count"),
        shot_rate_after_entry_5=("shot_within_5s", "mean"),
        shot_rate_after_entry_10=("shot_within_10s", "mean"),
        xg_within_10s=("xg_within_10s", "sum"),
        avg_time_to_first_shot_s=("first_shot_time_delta_s", "mean"),
    )


def _rank_profile_for_row(df: pd.DataFrame, row_mask: pd.Series) -> dict[str, tuple[int, int]]:
    """
    For one focal row in df, return 1-based ranks (ties: pandas 'min') vs all rows in df.

    Higher is better for entries, shot rates, and Shot Quality total; lower is better for avg time to first shot.
    Skips avg-time rank when the focal value is NaN.
    """
    t = df.reset_index(drop=True)
    m = row_mask.reset_index(drop=True).fillna(False).astype(bool)
    out: dict[str, tuple[int, int]] = {}
    if t.empty or not bool(m.any()):
        return out
    n = len(t)
    specs: list[tuple[str, bool]] = [
        ("entries", True),
        ("shot_rate_after_entry_5", True),
        ("shot_rate_after_entry_10", True),
        ("xg_within_10s", True),
        ("avg_time_to_first_shot_s", False),
    ]
    for col, higher in specs:
        if col not in t.columns:
            continue
        focal = t.loc[m, col]
        if focal.empty:
            continue
        focal_val = focal.iloc[0]
        if col == "avg_time_to_first_shot_s" and focal_val != focal_val:
            continue
        s = pd.to_numeric(t[col], errors="coerce")
        if higher:
            rk = s.rank(ascending=False, method="min", na_option="bottom")
        else:
            rk = s.rank(ascending=True, method="min", na_option="bottom")
        r = float(rk.loc[m].iloc[0])
        if r != r:
            continue
        out[col] = (int(r), n)
    return out


# Labels for the under-metric rank row when Season is All (first year spelled out, second shortened).
OVERVIEW_SEASON_RANK_CAPTION_TAGS: tuple[str, ...] = ("2024–25", "25–26")
# Full names for tooltip / help text.
OVERVIEW_SEASON_RANK_LABEL_LONG: tuple[str, ...] = ("2024–25", "2025–26")


def _overview_rank_suffix_and_help(
    col_key: str,
    *,
    season_label: str,
    team: str,
    rk_team: Optional[dict[str, tuple[int, int]]],
    rk_player: Optional[dict[str, tuple[int, int]]],
    rk_team_by_season: Optional[list[Optional[dict[str, tuple[int, int]]]]] = None,
    rk_player_by_season: Optional[list[Optional[dict[str, tuple[int, int]]]]] = None,
) -> tuple[str, Optional[str], str]:
    """
    Return (label_suffix, optional_help, rank_caption_below_metric).

    Ranks never go on the metric `label=` (Streamlit truncates long titles). The caption row starts with **Ranks:**.
    If a **player** is selected, only **player rank** is shown; with **Player → All** and a team picked, **team rank** only.
    With a team filter, player lines use **player rank on team:** before the fraction.
    """
    _player_rank_label = "player rank on team:" if str(team).strip() != "All" else "player rank:"

    if season_label == "All" and rk_team_by_season is not None and rk_player_by_season is not None:
        year_parts_short: list[str] = []
        year_parts_long: list[str] = []
        for i, (ycap, yl) in enumerate(zip(OVERVIEW_SEASON_RANK_CAPTION_TAGS, OVERVIEW_SEASON_RANK_LABEL_LONG)):
            t_d = rk_team_by_season[i] if i < len(rk_team_by_season) else None
            p_d = rk_player_by_season[i] if i < len(rk_player_by_season) else None
            has_t = t_d is not None and col_key in t_d
            has_p = p_d is not None and col_key in p_d
            if not has_t and not has_p:
                continue
            if has_p:
                rp, np_ = p_d[col_key]
                year_parts_short.append(f"{ycap}: {_player_rank_label} {rp}/{np_}")
                year_parts_long.append(f"{yl}: {_player_rank_label} {rp}/{np_}")
            elif has_t:
                rt, nt = t_d[col_key]
                year_parts_short.append(f"{ycap}: team rank {rt}/{nt}")
                year_parts_long.append(f"{yl}: team rank {rt}/{nt}")
        if year_parts_short:
            help_txt = "Season All: ranks within each regular season (after Entry type). " + " · ".join(year_parts_long)
            caption = "Ranks: " + " · ".join(year_parts_short)
            return "", help_txt, caption
        return "", None, ""

    ht = rk_team is not None and col_key in rk_team
    hp = rk_player is not None and col_key in rk_player
    if hp:
        rp, n_pl = rk_player[col_key]
        return "", None, f"Ranks: {_player_rank_label} {rp}/{n_pl}"
    if ht:
        rt, nt = rk_team[col_key]
        return "", None, f"Ranks: team rank {rt}/{nt}"
    return "", None, ""


def _team_format(v: str) -> str:
    return "All teams" if v == "All" else team_select_label(v)


def _reset_player_filter() -> None:
    st.session_state.flt_player_label = "All"
    st.session_state.flt_player_id_keep = None


def main() -> None:
    st.set_page_config(page_title="Zone Entries and Shot Generation in the NHL", layout="wide")
    st.title("Zone Entries and Shot Generation in the NHL")
    st.caption("Sequence-based offensive zone entry research — 2024–25 and 2025–26 NHL regular seasons (public play-by-play).")

    try:
        db_path = str(_ensure_sqlite_database())
    except Exception as ex:  # noqa: BLE001
        st.error(f"Could not prepare the SQLite database: {ex}")
        st.stop()

    if not Path(db_path).exists() or Path(db_path).stat().st_size < 4096:
        st.error(
            f"Database not found at `{db_path}`. **Local:** from the repo root, run `python src/ingest.py`, "
            "`python src/clean.py`, `python src/sequences.py`, and `python src/aggregate.py` (see README). "
            "**Streamlit Cloud:** add secret `SQLITE_DOWNLOAD_URL` with an HTTPS link to `nhl_zone_entries.sqlite3` "
            "(e.g. a GitHub Release asset), or include the file in the deployment environment."
        )
        st.stop()

    try:
        entries_all, _, _ = load_frames(db_path)
    except Exception as e:  # noqa: BLE001
        st.error(f"Failed reading SQLite: {e}")
        st.stop()

    if entries_all.empty:
        st.warning("No rows in `entry_outcomes`. Build the database with the pipeline scripts.")
        st.stop()

    for _k, _v in (
        ("flt_team", "All"),
        ("flt_entry_type", "All"),
        ("flt_player_label", "All"),
        ("flt_min_entries", 50),
        ("flt_shot_window", "10s (default)"),
        ("flt_season", "All"),
        ("flt_leaderboard_sort", LEADERBOARD_SORT_LABELS[0]),
        ("flt_team_leaderboard_sort", LEADERBOARD_SORT_LABELS[0]),
    ):
        if _k not in st.session_state:
            st.session_state[_k] = _v

    st.selectbox(
        "Season",
        ["All", "2024–25", "2025–26"],
        key="flt_season",
        help=(
            "Regular-season league years in the database. Team and player pickers rebuild from `entry_outcomes` for "
            "this choice. Your **Player** selection is kept when that skater still appears in the new list; otherwise "
            "it falls back to **All**."
        ),
    )

    season_label = str(st.session_state.flt_season)
    if season_label == "2024–25":
        entries = entries_all[entries_all["season"] == int(SEASON_IDS[0])].copy()
    elif season_label == "2025–26":
        entries = entries_all[entries_all["season"] == int(SEASON_IDS[1])].copy()
    else:
        entries = entries_all.copy()

    teams = _agg_teams_from_entries(entries)

    if entries.empty:
        st.warning("No entry rows for the selected season filter. Choose **All** or rebuild the database.")
        st.stop()

    team_abbrs = sorted(entries["team_abbr"].dropna().astype(str).unique().tolist())
    team_values = ["All"] + team_abbrs
    entry_type_options = ["All"] + sorted(entries["entry_type"].dropna().unique().tolist())

    sections = [
        "About",
        "Overview",
        "Player Entry Explorer",
        "Team Entry Explorer",
        "Sequence Outcomes",
        "Key insights",
    ]
    view = st.radio("Section", sections, horizontal=True, key="app_section")

    if view not in ("About", "Key insights"):
        st.divider()

    if view in ("Overview", "Sequence Outcomes"):
        st.caption("**Filters on this page:** team, entry type, and player apply to entry-level rows below.")
        c1, c2, c3 = st.columns(3)
        with c1:
            st.selectbox(
                "Team",
                team_values,
                format_func=_team_format,
                key="flt_team",
                on_change=_reset_player_filter,
            )
        with c2:
            st.selectbox(
                "Entry type",
                entry_type_options,
                key="flt_entry_type",
                format_func=_entry_type_ui_label,
            )
        with c3:
            _team = str(st.session_state.flt_team)
            _pl, _ = build_player_options_from_entries(entries, None if _team == "All" else _team)
            st.selectbox(
                "Player",
                _pl,
                key="flt_player_label",
                help="League-wide: **Name (TEAM)**. With a team selected: names for that team only.",
            )
    elif view == "Player Entry Explorer":
        st.caption(
            "The leaderboard and the two scatter plots only list player–team pairs with your choice number of entries "
            "in that scope. **Player** does not change the leaderboard—it only narrows the **entry map** when you pick a "
            "skater—so **no column** (including **Avg time to first shot** and **sequence length**) updates when you "
            "switch players. Those two still describe **that row's club's** first qualifying shot after **that row's** "
            "credited entries (same team-side definition as Team Entry Explorer), not the opponent's timing. The Player "
            "list can still show names below the cutoff so you can open the map for low-volume players."
        )
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.selectbox(
                "Team",
                team_values,
                format_func=_team_format,
                key="flt_team",
                on_change=_reset_player_filter,
            )
        with c2:
            st.slider("Minimum entries (leaderboard)", 1, 500, key="flt_min_entries")
        with c3:
            st.selectbox(
                "Entry type",
                entry_type_options,
                key="flt_entry_type",
                format_func=_entry_type_ui_label,
            )
        with c4:
            _team = str(st.session_state.flt_team)
            _pl, _ = build_player_options_from_entries(entries, None if _team == "All" else _team)
            st.selectbox("Player (for entry map)", _pl, key="flt_player_label")
    elif view == "Team Entry Explorer":
        st.caption(
            "**Entry type** scopes the **leaderboard**, charts, and **league entry-location heatmap** to that bucket "
            "(**Neutral Zone Entries**, **Untracked Entries**, **Other zone paths → O**, or **All**). **Team** and "
            "**Minimum entries** are not on this tab—every franchise with data in the slice appears. "
            "**Shot-quality bar window** only switches 5s vs 10s totals on the bar chart."
        )
        st.selectbox(
            "Entry type",
            entry_type_options,
            key="flt_entry_type",
            format_func=_entry_type_ui_label,
        )

    if view not in ("About", "Key insights"):
        st.divider()

    team = str(st.session_state.flt_team)
    entry_type = str(st.session_state.flt_entry_type)
    min_entries = int(st.session_state.flt_min_entries)
    shot_window = str(st.session_state.flt_shot_window)
    player_labels, player_ids_for_labels = build_player_options_from_entries(entries, None if team == "All" else team)
    _pick = str(st.session_state.get("flt_player_label", "All"))
    if _pick not in player_labels:
        keep_id = st.session_state.get("flt_player_id_keep")
        if keep_id is not None:
            for lab, pid in zip(player_labels, player_ids_for_labels):
                if pid is not None and int(pid) == int(keep_id):
                    st.session_state.flt_player_label = lab
                    _pick = lab
                    break
    if _pick not in player_labels:
        _pick = "All"
        st.session_state.flt_player_label = "All"
        st.session_state.flt_player_id_keep = None
    try:
        _pix = player_labels.index(_pick)
        selected_player_id = player_ids_for_labels[_pix]
    except (ValueError, IndexError):
        selected_player_id = None

    if selected_player_id is not None:
        st.session_state.flt_player_id_keep = int(selected_player_id)
    else:
        st.session_state.flt_player_id_keep = None

    filtered = _filter_entries(entries, team=team, player_id=selected_player_id, entry_type=entry_type)
    fcounts = _filter_counts(entries, team=team, player_id=selected_player_id, entry_type=entry_type)

    if view == "Sequence Outcomes":
        with st.expander("Filter debug (row counts)", expanded=False):
            st.markdown(
                f"- **Season:** {season_label}\n"
                f"- **`team_abbr`:** `{team}`\n"
                f"- **entry_outcomes rows (total):** {fcounts['entries_total']:,}\n"
                f"- **After team:** {fcounts['after_team_abbr']:,}\n"
                f"- **After entry type** ({_entry_type_ui_label(entry_type)}): {fcounts['after_entry_type']:,}\n"
                f"- **After player:** {fcounts['after_player_id']:,}\n"
                f"- **Final filtered rows:** {len(filtered):,}\n"
            )
            if team != "All" and fcounts["after_team_abbr"] == 0:
                known = sorted(entries["team_abbr"].dropna().unique().tolist())[:40]
                st.warning(f"No rows for team `{team}`. Sample abbrev in data: `{known}`.")

    shot5 = float(filtered["shot_within_5s"].mean()) if len(filtered) else 0.0
    shot10 = float(filtered["shot_within_10s"].mean()) if len(filtered) else 0.0
    total_xg10 = float(filtered["xg_within_10s"].sum()) if len(filtered) else 0.0
    total_xg5 = float(filtered["xg_within_5s"].sum()) if len(filtered) else 0.0
    avg_dt = float(filtered["first_shot_time_delta_s"].mean()) if len(filtered) else float("nan")

    if view == "About":
        st.markdown(
            """
Designed to explore how teams generate offense off zone entries and identify patterns that lead to higher-quality scoring chances.

### 🧊 About this app

This app is a lightweight research tool for analyzing how offensive-zone entries translate into immediate shot generation using NHL play-by-play data.

The goal is to evaluate whether certain entry patterns—such as speed of attack or entry type—lead to better offensive outcomes, measured by time to first shot and shot quality.

### 🎯 Key idea

Rather than focusing on total shots or goals, this project studies the sequence immediately after entering the offensive zone to understand how teams create scoring chances.

### 📊 What you’re seeing

Each “entry” represents a team gaining possession in the offensive zone. The app tracks what happens next:

- Whether a shot occurs within 5 or 10 seconds
- How long it takes to generate a shot
- The quality of those shots using a distance-based **Shot Quality Index**

These metrics help separate:

- Fast but low-quality offense
- vs slower but more dangerous scoring chances

### 📦 Data & scope

- **Source:** NHL public play-by-play API
- **Seasons:** 2024–25 and 2025–26 regular seasons
- **Events include:** shots on goal, goals, and missed shots

### ⚙️ Methodology

**Entry detection (rule-based)**

An offensive-zone entry is recorded when:

- A team transitions into the offensive zone
- The previous zone was neutral or defensive
- The team was not already in sustained offensive possession
- The event is not a stoppage (faceoff, whistle, etc.)

**Sequence tracking**

After each entry, the model tracks:

- Time until the first shot (if any)
- Whether a shot occurs within **5** or **10 game-clock seconds** after the entry (wall-clock style seconds from the NHL period clocks, not “real life” stopwatch time across stoppages)
- **All qualifying shot attempts** for the team that entered — **shots on goal, goals, and missed shots** from the official feed — whose time stamp falls in the same **5s** and **10s** post-entry windows (these drive the shot counts, “shot within 10 seconds” style rates, and Shot Quality totals in the app)
- **Shot Quality Index** — each qualifying shot gets a **simple danger score** from how far it was from the **net that team is shooting on** (closer usually means a higher score). We **add up** those scores only for shots that happen in the **first 5 seconds** or **first 10 seconds** after the entry, depending on which window you are looking at. In the app we call that total **Shot Quality Index**.

**Shot Quality Index** *(AKA xG proxy)*

- The index is estimated using that **distance-to-attacked-net** construction on shot coordinates
- This is not a full league-calibrated expected-goals model
- It provides a consistent way to compare chance quality across entries

### ⚠️ Assumptions & limitations

- No tracking data → entries are inferred from events (AKA inferred entries), not directly observed
- Entry types are approximations (based on zone transitions)
- The Shot Quality Index is simplified (distance-based, not a full model)
- Context such as rush vs. set play is only partially captured

### 🧠 Key takeaway

Faster shots after zone entries are not automatically better as this tool just helps explore the tradeoff between speed and shot quality.

### 💡 Why this app is valuable

- **Public data, serious questions** — studies what happens **right after zone entries** using only NHL play-by-play, so you can reason about offense without a tracking contract.  
- **Speed and danger are split** — separates **how quickly** shots arrive (5s / 10s / time-to-first-shot) from **Shot Quality Index** on those tries, so “fast” is not mistaken for “good” by default.  
- **Transparent rules** — entry detection, windows, and the index are documented and reproducible, which makes the output easier to **trust, critique, and improve** than a black-box feed.  
- **From events to tables to charts** — end-to-end pipeline (ingestion, SQL feature work, aggregates, Streamlit) in one repo: good for **learning**, **demos**, or **ops-style conversations** where provenance matters.  
- **Season- and team-aware views** — filter by league year and club so trades and roster churn do not blur **who did what** when you zoom in on a skater or team.
            """.strip()
        )

    elif view == "Key insights":
        st.subheader("Key insights")
        p_ki_base = _key_insights_player_floor(entries, min_entries=KEY_INSIGHTS_MIN_ENTRIES)
        ki_stats = _key_insights_summary(entries, teams, p_ki_base)
        ki_entry_type_df = _key_insights_entry_type_table(entries)
        _n = int(ki_stats.get("n_entries", 0))
        if _n == 0:
            st.warning("No attributed entry rows in this season slice—nothing to summarize.")
        else:
            _rho_e = float(ki_stats["corr_entry_time_xg"])
            _rho_p = float(ki_stats["corr_player_time_xg"])
            _rho_tv = float(ki_stats["corr_team_volume_xg"])
            _rho_ts = float(ki_stats["corr_team_volume_shot10"])
            _rho_pv = float(ki_stats["corr_player_volume_xg"])
            _rho_ps = float(ki_stats["corr_player_volume_shot10"])
            st.markdown(
                f"""
This tab answers the research questions with numbers from the loaded database for the season(s) you select.

### 🧠 The core idea

> **How do offensive-zone entries translate into shot generation, and what patterns lead to better scoring chances?**

**League slice you are looking at:** **{_ki_str(_n)}** inferred offensive-zone entry rows for this season choice.

---

### ⚡ 1. How often do zone entries lead to immediate offense?

**Measured answer:** among those **{_ki_str(_n)}** entries, **{_ki_str(float(ki_stats["pct_5"]), nd=2)}%** record a same-team **shot on goal, goal, or missed shot** within **5** game-clock seconds, and **{_ki_str(float(ki_stats["pct_10"]), nd=2)}%** within **10** seconds. The **extra** conversion you pick up between five and ten seconds is **{_ki_str(float(ki_stats["pct_extra_5_to_10"]), nd=2)} percentage points** ({_ki_str(float(ki_stats["pct_10"]), nd=2)} − {_ki_str(float(ki_stats["pct_5"]), nd=2)}).

So: **quick-strike share is modest on purpose**—most entries still end without a shot try inside ten seconds in this feed—but the **5s vs 10s gap** tells you how much of the offense arrives in the “late first window” band.

---

### ⏱️ 2. How long does it take to generate a shot after entering the zone?

**Measured answer:** **{_ki_str(int(ki_stats["n_first_shot_known"]))}** / **{_ki_str(_n)}** entries (**{_ki_str(100.0 * float(ki_stats["n_first_shot_known"]) / float(_n), nd=1)}%**) have a **timed** first same-team shot in the feed. Conditional on that, the **mean** time to first shot is **{_ki_str(float(ki_stats["mean_first_shot_s"]), nd=2)} s** and the **median** is **{_ki_str(float(ki_stats["median_first_shot_s"]), nd=2)} s**. The remaining **{_ki_str(int(ki_stats["n_no_first_shot"]))}** rows have **no** qualifying first shot within the modeled sequence (or no usable timestamp), so they do not enter that mean.

**How busy is the play before the first shot?** Where we can measure it, the average stretch from zone entry to first shot contains **{_ki_str(float(ki_stats["mean_seq_len"]), nd=2)}** separate **play-by-play events** logged between those two moments. That is a **count of things that happened in the feed**, not a duration: it does **not** tell you how many **seconds** of game clock elapsed, and a few seconds of real time can still include many discrete events.

---

### 🔄 3. Do faster shots lead to better chances?

{_ki_corr_blurb_tempo_xg(_rho_e)}

{_ki_corr_blurb_player_tempo_xg(_rho_p)}

These correlations are **descriptive**, not causal—but they answer “does faster line up with more danger *here*?” at the **entry** row grain and the **player–team** aggregate without hand-waving.

---

### 🎯 4. What is the average quality of chances generated from entries?

**Measured answer:** mean **Shot Quality Index** accumulated in the **5s** window is **{_ki_str(float(ki_stats["mean_xg5_sum_per_entry"]), nd=4)}** index points **per entry row** (sum of per-shot contributions / entry). In the **10s** window it is **{_ki_str(float(ki_stats["mean_xg10_sum_per_entry"]), nd=4)}** per entry, for **{float(ki_stats["total_xg10"]):,.0f}** total index points summed over **{_ki_str(_n)}** entries.

This index is a simple distance-based proxy rather than a calibrated xG model, but these values still represent the actual average scoring chance quality generated per entry in this dataset.

---

### 📊 5. Do more entries actually lead to better offense?

**Measured answer (team rows, ≥{KEY_INSIGHTS_MIN_ENTRIES} entries each):** Pearson correlation between **team entry volume** and **Shot Quality / entry** is **{_ki_corr_str(_rho_tv)}**; between volume and **Shot within 10s rate** it is **{_ki_corr_str(_rho_ts)}**.

**Player–team rows (same ≥{KEY_INSIGHTS_MIN_ENTRIES} floor):** volume vs **Shot Quality / entry** **{_ki_corr_str(_rho_pv)}**; volume vs **10s shot rate** **{_ki_corr_str(_rho_ps)}**.

So in this slice, “more entries ⇒ better conversion / better index” only holds when correlations are meaningfully positive (ρ ≳ +0.2). Values near 0 (|ρ| < 0.1) indicate little to no relationship, meaning entry volume and efficiency are largely independent—exactly what the scatter plots illustrate.
                """.strip()
            )

            st.markdown(
                f"""
### 👤 6. Which players create the most effective offense off entries?

**Direct answer from the loaded data:** the tables list the **actual top 10 player–team rows** for **Season → {season_label}**, **all teams**, **all entry types**, with **≥{KEY_INSIGHTS_MIN_ENTRIES}** credited entries (same floor as the default player leaderboard). “Most effective” is **not one name**—the app splits **efficiency**, **quick-strike share**, and **clock tempo**, and those leaderboards **diverge on purpose.**

| **If you mean…** | **Metric** |
| --- | --- |
| Most danger *per entry* in the 10s window | **Shot Quality / entry (10s)** |
| Most immediate shot pressure | **Shot within 10s (%)** |
| Fastest first same-team shot on average | **Avg time to 1st shot (s)** — **lower** is faster |

Players at the top of **Table 1** are the most effective at creating dangerous offense from each zone entry. **Table 2** answers “who fires fastest after credited entries?” **Table 3** answers “who gets to a first shot soonest on average (among rows where a first shot exists)?”
                """.strip()
            )

            if p_ki_base.empty:
                st.info("No player–team rows meet the snapshot threshold for this season slice.")
            else:
                st.markdown("##### Top 10 — Shot Quality / entry (10s)")
                st.dataframe(
                    _key_insights_player_display(
                        _key_insights_name_players_slice(
                            p_ki_base.dropna(subset=["xg_per_entry"])
                            .sort_values("xg_per_entry", ascending=False)
                            .head(10)
                        )
                    ),
                    hide_index=True,
                    use_container_width=True,
                )
                st.markdown("##### Top 10 — Shot within 10s (%)")
                st.dataframe(
                    _key_insights_player_display(
                        _key_insights_name_players_slice(
                            p_ki_base.sort_values("shot_rate_after_entry_10", ascending=False).head(10)
                        )
                    ),
                    hide_index=True,
                    use_container_width=True,
                )
                st.markdown("##### Top 10 — Fastest avg time to first shot (s)")
                st.dataframe(
                    _key_insights_player_display(
                        _key_insights_name_players_slice(
                            p_ki_base.dropna(subset=["avg_time_to_first_shot_s"])
                            .sort_values("avg_time_to_first_shot_s", ascending=True)
                            .head(10)
                        )
                    ),
                    hide_index=True,
                    use_container_width=True,
                )
                st.markdown(
                    "**Synthesis:** the skaters who look “best overall” in this framing are usually **high on both Shot Quality / entry *and* Shot within 10s** with a **healthy entry count**—not whoever wins the raw tempo table alone."
                )

            st.markdown(
                f"""
### 🏒 7. Which teams are most effective at generating offense from entries?

**Direct answer from the data:** Depending on the season(s) you select, **≥{KEY_INSIGHTS_MIN_ENTRIES}** team entries, **three leader tables** (efficiency, quick strike, tempo).

**Which club is “best”?** Same logic as players: **Shot Quality / entry** ranks offensive danger *per entry*; **Shot within 10s** ranks how often entries flip into an early shot try; **Avg time to 1st shot** ranks how quickly the first try shows up **when one exists**.
                """.strip()
            )

            t_ki = teams[teams["entries"] >= KEY_INSIGHTS_MIN_ENTRIES].copy()
            if t_ki.empty:
                st.info("No team rows meet the snapshot threshold for this season slice.")
            else:
                st.markdown("##### Top 10 teams — Shot Quality / entry (10s)")
                st.dataframe(
                    _key_insights_team_display(
                        t_ki.dropna(subset=["xg_per_entry"]).sort_values("xg_per_entry", ascending=False).head(10)
                    ),
                    hide_index=True,
                    use_container_width=True,
                )
                st.markdown("##### Top 10 teams — Shot within 10s (%)")
                st.dataframe(
                    _key_insights_team_display(t_ki.sort_values("shot_rate_after_entry_10", ascending=False).head(10)),
                    hide_index=True,
                    use_container_width=True,
                )
                st.markdown("##### Top 10 teams — Fastest avg time to first shot (s)")
                st.dataframe(
                    _key_insights_team_display(
                        t_ki.dropna(subset=["avg_time_to_first_shot_s"])
                        .sort_values("avg_time_to_first_shot_s", ascending=True)
                        .head(10)
                    ),
                    hide_index=True,
                    use_container_width=True,
                )

            st.markdown("### 🔀 8. Do different types of entries lead to different outcomes?")
            if not ki_entry_type_df.empty:
                st.markdown(
                    "**Measured answer:** each row is one entry type bucket in **your** slice; columns are computed the same way as the rest of the app."
                )
                st.dataframe(ki_entry_type_df, hide_index=True, use_container_width=True)
            else:
                st.info("No rows to summarize by entry type.")

            _ki_sq_players_block = _ki_checklist_top10_sq_players_block(p_ki_base)
            _ki_sq_teams_block = _ki_checklist_top10_sq_teams_block(teams)

            st.markdown(
                f"""
**How to read the table:** Compare how often a shot happens within 5 or 10 seconds and the average shot quality for each entry type. There are big differences between Neutral Zone Entries and Untracked Entries and it could be due to real play differences or just noise in how entries are identified. So, use it as a starting point to explore, not a final conclusion.

---

### 🧊 Plain-language checklist (numbers for **Season → {season_label}**)

- **Immediate shots?** **{_ki_str(float(ki_stats["pct_5"]), nd=2)}%** within 5s, **{_ki_str(float(ki_stats["pct_10"]), nd=2)}%** within 10s (**{_ki_str(float(ki_stats["pct_extra_5_to_10"]), nd=2)}** percentage points extra from 5→10).  
- **How fast is the first shot?** Mean **{_ki_str(float(ki_stats["mean_first_shot_s"]), nd=2)} s**, median **{_ki_str(float(ki_stats["median_first_shot_s"]), nd=2)} s** when timed; mean sequence length **{_ki_str(float(ki_stats["mean_seq_len"]), nd=2)}** events.  
{_ki_checklist_faster_better_line(_rho_e, _rho_p)}
- **Average chance quality?** **{_ki_str(float(ki_stats["mean_xg10_sum_per_entry"]), nd=4)}** mean Shot Quality index sum per entry in 10s (**{float(ki_stats['total_xg10']):,.0f}** total index points). As a rule of thumb, values below **0.01** are low, around **0.01–0.02** are moderate, and above **0.02** are relatively high within this build.    
- **Volume = value?** Team-level correlations: entries vs shot quality per entry (**{_ki_corr_str(_rho_tv)}**) and entries vs shot within 10s rate (**{_ki_corr_str(_rho_ts)}**). Player–team correlations: entries vs shot quality per entry (**{_ki_corr_str(_rho_pv)}**) and entries vs shot within 10s rate (**{_ki_corr_str(_rho_ps)}**). Correlations are meaningfully positive (ρ ≳ +0.2). Values near 0 (|ρ| < 0.1) indicate little to no relationship.  
- **Top 10 players by Shot Quality / entry (10s)** (**Season → {season_label}** — same ordering as Table 1):  
{_ki_sq_players_block}  
- **Top 10 teams by Shot Quality / entry (10s)** (**Season → {season_label}** — same ordering as first leaderboard):  
{_ki_sq_teams_block}  

---

### ⚠️ Hard limits (so the answers stay honest)

Entries are **inferred**, not tracked; windows use **game timestamps** (not a stopwatch across TV timeouts); there is **no full game-state model** (score, rush, personnel). The value is **transparent and** not pretending the feed is tracking data.
                """.strip()
            )

    elif view == "Overview":
        st.subheader("Overview")
        if len(filtered) == 0:
            if (
                selected_player_id is not None
                and team != "All"
                and fcounts["after_team_abbr"] > 0
                and fcounts["after_entry_type"] > 0
                and fcounts["after_player_id"] == 0
            ):
                pname = fetch_player_name(int(selected_player_id))
                st.error(
                    "**No entry rows for this team + player combination** (after **Entry type**).\n\n"
                    f"- Rows after **team** (`{team}`): **{fcounts['after_team_abbr']:,}**\n"
                    f"- Rows after **entry type** ({_entry_type_ui_label(entry_type)}): **{fcounts['after_entry_type']:,}**\n"
                    f"- Rows after **player** (**{pname}**): **0**\n\n"
                    "Pick **All** for player, choose another skater, or change **Entry type**."
                )
            elif (
                selected_player_id is not None
                and team == "All"
                and fcounts["after_entry_type"] > 0
                and fcounts["after_player_id"] == 0
            ):
                pname = fetch_player_name(int(selected_player_id))
                st.error(
                    f"**No attributed zone-entry rows for {pname}** in your current slice.\n\n"
                    f"The play-by-play has no credited zone entries for **{pname}** under **{_entry_type_ui_label(entry_type)}** "
                    f"for **{season_label}** — try **Entry type → All**, another skater, or another season."
                )
            else:
                st.error(
                    "**No entry rows match the current filters.**\n\n"
                    f"- Rows after team filter: **{fcounts['after_team_abbr']:,}**\n"
                    f"- Rows after entry-type filter: **{fcounts['after_entry_type']:,}**\n"
                    f"- Rows after player filter: **{fcounts['after_player_id']:,}**\n\n"
                    "Try **Team → All**, set player to **All**, or change **Entry type**."
                )

        rk_team: Optional[dict[str, tuple[int, int]]] = None
        rk_player: Optional[dict[str, tuple[int, int]]] = None
        rk_team_by_season: Optional[list[Optional[dict[str, tuple[int, int]]]]] = None
        rk_player_by_season: Optional[list[Optional[dict[str, tuple[int, int]]]]] = None

        if season_label == "All":
            rk_team_by_season = [None, None]
            rk_player_by_season = [None, None]
            _season_num = pd.to_numeric(entries_all["season"], errors="coerce")
            for i, sid in enumerate(SEASON_IDS):
                e_y = entries_all[_season_num == int(sid)].copy()
                if team != "All":
                    teams_py = _agg_teams_from_entries(
                        _filter_entries(e_y, team="All", player_id=None, entry_type=entry_type)
                    )
                    if not teams_py.empty:
                        tm = teams_py["team_abbr"] == str(team).strip().upper()
                        if tm.any():
                            r_team_y = _rank_profile_for_row(teams_py, tm)
                            if r_team_y:
                                rk_team_by_season[i] = r_team_y
                if selected_player_id is not None:
                    if team == "All":
                        e_peer = _filter_entries(e_y, team="All", player_id=None, entry_type=entry_type)
                        p_peer = _player_peer_league_from_entries(e_peer)
                        pm = p_peer["player_id"] == int(selected_player_id)
                    else:
                        e_peer = _filter_entries(e_y, team=team, player_id=None, entry_type=entry_type)
                        p_peer = _agg_players_from_entries(e_peer[e_peer["player_id"].notna()])
                        pm = p_peer["player_id"] == int(selected_player_id)
                    if not p_peer.empty and pm.any():
                        r_pl_y = _rank_profile_for_row(p_peer, pm)
                        if r_pl_y:
                            rk_player_by_season[i] = r_pl_y
        else:
            teams_peer = _agg_teams_from_entries(
                _filter_entries(entries, team="All", player_id=None, entry_type=entry_type)
            )
            if team != "All" and not teams_peer.empty:
                tm = teams_peer["team_abbr"] == str(team).strip().upper()
                if tm.any():
                    r_team = _rank_profile_for_row(teams_peer, tm)
                    if r_team:
                        rk_team = r_team
            if selected_player_id is not None:
                if team == "All":
                    e_peer = _filter_entries(entries, team="All", player_id=None, entry_type=entry_type)
                    p_peer = _player_peer_league_from_entries(e_peer)
                    pm = p_peer["player_id"] == int(selected_player_id)
                else:
                    e_peer = _filter_entries(entries, team=team, player_id=None, entry_type=entry_type)
                    p_peer = _agg_players_from_entries(e_peer[e_peer["player_id"].notna()])
                    pm = p_peer["player_id"] == int(selected_player_id)
                if not p_peer.empty and pm.any():
                    r_pl = _rank_profile_for_row(p_peer, pm)
                    if r_pl:
                        rk_player = r_pl

        _rk_kw = dict(
            season_label=season_label,
            team=team,
            rk_team=rk_team,
            rk_player=rk_player,
            rk_team_by_season=rk_team_by_season,
            rk_player_by_season=rk_player_by_season,
        )
        _, h_ent, cap_ent = _overview_rank_suffix_and_help("entries", **_rk_kw)
        _, h_5, cap_5 = _overview_rank_suffix_and_help("shot_rate_after_entry_5", **_rk_kw)
        _, h_10, cap_10 = _overview_rank_suffix_and_help("shot_rate_after_entry_10", **_rk_kw)
        _, h_xg, cap_xg = _overview_rank_suffix_and_help("xg_within_10s", **_rk_kw)
        _, h_dt, cap_dt = _overview_rank_suffix_and_help("avg_time_to_first_shot_s", **_rk_kw)

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Inferred entries (filtered)", f"{len(filtered):,}", help=h_ent)
        c2.metric("Shot within 5s (%)", f"{shot5 * 100:.1f}", help=h_5)
        c3.metric("Shot within 10s (%)", f"{shot10 * 100:.1f}", help=h_10)
        c4.metric("Total Shot Quality Index (10s)", f"{total_xg10:.2f}", help=h_xg)
        c5.metric("Avg time to 1st shot (s)", f"{avg_dt:.2f}" if avg_dt == avg_dt else "n/a", help=h_dt)

        if any((cap_ent, cap_5, cap_10, cap_xg, cap_dt)):
            r1, r2, r3, r4, r5 = st.columns(5)
            with r1:
                st.caption(cap_ent if cap_ent else "—")
            with r2:
                st.caption(cap_5 if cap_5 else "—")
            with r3:
                st.caption(cap_10 if cap_10 else "—")
            with r4:
                st.caption(cap_xg if cap_xg else "—")
            with r5:
                st.caption(cap_dt if cap_dt else "—")

        st.info(
            "**Key insight framing:** faster shots are not automatically better shots — compare the "
            "`Sequence Outcomes` charts to see how time-to-shot relates to the simple distance-based Shot Quality Index."
        )

        try:
            st.plotly_chart(visuals.shot_window_rates_bar(filtered), use_container_width=True)
        except Exception as ex:  # noqa: BLE001
            st.error(f"Chart failed: {ex}")
        else:
            st.markdown(
                """
**How to interpret this chart**

- **Baseline:** Each bar is the share of **in-zone entries** in your current filter slice (season, team, entry type, player) that are followed by a same-team shot in that window. With **Team → All** and **Player → All**, treat the pair of bars as a rough league-wide benchmark; when you tighten filters, compare those shares to this baseline to see if a club or skater converts entries into quick shots more or less often than the broader sample.
- **Conversion reality:** Values are often modest on purpose—many entries never produce a shot within 5s or 10s. The chart makes that scarcity visible instead of hiding it behind totals.
- **5s vs 10s gap:** The **10s** bar includes everything the **5s** bar does, plus entries where the first shot lands between five and ten seconds after the entry. The difference in height is the **extra** shot rate you pick up by counting that slightly longer window—useful for thinking about how much extra possession time buys another layer of shot attempts.
                """.strip()
            )

    elif view == "Player Entry Explorer":
        st.subheader("Player Entry Explorer")
        e_scope = _entries_scope_player_leaderboard(entries, team=team, entry_type=entry_type)
        n_scoped = len(e_scope)
        p_full = _agg_players_from_entries(e_scope)
        p_base = p_full[p_full["entries"] >= min_entries].copy()
        p = p_base
        if p.empty:
            st.warning(
                "**No player rows for this view.**\n\n"
                f"- **Minimum entries** (leaderboard): {min_entries}\n"
                f"- **Team filter:** `{team}`\n"
                f"- **Entry type:** {_entry_type_ui_label(entry_type)}\n"
                f"- Attributed entry rows in scope: **{n_scoped:,}**\n"
                f"- Player-team aggregates (before min_entries): **{len(p_full):,}**\n\n"
                "Lower **minimum entries**, choose **Team → All**, set **Entry type → All**, or confirm this slice has attributed skaters."
            )
        else:
            with st.spinner("Resolving player names from NHL API (cached after first load)…"):
                p["player_name"] = p["player_id"].astype(int).map(fetch_player_name)
            st.radio(
                "Sort leaderboard by",
                LEADERBOARD_SORT_LABELS,
                horizontal=True,
                key="flt_leaderboard_sort",
            )
            _sort_label = str(st.session_state.get("flt_leaderboard_sort", LEADERBOARD_SORT_LABELS[0]))
            _sort_map = {lab: (col, asc) for lab, col, asc in LEADERBOARD_SORT_OPTIONS}
            if _sort_label not in _sort_map:
                _sort_label = LEADERBOARD_SORT_LABELS[0]
                st.session_state.flt_leaderboard_sort = _sort_label
            _sort_col, _sort_asc = _sort_map[_sort_label]
            ranked = p.sort_values(_sort_col, ascending=_sort_asc, na_position="last").copy()
            ranked["Rank"] = ranked[_sort_col].rank(
                ascending=_sort_asc, method="min", na_option="bottom"
            ).astype("Int64")
            with st.expander("What each leaderboard column means", expanded=False):
                st.markdown(
                    """
- **Rank** — Position on **Sort leaderboard by** (same metric column). **1** = best for that metric under your filters (ties share a rank; next rank skips). Rows with no value for the sort metric sink to the bottom.
- **Player** — NHL profile name (API, cached). One row per **player–team** in this slice (same skater on two teams appears twice).
- **Team** — Full NHL team name.
- **Entries** — Count of attributed zone-entry rows credited to that skater on that team under your **Season / Team / Entry type** filters.
- **Shot Within 10s (%)** — For this **player–team** row, share of **that skater’s credited entries for that club** where a **shot on goal, goal, or missed shot** by **that same club** appears within **10 game-clock seconds** after the entry (not shots by the defending team).
- **Shot Quality Index (5s)** — Sum of Shot Quality Index scores for qualifying shots in the **first 5 seconds** after each entry (total quick-shot “weight” in that window).
- **Shot Quality Index (10s)** — Same idea for the **10s** post-entry window (includes everything in the 5s window plus shots from 5–10s).
- **Shot Quality per Entry** — **Shot Quality Index (10s)** total ÷ **Entries** (average index per entry).
- **Avg Time to First Shot (s)** — For this **player–team** row, average **game-clock seconds** from each **credited entry** to the **first** **shot on goal, goal, or missed shot** by **that row's club** (the team attacking after its own zone entry). Lower = faster first shot on average. **NaN** when there is no qualifying first shot in the entries that make up this average. **Sidebar Player** does not refilter this table, so changing skaters does not change these values (or any leaderboard column)—only season, team, entry type, and minimum entries rebuild the grid.
- **Avg sequence length (events)** — Same **player–team** sample: average number of **play-by-play events** from each credited entry through **that club's first** qualifying shot afterward. Counts **events**, not seconds; pair with **Avg Time to First Shot (s)** for elapsed time. Same note: **Player** in the sidebar only affects the map, not these cells. Overall, on average, how many plays does it take before a team gets a shot after entering the zone?
                    """.strip()
                )
            leaderboard_display = pd.DataFrame(
                {
                    "Rank": ranked["Rank"],
                    "Player": ranked["player_name"],
                    "Team": ranked["team_full"],
                    "Entries": ranked["entries"],
                    "Shot Within 10s (%)": (ranked["shot_rate_after_entry_10"] * 100.0).round(1),
                    "Shot Quality Index (5s)": ranked["xg_within_5s"].round(2),
                    "Shot Quality Index (10s)": ranked["xg_within_10s"].round(2),
                    "Shot Quality per Entry": ranked["xg_per_entry"].round(4),
                    "Avg Time to First Shot (s)": ranked["avg_time_to_first_shot_s"].round(2),
                    "Avg sequence length (events)": ranked["avg_sequence_length"].round(1),
                }
            )
            st.dataframe(
                leaderboard_display,
                use_container_width=True,
                height=420,
                hide_index=True,
            )
            try:
                st.plotly_chart(
                    visuals.player_xg_per_entry_scatter(p, min_entries=min_entries, top_n=250),
                    use_container_width=True,
                )
            except Exception as ex:  # noqa: BLE001
                st.error(f"Chart failed: {ex}")
            else:
                st.markdown(
                    """
**How to interpret this chart**

**1. Player volume vs Shot Quality per entry**  
- **Horizontal axis:** how many attributed zone entries that **player–team** row has in your current filters (volume).  
- **Vertical axis:** **Shot Quality per entry** — same definition as the leaderboard (total Shot Quality Index in the 10s window divided by entries).  
- **Bubble size:** also scales with volume so dominant skaters stand out.  
- **Color — Shot Within 10s (%):** share of that player’s entries where a same-team shot is recorded within **10 seconds** after the entry; warmer colors mean more “immediate” shot pressure after entries.  
- **Reading the cloud:** the **upper-right** is high volume *and* high quality per entry; **lower-left** is low usage or low index per entry. Compare a skater’s position to the league cloud after changing **Season / Team / Entry type** to see whether they are driving efficient offense off entries or mostly adding volume without index.
                    """.strip()
                )

            try:
                st.plotly_chart(
                    visuals.time_to_shot_vs_xg_per_entry(p, min_entries=min_entries),
                    use_container_width=True,
                )
            except Exception as ex:  # noqa: BLE001
                st.error(f"Chart failed: {ex}")
            else:
                st.markdown(
                    """
**How to interpret this chart**

**2. Tempo vs Shot Quality per entry**  
- **Horizontal axis:** **Avg Time to First Shot (s)** — average game-clock seconds from entry to the first qualifying same-team shot (when one exists); **left** means a faster first shot on average, **right** means more patience before the first shot.  
- **Vertical axis:** **Shot Quality per entry** again, so you can see whether “faster” pairs with better or worse per-entry index.  
- **Color — Entries (volume):** highlights which dots are high-sample skaters (darker) vs. low-sample outliers (lighter); treat pale dots cautiously.  
- **Reading the pattern:** there is **no single “correct” quadrant** — the value is seeing whether your filtered slice clusters toward **fast-but-light** index or **slower-but-heavier** index, and whether that matches how you think that team or role should attack off entries.
                    """.strip()
                )

            if selected_player_id is not None:
                st.caption(f"Selected player: **{fetch_player_name(int(selected_player_id))}**")
                pe = filtered[filtered["player_id"] == int(selected_player_id)].dropna(subset=["entry_x", "entry_y"])
                if len(pe) >= 5:
                    try:
                        _fig_map = px.scatter(pe, x="entry_x", y="entry_y", opacity=0.35)
                        _fig_map.update_xaxes(title_text="Entry x (NHL rink coords, ft)")
                        _fig_map.update_yaxes(title_text="Entry y (NHL rink coords, ft)")
                        visuals.style_figure(
                            _fig_map,
                            title="Entry location map — credited entries for selected player",
                        )
                        st.plotly_chart(_fig_map, use_container_width=True)
                    except Exception as ex:  # noqa: BLE001
                        st.error(f"Scatter failed: {ex}")
                    else:
                        st.markdown(
                            """
**How to interpret this chart**

**3. Entry location map (selected player)**  
- **What it is:** One dot per **credited zone entry** for the **Player** you picked in this view’s filters (**Season / Team / Entry type** and any other scope). Same data as the table and scatter plots above, shown **spatially** instead of as aggregates.  
- **Horizontal axis (entry x):** NHL **along-ice** coordinate in **feet**. Dots pile up near the **zone boundary / blue-line** region (often toward **±100** on this scale); the **middle** of the axis is closer to **center ice / neutral ice**, where fewer of our inferred entries land—so you often see **two clouds** with a **gap** between them, not a bug in the chart.  
- **Vertical axis (entry y):** NHL **across-ice** coordinate in **feet** (about **±42.5** is boards to boards). **Larger |y|** means entries registered **wider** toward the **boards**; **y near 0** is **middle-lane** traffic.  
- **Reading the pattern:** Look for **favorite lanes** (left vs right wing vs middle), how tight the cloud is after you filter **Team** or **Entry type**, and whether the skater’s shape matches how you think they attack the line. **Opacity** stacks dense areas; a thin scatter usually means **few located events** in the slice, not that the skater rarely enters.
                            """.strip()
                        )
                elif len(pe) > 0:
                    st.info("Fewer than 5 entry locations with coordinates for this player in the filtered sample.")

    elif view == "Team Entry Explorer":
        st.subheader("Team Entry Explorer")
        e_te = entries.copy()
        if entry_type != "All":
            e_te = e_te[e_te["entry_type"] == entry_type]
        teams_te = _agg_teams_from_entries(e_te)
        t = teams_te[teams_te["entries"] >= TEAM_EXPLORER_MIN_ENTRIES].copy()
        if t.empty:
            st.warning(
                "No team aggregates for this **Entry type** slice. Pick **All** or another type, or confirm the "
                "database has rows for the current **Season**."
            )
        else:
            st.success(
                f"**Entry type:** {_entry_type_ui_label(entry_type)} — **{len(e_te):,}** attributed entry rows, "
                f"**{len(t)}** teams on the leaderboard (**Season → {season_label}**)."
            )
            st.radio(
                "Sort leaderboard by",
                LEADERBOARD_SORT_LABELS,
                horizontal=True,
                key="flt_team_leaderboard_sort",
            )
            _tsl = str(st.session_state.get("flt_team_leaderboard_sort", LEADERBOARD_SORT_LABELS[0]))
            _tsort_map = {lab: (col, asc) for lab, col, asc in LEADERBOARD_SORT_OPTIONS}
            if _tsl not in _tsort_map:
                _tsl = LEADERBOARD_SORT_LABELS[0]
                st.session_state.flt_team_leaderboard_sort = _tsl
            _tcol, _tasc = _tsort_map[_tsl]
            ranked_t = t.sort_values(_tcol, ascending=_tasc, na_position="last").copy()
            ranked_t["Rank"] = ranked_t[_tcol].rank(
                ascending=_tasc, method="min", na_option="bottom"
            ).astype("Int64")
            with st.expander("What each leaderboard column means", expanded=False):
                st.markdown(
                    """
- **Rank** — Position on **Sort leaderboard by** for teams in this slice (ties share a rank; next rank skips).
- **Team** — Full club name for that club’s abbreviation in your **Season** slice (one row per franchise).
- **Entries** — Count of inferred zone-entry rows credited to that team after your **Entry type** filter on this tab (**Season** still applies globally).
- **Shot Within 10s (%)** — Share of that club’s entries where a **shot on goal, goal, or missed shot** by **that same club** (the one that entered) is recorded within **10 game-clock seconds** after the entry (not opponent shots).
- **Shot Quality Index (5s)** — Sum of Shot Quality Index scores for qualifying shots in the **first 5 seconds** after each of that team’s entries.
- **Shot Quality Index (10s)** — Same for the **10s** post-entry window.
- **Shot Quality per Entry** — **Shot Quality Index (10s)** total ÷ **Entries** (team-average index per entry).
- **Avg Time to First Shot (s)** — Average **game-clock seconds** from the zone entry to the **first** **shot on goal, goal, or missed shot** by **that same team** (the entering team’s shot, not the opponent’s). Lower = faster first shot on average. **NaN** when the sample has no qualifying first shot to average.
- **Avg sequence length (events)** — Average number of **play-by-play events** from the entry through that team’s **first** qualifying shot. This is an **event count**, not seconds; for **elapsed time**, use **Avg Time to First Shot (s)** in this table.
                    """.strip()
                )
            team_leaderboard_display = pd.DataFrame(
                {
                    "Rank": ranked_t["Rank"],
                    "Team": ranked_t["team_full"],
                    "Entries": ranked_t["entries"],
                    "Shot Within 10s (%)": (ranked_t["shot_rate_after_entry_10"] * 100.0).round(1),
                    "Shot Quality Index (5s)": ranked_t["xg_within_5s"].round(2),
                    "Shot Quality Index (10s)": ranked_t["xg_within_10s"].round(2),
                    "Shot Quality per Entry": ranked_t["xg_per_entry"].round(4),
                    "Avg Time to First Shot (s)": ranked_t["avg_time_to_first_shot_s"].round(2),
                    "Avg sequence length (events)": ranked_t["avg_sequence_length"].round(1),
                }
            )
            st.dataframe(
                team_leaderboard_display,
                use_container_width=True,
                height=420,
                hide_index=True,
            )

            value_col = "xg_within_5s" if shot_window.startswith("5") else "xg_within_10s"
            try:
                st.plotly_chart(visuals.team_xg_bar(t, value_col=value_col), use_container_width=True)
            except Exception as ex:  # noqa: BLE001
                st.error(f"Team bar chart failed: {ex}")
            else:
                st.markdown(
                    """
**How to read the team bar chart**

- **Height** — Total **Shot Quality Index** summed in the window selected with **Shot-quality bar window** directly below (**5s** or **10s**). Taller bars mean more cumulative post-entry shot danger in that window, mixing **entry volume** with **how dangerous** quick shots are.  
- **Reading it** — Compare franchises at a glance; **Season** and **Entry type** on this tab gate the slice—**Shot-quality bar window** does not change the leaderboard table.
                    """.strip()
                )

            st.selectbox(
                "Shot-quality bar window",
                ["10s (default)", "5s"],
                key="flt_shot_window",
                help=(
                    "Switches the **team bar chart only** between total Shot Quality Index summed in **5** vs **10** "
                    "seconds after entries. The leaderboard lists **Shot Quality Index (5s)** and **(10s)** columns; "
                    "the scatter plot’s vertical axis stays **Shot Quality Index (10s)** totals (sum in the 10s window, not per-entry)."
                ),
            )

            try:
                st.plotly_chart(visuals.entries_vs_xg_team_scatter(t), use_container_width=True)
            except Exception as ex:  # noqa: BLE001
                st.error(f"Team scatter chart failed: {ex}")
            else:
                st.markdown(
                    """
**How to read the team scatter**

- **Horizontal axis:** **Inferred entries** — total count of **offensive-zone entry** rows credited to that team in this **Season** + **Entry type** slice. **Inferred** means the pipeline tags entries from **NHL play-by-play** (zone transitions, timestamps, exclusions like stoppages)—not optical “carry-in” tracking; same rules as **About → Methodology**. The axis is **how many such entries** that club has in the slice (**volume**).  
- **Vertical axis:** **Shot Quality Index (10s)** — total index summed in the **10s** post-entry window for that team (same **Shot Quality Index (10s)** column as the leaderboard; **not** divided by entries—this axis is **cumulative** danger off entries, so high-volume teams can sit higher).  
- **Color — Shot Within 10s (%):** team share of entries with a shot in **10s** after the entry; highlights teams that pair volume with immediate shot pressure vs. teams that create index without as many quick shots.  
- **Labels** — Each point is labeled with the team name; use this to spot **high-volume / high-total-index** teams and whether they sit in the “fast trigger” part of the color scale.
                    """.strip()
                )

            te_xy = e_te.dropna(subset=["entry_x", "entry_y"])
            if len(te_xy) >= 20:
                _hm_title = f"All teams — {_entry_type_ui_label(entry_type)}"
                try:
                    st.plotly_chart(
                        visuals.entry_location_density(e_te, team=None, team_title=_hm_title),
                        use_container_width=True,
                    )
                except Exception as ex:  # noqa: BLE001
                    st.error(f"Heatmap failed: {ex}")
                else:
                    st.markdown(
                        """
**How to read the entry-location heatmap**

- **What you are seeing:** **2D density** of **every** inferred entry in your **Entry type** slice (all NHL teams), using play-by-play **x/y** at the entry event.  
- **Color scale — Count:** **Darker red** means more entries landed in that rink bin; **pale** means few. Raw **frequency**, not shot quality.  
- **Axes:** **Entry x** is along-ice (NHL coords); **Entry y** is width. Clusters show where entries in this bucket tend to be tagged—compare **Neutral** vs **Untracked** types to see if lane shapes differ.  
- **Gaps:** blank bands can be neutral ice or missing coordinates—**“no signal”**, not proof teams avoid an area.
                        """.strip()
                    )
            elif len(te_xy) > 0:
                st.info("Heatmap needs at least 20 entry events with x/y coordinates in this Entry type slice.")
            else:
                st.info("No entry coordinates in this Entry type slice.")

    elif view == "Sequence Outcomes":
        st.subheader("Sequence Outcomes")
        if len(filtered) == 0:
            st.warning(
                "No filtered entry rows — charts use empty-state placeholders. Adjust **team**, **entry type**, "
                "or **player** above."
            )
        try:
            st.plotly_chart(visuals.time_to_shot_histogram(filtered), use_container_width=True)
        except Exception as ex:  # noqa: BLE001
            st.error(f"Histogram failed: {ex}")
        else:
            st.markdown(
                """
**How to read the histogram**

- **Horizontal axis:** game-clock **seconds from the zone entry** to the **first** same-team shot on goal, goal, or missed shot (rows without a first-shot time are dropped here). Values are clipped for readability, so very long delays pile into the right tail.  
- **Vertical axis:** how many **entries** in your current filter fall into each time bucket — **taller early bars** mean more entries produce a first shot quickly; a **long middle tail** means many entries wait several seconds before the first shot.  
- **Use it with filters:** when you narrow to one team or player, you are seeing **their** tempo distribution, not a fixed league benchmark.
                """.strip()
            )

        # Compare windows on the same filtered sample
        cmp = pd.DataFrame(
            {
                "metric": ["Shot Quality (5s window, total)", "Shot Quality (10s window, total)"],
                "value": [total_xg5, total_xg10],
            }
        )
        try:
            st.plotly_chart(px.bar(cmp, x="metric", y="value"), use_container_width=True)
        except Exception as ex:  # noqa: BLE001
            st.error(f"Bar chart failed: {ex}")
        else:
            st.markdown(
                """
**How to read the two-bar comparison**

- **Left bar (5s window)**
  - → All shot quality generated **within 5 seconds after entering the offensive zone**
- **Right bar (10s window)**
  - → All shot quality generated **within 10 seconds after entering the zone**

- Each bar is the **sum** of Shot Quality Index contributions in that **post-entry window** across **every row** in your current filtered sample (same slice as the histogram). Units are the same as the per-shot index summed over shots that land in the window.  
- The **10s** bar **includes** everything counted in **5s** plus any additional index from shots that arrive between five and ten seconds after the entry — so the 10s total is almost always **≥** the 5s total.  
- **Not a rate:** these are **totals**, so wider filters (more entries) mechanically push both bars up; compare shapes after changing **Season / team / entry type / player**, not to other apps’ “per 60” style stats.
                """.strip()
            )

        # Team tempo vs efficiency (10s window) — fixed threshold so this view does not depend on hidden sliders.
        seq_team_min_entries = 50
        if not teams.empty:
            t2 = teams[teams["entries"] >= seq_team_min_entries].dropna(subset=["avg_time_to_first_shot_s", "xg_per_entry"])
            if t2.empty:
                st.info(
                    "Not enough team-level tempo + Shot Quality per entry data to plot the league scatter (many NaNs)."
                )
            else:
                text_col = "team_full" if "team_full" in t2.columns else "team_abbr"
                try:
                    fig = px.scatter(
                        t2,
                        x="avg_time_to_first_shot_s",
                        y="xg_per_entry",
                        text=text_col,
                        size="entries",
                        title=(
                            f"Team tempo vs Shot Quality per entry (teams with ≥{seq_team_min_entries} entries)"
                        ),
                    )
                    fig.update_traces(textposition="top center")
                    fig.update_xaxes(title="Avg Time to First Shot (s)")
                    fig.update_yaxes(title="Shot Quality per entry (10s window)")
                    st.plotly_chart(fig, use_container_width=True)
                except Exception as ex:  # noqa: BLE001
                    st.error(f"Team scatter failed: {ex}")
                else:
                    st.markdown(
                        """
**How to read the team scatter**

- **Horizontal axis — Avg Time to First Shot (s):** each point is one **team** (regular-season slice in your **Season** control); the value is the club’s mean seconds from entry to first qualifying shot. **Left** = faster first shot on average; **right** = more patience.  
- **Vertical axis — Shot Quality per entry (10s window):** same **per-entry** index as elsewhere: total Shot Quality Index in the **10s** window divided by that team’s entry count in this view.  
- **Hover:** move over a point to see the number of **inferred zone entries** for that team in the filtered slice.  
- **Reading the cloud:** look for teams that combine **low time-to-shot** with **high per-entry index** (upper-left quadrant is “quick and heavy” in this proxy), versus **slow-but-efficient** or **fast-but-light** profiles further right or lower.
                        """.strip()
                    )


if __name__ == "__main__":
    main()
