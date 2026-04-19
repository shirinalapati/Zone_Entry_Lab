-- Heavy SQL feature engineering: one row per inferred offensive-zone entry, with post-entry outcomes.
-- Season scope (2024–25 and 2025–26 regular seasons) is enforced when building `events` in clean/ingest.
--
-- Assumptions (see README):
-- - `events.zone_code` is interpreted in the NHL's event-relative sense (O/N/D).
-- - An "entry" is a play where a team is recorded in the offensive zone and either:
--   (a) the same team's last recorded zone was neutral/defensive, or
--   (b) no prior zone was recorded for that team in the game (sparse zone tags), flagged separately.
-- - Faceoffs/stoppages/period markers are excluded as entry carriers to reduce structural false positives.
-- - Shots are defined as {shot-on-goal, goal, missed-shot} for the entering team.

BEGIN;

DELETE FROM entry_outcomes;

WITH
ordered_fix AS (
  SELECT
    e.*,
    LAG(e.event_idx) OVER (PARTITION BY e.game_id ORDER BY e.event_idx) AS prev_event_idx,
    LAG(e.game_seconds) OVER (PARTITION BY e.game_id ORDER BY e.event_idx) AS prev_game_seconds
  FROM events e
),
lead_ctx AS (
  SELECT
    o.*,
    LEAD(o.event_idx) OVER (PARTITION BY o.game_id ORDER BY o.event_idx) AS next_event_idx,
    LEAD(o.event_type) OVER (PARTITION BY o.game_id ORDER BY o.event_idx) AS next_event_type,
    LEAD(o.team_abbr) OVER (PARTITION BY o.game_id ORDER BY o.event_idx) AS next_team_abbr
  FROM ordered_fix o
),
shots AS (
  SELECT
    s.game_id,
    s.event_idx,
    s.team_abbr,
    s.game_seconds,
    COALESCE(CAST(s.xg_proxy AS REAL), 0.0) AS xg_proxy
  FROM events s
  WHERE s.event_type IN ('shot-on-goal', 'goal', 'missed-shot')
    AND s.team_abbr IS NOT NULL
    AND s.team_abbr != ''
),
entries AS (
  SELECT
    l.game_id,
    l.event_idx AS entry_event_idx,
    l.team_abbr,
    l.player_id,
    l.period,
    l.game_seconds,
    CAST(l.x_coord AS REAL) AS entry_x,
    CAST(l.y_coord AS REAL) AS entry_y,
    l.zone_code,
    l.prev_zone_same_team,
    l.event_type,
    l.next_event_idx,
    l.next_event_type,
    l.next_team_abbr,
    l.prev_game_seconds,
    CASE
      WHEN l.prev_game_seconds IS NULL THEN NULL
      ELSE (CAST(l.game_seconds AS REAL) - CAST(l.prev_game_seconds AS REAL))
    END AS time_since_prev_event_s,
    CASE
      WHEN l.next_team_abbr = l.team_abbr
       AND IFNULL(l.next_event_type, '') NOT IN ('stoppage', 'period-end', 'game-end')
      THEN 1 ELSE 0
    END AS same_team_retained_possession,
    CASE
      WHEN l.prev_zone_same_team IN ('N', 'D') THEN 'zone_transition_ND_to_O'
      WHEN l.prev_zone_same_team IS NULL OR TRIM(IFNULL(l.prev_zone_same_team, '')) = '' THEN 'zone_transition_unknown_prior_to_O'
      ELSE 'zone_transition_other_to_O'
    END AS entry_type,
    CASE
      WHEN l.prev_zone_same_team IN ('N', 'D') THEN 'prev_zone_state=ND'
      WHEN l.prev_zone_same_team IS NULL OR TRIM(IFNULL(l.prev_zone_same_team, '')) = '' THEN 'prev_zone_state=unknown'
      ELSE 'prev_zone_state=nonstandard'
    END AS entry_inference_flags
  FROM lead_ctx l
  WHERE l.zone_code = 'O'
    AND l.team_abbr IS NOT NULL
    AND l.team_abbr != ''
    AND (
      l.prev_zone_same_team IN ('N', 'D')
      OR l.prev_zone_same_team IS NULL
      OR TRIM(IFNULL(l.prev_zone_same_team, '')) = ''
    )
    AND IFNULL(l.prev_zone_same_team, '') != 'O'
    AND l.event_type NOT IN (
      'faceoff',
      'period-start',
      'period-end',
      'game-end',
      'stoppage'
    )
),
entry_shot_first AS (
  SELECT
    e.*,
    (
      SELECT MIN(s.event_idx)
      FROM shots s
      WHERE s.game_id = e.game_id
        AND s.team_abbr = e.team_abbr
        AND s.event_idx > e.entry_event_idx
    ) AS first_shot_event_idx
  FROM entries e
),
entry_join_first_shot AS (
  SELECT
    e.*,
    fs.game_seconds AS first_shot_game_seconds
  FROM entry_shot_first e
  LEFT JOIN shots fs
    ON fs.game_id = e.game_id
   AND fs.event_idx = e.first_shot_event_idx
),
entry_shot_agg AS (
  SELECT
    j.*,
    (
      SELECT COUNT(1)
      FROM shots s
      WHERE s.game_id = j.game_id
        AND s.team_abbr = j.team_abbr
        AND s.event_idx > j.entry_event_idx
        AND s.game_seconds <= j.game_seconds + 5
    ) AS shots_le_5_ct,
    (
      SELECT COUNT(1)
      FROM shots s
      WHERE s.game_id = j.game_id
        AND s.team_abbr = j.team_abbr
        AND s.event_idx > j.entry_event_idx
        AND s.game_seconds <= j.game_seconds + 10
    ) AS shots_le_10_ct,
    (
      SELECT IFNULL(SUM(s.xg_proxy), 0.0)
      FROM shots s
      WHERE s.game_id = j.game_id
        AND s.team_abbr = j.team_abbr
        AND s.event_idx > j.entry_event_idx
        AND s.game_seconds <= j.game_seconds + 5
    ) AS xg_le_5,
    (
      SELECT IFNULL(SUM(s.xg_proxy), 0.0)
      FROM shots s
      WHERE s.game_id = j.game_id
        AND s.team_abbr = j.team_abbr
        AND s.event_idx > j.entry_event_idx
        AND s.game_seconds <= j.game_seconds + 10
    ) AS xg_le_10,
    (
      SELECT COUNT(1)
      FROM events e2
      WHERE e2.game_id = j.game_id
        AND e2.event_idx > j.entry_event_idx
        AND (
          j.first_shot_event_idx IS NULL
          OR e2.event_idx < j.first_shot_event_idx
        )
    ) AS events_until_first_shot_exclusive
  FROM entry_join_first_shot j
)
INSERT INTO entry_outcomes (
  game_id,
  entry_event_idx,
  team_abbr,
  player_id,
  period,
  game_seconds,
  entry_x,
  entry_y,
  entry_type,
  entry_inference_flags,
  next_event_idx,
  next_event_type,
  time_since_prev_event_s,
  shot_within_5s,
  shot_within_10s,
  first_shot_event_idx,
  first_shot_time_delta_s,
  shots_within_10s,
  xg_within_5s,
  xg_within_10s,
  sequence_length_events,
  same_team_retained_possession,
  score_state,
  strength_state
)
SELECT
  e.game_id,
  e.entry_event_idx,
  e.team_abbr,
  e.player_id,
  e.period,
  e.game_seconds,
  e.entry_x,
  e.entry_y,
  e.entry_type,
  e.entry_inference_flags,
  e.next_event_idx,
  e.next_event_type,
  e.time_since_prev_event_s,
  CASE WHEN e.shots_le_5_ct > 0 THEN 1 ELSE 0 END AS shot_within_5s,
  CASE WHEN e.shots_le_10_ct > 0 THEN 1 ELSE 0 END AS shot_within_10s,
  e.first_shot_event_idx,
  CASE
    WHEN e.first_shot_game_seconds IS NULL THEN NULL
    ELSE (CAST(e.first_shot_game_seconds AS REAL) - CAST(e.game_seconds AS REAL))
  END AS first_shot_time_delta_s,
  CAST(e.shots_le_10_ct AS INTEGER) AS shots_within_10s,
  CAST(e.xg_le_5 AS REAL) AS xg_within_5s,
  CAST(e.xg_le_10 AS REAL) AS xg_within_10s,
  CASE
    WHEN e.first_shot_event_idx IS NULL THEN NULL
    ELSE CAST(e.events_until_first_shot_exclusive AS INTEGER)
  END AS sequence_length_events,
  e.same_team_retained_possession,
  NULL AS score_state,
  NULL AS strength_state
FROM entry_shot_agg e;

COMMIT;
