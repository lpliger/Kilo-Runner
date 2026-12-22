"""Read a /local-handoff queue: PROMPTS.md plus the job briefs beside it."""
import re
from dataclasses import dataclass, field
from pathlib import Path

LEVELS = ["off", "low", "medium", "high", "xhigh", "max"]
JOB_HEAD = re.compile(r"^## Job (\d+)\s*:\s*(.+?)\s*$")
FIELD = re.compile(r"^(Thinking effort|Parallel|Needs|Estimated time|Model):\s*(.*)$")
PATHLIKE = re.compile(r"`([\w./\\ -]*[\w-]\.[A-Za-z][\w]{0,7})`")
SPEED_REASON = re.compile(r"one session at a time|two sessions|prompt cache|same server", re.I)


@dataclass
class Job:
    number: int
    title: str
    prompt: str
    level: str = ""
    needs: set = field(default_factory=set)
    needs_text: str = ""
    parallel: str = ""
    time: str = ""
    file: str = ""            # brief's file name, e.g. 03-task-create.md
    commit_message: str = ""
    files: set = field(default_factory=set)
    agent: str = ""           # overrides the agent mode in Settings
    reads_only: bool = False  # a bug sweep part: never commits

    @property
    def alone(self):
        """'' | 'speed' (the concurrency setting may override) | 'strict'."""
        if not self.parallel.lower().startswith("run alone"):
            return ""
        return "speed" if SPEED_REASON.search(self.parallel) else "strict"

    @property
    def partners(self):
        """Job numbers explicitly allowed beside this one, or None when no list is given."""
        m = re.search(r"one of these jobs:\s*([^.]*)", self.parallel, re.I)
        return numbers(m.group(1)) if m else None


def numbers(text):
    """Job numbers in '01, 02 and 05 to 07'."""
    out = set()
    for a, b in re.findall(r"(\d+)(?:\s*(?:to|-|–)\s*(\d+))?", text):
        out.update(range(int(a), int(b or a) + 1))
    return out


def parse_needs(text, number, all_numbers):
    if re.search(r"every earlier job|all earlier jobs", text, re.I):
        return {n for n in all_numbers if n < number}
    # only the job list itself: "job 05 committed (port 8090 ...)" must not add 8090
    m = re.search(r"\bjobs?\s+((?:\d+(?:\s*(?:to|-|–|,|and|&)\s*)*)+)", text, re.I)
    return {n for n in numbers(m.group(1)) if n in all_numbers and n != number} if m else set()


def brief_details(text):
    """(files the job edits, commit message) from a brief."""
    files = set()
    for m in re.finditer(r"^\*\*(Where|Create|Edit|Files|Change)[^*]*\*\*(.*?)(?=^\*\*[A-Z]|\Z)", text, re.M | re.S):
        body = re.sub(r"```.*?```", "", m.group(2), flags=re.S)
        for p in PATHLIKE.findall(body):
            p = p.replace("\\", "/").strip().lower()
            if not p.endswith("done.md"):
                files.add(p)
    c = re.search(r"^\*\*Commit message:\*\*\s*`?(.+?)`?\s*$", text, re.M)
    return files, (c.group(1).strip() if c else "")


def same_file(a, b):
    """True when two brief paths can mean one file ('cli.py' and 'autotune/cli.py')."""
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def load(prompts_path):
    path = Path(prompts_path)
    jobs, cur, fence = [], None, None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if fence is not None:
            if line.startswith("```"):
                cur.prompt, fence = "\n".join(fence).strip(), None
            else:
                fence.append(line)
            continue
        h = JOB_HEAD.match(line)
        if h:
            cur = Job(int(h.group(1)), h.group(2), "")
            jobs.append(cur)
        elif cur and line.startswith("```") and not cur.prompt:
            fence = []
        elif cur and (f := FIELD.match(line)):
            key, val = f.groups()
            if key == "Thinking effort":
                word = re.split(r"[^a-z]", val.lower(), maxsplit=1)[0]
                cur.level = word if word in LEVELS else ""
            elif key == "Parallel":
                cur.parallel = val
            elif key == "Needs":
                cur.needs_text = val
            elif key == "Estimated time":
                cur.time = val
    if not jobs:
        raise ValueError("No '## Job NN: title' sections found in " + str(path))
    bad = [j.number for j in jobs if not j.prompt]
    if bad:
        raise ValueError("No prompt block for job(s) %s" % bad)
    nums = [j.number for j in jobs]
    if len(set(nums)) != len(nums):
        raise ValueError("The same job number appears twice in " + str(path))
    for j in jobs:
        j.needs = parse_needs(j.needs_text, j.number, set(nums))
        m = re.search(r"local-jobs[/\\](\d+[\w.-]*\.md)", j.prompt)
        j.file = m.group(1) if m else ""
        brief = path.parent / j.file
        if j.file and brief.is_file():
            j.files, j.commit_message = brief_details(brief.read_text(encoding="utf-8-sig"))
    return jobs


def check_point(prompts_path):
    """Last job before the queue says to stop for a Check, or None."""
    text = Path(prompts_path).read_text(encoding="utf-8-sig")
    m = re.search(r"^.*\bjobs? \d+ to (\d+)\b.*\bstop\b.*\bcheck\b", text, re.M | re.I)
    return int(m.group(1)) if m else None


def may_overlap(a, b, override_speed=True):
    for x, y in ((a, b), (b, a)):
        if x.alone == "strict" or (x.alone == "speed" and not override_speed):
            return False
        if x.partners is not None and y.number not in x.partners:
            return False
    if not a.files or not b.files:
        return False
    return not any(same_file(p, q) for p in a.files for q in b.files)
