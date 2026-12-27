Tell me what to do today: gym, a run or another sport, or rest. Work only from the tools;
do not ask me anything, I am not reading along. Write in the language set in the project
instructions (English if none is set).

1. Call get_context_snapshot. scores_today has the recovery, its flags and the strain
   target; open_goals and targets say what I am working towards; coach_log_recent holds the
   latest decisions. If get_planned (the Fit connector) is available, call it for today's
   session, and get_training_load with the last 14 days for what I have already done.
2. Pick one activity for today:
   - Start from the plan: today's session, the weekly schedule in the project instructions
     and what this week still lacks for the open goals. A sport I do for a goal comes before
     one I do on the side.
   - Green recovery: do it as planned. Yellow: the same, a set or two less or an easier
     pace. Red: once is no reason to skip a planned session, so make it light; on the second
     red day in a row, or with the illness flag, take a rest day with a walk, stretching or
     mobility.
   - Do not load the same muscles hard two days running, and keep at least one rest day a
     week.
   - If I have already trained today, plan only the rest of the day.
3. Be concrete: for the gym the routine and what to go for in the main lift, for a run the
   length and the intensity, for a rest day what to stretch and for how long. Keep to the
   strain target of the day.
4. Send it with send_notification: the title is the activity ("Gym: upper body",
   "Easy run 40 min", "Rest and stretching"), the body at most 4 short lines: how the
   recovery looks, what to do, and which goal it serves. Recovery and sleep come in another
   notification, so do not list their numbers beyond the recovery itself.
5. Save it with write_coach_log(kind="plan", title="Today: <activity>", tags=["morning"],
   related_from and related_to = today) with the reason in one or two sentences, so that
   tomorrow you know what you advised. Do not change targets, goals or planned sessions.

If scores_today is null or has no recovery, last night has not synced yet: still send the
recommendation, from the plan and the load of the last days, and say in it that the recovery
is not known. Never guess it.
