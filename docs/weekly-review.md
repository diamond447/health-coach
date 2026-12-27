# Weekly review, morning plan and alerts

## In the worker

| Job | When | What |
| --- | --- | --- |
| Data-quality check | daily 09:00 | ntfy message "Data check" when a source has not synced for 24 h, a sync keeps failing; on Mondays also when nutrition was logged on fewer than 5 days of the past week, or there were fewer than 3 weigh-ins |
| Morning recovery | every 10 min 05:00–11:50 | ntfy push with recovery %, zone, strain target, and sleep duration once scores and main sleep exist |
| Bedtime reminder | every 5 min | ntfy reminder starting 30 min before planned bedtime with bedtime, sleep need, and alarm/wake time |
| Failure alerts | on failure | ntfy alert after 3 failures in a row of one sync; a revoked Google grant alerts at once with the re-auth command |

Notifications need `HC_NTFY_TOPIC` (and `HC_NTFY_URL` if not ntfy.sh, plus `HC_NTFY_TOKEN` if the server requires auth). Message language is set via `HC_NOTIFY_LANG` (`en` default, `cs`).

## Weekly review in Claude (recommended runner)

The review itself is done by Claude through the connector, so it runs where Claude
runs. The MCP server ships the procedure as the prompt `weekly_review`
(`src/health_coach/prompts/weekly_review.md`) and the coach instructions as
`coach_instructions`.

1. In claude.ai create a project "Coach", paste `coach_instructions.md` into the project
   instructions, fill in its placeholders (including the language for reviews), and
   enable the health-coach connector for it.
2. Create a scheduled task in that project: weekly, Sunday 19:00, with the text of
   `weekly_review.md` as the prompt (or "Use the weekly_review prompt of the
   health-coach connector").
3. The task ends with `send_notification`, so the summary arrives on the phone.

Instead of a scheduled task you can run the same prompt headless from any machine that
has a Claude login and the connector configured, for example
`claude -p "Use the weekly_review prompt of the health-coach connector"` from cron.

## Morning plan in Claude

Every morning Claude can recommend the day's activity (gym, a run, another sport, or rest with
stretching) from last night's recovery, the open goals, the coach log, the recent load and the
session planned in openGym, and send it to the phone. The procedure is the prompt
`morning_plan` (`src/health_coach/prompts/morning_plan.md`).

1. In the same project create a second scheduled task: daily, with the text of
   `morning_plan.md` as the prompt (or "Use the morning_plan prompt of the health-coach
   connector"). Enable the fit connector too, so that it sees the planned session.
2. Set the time 45 to 60 minutes after you usually get up. The recovery needs the night from
   the watch: it syncs every 30 minutes and the scores follow 10 minutes later. The "Morning
   recovery" notification comes when they are ready. If they are not when the task runs, the
   recommendation says so and goes by the plan and the load.
3. Run the task once by hand and allow the tools it asks for permanently (`send_notification`
   and `write_coach_log` write), otherwise it waits for a confirmation in the morning.

The recommendation is saved in the coach log with the tag `morning`, so the coach knows it in
other conversations and on the next day.
