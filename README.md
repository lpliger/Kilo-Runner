# Kilo Runner

Works through a `/local-handoff` queue inside the visible Kilo desktop app. Double-click `Kilo Runner.bat`.

Needs Windows, Python and `pip install PySide6 comtypes pywin32 psutil`.

1. Start ninfer and open Kilo. 2. Pick the queue, check the Kilo workspace name. 3. Tick the jobs, press Start.

- Keep Kilo open and the PC unlocked. To send something it waits until you stop typing, shows a countdown at the top of every screen, uses Kilo for a few seconds (a small turning symbol stays at the top meanwhile), then goes back to the app you were in. Both are in Settings. A game in exclusive full screen may hide the countdown.
- **Pause**: starts nothing new and sends nothing; working agents carry on. **Stop**: same, and the runner stops watching. Start picks up where it left off.
- **Bug sweeps** (Settings, off at 0): the Local Debug agent reads all the code the jobs added, that many times with a different focus each time. It starts when no job is left to start and an agent is free, with the files the last jobs do not touch; the rest follows when they are done. A file that changes after it was read is read again. To install that agent, copy `kilo-agents/local-debug.md` to `~/.config/kilo/agents/` and restart Kilo (Kilo's own Debug agent spends 44,000 tokens or more before reading any code). It only reports: the summary is in the log at the bottom, the full list in `local-jobs/SWEEPS.md`. Treat them as claims to check. Press Start on a finished queue to run or repeat the report.
- The line at the top shows about how long is left, bug sweeps included. It starts from the times in the queue and corrects itself as jobs finish; hover over it for the details.
- **Needs you**: right-click the job to keep going, start again, mark as done or skip.
- A job is done when its agent has stopped, `DONE.md` has its note and git has its commit.
- Progress is in `state/`, settings in `settings.json`. Rules and design: `docs/DESIGN.md`.

## The `/local-handoff` skill

The queues come from `/local-handoff`, a Claude Code skill. A copy is in `skills/local-handoff/`. It asks which model setup you will run (such as "3x bonsai 75k"), then splits the rest of a project into small jobs sized for it: `local-jobs/PROMPTS.md`, one brief per job, and `job.py`, which gives each job its own git worktree and merges it only after the checks pass. `/local-handoff check` has Claude review the finished work.

To install it, copy that folder to `~/.claude/skills/local-handoff`, then type `/local-handoff` in Claude Code inside your project. The model notes and `setups.json` hold measurements from one PC, so replace them with your own. `plan_setup.py` looks for ninfer's server files in `F:/AI/ninfer`; pass `--servers` or change that default.

## Tests

`python -m unittest discover -s tests`. With Kilo open: `tests/live_ui_check.py` (sends nothing) and `tests/live_end_to_end.py` (stand-in model, ninfer off). The skill's own tests: `test_job.py` and `test_plan_setup.py` in `skills/local-handoff/scripts`. A Kilo update that renames its buttons will break `kilo_ui.py`; run the live check first.
