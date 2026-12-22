# Kilo runner: design and plan (2026-12-21)

**Purpose.** Run a `/local-handoff` queue (`local-jobs/PROMPTS.md`) unattended inside the visible Kilo desktop app: one new Agent page per job, thinking level set, prompt sent, "continue" when it stops early, next job when it is done.

## Approaches
1. **Windows accessibility (chosen).** Presses Kilo's real buttons. Tested on Kilo 1.0.3: new agent, model, effort, paste and tabs all work. Needs the window un-minimized and the PC unlocked; takes focus briefly to paste.
2. Chromium debugging port. Kilo refuses to start with it on purpose. Not bypassed.
3. Kilo's local server or a plugin. Works behind the window; the user ruled it out.

## Rules
- Concurrency = `max-concurrency` of the running ninfer config, or a manual number.
- It overrides "run alone" only when the reason is session speed. Other reasons (times the model, describes all jobs) are kept. Explicit "may run with" lists are kept.
- "Needs" always holds. Jobs whose briefs name the same file, or name none, never overlap.
- "Suggested model" is ignored. The model is the one ninfer is running, or whatever Kilo has selected.
- Done = the agent is idle AND `DONE.md` has a new note for the job AND a matching new commit exists.
- Idle but not done: send "continue", up to the limit (10). A note without a commit gets one "continue", then needs you.
- Out of context: Kilo stops for good after 3 summaries, however well they went. Send "continue" in the same chat, which allows 3 more; it counts toward the same limit. A new agent would throw the summary away.
- "Keep going in the same chat" follows the job's most recently active chat, including one the user continued by hand.
- You pressed stop, server error, a question from the agent, or no activity for a long time: needs you.
- Never approves anything. Never sends twice when unsure whether the first send arrived.
- Before typing into a chat, the page must show that job's file name.
- Every use of the window starts in `_ready` (pause, countdown, remember the user's window) and ends in `_give_back`, which switches back only if Kilo is still in front.
- Bug sweep parts are added to the queue's own engine (`Sweeps.more`): once every remaining job is running and an agent is free, for files the running jobs' briefs do not name; after the last job, for everything not read yet in its present version. One part is about 450 added lines, a file with its test, for one agent, done when the agent's last message is a finished report. They use the lean Local Debug agent (`kilo-agents/local-debug.md`). Agents must not edit; the report warns if project files changed and names files an agent did not get to. The plan and the file versions each part read are in `state/*-sweeps.json`, so a restart resumes and a new commit only adds parts for the files it changed.
- Long-range mode never waits for a person. Whatever would be "needs you" ends the try instead. Before a fresh chat the old agent must have stopped, so two agents never share one job's copy. Trouble with Kilo's window is not the job's fault: it does not use up a try, and after 3 in a row Kilo is restarted. After a restart, a chat whose newest message has not changed since counts as cut off and gets "continue". A prompt whose chat was not found is looked for again before it is sent again.
- Long-range hang limits (`guard.py`): ninfer silent for 3 minutes; requests in progress but no token read or written for 10; an agent "working" for 15 minutes while ninfer is idle and no tool runs; Kilo's window hung on 3 looks in a row. A long prompt moves ninfer's counters and a build counts as a running tool, so neither is a hang.
- The backup push is never forced, so a rewritten history raises an alert and leaves the copy alone.
- Kilo's session database is opened read-only (tables session, message, part), for status only.

## Files
- `queue_file.py` parse PROMPTS.md and briefs; which jobs may run together
- `evidence.py` DONE.md and git checks
- `records.py` session status from Kilo's database, read-only
- `ninfer.py` running model and concurrency
- `engine.py` decides what to do each tick; takes fakes in tests
- `sweep.py` what to sweep, the prompts, and the report
- `estimate.py` how long the rest of the run takes
- `notice.py` the on-screen countdown and symbol
- `guard.py` the long-range watchdog; restarts ninfer and Kilo
- `phone.py` alerts through ntfy, and the token in Credential Manager
- `kilo_ui.py` the only file that touches the window
- `app.py` GUI and settings
- `tests/` run with `python -m unittest discover -s tests`
