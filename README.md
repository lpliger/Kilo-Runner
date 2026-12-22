# Kilo Runner

Works through a `/local-handoff` queue inside the visible Kilo desktop app. Double-click `Kilo Runner.bat`.

Needs Windows, Python and `pip install PySide6 comtypes pywin32 psutil`.

1. Start ninfer and open Kilo. 2. Pick the queue, check the Kilo workspace name. 3. Tick the jobs, press Start.

- Keep Kilo open and the PC unlocked. To send something it waits until you stop typing, shows a countdown at the top of the screen, uses Kilo for a few seconds (a small turning symbol stays at the top meanwhile), then goes back to the app you were in. Both are in Settings. A game in exclusive full screen may hide the countdown.
- **Pause**: starts nothing new and sends nothing; working agents carry on. **Stop**: same, and the runner stops watching. Start picks up where it left off.
- **Bug sweeps** (Settings, off at 0): when every job in the queue is done, Kilo's Debug agent reads all the code the jobs added, that many times with a different focus each time. It only reports: the summary is in the log at the bottom, the full list in `local-jobs/SWEEPS.md`. Treat them as claims to check. Press Start on a finished queue to run or repeat the report.
- **Needs you**: right-click the job to keep going, start again, mark as done or skip.
- A job is done when its agent has stopped, `DONE.md` has its note and git has its commit.
- Progress is in `state/`, settings in `settings.json`. Rules and design: `docs/DESIGN.md`.

Tests: `python -m unittest discover -s tests`. With Kilo open: `tests/live_ui_check.py` (sends nothing) and `tests/live_end_to_end.py` (stand-in model, ninfer off). A Kilo update that renames its buttons will break `kilo_ui.py`; run the live check first.
