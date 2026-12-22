"""Split a jobs source file into one file per job and write PROMPTS.md and DONE.md.

usage: python split_jobs.py SOURCE OUT_DIR PROJECT_DIR_AS_SHOWN_TO_THE_MODEL
"""
import json
import pathlib
import re
import shutil
import sys

src, out, project = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
out.mkdir(parents=True, exist_ok=True)
name, lines, files = None, [], []
number = lambda n: (re.match(r"\d{2,3}(?=-)", n) or [""])[0]      # 07-x.md, 112-x.md
for line in src.read_text(encoding="utf-8").splitlines():
    if line.startswith("=== FILE: ") and line.endswith(" ==="):
        if name:
            files.append((name, lines))
        name, lines = line[10:-4].strip(), []
    elif name:
        lines.append(line)
if name:
    files.append((name, lines))

# briefs of an earlier split that this source no longer has would still be found by their number
names = {n for n, _ in files}
for stale in sorted(out.glob("[0-9]*-*.md")):
    if number(stale.name) and stale.name not in names:
        (out / "old").mkdir(exist_ok=True)
        stale.replace(out / "old" / stale.name)
        print("moved to old/:", stale.name)

jobs = []
for name, body in files:
    text = "\n".join(body).strip() + "\n"
    (out / name).write_text(text, encoding="utf-8", newline="\n")
    if number(name):
        title = next((l[2:] for l in body if l.startswith("# ")), name)
        needs = next((l.replace("**Needs:**", "").strip() for l in body if l.startswith("**Needs:**")), "")
        think = next((l.replace("**Thinking:**", "").strip() for l in body if l.startswith("**Thinking:**")), "")
        para = next((l.replace("**Parallel:**", "").strip() for l in body if l.startswith("**Parallel:**")), "")
        time = next((l.replace("**Time:**", "").strip() for l in body if l.startswith("**Time:**")), "")
        model = next((l.replace("**Model:**", "").strip() for l in body if l.startswith("**Model:**")), "")
        jobs.append((name, title, needs, len(text), think, para, time, model))


def minutes(text):
    digits = "".join(c if c.isdigit() else " " for c in text).split()
    return int(digits[0]) if digits else 0


total = sum(minutes(j[6]) for j in jobs)
conf = next((json.loads("\n".join(body)) for name, body in files if name == "job.json"), None)
copies = conf is not None      # each job works in its own copy, through job.py
agents = int(conf.get("agents", 3)) if copies else 1
fewer = {1: "one at a time, in order", 2: "up to 2 at once (1 also works, with the same prompts)"}.get(
    agents, "up to %d at once (fewer also work, with the same prompts)" % agents)
if copies:
    shutil.copy2(pathlib.Path(__file__).with_name("job.py"), out / "job.py")

p = ["# Prompts: paste one per NEW session", "",
     (("Planned for this setup: " + conf["setup"] + ". " if conf.get("setup") else "")
      + "Start a fresh session for every job, " + fewer + ". Start a job only "
      "when every job under its Needs is merged: its note in `local-jobs/DONE.md` names a commit. " if copies else
      "Start a fresh session for every job, ONE session at a time, in order. ")
     + "When it stops, close the session. Do not reuse a session for the next job.",
     "If a job's note in `local-jobs/DONE.md` says something was not done, start a new session with the same prompt.",
     "Pick the model and set the thinking effort shown for the job BEFORE pasting its prompt. The scale is off, low, medium, high, xhigh, "
     "max. If your tool lacks a level, use the nearest lower one it has; if it only has thinking on or off, use off "
     "for `off` and on for everything else.", ""]
if total:
    p += ["The times of all %d jobs add up to about %d hours %d minutes%s. The time shown per job is an estimate for a job "
          "that passes first try; a job that has to be run again costs its time again."
          % (len(jobs), total // 60, total % 60, " (several run at once: the schedule says how long the queue takes)"
             if copies else ""), ""]
sched = next((body for name, body in files if name == "SCHEDULE.md"), None)
if sched:
    p += [l for l in sched] + [""]
for name, title, needs, size, think, para, time, model in jobs:
    p += ["## " + title, ""]
    if model:
        p += ["Model: " + model, ""]
    if think:
        p += ["Thinking effort: " + think, ""]
    if time:
        p += ["Estimated time: " + time, ""]
    if para:
        p += ["Parallel: " + para, ""]
    if needs:
        p += ["Needs: " + needs, ""]
    p += ["```",
          "Project folder: " + project + " . In ONE message, read both local-jobs/RULES.md and local-jobs/" + name
          + " . Do only that job, following the rules exactly. Read nothing else in local-jobs. Send searches and "
          "reads that do not depend on each other together in one message. Never open a whole source file; search "
          "for the name and read about 60 lines around it. No web, no todo list. "
          + ("Other agents may be working on other jobs: first run `python local-jobs/job.py start " + number(name) + "`, then "
             "read and edit only inside the copy it names. When the job's 'Done when' checks pass, write NOTE.md in "
             "your copy, run `python local-jobs/job.py finish " + number(name) + "`, and stop when it says DONE."
             if copies else "When the job's 'Done when' checks "
             "pass, commit as the rules say, add your note to local-jobs/DONE.md, and stop."),
          "```", ""]
(out / "PROMPTS.md").write_text("\n".join(p), encoding="utf-8", newline="\n")
done = out / "DONE.md"
if not done.exists():
    done.write_text("# Notes from each job (newest at the end)\n", encoding="utf-8", newline="\n")
for name, title, needs, size, think, para, time, model in jobs:
    print(f"{size:6d}  {minutes(time):3d} min  {name}  {model.split(' ')[0] if model else ''}")
print(len(jobs), "jobs,", total, "minutes")
