"""Bug sweeps: debugging agents read everything the jobs added and report possible bugs. Nothing is fixed.

They start on finished code as soon as no job is left to start and an agent is free; the rest follows after the last job.
"""
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import engine
from estimate import SWEEP_PART
from evidence import Evidence, git
from queue_file import Job, same_file

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
NOT_CODE = {".md", ".txt", ".lock", ".csv", ".svg", ".log"}
PART_LINES = 450                 # added lines one agent reads; with 900 a 150k model filled its context twice and never reported
LEVEL = "high"
AGENT = "Local Debug"            # kilo-agents/local-debug.md; Kilo's own Debug agent starts at 44,000 tokens or more
BEGIN, END = "SWEEP REPORT", "END OF REPORT"
FOCUS = [
    "Read every added line and compare it with what the briefs and the code they name ask for: wrong conditions, "
    "missing cases, wrong units, off-by-one errors, wrong or missing messages.",
    "Look for what goes wrong when things do not go to plan: two things at the same moment, a crash halfway through, "
    "empty or odd input, time zones and clock changes, something stored but never read, an error nobody sees.",
    "Look at how the pieces work together: every caller of each added function, arguments left at a default, state that two "
    "places change, and tests that would still pass if the code were wrong.",
]
UNREAD = re.compile(r"^[\s*>-]*NOT READ\s*\|\s*`?([^|`<>]+?)`?\s*$", re.I | re.M)
SEVERITIES = ["high", "medium", "low"]
BUG = re.compile(r"^[\s*>-]*BUG\s*\|\s*\**(high|medium|low)\**\s*\|\s*`?([^|`]+?)`?\s*\|\s*(.+?)\s*$", re.I | re.M)


@dataclass
class Finding:
    severity: str
    file: str
    line: int
    text: str
    sweeps: set = field(default_factory=set)


def added(project, jobs):
    """(first commit's parent, {file: added lines}, {file: briefs of the jobs that touched it})."""
    order = {h: i for i, h in enumerate(git(project.folder, "rev-list", "--topo-order", "HEAD").splitlines())}
    found = [(j, h) for j in jobs for h in [project.commit_of(j)] if h in order]
    if not found:
        return "", {}, {}
    first = max((h for _, h in found), key=order.get)
    base = git(project.folder, "rev-parse", "--verify", "-q", first + "^") or EMPTY_TREE
    lines = {}
    for row in git(project.folder, "-c", "core.quotepath=off", "diff", "--numstat", "--no-renames", base, "HEAD").splitlines():
        n, _, name = row.split("\t", 2)
        if n.isdigit() and int(n) and Path(name).suffix.lower() not in NOT_CODE:
            lines[name] = int(n)
    briefs = {}
    for j, h in found:
        for name in git(project.folder, "-c", "core.quotepath=off", "show", "--format=", "--name-only", h).splitlines():
            if j.file:
                briefs.setdefault(name, []).append(j.file)
    return base, lines, briefs


def stem(f):
    """The same for a file and its test."""
    return re.sub(r"^tests?_|_?tests?$", "", Path(f).stem.lower())


def split(lines, limit=PART_LINES):
    """Parts of about `limit` added lines; a file and its test stay together."""
    groups = {}
    for f in sorted(lines):
        groups.setdefault(stem(f), []).append(f)
    parts, size = [], 0
    for _, files in sorted(groups.items()):
        n = sum(lines[f] for f in files)
        if not parts or size + n > limit:
            parts.append([])
            size = 0
        parts[-1] += files
        size += n
    return parts


def prompt(project, base, files, lines, briefs, sweep, marker):
    asked = sorted({b for f in files for b in briefs.get(f, [])})
    return "\n".join([
        "Bug sweep %s. Project folder: %s . Find bugs in code that was just added. Report only: do not change, create or "
        "delete any file, run no build, commit nothing, and ask no questions." % (marker, project.folder),
        "", "Files to check, with the lines added since commit %s:" % base[:10],
        *["- %s (%d)" % (f, lines[f]) for f in files], "",
        "See what was added with: git diff %s HEAD -- \"<file>\" . Read every added line of every file in the list." % base[:10],
        *(["The briefs that asked for this code are in local-jobs/: %s. They name the code it must match." % ", ".join(asked)] if asked else []),
        "", "Keep it short, because your context is small and is summarised when it fills up:",
        "1. Take the files one at a time. Read a file's diff once, then only the code it calls or copies, about 60 lines around it. "
        "Never open a whole large file, and never read the same thing twice.",
        "2. After each file write one short message: the file's name, then its BUG lines so far or \"no bugs\". After a summary, go on "
        "with the next file; do not start again and do not check line numbers again.",
        "3. Stay in the project folder and load no skills. Do not open libraries, jar files, build output or caches, and do not look at file times. "
        "The code compiles and its tests pass, so do not check that.",
        "4. Use about 25 tool calls at most. Then write the report, even if files are left, and name those as shown below.",
        "", "This sweep's focus: " + FOCUS[(sweep - 1) % len(FOCUS)], "",
        "Report only real bugs: say which input or situation leads to which wrong result. Before you report one, try to prove "
        "yourself wrong from what you have already read; drop it if you cannot name the wrong result. Leave out style, naming and wishes. "
        "Finding none is a fine answer.",
        "", "End with one message in exactly this form, one line per bug, and nothing after it:", BEGIN,
        "BUG | <high, medium or low> | <file path>:<line> | <what goes wrong, and when>",
        "NOT READ | <file path>   (only for a file in the list that you did not get to)", END,
        "High means lost data, or something important silently not happening. With no bugs, write only the first and last line."])


def settled(lines, busy):
    """Without the files that running jobs may still change, and without the tests of those files."""
    moving = {stem(f) for f in lines if any(same_file(f.lower(), t) for j in busy for t in j.files)}
    return {f: n for f, n in lines.items() if stem(f) not in moving}


def versions(project):
    """{file: hash of its contents} at the newest commit."""
    rows = git(project.folder, "-c", "core.quotepath=off", "ls-tree", "-r", "HEAD").splitlines()
    return {name: about.split()[2] for about, _, name in (r.partition("\t") for r in rows)}


def read_report(text):
    """The findings in an agent's last message, or None when it holds no finished report."""
    start = text.rfind(BEGIN)
    if start < 0 or END not in text[start:]:
        return None
    out = []
    for sev, where, what in BUG.findall(text[start:text.index(END, start)]):
        m = re.match(r"(.*?)(?::(\d+))?(?:[-:,–].*)?$", where.strip())
        out.append(Finding(sev.lower(), m.group(1).replace("\\", "/"), int(m.group(2) or 0), what))
    return out


def unread(text):
    """Files the agent says it did not get to."""
    return UNREAD.findall(text[text.rfind(BEGIN):])


def same_place(a, b):
    x, y = a.file.lower(), b.file.lower()
    return (x == y or x.endswith("/" + y) or y.endswith("/" + x)) and a.line and b.line and abs(a.line - b.line) <= 5


def merge(per_sweep):
    """One list; the same place reported by different sweeps becomes one finding."""
    out = []
    for s, findings in sorted(per_sweep.items()):
        for f in findings:
            twin = next((o for o in out if s not in o.sweeps and same_place(o, f)), None)
            if twin:
                twin.sweeps.add(s)
                twin.severity = min(twin.severity, f.severity, key=SEVERITIES.index)
            else:
                out.append(Finding(f.severity, f.file, f.line, f.text, {s}))
    return sorted(out, key=lambda f: (SEVERITIES.index(f.severity), -len(f.sweeps), f.file, f.line))


class Sweeps:
    """Stands in for evidence.Project and adds the sweep parts to the engine when their code is ready.

    A part is done when its agent's last message is a finished report. The plan is saved, because a part's prompt and the
    versions of the files it read must stay the same when the runner is reopened.
    """

    def __init__(self, project, records, queue, settings, plan_file, log=print):
        self.project, self.records, self.queue, self.settings, self.log = project, records, queue, settings, log
        self.plan_file, self.data = Path(plan_file), {"sweeps": settings.sweeps, "parts": [], "lines": {}, "before": None}
        if self.plan_file.is_file():
            self.data = json.loads(self.plan_file.read_text(encoding="utf-8"))
        self.jobs = [self._job(p) for p in self.data["parts"]]
        self.seen, self.complete, self.failures = None, False, 0

    def __getattr__(self, name):           # folder, branch, dirty, ...
        return getattr(self.__dict__["project"], name)

    def _save(self):
        self.plan_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.plan_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        tmp.replace(self.plan_file)

    @staticmethod
    def _job(p):
        return Job(p["number"], p["title"], p["prompt"], level=LEVEL, file=p["marker"], files={p["marker"]}, agent=AGENT,
                   time="about %d minutes" % SWEEP_PART, reads_only=True)

    def part(self, number):
        return next((p for p in self.data["parts"] if p["number"] == number), None)

    # ---- planning
    def queue_done(self, eng):
        return all(self._over(eng, j) for j in self.queue)

    def _over(self, eng, job):
        """In a long-range run a job that was set aside, and whatever waits for it, does not hold up the check of the rest."""
        return eng.given_up(job.number) if self.settings.long_range else eng.states[job.number].status in (engine.DONE, engine.SKIPPED)

    def more(self, eng):
        """The engine asks this before it starts anything."""
        want = self.settings.sweeps
        if want != self.data["sweeps"]:
            for p in self.data["parts"]:
                if eng.states[p["number"]].status == engine.PENDING:
                    eng.states[p["number"]].selected = p["sweep"] <= want
            self.data["sweeps"] = want
            self._save()
        busy = [j for j in self.queue if eng.states[j.number].status == engine.RUNNING]
        if not want or any(j not in busy and not self._over(eng, j) for j in self.queue):
            return
        now = (want, tuple(j.number for j in busy))
        if now == self.seen or busy and len(eng.running()) >= eng.limit():
            return
        try:
            new = self._plan(eng, busy, want)
        except Exception as e:
            self.failures += 1
            if self.failures < 3:
                raise                      # the worker says so and tries again
            self.log("The bug sweep could not be planned: %s" % e)
            new = []
        self.seen, self.complete = now, not busy
        if new:
            self.log("%s Bug sweep: %d parts added" % (
                "Only job %s is still running, so a free agent starts looking for bugs in the finished code."
                % ", ".join("%02d" % j.number for j in busy) if busy else "All jobs are done.", len(new)))
        elif not busy and not self.jobs:
            self.log("Bug sweep skipped: no added code was found")

    def _plan(self, eng, busy, want):
        """Parts for every added file that no part of the same sweep has read, or will read, in its present version."""
        base, lines, briefs = added(self.project, self.queue)
        now, parts = versions(self.project), self.data["parts"]
        for p in parts:
            if eng.states[p["number"]].status == engine.PENDING:
                p["files"] = {f: now.get(f, "") for f in p["files"]}
        ready, number, new = settled(lines, busy), max(j.number for j in eng.jobs), []
        for s in range(1, want + 1):
            mine = [p for p in parts if p["sweep"] == s]
            read = {x for p in mine for x in p["files"].items()}
            left = {f: n for f, n in ready.items() if (f, now.get(f, "")) not in read}
            for i, files in enumerate(split(left), len(mine) + 1):
                number += 1
                marker = "sweep-%d-part-%02d" % (s, i)
                names = ", ".join(sorted({Path(f).stem for f in files if "test" not in Path(f).stem.lower()} or {Path(files[0]).stem}))
                new.append({"number": number, "sweep": s, "marker": marker, "title": "Sweep %d, part %d: %s" % (s, i, names),
                            "prompt": prompt(self.project, base, files, lines, briefs, s, marker),
                            "files": {f: now.get(f, "") for f in files}})
        if not self.data["before"] or not any(r.reads_only for r in eng.running()):
            self.data["before"] = self._changes()
        self.data.update(parts=parts + new, lines=lines, head=self.project.head())
        self._save()                       # before the engine knows them, so saved progress never lacks its parts
        jobs = [self._job(p) for p in new]
        self.jobs = self.jobs + jobs
        eng.add(jobs)
        for j, p in zip(jobs, new):
            self._pick_up(eng, j, p["files"])
        return new

    def _pick_up(self, eng, job, files):
        """Use a chat that already got this very prompt, if the files have not changed since."""
        chat = self.records.latest(job.prompt)
        span = chat and self.records.span(chat.id)
        if not span or span[0] < int(git(self.folder, "log", "-1", "--format=%ct", "HEAD", "--", *files) or 0):
            return
        s, found = eng.states[job.number], read_report(self.records.last_text(chat.id))
        if found is not None:
            s.session, s.work_session, s.status, s.detail = chat.id, chat.work_session, engine.DONE, self._count(found)
        elif self.records.status(chat.id).kind == "working" and time.time() - span[1] < self.settings.stall_minutes * 60:
            eng.resume(job.number)

    def _changes(self):
        """What git sees as changed outside local-jobs, with the contents of changed tracked files."""
        rest = ("--", ".", ":(exclude)" + self.jobs_dir.name)
        return [git(self.folder, "status", "--porcelain", *rest).splitlines(),
                hashlib.sha1(git(self.folder, "diff", "HEAD", *rest).encode()).hexdigest()]

    # ---- what the engine asks a project
    def baseline(self, number):
        return {"sweep": True} if self.part(number) else self.project.baseline(number)

    def already_done(self, job):
        return not job.reads_only and self.project.already_done(job)

    def check(self, job, base, only_one):
        if not job.reads_only:
            return self.project.check(job, base, only_one)
        f = self.findings(job)
        return Evidence(False, False) if f is None else Evidence(True, True, detail=self._count(f))

    @staticmethod
    def _count(found):
        return "%d possible bug%s" % (len(found), "" if len(found) == 1 else "s")

    def _text(self, job):
        s = self.records.latest(job.prompt)
        return self.records.last_text(s.id) if s else ""

    def findings(self, job):
        return read_report(self._text(job))

    def report(self):
        """(lines for the log, path of the full report)."""
        parts = [p for p in self.data["parts"] if p["sweep"] <= self.settings.sweeps]
        per, missing, skipped = {s: [] for s in range(1, self.settings.sweeps + 1)}, [], []
        for j in (j for j in self.jobs if self.part(j.number) in parts):
            f = self.findings(j)
            if f is None:
                missing.append(j.file)
            else:
                per[int(j.file.split("-")[1])] += f
                skipped += ["%s (%s)" % (Path(u).name, j.file) for u in unread(self._text(j))]
        found = merge(per)
        count = lambda k: sum(f.severity == k for f in found)
        out = ["BUG SWEEP REPORT: %d possible bug%s in %d files (%d added lines)" % (
            len(found), "" if len(found) == 1 else "s", len(self.data["lines"]), sum(self.data["lines"].values()))]
        out.append("  " + ", ".join("sweep %d found %d" % (s, len(f)) for s, f in per.items()))
        if found:
            twice = sum(len(f.sweeps) > 1 for f in found)
            out.append("  %d high, %d medium, %d low; %d reported by more than one sweep" % (*map(count, SEVERITIES), twice))
        if missing:
            out.append("  NOT CHECKED: %s gave no report" % ", ".join(missing))
        if skipped:
            out.append("  NOT READ by its agent: " + ", ".join(skipped))
        first, again = {}, set()
        for p in parts:
            again |= {f for f, v in p["files"].items() if first.setdefault((p["sweep"], f), v) != v}
        if again:
            out.append("  Changed after a first reading and read again (older line numbers may be off): " + ", ".join(sorted(again)))
        if self.data["head"] != self.project.head() or self.data["before"] != self._changes():
            out.append("  WARNING: project files changed while the sweeps ran; look at git status")
        rows = [(f, " (sweeps %s)" % ", ".join(map(str, sorted(f.sweeps))) if len(f.sweeps) > 1 else "") for f in found]
        path = self.project.jobs_dir / "SWEEPS.md"
        path.write_text("\n".join(["# Bug sweep at commit %s" % self.project.head()[:10], "",
                                   "Claims by the debugging agents, not confirmed bugs. Nothing was changed.", "",
                                   *[l.strip() + "  " for l in out], "",
                                   *["- [ ] **%s** `%s:%d`%s: %s" % (f.severity, f.file, f.line, more, f.text) for f, more in rows], ""]),
                        encoding="utf-8")
        out += ["  %-6s %s:%d%s  %s" % (f.severity, Path(f.file).name, f.line, more, f.text[:160]) for f, more in rows[:12]]
        if len(rows) > 12:
            out.append("  ... and %d more" % (len(rows) - 12))
        out.append("  These are claims, not confirmed bugs. Full list: %s" % path)
        return out, path
