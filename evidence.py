"""Did a job really finish? Its DONE.md note plus a commit."""
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import queue_file

NO_WINDOW = 0x08000000


@dataclass
class Evidence:
    note: bool
    commit: bool
    note_text: str = ""
    detail: str = ""          # shown for a finished job


def git(folder, *args):
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=30, creationflags=NO_WINDOW)
    return r.stdout.strip() if r.returncode == 0 else ""


def norm(s):
    return re.sub(r"\W+", " ", s).strip().lower()


class Project:
    def __init__(self, prompts_path):
        self.jobs_dir = Path(prompts_path).parent
        self.folder = self.jobs_dir.parent
        self.done_file = self.jobs_dir / "DONE.md"

    def head(self):
        return git(self.folder, "rev-parse", "HEAD")

    def branch(self):
        return git(self.folder, "rev-parse", "--abbrev-ref", "HEAD")

    def last_commit(self):
        return git(self.folder, "log", "-1", "--format=%h %s")

    def back_up(self, folder):
        """Copy the current branch's history to a bare repository in another place. Never overwrites: a rewritten history fails."""
        to, branch = Path(folder) / (self.folder.name + ".git"), self.branch()
        for args in ([["init", "-q", "--bare", str(to)]] if not (to / "HEAD").is_file() else []) + [
                ["-C", str(self.folder), "push", "-q", str(to), "refs/heads/%s:refs/heads/%s" % (branch, branch)]]:
            r = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                               stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            if r.returncode:
                raise RuntimeError((r.stderr or r.stdout).strip()[:300])

    def dirty(self):
        return bool(git(self.folder, "status", "--porcelain", "--untracked-files=no"))

    def notes(self, number):
        """Every DONE.md section headed 'Job NN'."""
        try:
            text = self.done_file.read_text(encoding="utf-8-sig", errors="replace")
        except FileNotFoundError:
            return []
        parts = re.split(r"(?m)^(?=#{1,4}\s|\*\*Job\s)", text)
        return [p.strip() for p in parts if re.match(r"(?i)(#{1,4}\s*|\*\*)job\s*0*%d\b" % number, p)]

    def baseline(self, number):
        return {"head": self.head(), "notes": len(self.notes(number))}

    def check(self, job, base, only_one):
        """only_one: no other agent has run since this job started, so any new commit is its own."""
        notes = self.notes(job.number)
        note = len(notes) > base.get("notes", 0)
        commit = False
        if base.get("head"):
            log = git(self.folder, "log", "--name-only", "--format=%x01%s", base["head"] + "..HEAD")
        else:
            log = git(self.folder, "log", "--name-only", "--format=%x01%s")
        entries = [e.strip().splitlines() for e in log.split("\x01") if e.strip()]
        want = norm(job.commit_message)
        for lines in entries:
            touched = {l.strip().lower() for l in lines[1:] if l.strip()}
            if only_one or (want and norm(lines[0])[:50] == want[:50]) or any(
                    t == f or t.endswith("/" + f) for t in touched for f in job.files):
                commit = True
        return Evidence(note, commit, notes[-1] if note else "")

    def commit_of(self, job):
        """The full hash of a job's commit: the one its note names, or the one with the brief's message; else ''."""
        notes = self.notes(job.number)
        if not notes:
            return ""
        for h in re.findall(r"\b[0-9a-f]{7,40}\b", notes[-1]):
            full = git(self.folder, "rev-parse", "--verify", "-q", h + "^{commit}")
            if full:
                return full
        want = norm(job.commit_message)
        for row in git(self.folder, "log", "-500", "--format=%H %s").splitlines() if want else []:
            if norm(row[41:])[:50] == want[:50]:
                return row[:40]
        return ""

    def already_done(self, job):
        """Finished before the runner looked: its note is there and so is its commit."""
        return bool(self.commit_of(job))


def queue_problems(path):
    """Why this queue could not start by itself, as a list of sentences."""
    try:
        queue_file.load(path)
    except (OSError, ValueError) as e:
        return ["it cannot be read: %s" % e]
    p, out = Project(path), []
    if not p.head():
        out.append("its project has no git history")
    conf = p.jobs_dir / "job.json"
    if conf.is_file():
        try:
            want = json.loads(conf.read_text(encoding="utf-8-sig")).get("branch", "")
        except ValueError:
            want = ""
            out.append("job.json cannot be read")
        if want and want != p.branch():
            out.append("the project is on branch %s, but the queue needs %s" % (p.branch() or "(none)", want))
    if p.dirty():
        out.append("the project has uncommitted changes")
    return out
