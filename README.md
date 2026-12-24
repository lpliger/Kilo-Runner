# Kilo Runner

Works through a `/local-handoff` queue inside the visible Kilo desktop app. Double-click `Kilo Runner.bat`.

Needs Windows, Python and `pip install PySide6 comtypes pywin32 psutil`.

1. Start ninfer and open Kilo. 2. Pick the queue, check the Kilo workspace name. 3. Tick the jobs, press Start.

- Keep Kilo open and the PC unlocked. To send something it waits until you stop typing, shows a countdown at the top of every screen, uses Kilo for a few seconds (a small turning symbol stays at the top meanwhile), then goes back to the app you were in. Both are in Settings. A game in exclusive full screen may hide the countdown.
- **Pause**: starts nothing new and sends nothing; working agents carry on. **Stop**: same, and the runner stops watching. Start picks up where it left off.
- **Bug sweeps** (Settings, off at 0): the Local Debug agent reads all the code the jobs added, that many times with a different focus each time. It starts when no job is left to start and an agent is free, with the files the last jobs do not touch; the rest follows when they are done. A file that changes after it was read is read again. To install that agent, copy `kilo-agents/local-debug.md` to `~/.config/kilo/agents/` and restart Kilo (Kilo's own Debug agent spends 44,000 tokens or more before reading any code). It only reports: the summary is in the log at the bottom, the full list in `local-jobs/SWEEPS.md`. Treat them as claims to check. Press Start on a finished queue to run or repeat the report.
- The line at the top shows about how long is left, bug sweeps included. It starts from the times in the queue and corrects itself as jobs finish; hover over it for the details.
- **Speed**: the blue number at the top is what ninfer writes for all agents together right now (average of 10 seconds). The Tok/s column is each running agent's own speed in its newest finished replies, so it lags a little and may not add up to the combined number.
- **Needs you**: right-click the job to keep going, start again, mark as done or skip.
- A job is done when its agent has stopped, `DONE.md` has its note and git has its commit.
- **Long-range jobs** (button): for runs of several days with nobody there. Turning it off brings your earlier settings back. While it is on:
  - A failed job gets up to 3 fresh chats of at most 2 hours each, then it is set aside and everything that does not need it goes on. A chat that ran out of context is continued and is not a try.
  - A watchdog looks once a minute whether ninfer really produces tokens and whether Kilo is alive, restarts what hangs, and lets the agents carry on. After 3 restarts without a finished job it stops and tells you. ninfer is restarted with the settings file it was running, through the script named in `settings.json` (`ninfer_script`).
  - After every merge the git history is copied to a bare repository in the backup folder. Trouble, the end of the run and a quiet daily message go to your phone through an [ntfy](https://ntfy.sh) server; the login token is kept in Windows Credential Manager.
  - Text left in Kilo's message box is cleared, so do not leave a draft there. It does not survive a restart of the PC.
- **Next queues**: `PROMPTS.md` files to start, in order, when the current queue ends. One that is on the wrong branch or has uncommitted changes is skipped with an alert. Stop does not go on to the next one.
- Progress is in `state/`, settings in `settings.json`. Rules and design: `docs/DESIGN.md`.

## The `/local-handoff` skill

The queues come from `/local-handoff`, a Claude Code skill. A copy is in `skills/local-handoff/`. It asks which model setup you will run (such as "3x bonsai 75k"), then splits the rest of a project into small jobs sized for it: `local-jobs/PROMPTS.md`, one brief per job, and `job.py`, which gives each job its own git worktree and merges it only after the checks pass. `/local-handoff check` has Claude review the finished work.

To install it, copy that folder to `~/.claude/skills/local-handoff`, then type `/local-handoff` in Claude Code inside your project. The model notes and `setups.json` hold measurements from one PC, so replace them with your own. `plan_setup.py` looks for ninfer's server files in `F:/AI/ninfer`; pass `--servers` or change that default.

`/local-handoff-long-range` (in `skills/local-handoff-long-range/`, install it beside the first) makes queues that run for days with nobody there: shared interfaces are written and locked first, local jobs turn Claude's examples into locked acceptance tests, the bug sweeps below look for bugs and Claude checks only what they find (the usage this saves is not measured yet; `full` has Claude write the tests), every job has a fallback, and `check_long.py` finds what would stall the queue and says how long it really lasts.

## See it on your phone

`python bridge.py` tells the Exec Assistant phone app what is being built: Kilo's chats, the queue and its progress, the plan (`PATHWAY.md`, a step table in a `*PLAN*.md`, or the tick boxes in `PROJECT.md`) and the last commits. It prints an address and a key to type into the app (Settings > Dev tools > Kilo), and runs until you close it. It only reads, answers only to that key, and only to your own network and Tailscale. It doesn't need Kilo Runner to be open.

- `python bridge.py --show` prints everything the phone would get, and stops.
- `python bridge.py --skip NAME` leaves a project out, from then on.
- Keys that look like keys are hidden, but the last words of a chat can hold anything you talked about there. The connection isn't encrypted on your own network; Tailscale encrypts it.

## Tests

`python -m unittest discover -s tests`. With Kilo open: `tests/live_ui_check.py` (sends nothing) and `tests/live_end_to_end.py` (stand-in model, ninfer off). The skill's own tests: `test_job.py` and `test_plan_setup.py` in `skills/local-handoff/scripts`. A Kilo update that renames its buttons will break `kilo_ui.py`; run the live check first.
