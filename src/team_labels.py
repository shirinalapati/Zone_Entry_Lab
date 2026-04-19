"""
NHL team abbreviations and UI labels (Streamlit / charts).

Kept separate from `utils.py` so the app never depends on a large shared module for small UI helpers
(and to avoid import issues if `utils` is shadowed or out of date).
"""

from __future__ import annotations

import re
from typing import Dict

# Canonical NHL team abbreviations -> official-style full names (UI only; DB keeps abbrev).
TEAM_FULL_NAMES: Dict[str, str] = {
    "ANA": "Anaheim Ducks",
    "ARI": "Arizona Coyotes",
    "BOS": "Boston Bruins",
    "BUF": "Buffalo Sabres",
    "CAR": "Carolina Hurricanes",
    "CBJ": "Columbus Blue Jackets",
    "CGY": "Calgary Flames",
    "CHI": "Chicago Blackhawks",
    "COL": "Colorado Avalanche",
    "DAL": "Dallas Stars",
    "DET": "Detroit Red Wings",
    "EDM": "Edmonton Oilers",
    "FLA": "Florida Panthers",
    "LAK": "Los Angeles Kings",
    "MIN": "Minnesota Wild",
    "MTL": "Montréal Canadiens",
    "NJD": "New Jersey Devils",
    "NSH": "Nashville Predators",
    "NYI": "New York Islanders",
    "NYR": "New York Rangers",
    "OTT": "Ottawa Senators",
    "PHI": "Philadelphia Flyers",
    "PIT": "Pittsburgh Penguins",
    "SEA": "Seattle Kraken",
    "SJS": "San Jose Sharks",
    "STL": "St. Louis Blues",
    "TBL": "Tampa Bay Lightning",
    "TOR": "Toronto Maple Leafs",
    "UTA": "Utah (UTA)",
    "VAN": "Vancouver Canucks",
    "VGK": "Vegas Golden Knights",
    "WPG": "Winnipeg Jets",
    "WSH": "Washington Capitals",
}


def team_full_name(abbr: str) -> str:
    """Return a human-readable team name for a canonical NHL abbreviation."""
    if not abbr:
        return ""
    return TEAM_FULL_NAMES.get(abbr, abbr)


def team_select_label(abbr: str) -> str:
    """Sidebar / filter label: `TOR | Toronto Maple Leafs` (ASCII `|` avoids Unicode dash mismatches)."""
    full = team_full_name(abbr)
    if full == abbr:
        return abbr
    return f"{abbr} | {full}"


def split_team_select_label(label: str) -> str:
    """
    Recover NHL team abbrev from a sidebar label, or `All`.

    Accepts labels from `team_select_label` (`ANA | Anaheim Ducks`) and legacy forms with
    en/em dashes or hyphens, then falls back to leading 2–3 letter team code.
    """
    if not label or str(label).strip() == "All":
        return "All"
    s = str(label).strip()
    for sep in (" | ", " — ", " – ", " - ", "|", "—", "–", "-"):
        if sep in s:
            abbr = s.split(sep, 1)[0].strip().upper()
            if len(abbr) <= 4:
                return abbr
    m = re.match(r"^([A-Za-z]{2,3})\b", s)
    if m:
        return m.group(1).upper()
    return s.upper()
