"""Check a queue before it runs for days with nobody there, and say how long it really lasts.

    python check_long.py "<project>/local-jobs/PROMPTS.md" --agents 2 [--days 5] [--pace 1.3] [--runner FOLDER]

--pace    real time against planned time. 1.3 comes from 30 finished jobs (2 projects, Bonsai, December 2026).
--runner  Kilo Runner's folder; its own parser is used, so this tests what will really run.
Lines starting with ! must be fixed. Exit code 1 while there are any.
"""
import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

LONGEST = 45             # planned minutes; the runner ends a try after 2 hours
BETWEEN = 1              # minutes between two jobs of one agent


def minutes(job):
    m = re.search(r"\d+", job.time)
    return int(m.group()) if m else 0


def play(jobs, agents, pace, overlap, lost=()):
    """(hours, finished jobs), playing the queue the way the runner does. lost: jobs that fail for good."""
    by, todo, busy, done, now = {j.number: j for j in jobs}, [j for j in jobs if j.number not in lost], {}, set(), 0.0
    while True:
        for j in list(todo):
            if len(busy) < agents and j.needs <= done and all(overlap(j, by[n]) for n in busy):
                busy[j.number] = now + minutes(j) * pace + BETWEEN
                todo.remove(j)
        if not busy:
            return now / 60, done
        n = min(busy, key=busy.get)
        now = busy.pop(n)
        done.add(n)


def dependents(jobs):
    """{job: every job that directly or indirectly needs it}"""
    out = {j.number: set() for j in jobs}
    for j in jobs:
        seen, stack = set(), list(j.needs)
        by = {x.number: x for x in jobs}
        while stack:
            n = stack.pop()
            if n not in seen:
                seen.add(n)
                out[n].add(j.number)
                stack += by[n].needs
    return out


def problems(jobs, path, queue_file, agents):
    out, nums, below = [], {j.number for j in jobs}, dependents(jobs)
    say = lambda j, t: out.append("job %02d: %s" % (j.number, t))
    for j in jobs:
        f = path.parent / j.file
        if not j.file or not f.is_file():
            say(j, "its brief is missing")
            continue
        text = f.read_text(encoding="utf-8-sig")
        if j.needs_text:
            m = re.search(r"\bjobs?\s+((?:\d+(?:\s*(?:to|-|–|,|and|&)\s*)*)+)", j.needs_text, re.I)
            wanted = queue_file.numbers(m.group(1)) if m else set()
            if wanted - nums:
                say(j, "needs %s, which is not in this queue. The runner would ignore that need" % sorted(wanted - nums))
            if not j.needs:
                say(j, 'its Needs line names no job the runner can read: "%s"' % j.needs_text)
        if any(n >= j.number for n in j.needs):
            say(j, "needs a job with a higher number")
        if not j.files:
            say(j, "no edited file in backticks under Where, so it can never run beside another")
        if not j.commit_message:
            say(j, "no commit message")
        if not minutes(j):
            say(j, "no estimated time")
        elif minutes(j) > LONGEST:
            say(j, "planned for %d minutes; split it (at most %d, because a try ends after 2 hours)" % (minutes(j), LONGEST))
        if agents > 1 and j.alone == "strict":
            say(j, "runs alone. The runner starts other jobs around it, so it would wait until almost everything else is done")
        if below[j.number] and not re.search(r"^\*\*If stuck:\*\*\s*\S", text, re.M):
            say(j, "%d jobs wait for it, but it has no If stuck line" % len(below[j.number]))
        if re.search(r"\b(ask|check with|wait for) (the user|me|Claude)\b", text, re.I):
            say(j, "tells the agent to ask or wait for someone. Nobody is there")
    for m, n in Counter(j.commit_message for j in jobs if j.commit_message).items():
        if n > 1:
            out.append('%d jobs share the commit message "%s"' % (n, m))
    stop = queue_file.check_point(path)
    if stop:
        out.append("the schedule says to stop for a Check after job %02d, so the runner would not tick the later jobs" % stop)
    return out


def project_problems(path):
    folder, conf, out = path.parent.parent, path.parent / "job.json", []
    git = lambda *a: subprocess.run(["git", "-C", str(folder), *a], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
    if not conf.is_file():
        return ["job.json is missing"]
    c = json.loads(conf.read_text(encoding="utf-8-sig"))
    if git("rev-parse", "--abbrev-ref", "HEAD") != c.get("branch"):
        out.append("the project is not on branch %s" % c.get("branch"))
    if git("status", "--porcelain"):
        out.append("the project has uncommitted changes")
    if not c.get("fixed"):
        out.append('job.json has no "fixed" list, so agents could change the contract and the acceptance tests')
    for f in c.get("fixed", []):
        if not (folder / f).exists():
            out.append('"fixed" names %s, which does not exist' % f)
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("prompts", type=Path)
    a.add_argument("--agents", type=int, required=True)
    a.add_argument("--days", type=float, default=0)
    a.add_argument("--pace", type=float, default=1.3)
    a.add_argument("--runner", type=Path, default=Path(__file__).resolve().parents[3])
    a = a.parse_args()
    if not (a.runner / "queue_file.py").is_file():
        sys.exit("Kilo Runner is not in %s; give its folder with --runner" % a.runner)
    sys.path.insert(0, str(a.runner))
    import queue_file
    try:
        jobs = queue_file.load(a.prompts)
    except (OSError, ValueError) as e:
        sys.exit("! " + str(e))
    bad = problems(jobs, a.prompts, queue_file, a.agents) + project_problems(a.prompts.resolve())
    for b in bad:
        print("! " + b)
    for n in range(a.agents, 0, -1):
        h, done = play(jobs, n, a.pace, queue_file.may_overlap)
        print("%d at once: about %.0f hours (%.1f days) for %d jobs" % (n, h, h / 24, len(done)))
        if n == a.agents and a.days and h < a.days * 24:
            print("  That fills %.0f%% of %g days. The PC is idle after that, unless another queue follows" % (100 * h / 24 / a.days, a.days))
    below = dependents(jobs)
    print("Jobs that would hold up the most others if they failed for good:")
    for n in sorted(below, key=lambda n: -len(below[n]))[:5]:
        if below[n]:
            print("  job %02d: %d of %d would still run" % (n, len(play(jobs, a.agents, a.pace, queue_file.may_overlap, {n})[1]), len(jobs)))
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
