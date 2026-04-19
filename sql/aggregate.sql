-- Aggregate entry_outcomes into player- and team-level summaries.
-- All groups are retained; use the Streamlit app sidebar to filter by minimum entries for display.

BEGIN;

DELETE FROM agg_team_entries;
INSERT INTO agg_team_entries (
  team_abbr,
  entries,
  shots_within_5s,
  shots_within_10s,
  shot_rate_after_entry_5,
  shot_rate_after_entry_10,
  xg_within_5s,
  xg_within_10s,
  xg_per_entry,
  avg_time_to_first_shot_s,
  avg_sequence_length
)
SELECT
  e.team_abbr,
  COUNT(*) AS entries,
  SUM(e.shot_within_5s) AS shots_within_5s,
  SUM(e.shot_within_10s) AS shots_within_10s,
  AVG(e.shot_within_5s) AS shot_rate_after_entry_5,
  AVG(e.shot_within_10s) AS shot_rate_after_entry_10,
  SUM(e.xg_within_5s) AS xg_within_5s,
  SUM(e.xg_within_10s) AS xg_within_10s,
  SUM(e.xg_within_10s) / COUNT(*) AS xg_per_entry,
  AVG(e.first_shot_time_delta_s) AS avg_time_to_first_shot_s,
  AVG(e.sequence_length_events) AS avg_sequence_length
FROM entry_outcomes e
GROUP BY e.team_abbr;

DELETE FROM agg_player_entries;
INSERT INTO agg_player_entries (
  player_id,
  team_abbr,
  entries,
  shots_within_5s,
  shots_within_10s,
  shot_rate_after_entry_5,
  shot_rate_after_entry_10,
  xg_within_5s,
  xg_within_10s,
  xg_per_entry,
  avg_time_to_first_shot_s,
  avg_sequence_length
)
SELECT
  e.player_id,
  e.team_abbr,
  COUNT(*) AS entries,
  SUM(e.shot_within_5s) AS shots_within_5s,
  SUM(e.shot_within_10s) AS shots_within_10s,
  AVG(e.shot_within_5s) AS shot_rate_after_entry_5,
  AVG(e.shot_within_10s) AS shot_rate_after_entry_10,
  SUM(e.xg_within_5s) AS xg_within_5s,
  SUM(e.xg_within_10s) AS xg_within_10s,
  SUM(e.xg_within_10s) / COUNT(*) AS xg_per_entry,
  AVG(e.first_shot_time_delta_s) AS avg_time_to_first_shot_s,
  AVG(e.sequence_length_events) AS avg_sequence_length
FROM entry_outcomes e
WHERE e.player_id IS NOT NULL
GROUP BY e.player_id, e.team_abbr;

COMMIT;
