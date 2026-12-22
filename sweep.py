"""Bug sweeps: after the queue, debugging agents read everything the jobs added and report possible bugs. Nothing is fixed."""
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from estimate import SWEEP_PART
from evidence import Evidence, git
from queue_file import Job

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


def split(lines, limit=PART_LINES):
    """Parts of about `limit` added lines; a file and its test stay together."""
    stem = lambda f: re.sub(r"^tests?_|_?tests?$", "", Path(f).stem.lower())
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


def make_jobs(project, queue_jobs, sweeps):
    base, lines, briefs = added(project, queue_jobs)
    parts, jobs = split(lines), []
    for s in range(1, sweeps + 1):
        for p, files in enumerate(parts, 1):
            marker = "sweep-%d-part-%02d" % (s, p)
            names = ", ".join(sorted({Path(f).stem for f in files if "test" not in Path(f).stem.lower()} or {Path(files[0]).stem}))
            jobs.append(Job(len(jobs) + 1, "Sweep %d of %d, part %d of %d: %s" % (s, sweeps, p, len(parts), names),
                            prompt(project, base, files, lines, briefs, s, marker), level=LEVEL, file=marker,
                            files={marker}, agent=AGENT, time="about %d minutes" % SWEEP_PART))
    return jobs, lines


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


class SweepProject:
    """Stands in for evidence.Project: a part is done when its agent's last message is a finished report."""

    def __init__(self, project, records, jobs, lines, sweeps, state_dir):
        self.project, self.records, self.jobs, self.lines, self.sweeps = project, records, jobs, lines, sweeps
        self.folder, self.branch, self.dirty = project.folder, project.branch, project.dirty
        key = hashlib.sha1((project.head() + "\0".join(j.prompt for j in jobs)).encode()).hexdigest()[:12]
        self.state_file = Path(state_dir) / ("%s-sweep-%s.json" % (project.folder.name, key))
        self.before_file = self.state_file.with_suffix(".before")
        if not self.before_file.is_file():
            self.before_file.parent.mkdir(parents=True, exist_ok=True)
            self.before_file.write_text(json.dumps(self._files()), encoding="utf-8")

    def _files(self):
        """What git sees as changed, with the contents of changed tracked files."""
        status = [l for l in git(self.folder, "status", "--porcelain").splitlines() if not l.endswith("SWEEPS.md")]
        return [git(self.folder, "rev-parse", "HEAD"), status,
                hashlib.sha1(git(self.folder, "diff", "HEAD").encode()).hexdigest()]

    def baseline(self, number):
        return {"sweep": True}

    def already_done(self, job):
        return False

    def _text(self, job):
        s = self.records.latest(job.prompt)
        return self.records.last_text(s.id) if s else ""

    def findings(self, job):
        return read_report(self._text(job))

    def check(self, job, base, only_one):
        f = self.findings(job)
        if f is None:
            return Evidence(False, False)
        return Evidence(True, True, detail="%d possible bug%s" % (len(f), "" if len(f) == 1 else "s"))

    def report(self):
        """(lines for the log, path of the full report)."""
        per, missing, skipped = {s: [] for s in range(1, self.sweeps + 1)}, [], []
        for j in self.jobs:
            f = self.findings(j)
            if f is None:
                missing.append(j.file)
            else:
                per[int(j.file.split("-")[1])] += f
                skipped += ["%s (%s)" % (Path(u).name, j.file) for u in unread(self._text(j))]
        found = merge(per)
        count = lambda k: sum(f.severity == k for f in found)
        out = ["BUG SWEEP REPORT: %d possible bug%s in %d files (%d added lines)" % (
            len(found), "" if len(found) == 1 else "s", len(self.lines), sum(self.lines.values()))]
        out.append("  " + ", ".join("sweep %d found %d" % (s, len(f)) for s, f in per.items()))
        if found:
            twice = sum(len(f.sweeps) > 1 for f in found)
            out.append("  %d high, %d medium, %d low; %d reported by more than one sweep" % (*map(count, SEVERITIES), twice))
        if missing:
            out.append("  NOT CHECKED: %s gave no report" % ", ".join(missing))
        if skipped:
            out.append("  NOT READ by its agent: " + ", ".join(skipped))
        if json.loads(self.before_file.read_text(encoding="utf-8")) != self._files():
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
