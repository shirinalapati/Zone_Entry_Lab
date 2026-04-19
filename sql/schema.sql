-- SQLite schema for zone-entry sequence analysis (2024–25 and 2025–26 regular seasons; scope enforced upstream).

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

DROP TABLE IF EXISTS games;
CREATE TABLE games (
  game_id INTEGER PRIMARY KEY,
  season INTEGER NOT NULL,
  game_type INTEGER NOT NULL,
  game_date TEXT NOT NULL,
  home_abbr TEXT NOT NULL,
  away_abbr TEXT NOT NULL
);

DROP TABLE IF EXISTS events;
CREATE TABLE events (
  game_id INTEGER NOT NULL,
  season INTEGER NOT NULL,
  game_type INTEGER NOT NULL,
  game_date TEXT NOT NULL,
  event_idx INTEGER NOT NULL,
  period INTEGER NOT NULL,
  game_seconds INTEGER NOT NULL,
  home_abbr TEXT NOT NULL,
  away_abbr TEXT NOT NULL,
  team_abbr TEXT NOT NULL,
  opponent_abbr TEXT NOT NULL,
  event_owner_team_id INTEGER,
  player_id INTEGER,
  event_type TEXT NOT NULL,
  x_coord REAL,
  y_coord REAL,
  zone_code TEXT,
  strength_raw TEXT NOT NULL,
  xg_proxy REAL,
  home_defends_right INTEGER NOT NULL,
  prev_zone_same_team TEXT,
  PRIMARY KEY (game_id, event_idx)
);

DROP TABLE IF EXISTS entry_outcomes;
CREATE TABLE entry_outcomes (
  game_id INTEGER NOT NULL,
  entry_event_idx INTEGER NOT NULL,
  team_abbr TEXT NOT NULL,
  player_id INTEGER,
  period INTEGER NOT NULL,
  game_seconds INTEGER NOT NULL,
  entry_x REAL,
  entry_y REAL,
  entry_type TEXT NOT NULL,
  entry_inference_flags TEXT NOT NULL,
  next_event_idx INTEGER,
  next_event_type TEXT,
  time_since_prev_event_s REAL,
  shot_within_5s INTEGER NOT NULL,
  shot_within_10s INTEGER NOT NULL,
  first_shot_event_idx INTEGER,
  first_shot_time_delta_s REAL,
  shots_within_10s INTEGER NOT NULL,
  xg_within_5s REAL NOT NULL,
  xg_within_10s REAL NOT NULL,
  sequence_length_events INTEGER,
  same_team_retained_possession INTEGER NOT NULL,
  score_state TEXT,
  strength_state TEXT,
  PRIMARY KEY (game_id, entry_event_idx)
);

DROP TABLE IF EXISTS agg_player_entries;
CREATE TABLE agg_player_entries (
  player_id INTEGER NOT NULL,
  team_abbr TEXT NOT NULL,
  entries INTEGER NOT NULL,
  shots_within_5s INTEGER NOT NULL,
  shots_within_10s INTEGER NOT NULL,
  shot_rate_after_entry_5 REAL NOT NULL,
  shot_rate_after_entry_10 REAL NOT NULL,
  xg_within_5s REAL NOT NULL,
  xg_within_10s REAL NOT NULL,
  xg_per_entry REAL NOT NULL,
  avg_time_to_first_shot_s REAL,
  avg_sequence_length REAL
);

DROP TABLE IF EXISTS agg_team_entries;
CREATE TABLE agg_team_entries (
  team_abbr TEXT PRIMARY KEY,
  entries INTEGER NOT NULL,
  shots_within_5s INTEGER NOT NULL,
  shots_within_10s INTEGER NOT NULL,
  shot_rate_after_entry_5 REAL NOT NULL,
  shot_rate_after_entry_10 REAL NOT NULL,
  xg_within_5s REAL NOT NULL,
  xg_within_10s REAL NOT NULL,
  xg_per_entry REAL NOT NULL,
  avg_time_to_first_shot_s REAL,
  avg_sequence_length REAL
);
