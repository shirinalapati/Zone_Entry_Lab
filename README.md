# Zone Entries and Shot Generation in the NHL  
*(2024–25 & 2025–26 NHL regular seasons)*

**Zone Entries and Shot Generation in the NHL** is a production-style hockey research repository that studies **how inferred offensive-zone entries relate to immediate shot generation** and a transparent **Shot Quality Index** (distance-based, not vendor xG), using **2024–25 and 2025–26** NHL regular-season play-by-play only.

This is intentionally a **sequence-based strategy project** (not a predictive modeling competition entry): reproducible event sequencing, **SQL-heavy feature engineering**, and an interactive **Streamlit** app suitable for demos and portfolio review.

**Full methodology and research framing:** see **[`docs/WHITE_PAPER.md`](docs/WHITE_PAPER.md)**.

---

## Contents

- [Why zone entry efficiency matters](#why-zone-entry-efficiency-matters)
- [Data source and season scope](#data-source-and-strict-season-scope)
- [Repository layout](#repository-layout)
- [Methodology (high level)](#methodology-high-level)
- [SQL usage](#sql-usage-what-makes-this-project-sql-heavy)
- [Core tables](#core-tables)
- [Metric definitions](#metric-definitions-short)
- [Local setup](#local-setup)
- [Run the app](#run-the-streamlit-app)
- [Deployment (overview)](#deployment-overview)
- [Limitations](#limitations-read-this-before-presenting-results)
- [Future improvements](#future-improvements)
- [License / attribution](#license--attribution)

---

## Why zone entry efficiency matters

Offensive zone entries are a natural pivot in modern hockey strategy: they mark the transition into sustained attack opportunity. Without full player tracking, public play-by-play still supports disciplined questions about **tempo**, **conversion**, and **shot danger in short post-entry windows**—when methodology and limitations are explicit.

---

## Data source and strict season scope

- **Source:** NHL public web API (`api-web.nhle.com`) play-by-play JSON (`/v1/gamecenter/{game_id}/play-by-play`)
- **Season ids:** `20242025` (**2024–25**) and `20252026` (**2025–26**) — NHL 8-digit season codes
- **Game type:** `game_type = 2` (**regular season only**)

Ingestion filters the schedule using both `season` and `gameType` so **only** those two regular seasons enter the pipeline.

If you have **other** seasons in `data/raw/`, remove or archive stray `pbp_*.json` files so `clean.py` does not process games outside the intended scope.

---

## Repository layout

```
/data
  /raw            # downloaded pbp_<game_id>.json (gitignored by default)
  /processed      # SQLite DB + optional CSV exports (gitignored by default)
/docs
  WHITE_PAPER.md  # methodology & research note (commit this file)
/sql
  schema.sql
  entry_outcomes.sql
  aggregate.sql
/src
  ingest.py
  clean.py
  sequences.py
  aggregate.py
  visuals.py
  utils.py
  team_labels.py
/app
  streamlit_app.py
/notebooks
README.md
requirements.txt
```

---

## Methodology (high level)

### Offensive zone entry inference (public data constraints)

Public feeds do not provide one canonical “zone entry” for every possession. This project uses a **practical, reproducible heuristic**:

An **entry** is recorded when:

- the event-owning team’s `zone_code` is **`O`**, and  
- the same team’s **most recently recorded zone** along the game timeline was **`N` or `D`**, **or zone history is missing** for that team before this event (common when zone tags are sparse), and  
- the prior recorded zone for that team was **not already** **`O`** (avoids double-counting sustained offensive-zone possession), and  
- the event is **not** a structural clock/stoppage marker (`faceoff`, `period-*`, `game-end`, `stoppage`)

Sparse-zone cases are labeled `zone_transition_unknown_prior_to_O` in `entry_type` for transparency.

This is a **zone-transition** definition. It will miss some entries and include imperfect rows; the goal is **consistency and interpretability**, not tracking-level truth.

### Post-entry outcomes (SQL-first)

For each entry row, SQL computes outcomes against subsequent same-team shot events:

- shot within **5** and **10** seconds (game clock)  
- time to first shot  
- count of shots within 10 seconds  
- **Shot Quality Index sums** (`xg_within_*` columns in SQLite) within 5/10 seconds  

### Shot Quality Index (important)

This repository does **not** ship a calibrated league expected-goals model. The **Shot Quality Index** is an explicit **distance-to-attacked-net** construction from shot coordinates and `homeTeamDefendingSide`. Treat it as a **relative shot-danger index** for comparing entries and skaters, not as official xG.

---

## SQL usage (what makes this project “SQL-heavy”)

The pipeline loads standardized events into SQLite, then materializes analytics using:

- **CTEs**  
- **window functions** (`LAG`, `LEAD`)  
- **partitioned ordering** (`PARTITION BY game_id ORDER BY event_idx`)  
- **correlated subqueries** for “first subsequent shot” and windowed sums  

The primary artifact is `entry_outcomes`, built from `sql/entry_outcomes.sql`.

---

## Core tables

- **`games`**: one row per game (header fields from events)  
- **`events`**: standardized, ordered play-by-play for the scoped season/game type  
- **`entry_outcomes`**: one row per inferred entry + post-entry sequence metrics  
- **`agg_team_entries` / `agg_player_entries`**: SQL aggregates (the app applies minimum-entry filters for display)

---

## Metric definitions (short)

- **`shot_within_5s` / `shot_within_10s`**: indicator if the entering team records a shot (`shot-on-goal`, `goal`, `missed-shot`) within the **game-second** window after the entry timestamp  
- **`first_shot_time_delta_s`**: seconds from entry to first qualifying shot (if any)  
- **`shots_within_10s`**: count of qualifying shots within 10 seconds  
- **`xg_within_*`**: sum of **Shot Quality Index** contributions for qualifying shots in the window (legacy column names in SQLite)  
- **`sequence_length_events`**: count of events strictly between entry and first shot (exclusive endpoints), when a shot exists  

---

## Screenshots (optional)

Add screenshots after you run the app, for example:

- `docs/images/overview.png`  
- `docs/images/player_explorer.png`  
- `docs/images/team_explorer.png`  

*(Create `docs/images/` locally; add that folder to `.gitignore` if you prefer not to commit large images.)*

---

## Local setup

Create a virtual environment, install dependencies, then run the pipeline.

On macOS/Homebrew Python (PEP 668), prefer a venv instead of installing into the system interpreter.

```bash
cd Zone_Entry
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Ingest 2024–25 and 2025–26 regular-season play-by-play (writes `/data/raw`)

```bash
python src/ingest.py --start 2024-10-01 --end 2026-04-19
```

**Performance note:** ingestion defaults to **`--schedule-mode club`** (parallel team schedule calls), **`--workers`** for parallel play-by-play downloads (default 12), and **compact JSON** on disk. Re-runs skip games that already exist unless you pass **`--overwrite`**.

Optional tuning:

```bash
python src/ingest.py --start 2024-10-01 --end 2026-04-19 --workers 16 --schedule-workers 12
python src/ingest.py --start 2024-10-01 --end 2026-04-19 --schedule-mode daily   # slower legacy mode
```

Smoke test (one game per season):

```bash
python src/ingest.py --game-id 2024020003 2025020004
```

### Clean + load SQLite

```bash
python src/clean.py --db data/processed/nhl_zone_entries.sqlite3
```

### Materialize SQL sequence features

```bash
python src/sequences.py --db data/processed/nhl_zone_entries.sqlite3
```

### Aggregate to player/team tables

```bash
python src/aggregate.py --db data/processed/nhl_zone_entries.sqlite3 --export-csv
```

Optional QA:

```bash
python src/aggregate.py --db data/processed/nhl_zone_entries.sqlite3 --qa
```

### Run the Streamlit app

```bash
streamlit run app/streamlit_app.py
```

The app title in the UI is **Zone Entries and Shot Generation in the NHL** (browser tab title matches).

---

## Deployment overview

1. **Push this repository to GitHub** (or another Git host). Ensure `.gitignore` excludes large raw JSON and the SQLite file; keep `requirements.txt` up to date.  
2. **Choose a host** that runs Streamlit (e.g. **Streamlit Community Cloud**).  
3. **App entrypoint:** `app/streamlit_app.py` · **Branch:** usually `main`.

### Streamlit Community Cloud + database (required)

The SQLite file **`data/processed/nhl_zone_entries.sqlite3`** is **not** committed (too large for GitHub). The app can still run in the cloud if you provide a **direct HTTPS download URL** on first launch:

1. Build the DB locally with the pipeline (see above).  
2. **Upload the file** somewhere reachable by HTTPS. A common pattern is a **GitHub Release**: create a release, attach `nhl_zone_entries.sqlite3` as a release asset, then copy the **browser download URL** for that asset (it should look like `https://github.com/OWNER/REPO/releases/download/TAG/nhl_zone_entries.sqlite3`).  
3. In Streamlit Cloud → your app → **Settings → Secrets**, add:

   ```toml
   SQLITE_DOWNLOAD_URL = "https://github.com/OWNER/REPO/releases/download/TAG/nhl_zone_entries.sqlite3"
   ```

4. Redeploy or restart the app. The first load may take **several minutes** while the file downloads.

Alternatively set the same URL in the environment as `SQLITE_DOWNLOAD_URL` or `NHL_ZONE_ENTRIES_SQLITE_URL`.

**Local runs** do not need this secret if the SQLite file already exists under `data/processed/`.

---

## Limitations (read this before presenting results)

- Public data lacks continuous tracking; **entries are inferred**, not measured blue-line crossings.  
- Game-second windows can behave oddly around stoppages, reviews, and clock resets.  
- The Shot Quality Index is **not** a calibrated expected-goals model and should not be compared to vendor xG without re-derivation.  
- Player attribution on entries follows NHL event `playerId` rules in `clean.py` (see code comments).

---

## Future improvements

- Richer possession segmentation (stoppage-aware sequences)  
- Roster-aware naming and position splits  
- Score/strength decoding from `situationCode` with explicit QA  
- PostgreSQL for larger multi-season rollups (this repo is scoped to **2024–25 and 2025–26 regular seasons** only)

---

## License / attribution

Team logos and player identifiers are the property of the NHL and its teams. This project is an independent research template intended for education and portfolio use.
