# MCP tools

**health-coach**

| Area | Tools |
| --- | --- |
| Orientation | `get_context_snapshot`, `get_schema`, `get_data_coverage` |
| Overviews | `get_weekly_summary`, `get_scores`, `get_healthspan` |
| Analytics | `estimate_tdee`, `get_nutrition_summary`, `get_sleep_analysis`, `get_training_load`, `get_exercise_progress`, `get_personal_records`, `compare_periods` |
| SQL | `query_sql`: one read-only `SELECT`, checked by sqlglot, run as `coach_ro` with a timeout and row cap |
| Logging | `search_food`, `save_food`, `log_meal`, `update_nutrition_entry`, `log_body_metric`, `log_checkin`, `log_exercise_session`, `delete_entry` |
| Journal & settings | `log_journal`, `get_journal`, `get_journal_insights`, `set_profile` |
| Training (read) | `get_workout_log` |
| Coaching state | `set_targets`, `read_coach_log`, `write_coach_log`, `manage_goal` |
| Notifications | `send_notification` |

Goals (`manage_goal`) follow one of a few metrics: `weight_kg`, `body_fat_pct`, `steps`,
`sleep_min`, `resting_hr`, `hrv_rmssd_ms` (7-day averages) or `e1rm:<exercise id>` (best
estimated 1RM of 28 days). `get_context_snapshot` and the web page `/prehled` show the way done
since the goal was set and, once there are 5 readings over 2 weeks, where the pace of the last
4 weeks (8 for a lift) leads by the deadline. Goals saved earlier with another metric are listed without that.

Prompts: `coach_instructions`, `weekly_review`, `morning_plan`.

Every health-coach tool answers with one text block holding compact JSON (no indentation,
no duplicate `structuredContent`). Lists of days come as `{"columns": [...], "rows": [[...]]}`.

The definitions of all tools are part of every conversation, so a tool has to earn its place:
one more `SELECT` on a view is an example in `get_schema`, not a tool, and a parameter gets a
description only when its name, type and limits do not say it.

`delete_entry(kind, entry_id?, date?)` deletes a `meal`, `body_metric`, `exercise`, `journal` or
`coach_log` entry; without `entry_id` it lists that day's entries with their IDs. Synced entries
are refused. Coach log entries are deleted from the database, not only hidden: the coach reads
them back at the start of every conversation, so a wrong or planted one has to go for good. The
answer holds the last copy. The reason given to `set_targets` is also kept with the targets and
is read back until the next `set_targets`.

Tools that are gone, for prompts and scheduled tasks that still name them:

| Before | Now |
| --- | --- |
| `get_recovery_status(date)` | `get_scores` with `start` = `end`, part `context` |
| `get_targets` | `targets` in `get_context_snapshot`; history: `query_sql` on `targets` |
| `get_profile`, `get_sleep_settings` | `profile` in `get_context_snapshot` |
| `set_sleep_settings(base_need_min, alarm_time, clear_alarm)` | `set_profile(sleep_need_base_min, alarm_time, clear=["alarm_time"])` |
| `get_daily_overview` | `last_7_days` in `get_context_snapshot`; other days: `query_sql` on `daily_range(from, to)` |
| `get_weight_trend` | `weight` in `get_context_snapshot`; history: `query_sql` on `v_weight_trend` |
| `search_exercises` | the one of the fit connector, or `query_sql` on `exercises` |
| `delete_nutrition_entry`, `delete_body_metric`, `delete_journal_entry` | `delete_entry` |

**fit**: `link_opengym`, `unlink_opengym`, `get_account`, `search_exercises`,
`get_training_history`, `get_routines`, `get_routine`, `get_planned`, `plan_session`,
`update_routine`, `schedule_week`, `delete_planned`, `log_session`.
