"""One private working copy per job, so several agents can work on one project at once.

    python local-jobs/job.py start 05            make (or reopen) the copy for job 05
    python local-jobs/job.py test 05 SomeTest    run one test module or class in that copy
    python local-jobs/job.py finish 05           commit, bring in the others' work, run everything, merge, write the note
    python local-jobs/job.py stop 05             could not finish: write the note, merge nothing, keep the copy
    python local-jobs/job.py fresh 05            an earlier agent left a mess: save its work as a patch, begin again

Settings are in job.json beside this file:
  branch     the branch finished jobs are merged into; it must be checked out in the project folder
  copies     folder for the copies, relative to the project folder
  bring      untracked files a copy needs (never secrets)
  allowed    only paths starting with one of these may change
  fixed      optional: paths starting with one of these may never change, even inside allowed
  test, all  commands run from the copy's folder; {name} is the test module or class
  show       regular expression: which output lines are printed
  failures   optional: JUnit XML files (glob) used to print what failed

A brief may name tests that must also pass before its job is merged: **Accept:** `TestOne`, `TestTwo`

A job that writes locked tests for later jobs names both of these:
  **Writes tests:** `tests/accept/test_one.py`    the only fixed files this job may change (exact paths)
  **Must fail:** `TestOne`                        must run, fail and print "not implemented" before the merge
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
CONF = json.loads((HERE / "job.json").read_text(encoding="utf-8"))
WAIT = 1500      # seconds to wait for another agent's build


def fail(text):
    print("STOPPED: " + text)
    sys.exit(1)


def git(where, *args, check=True):
    r = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        fail("git %s: %s" % (" ".join(args[:2]), (r.stderr or r.stdout).strip()[:600]))
    return r.stdout.strip() if check else r


class Lock:
    """One build or merge at a time. The operating system frees it if the holder dies."""

    def __enter__(self):
        self.f = open(HERE / ".job.lock", "a+")
        end, told = time.time() + WAIT, False
        while True:
            try:
                self.f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.time() > end:
                    fail("another job's build has been running too long. Run the same command again later")
                if not told:
                    print("Waiting for another job's build...", flush=True)
                    told = True
                time.sleep(1)

    def __exit__(self, *_):
        if os.name == "nt":
            import msvcrt
            self.f.seek(0)
            msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        self.f.close()


def failures(copy, since):
    pattern = CONF.get("failures")
    for x in sorted(copy.glob(pattern)) if pattern else []:
        if x.stat().st_mtime < since:
            continue
        for case in ET.parse(x).getroot().iter("testcase"):
            bad = case.find("failure") if case.find("failure") is not None else case.find("error")
            if bad is not None:
                lines = [l for l in (bad.text or bad.get("message") or "").splitlines() if l.strip()]
                where = next((l.strip() for l in lines[1:] if case.get("classname", "?").split(".")[-1] in l), "")
                print("FAILED %s.%s\n  %s\n  %s" % (case.get("classname", "").split(".")[-1], case.get("name"),
                                                   " ".join(lines[:1])[:400], where))


def named(text, label):
    """The backticked names on a brief's **label:** line."""
    line = re.search(r"^\*\*%s:\*\*(.*)$" % label, text, re.M)
    return re.findall(r"`([\w.:/\\-]+)`", line.group(1)) if line else []


def run(copy, command, seen=None):
    began = time.time()
    r = subprocess.run(command, cwd=copy, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if seen is not None:
        seen.append(r.stdout + "\n" + r.stderr)
    lines = [l for l in (r.stdout + "\n" + r.stderr).splitlines() if re.search(CONF["show"], l)]
    for l in lines[:30]:
        print(l[:400].replace(str(copy) + os.sep, ""))
    if len(lines) > 30:
        print("... and %d more lines" % (len(lines) - 30))
    if r.returncode:
        failures(copy, began - 2)
        if not lines:
            print("\n".join((r.stdout + r.stderr).strip().splitlines()[-12:]))
    print("exit %d (%d s)" % (r.returncode, time.time() - began))
    return r.returncode


def changed(copy):
    # -uall lists new files one by one; -z keeps odd names intact
    out, skip, files = git(copy, "-c", "core.quotepath=off", "status", "--porcelain", "-uall", "-z"), False, []
    for item in out.split("\0"):
        if skip or not item:
            skip = False
            continue
        code, path = (item[:2], item[3:]) if item[2:3] == " " else (" " + item[:1], item[2:])
        files.append(path)
        skip = "R" in code
    return [f for f in files if f != "NOTE.md"]


def add_note(job, copy, commit):
    text = (copy / "NOTE.md").read_text(encoding="utf-8-sig").strip()
    text = re.sub(r"\A#+.*\n?", "", text).strip()          # its own heading, if it wrote one
    text = re.sub(r"(?m)^#+\s*", "", text)                 # headings inside would look like other jobs' notes
    title = brief(job).read_text(encoding="utf-8-sig").splitlines()[0].split(":", 1)[-1].strip()
    with open(HERE / "DONE.md", "a", encoding="utf-8", newline="\n") as f:
        f.write("\n## Job %s: %s\nCommit: %s\n%s\n" % (job, title, commit, text))


def brief(job):
    found = sorted(HERE.glob(job + "-*.md"))
    if not found:
        fail("there is no job " + job)
    return found[0]


def remove(copy):
    """Delete a finished copy. git cannot: build folders pass Windows' 260-character path limit."""
    def writable(f, path, _):
        os.chmod(path, 0o700)
        f(path)
    try:
        shutil.rmtree(("\\\\?\\" if os.name == "nt" else "") + str(copy), onerror=writable)
    except OSError as e:
        print("(The finished copy could not be fully deleted: %s. This does not matter.)" % e)


def need_note(copy):
    if not (copy / "NOTE.md").is_file() or not (copy / "NOTE.md").read_text(encoding="utf-8-sig").strip():
        fail("write your note first, in " + str(copy / "NOTE.md"))


def start(job, copy, branch):
    brief(job)
    if git(PROJECT, "rev-parse", "--abbrev-ref", "HEAD") != CONF["branch"]:
        fail("the project folder is not on branch " + CONF["branch"])
    if copy.is_dir():
        print("This job was started before. Carry on from what is there:")
        print("\n".join("  " + f for f in changed(copy)) or "  (no changes yet)")
    else:
        with Lock():
            git(PROJECT, "worktree", "prune")
            if git(PROJECT, "rev-parse", "-q", "--verify", "refs/heads/" + branch, check=False).returncode == 0:
                git(PROJECT, "worktree", "add", str(copy), branch)
            else:
                git(PROJECT, "worktree", "add", "-b", branch, str(copy), CONF["branch"])
            for f in CONF.get("bring", []):
                if (PROJECT / f).is_file():
                    (copy / f).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(PROJECT / f, copy / f)
    print("Your copy: %s\nRead and edit files only there." % copy)


def fresh(job, copy):
    """Back to the merged state. The earlier work goes to local-jobs/old, so nothing is lost."""
    files, old = changed(copy), HERE / "old"
    base = git(copy, "merge-base", CONF["branch"], "HEAD")
    old.mkdir(exist_ok=True)
    save = old / ("job-%s-%s" % (job, time.strftime("%Y%m%d-%H%M%S")))
    if files:
        git(copy, "add", "-A", "--", *files)
    git(copy, "diff", "--cached", "--binary", "--output=" + str(save) + ".patch", base)
    if (copy / "NOTE.md").is_file():
        shutil.move(str(copy / "NOTE.md"), str(save) + ".md")
    git(copy, "reset", "-q", "--hard", CONF["branch"])
    print("The earlier work is saved in %s.patch. Your copy is like new: %s" % (save, copy))


def finish(job, copy, branch):
    need_note(copy)
    files = changed(copy)
    text = brief(job).read_text(encoding="utf-8-sig")
    writes = named(text, "Writes tests")
    wrong = [f for f in files if not any(f.startswith(a) for a in CONF["allowed"])
             or (f not in writes and any(f.startswith(a) for a in CONF.get("fixed", [])))]
    if wrong:
        fail("these files are outside what jobs may change; undo them: " + ", ".join(wrong[:10]))
    if writes and not named(text, "Must fail"):
        fail("the brief writes tests but has no Must fail line")
    m = re.search(r"^\*\*Commit message:\*\*\s*`?(.+?)`?\s*$", text, re.M)
    if not m:
        fail("the brief has no commit message")
    with Lock():
        if git(PROJECT, "rev-parse", "--abbrev-ref", "HEAD") != CONF["branch"]:
            fail("the project folder is not on branch " + CONF["branch"])
        ahead = int(git(copy, "rev-list", "--count", CONF["branch"] + "..HEAD"))
        if files:
            git(copy, "add", "--", *files)
            git(copy, "commit", "-q", "-m", m.group(1), *(["--amend"] if ahead else []))
        elif not ahead:
            fail("nothing was changed in your copy, so there is nothing to finish")
        if git(copy, "rebase", "-q", CONF["branch"], check=False).returncode:
            names = git(copy, "diff", "--name-only", "--diff-filter=U")
            git(copy, "rebase", "--abort")
            fail("another job changed the same lines in: %s. Run the stop command and say so in your note" % names)
        if run(copy, CONF["all"]):
            fail("not merged. Fix what is listed above in your copy, then run finish again")
        for name in named(text, "Accept"):
            print("Acceptance test " + name)
            if run(copy, CONF["test"].replace("{name}", name)):
                fail("not merged. The acceptance test %s must pass, and it may not be changed. Fix your code, then run finish again" % name)
        for name in named(text, "Must fail"):
            print("Test that must fail for now: " + name)
            out = []
            if not run(copy, CONF["test"].replace("{name}", name), out):
                fail("not merged. %s passed, but the feature is not written yet, so it tests nothing. Make it check the brief's examples" % name)
            if not re.search(r"not[ _]?implemented", out[0], re.I):
                fail('not merged. %s failed without reaching a stub ("not implemented"): it probably does not build or has a mistake. Fix it' % name)
        left = changed(copy)
        if left:
            fail("the build changed files that are not committed: " + ", ".join(left[:10]))
        git(PROJECT, "merge", "-q", "--ff-only", branch)
        commit = git(PROJECT, "rev-parse", "--short", "HEAD")
        add_note(job, copy, commit)
        remove(copy)
        git(PROJECT, "worktree", "prune", check=False)
        git(PROJECT, "branch", "-d", branch, check=False)
    print("DONE: merged as %s and the note is written. Stop here." % commit)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 3 or sys.argv[1] not in ("start", "test", "finish", "stop", "fresh") or not sys.argv[2].isdigit():
        print(__doc__)
        sys.exit(2)
    what, job = sys.argv[1], "%02d" % int(sys.argv[2])
    copy, branch = (PROJECT / CONF["copies"] / job).resolve(), "job-" + job
    if what == "start":
        return start(job, copy, branch)
    if not copy.is_dir():
        fail("job %s has no copy. Either run start first, or it is already finished (see DONE.md)" % job)
    if what == "test":
        if len(sys.argv) < 4 or not re.fullmatch(r"[\w.:/\\-]+", sys.argv[3]):
            fail("name one test, for example: test %s SomeTest" % job)
        with Lock():
            code = run(copy, CONF["test"].replace("{name}", sys.argv[3]))
        sys.exit(code)
    if what == "fresh":
        return fresh(job, copy)
    if what == "finish":
        return finish(job, copy, branch)
    need_note(copy)
    with Lock():
        add_note(job, copy, "none (not finished; work is in %s)" % copy)
    print("Note written, nothing merged. Stop here.")


if __name__ == "__main__":
    main()
