"""
Presentation-ready charts for zone-entry research outputs.

These functions are intentionally thin wrappers around Plotly so the Streamlit app stays readable.
"""

from __future__ import annotations

from typing import Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go


def _team_col(df: pd.DataFrame) -> str:
    return "team_full" if "team_full" in df.columns else "team_abbr"


def style_figure(fig: go.Figure, *, title: str) -> go.Figure:
    fig.update_layout(
        title=title,
        template="plotly_white",
        margin=dict(l=10, r=10, t=60, b=10),
        legend_title_text="",
    )
    return fig


def _empty_figure(*, title: str, message: str = "No data to display for this filter.") -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(
        text=message,
        xref="paper",
        yref="paper",
        x=0.5,
        y=0.5,
        showarrow=False,
        font=dict(size=14),
    )
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return style_figure(fig, title=title)


def team_xg_bar(df: pd.DataFrame, *, value_col: str = "xg_within_10s", top_n: int = 32) -> go.Figure:
    _win = "5s" if value_col == "xg_within_5s" else "10s"
    _y_title = f"Shot Quality Index ({_win} Window)"
    _chart_title = f"Team Shot Quality Index — total ({_win} Window)"
    if df is None or df.empty:
        return _empty_figure(title=_chart_title)
    d = df.sort_values(value_col, ascending=False).head(top_n).copy()
    if d.empty:
        return _empty_figure(title=_chart_title)
    tc = _team_col(d)
    fig = px.bar(
        d,
        x=tc,
        y=value_col,
        color=value_col,
        color_continuous_scale="Blues",
        labels={value_col: _y_title},
    )
    fig.update_xaxes(title="Team", tickangle=-28)
    fig.update_yaxes(title_text=_y_title, title_standoff=12)
    fig.update_layout(
        yaxis_title=_y_title,
        showlegend=False,
        coloraxis_showscale=False,
    )
    return style_figure(fig, title=_chart_title)


def player_xg_per_entry_scatter(df: pd.DataFrame, *, min_entries: int = 30, top_n: Optional[int] = 200) -> go.Figure:
    if df is None or df.empty:
        return _empty_figure(title="Player volume vs Shot Quality per entry")
    d = df[df["entries"] >= min_entries].copy()
    if d.empty:
        return _empty_figure(title="Player volume vs Shot Quality per entry")
    if top_n is not None:
        d = d.sort_values("xg_per_entry", ascending=False).head(top_n)
    if d.empty:
        return _empty_figure(title="Player volume vs Shot Quality per entry")
    d["Shot Within 10s (%)"] = d["shot_rate_after_entry_10"] * 100.0
    hover_cols = [c for c in ("player_name", "team_full", "team_abbr") if c in d.columns]
    if not hover_cols:
        hover_cols = ["entries"]
    fig = px.scatter(
        d,
        x="entries",
        y="xg_per_entry",
        size="entries",
        hover_data=hover_cols,
        color="Shot Within 10s (%)",
        color_continuous_scale="Viridis",
    )
    fig.update_xaxes(title="Entries (volume)")
    fig.update_yaxes(title="Shot Quality per entry (10s window)")
    fig.update_layout(coloraxis_colorbar=dict(title="Shot Within 10s<br>(%)"))
    return style_figure(fig, title="Player volume vs Shot Quality per entry")


def entries_vs_xg_team_scatter(df: pd.DataFrame) -> go.Figure:
    """Y is total Shot Quality Index summed in the 10s post-entry window (same as `xg_within_10s` in SQLite)."""
    _y_col = "Shot Quality Index (10s)"
    _chart_title = "Team entries vs Shot Quality Index (10s)"
    if df is None or df.empty:
        return _empty_figure(title=_chart_title)
    d = df.copy()
    if d.empty:
        return _empty_figure(title=_chart_title)
    d["Shot Within 10s (%)"] = d["shot_rate_after_entry_10"] * 100.0
    d[_y_col] = d["xg_within_10s"]
    tc = _team_col(d)
    fig = px.scatter(
        d,
        x="entries",
        y=_y_col,
        text=tc,
        color="Shot Within 10s (%)",
        color_continuous_scale="Plasma",
        labels={"entries": "Inferred entries"},
    )
    fig.update_traces(textposition="top center", textfont_size=9)
    fig.update_xaxes(title="Inferred entries", tickangle=0)
    fig.update_yaxes(title_text=_y_col, title_standoff=12)
    fig.update_layout(
        yaxis_title=_y_col,
        coloraxis_colorbar=dict(title="Shot within 10s<br>(%)"),
    )
    return style_figure(fig, title=_chart_title)


def time_to_shot_vs_xg_per_entry(df: pd.DataFrame, *, min_entries: int = 30) -> go.Figure:
    if df is None or df.empty:
        return _empty_figure(title="Tempo vs Shot Quality per entry (player aggregates)")
    d = df[df["entries"] >= min_entries].copy()
    if d.empty:
        return _empty_figure(title="Tempo vs Shot Quality per entry (player aggregates)")
    # Do not require both axes non-null; many players have no first-shot time yet still have SQI/entry.
    d = d.dropna(subset=["xg_per_entry"]).copy()
    if d.empty:
        return _empty_figure(
            title="Tempo vs Shot Quality per entry (player aggregates)",
            message="No Shot Quality per entry values to plot.",
        )
    hover_cols = [c for c in ("player_name", "team_full", "team_abbr", "entries") if c in d.columns]
    fig = px.scatter(
        d,
        x="avg_time_to_first_shot_s",
        y="xg_per_entry",
        hover_data=hover_cols,
        color="entries",
        color_continuous_scale="Teal",
    )
    fig.update_xaxes(title="Avg Time to First Shot (s)")
    fig.update_yaxes(title="Shot Quality per entry (10s window)")
    fig.update_layout(coloraxis_colorbar=dict(title="Entries<br>(volume)"))
    return style_figure(fig, title="Tempo vs Shot Quality per entry (player aggregates)")


def time_to_shot_histogram(entries_df: pd.DataFrame) -> go.Figure:
    if entries_df is None or entries_df.empty:
        return _empty_figure(title="Distribution: time to first shot after entries")
    d = entries_df["first_shot_time_delta_s"].dropna().clip(lower=-5, upper=120)
    if len(d) == 0:
        return _empty_figure(
            title="Distribution: time to first shot after entries",
            message="No first-shot timestamps in the filtered sample.",
        )
    fig = px.histogram(d, nbins=45)
    fig.update_xaxes(title="Seconds to first same-team shot (after entry)")
    fig.update_yaxes(title="Count")
    return style_figure(fig, title="Distribution: time to first shot after entries")


def shot_window_rates_bar(entries_df: pd.DataFrame) -> go.Figure:
    if entries_df is None or entries_df.empty:
        return _empty_figure(title="Shot generation after entries (filtered sample)")
    p5 = float(entries_df["shot_within_5s"].mean()) if len(entries_df) else 0.0
    p10 = float(entries_df["shot_within_10s"].mean()) if len(entries_df) else 0.0
    fig = go.Figure(
        data=[
            go.Bar(x=["Shot within 5s", "Shot within 10s"], y=[p5 * 100.0, p10 * 100.0], marker_color="#1f77b4")
        ]
    )
    fig.update_yaxes(title="Share of entries (%)", range=[0, 100])
    return style_figure(fig, title="League-wide shot generation after entries (selected sample)")


def entry_location_density(
    entries_df: pd.DataFrame,
    *,
    team: Optional[str] = None,
    team_title: Optional[str] = None,
) -> go.Figure:
    if entries_df is None or entries_df.empty:
        return _empty_figure(title="Inferred entry locations (heatmap)")
    d = entries_df.copy()
    if team:
        d = d[d["team_abbr"] == team]
    d = d.dropna(subset=["entry_x", "entry_y"])
    if d.empty:
        return _empty_figure(
            title="Inferred entry locations (heatmap)",
            message="No entry coordinates for this filter.",
        )
    fig = px.density_heatmap(
        d,
        x="entry_x",
        y="entry_y",
        nbinsx=28,
        nbinsy=16,
        color_continuous_scale="YlOrRd",
    )
    fig.update_xaxes(title="Entry x (NHL coordinates)")
    fig.update_yaxes(title="Entry y")
    fig.update_layout(coloraxis_colorbar=dict(title="Count"))
    title = "Inferred entry locations (heatmap)"
    if team_title:
        title = f"{title} — {team_title}"
    return style_figure(fig, title=title)
