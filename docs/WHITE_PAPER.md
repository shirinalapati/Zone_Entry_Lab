# Zone Entries and Shot Generation in the NHL  
### A technical note on methodology, data, and the accompanying application

**Scope:** 2024–25 and 2025–26 NHL regular seasons · public play-by-play only  

---

## Abstract

This document describes **Zone Entries and Shot Generation in the NHL**, an end-to-end research pipeline and **Streamlit** application that link **inferred offensive-zone entries** from public NHL event data to **immediate shot generation** and a transparent **Shot Quality Index** in short post-entry windows. The work is intentionally **descriptive and reproducible**: it foregrounds explicit event rules, SQL-driven feature construction, and clear limitations of inference without tracking data. The companion app supports exploration by season, team, player, and entry type, with aggregates and visuals aligned to the same definitions as the database.

---

## 1. Motivation

Offensive zone entries are a standard strategic hinge: they mark the transition into attack-oriented ice time. Even without player tracking, modern play-by-play feeds encode **zones**, **timestamps**, and **shot attempts** with enough regularity to study **tempo** (how quickly shots arrive), **conversion** (whether shots occur within fixed game-clock windows), and **danger proxies** on those shots—provided the analyst states **exactly** how entries and windows are defined.

This project is **not** framed as a predictive competition model. Its value is **operational clarity**: repeatable SQL, a single SQLite-shaped fact table per entry, and an interface that separates **volume**, **quick-strike rate**, **clock tempo**, and **per-entry shot-quality summaries** so users do not conflate “fast” with “good” by default.

---

## 2. Data source and season scope

| Item | Detail |
|------|--------|
| **Source** | NHL public web API (`api-web.nhle.com`), play-by-play JSON per game |
| **Seasons** | `20242025` (2024–25), `20252026` (2025–26), NHL 8-digit season identifiers |
| **Game type** | Regular season only (`game_type = 2`) |
| **Attribution** | Team and player identifiers are those of the NHL and its clubs; this is independent research. |

Ingestion filters the schedule so **only** these regular-season games enter the pipeline. Other seasons’ raw files, if present locally, should not be mixed into the same clean run without adjusting scope.

---

## 3. Entry inference (zone-transition heuristic)

Public feeds do **not** provide a universal “zone entry” event. This build uses a **zone-transition** rule that is easy to audit in SQL:

An **inferred entry** is emitted when:

1. The event-owning team’s `zone_code` is **`O`** (offensive zone).  
2. That team’s **most recent prior** zone along the game timeline was **`N`** or **`D`**, **or** zone history is missing before this event (sparse tagging).  
3. The prior zone was **not already** **`O`** (reduces double-counting sustained O-zone possession).  
4. The event is **not** treated as a structural clock/stoppage marker (e.g. faceoff, period boundaries, game end, generic stoppage class per pipeline rules).

When prior zone is unknown but the transition is still scored into offense, the row may carry an entry type such as **`zone_transition_unknown_prior_to_O`** so transparency is preserved.

This definition **will** misclassify some real-world entries and **will** include some imperfect rows. The design goal is **consistency and interpretability**, not full fidelity to tracking-based entry detection.

---

## 4. Post-entry outcomes and windows

For each entry row, downstream SQL attaches outcomes tied to **subsequent same-team** shot events (shots on goal, goals, missed shots as defined in the pipeline):

- **Shot within 5s / 10s:** binary indicators using **game-clock** deltas from the entry timestamp to the shot, in the sense implemented in the feed (not a real-world stopwatch across long stoppages).  
- **Time to first shot:** seconds to the first qualifying shot, when present.  
- **Shot Quality Index sums** in the **5s** and **10s** windows: sums of per-shot index values for attempts that fall in those windows.  
- **Sequence length (events):** count of play-by-play events strictly **between** entry and first shot (exclusive endpoints), when a shot exists—an **event-busyness** count, not elapsed seconds.

Aggregates (`agg_team_entries`, `agg_player_entries`, and in-app rollups) derive from these row-level facts, with the Streamlit UI applying **minimum sample sizes** where noted (e.g. leaderboards, key correlations).

---

## 5. Shot Quality Index (not vendor xG)

The implementation does **not** ship a league-calibrated expected-goals model. The **Shot Quality Index** is a **distance-to-attacked-net** construction from shot coordinates and the game’s defending-side convention. It behaves as a **relative danger index** for comparing shots and aggregating within windows.

It should be labeled honestly in any presentation: **distance-based proxy**, useful for **internal consistency** in this repo, **not** interchangeable with vendor xG without re-derivation and calibration.

---

## 6. Pipeline architecture

1. **`ingest.py`** — Download and cache raw play-by-play JSON.  
2. **`clean.py`** — Normalize events, build `games` / `events`, load SQLite.  
3. **`sequences.py` / `sql/entry_outcomes.sql`** — Materialize `entry_outcomes` with windowed logic (CTEs, window functions, subqueries).  
4. **`aggregate.py` / `sql/aggregate.sql`** — Team and player summary tables.  
5. **`app/streamlit_app.py`** — Interactive exploration: filters, tables, Plotly charts (`src/visuals.py`).

The **source of truth** for metrics is the SQL-backed row set after a full run; the app recomputes some slices from filtered `entry_outcomes` for flexibility (e.g. dynamic player lists by season).

---

## 7. Application overview

The Streamlit app is organized into sections such as **About**, **Overview**, **Player Entry Explorer**, **Team Entry Explorer**, **Sequence Outcomes**, and **Key insights**. Across these views, users can:

- Filter by **season**, **team**, **entry type**, and (where relevant) **player**.  
- Inspect **leaderboards**, **scatter plots**, **histograms**, and **heatmaps** that use the same column semantics as the SQL layer.  
- Read **in-app** explanations of axes, windows, and correlation summaries computed on the **currently loaded** database slice.

Naming in the UI uses **Shot Quality Index** language; legacy column names in SQLite may still use `xg_*` prefixes from earlier development—the mapping is documented in code and in the main README.

---

## 8. Limitations

- **No tracking:** entries are **inferred** from zones and event order, not measured blue-line crossings.  
- **Clock semantics:** game-second windows can be awkward around stoppages, reviews, and resets.  
- **Attribution:** player credit on entries follows rules encoded in `clean.py` from the NHL event model.  
- **Single-build index:** the Shot Quality Index is a simplified spatial score, not a full xG system.  
- **Scope:** results generalize to the **implemented seasons and filters**, not to all NHL hockey history without re-running the pipeline.

---

## 9. Conclusion

**Zone Entries and Shot Generation in the NHL** packages a defensible entry definition, transparent post-entry metrics, and an interactive layer suitable for **communication and critique** rather than black-box claims. The same definitions that power the charts are the ones encoded in SQL—an intentional design choice for portfolios, demos, and further research extensions.

---

## References (informal)

- NHL public API endpoints as used in `src/ingest.py`.  
- Internal repository: `README.md`, `sql/*.sql`, `src/*.py`.

*Document version aligns with the repository layout at time of writing; regenerate metrics after pipeline changes.*
