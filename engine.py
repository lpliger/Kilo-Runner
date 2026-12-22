"""Decides what to do next. Knows nothing about windows: ui, records, project and clock are passed in."""
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import queue_file

PENDING, RUNNING, DONE, NEEDS_YOU, SKIPPED = "waiting", "running", "done", "needs you", "skipped"
ASIDE = "set aside"           # long-range jobs only: every try failed; the rest of the queue goes on
TRIES = 3                     # long-range: fresh chats per job
TRY_SECONDS = 2 * 3600        # long-range: the longest one try may take
TOOL_SECONDS = 3600           # long-range: the longest one build or test may take
ERRORS = 5                    # long-range: errors in a row answered with "continue"


class UIBusy(Exception):
    """Cannot act right now (user is typing, screen locked). Try again later; nothing was done."""


class UIError(Exception):
    """Kilo's window did not behave as expected; nothing was sent."""


class UIUnsure(Exception):
    """Something may or may not have been sent. Never retried automatically."""


@dataclass
class Settings:
    concurrency_mode: str = "ninfer"     # ninfer | manual
    concurrency: int = 1
    override_speed_alone: bool = True
    model_mode: str = "ninfer"           # ninfer | kilo
    agent: str = "Local"                 # '' leaves Kilo's choice
    max_continues: int = 10
    settle_seconds: int = 15
    stall_minutes: int = 30
    user_idle_seconds: int = 3
    warn_seconds: int = 3                # 0 = no warning before Kilo comes forward
    switch_back: bool = True
    hold_on_problem: bool = True
    keep_awake: bool = True
    alerts: bool = True
    sweeps: int = 0                      # bug sweeps by the Local Debug agent once no job is left to start
    # long-range jobs: runs of several days with nobody there
    long_range: bool = False
    before_long: dict = field(default_factory=dict)   # what the preset replaced
    next_queues: list = field(default_factory=list)   # PROMPTS.md files to start after this queue, in order
    backup_dir: str = ""                 # a bare copy of each project's history goes here after every merge
    ntfy_url: str = "http://127.0.0.1:2586"
    ntfy_topic: str = "kilo-runner"
    daily_message: bool = True
    ninfer_script: str = "F:/AI/ninfer/start-ninfer.ps1"

    PRESET = {"hold_on_problem": False, "keep_awake": True, "alerts": True, "max_continues": 20}

    def set_long_range(self, on):
        if on == self.long_range:
            return
        if on:
            self.before_long = {k: getattr(self, k) for k in self.PRESET}
        for k, v in (self.PRESET if on else self.before_long).items():
            setattr(self, k, v)
        self.long_range = on
        if not on:
            self.before_long = {}


@dataclass
class State:
    status: str = PENDING
    selected: bool = True
    session: str = ""
    work_session: str = ""
    continues: int = 0
    attempts: int = 0
    baseline: dict = field(default_factory=dict)
    shared: bool = False           # another agent ran at some point during this job
    last_seen: str = ""            # newest message when we last sent "continue"
    sent_at: float = 0
    nudged_after_note: bool = False
    stall_alerted: bool = False
    detail: str = ""
    tries: int = 0                 # long-range: failed chats so far
    began: float = 0
    errors: int = 0                # in a row
    past: list = field(default_factory=list)   # chats of failed tries
    interrupted: str = ""          # newest message when Kilo was restarted under this agent
    unsure_since: int = 0          # a prompt may have been sent then (ms) without its chat being found


class Engine:
    def __init__(self, jobs, project, records, ui, settings, server, workspace, state_file=None,
                 clock=time.time, log=print, alert=lambda t: None):
        self.jobs, self.project, self.records, self.ui = jobs, project, records, ui
        self.settings, self.server, self.workspace = settings, server, workspace
        self.state_file, self.clock, self.log, self.alert = state_file, clock, log, alert
        self.by_number = {j.number: j for j in jobs}
        self.states = {j.number: State() for j in jobs}
        self.paused = False
        self.more = None           # asked before each start; may add() jobs, e.g. bug sweep parts
        self.held = ""             # why nothing new is started
        self.waiting = ""          # why the window cannot be used right now
        self.work_session = ""
        self.ui_failures = 0       # long-range: in a row
        self.kilo_trouble = ""     # long-range: why the watchdog should restart Kilo
        self._load()

    # ---- saved progress
    def _load(self):
        if not self.state_file or not Path(self.state_file).is_file():
            return
        d = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        self.work_session = d.get("work_session", "")
        for k, v in d.get("jobs", {}).items():
            if int(k) in self.states:
                self.states[int(k)] = State(**{a: b for a, b in v.items() if a in State.__dataclass_fields__})

    def save(self):
        if self.state_file:
            p = Path(self.state_file)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps({"work_session": self.work_session,
                                       "jobs": {k: asdict(v) for k, v in self.states.items()}}, indent=1), encoding="utf-8")
            tmp.replace(p)

    def add(self, jobs):
        """New jobs at the end of the list. Replaces the containers, because the window reads them from its own thread."""
        self.by_number = {**self.by_number, **{j.number: j for j in jobs}}
        self.states = {**self.states, **{j.number: State() for j in jobs}}
        self.jobs = self.jobs + jobs

    def mark_finished_earlier(self):
        for j in self.jobs:
            s = self.states[j.number]
            if s.status == PENDING and self.project.already_done(j):
                s.status, s.detail = DONE, "finished before this run"

    # ---- questions
    def running(self):
        return [j for j in self.jobs if self.states[j.number].status == RUNNING]

    def limit(self):
        s = self.server()
        if self.settings.concurrency_mode == "ninfer" and s:
            return s.concurrency
        return max(1, self.settings.concurrency)

    def blocked_by(self, job):
        return sorted(n for n in job.needs if self.states[n].status != DONE)

    def why_waiting(self, job):
        s = self.states[job.number]
        if not s.selected:
            return "not selected"
        b = self.blocked_by(job)
        if b:
            return "waiting for job " + ", ".join("%02d" % n for n in b)
        for r in self.running():
            if not queue_file.may_overlap(job, r, self.settings.override_speed_alone):
                return "cannot run beside job %02d" % r.number
        return ""

    def given_up(self, n):
        """This job is over, or can never start because a job it needs is."""
        s = self.states[n]
        return s.status in (DONE, SKIPPED, ASIDE) or s.status == PENDING and (
            not s.selected or any(self.states[m].status != DONE and self.given_up(m) for m in self.by_number[n].needs))

    def server_missing(self):
        """Long-range: ninfer should be there but is not; the watchdog brings it back."""
        return self.settings.long_range and self.settings.model_mode == "ninfer" and not self.server()

    def finished(self):
        """Nothing running and nothing left that could ever start."""
        return not self.running() and not (self.paused and self.more) and not any(
            s.status == PENDING and s.selected and not self.blocked_by(self.by_number[n]) for n, s in self.states.items())

    # ---- one step
    def tick(self):
        self.waiting = ""
        try:
            for j in self.running():
                self._watch(j)
            if not self.paused:
                self._fill()
        except UIBusy as e:
            self.waiting = str(e)
        self.save()

    def _problem(self, job, why):
        if self.settings.long_range:
            return self._failed(job, why)
        s = self.states[job.number]
        s.status, s.detail = NEEDS_YOU, why
        self.log("Job %02d needs you: %s" % (job.number, why))
        self.alert("Job %02d needs you: %s" % (job.number, why))

    def _failed(self, job, why):
        """Long-range: end this try; the next one gets a fresh chat, and after the last one the job is set aside."""
        s = self.states[job.number]
        if s.session and self.records.status(s.session).kind in ("working", "question") and not self._cut(s):
            try:                           # two agents must never work on the same job
                self.ui.stop_agent((self.records.session(s.session).title, job.file), *self._chats(s.work_session))
            except (UIError, UIUnsure) as e:
                s.detail = "%s; could not stop its agent: %s" % (why, e)
                return self._ui_failed(e)
            self.ui_failures = 0
        ev = self.project.check(job, s.baseline, not s.shared) if s.baseline else None
        if ev and ev.note and ev.commit:   # it was finished all the same
            s.status, s.detail = DONE, getattr(ev, "detail", "") or "note and commit found"
            return self.log("Job %02d done, though %s" % (job.number, why))
        tries = s.tries + 1
        self.states[job.number] = s = State(selected=s.selected, tries=tries, past=s.past + [s.session][:bool(s.session)],
                                              detail="try %d failed: %s" % (tries, why))
        self.log("Job %02d try %d of %d failed: %s" % (job.number, tries, TRIES, why))
        if tries >= TRIES:
            s.status = ASIDE
            waiting = [n for n in self.states if n != job.number and self.states[n].status == PENDING and self.given_up(n)]
            self.alert("Job %02d failed %d times and is set aside. Last reason: %s.%s" % (job.number, tries, why,
                       " Waiting for it: " + ", ".join("%02d" % n for n in waiting) if waiting else " Nothing else needs it"))

    def _ui_failed(self, e):
        """Long-range: Kilo's window failed us, not the job. The watchdog restarts Kilo after three in a row."""
        self.ui_failures += 1
        self.log("Kilo's window (%d of 3): %s" % (self.ui_failures, e))
        if self.ui_failures >= 3:
            self.ui_failures, self.kilo_trouble = 0, str(e)

    def _cut(self, s):
        """Kilo was restarted under this agent and nothing has happened in its chat since."""
        return bool(s.interrupted) and self.records.status(s.session).last_id == s.interrupted

    def interrupt(self):
        """Kilo was restarted: its agents stopped, even if their last message looks unfinished."""
        for j in self.running():
            s = self.states[j.number]
            s.interrupted, s.last_seen, s.began = self.records.status(s.session).last_id, "", self.clock()

    def _watch(self, job):
        s, now = self.states[job.number], self.clock()
        if any(r is not job and not r.reads_only for r in self.running()):
            s.shared = True
        st = self.records.status(s.session)
        long, cut = self.settings.long_range, bool(s.interrupted) and st.last_id == s.interrupted
        if st.kind == "question" and long and not cut:
            return self._failed(job, "it asked a question, and nobody is there to answer")
        if st.kind == "question" and not cut:
            if s.detail != "the agent asked you a question":
                s.detail = "the agent asked you a question"
                self.alert("Job %02d: the agent asked you a question in Kilo" % job.number)
            return
        if (st.kind == "working" and not cut) or (s.last_seen and st.last_id == s.last_seen):
            if s.last_seen and st.last_id == s.last_seen:
                if now - s.sent_at > 90 and long:
                    s.last_seen = ""       # send it again; the limits on "continue" and time still hold
                    self._ui_failed('"continue" did not show up in the chat of job %02d' % job.number)
                elif now - s.sent_at > 90:
                    self._problem(job, '"continue" was sent but did not show up in the chat')
                return
            s.last_seen = ""
            idle = now - st.updated_ms / 1000 if st.updated_ms else 0
            if long:
                s.errors = 0
                if s.began and now - s.began > TRY_SECONDS:
                    return self._failed(job, "not done after %d hours" % (TRY_SECONDS // 3600))
                quiet = TOOL_SECONDS if self.records.tool_running(s.session) else self.settings.stall_minutes * 60
                if idle > quiet:
                    return self._failed(job, "no activity for %d minutes" % (idle // 60))
            if idle > self.settings.stall_minutes * 60:
                s.detail = "no activity for %d min; it may be waiting for your approval" % (idle // 60)
                if not s.stall_alerted:
                    s.stall_alerted = True
                    self.alert("Job %02d: %s" % (job.number, s.detail))
            else:
                s.stall_alerted, s.detail = False, "working"
            return
        if now - st.updated_ms / 1000 < self.settings.settle_seconds:
            return
        ev = self.project.check(job, s.baseline, not s.shared)
        if ev.note and ev.commit:
            s.status, s.detail = DONE, getattr(ev, "detail", "") or "note and commit found"
            self.log("Job %02d done%s" % (job.number, ": " + ev.detail if getattr(ev, "detail", "") else ""))
            return
        if self.paused:
            return
        if long and self.server_missing():
            s.detail = "waiting for ninfer"
            return
        if long and s.began and now - s.began > TRY_SECONDS:
            return self._failed(job, "not done after %d hours" % (TRY_SECONDS // 3600))
        if long and st.kind == "error":
            s.errors += 1
            if s.errors > ERRORS:
                return self._failed(job, "error: " + st.detail)
        if st.kind == "aborted" and not cut:
            return self._problem(job, "it was stopped in Kilo")
        if st.kind == "error" and not long:
            return self._problem(job, "error: " + st.detail)
        if ev.note and s.nudged_after_note:
            return self._problem(job, "it wrote its note but no commit was found: " + " ".join(ev.note_text.split())[:200])
        if s.continues >= self.settings.max_continues:
            return self._problem(job, 'still not done after "continue" %d times' % s.continues)
        try:
            self.ui.send_continue((self.records.session(s.session).title, job.file), *self._chats(s.work_session))
        except (UIUnsure, UIError) as e:
            if long:
                s.detail = "could not reach its chat: %s" % e
                return self._ui_failed(e)
            if isinstance(e, UIUnsure):
                return self._problem(job, str(e))
            s.attempts += 1
            s.detail = "could not reach its chat: %s" % e
            if s.attempts >= 3:
                self._problem(job, s.detail)
            return
        s.attempts = self.ui_failures = 0      # s.interrupted stays until the chat has a newer message
        s.continues += 1
        s.nudged_after_note = s.nudged_after_note or ev.note
        s.last_seen, s.sent_at = st.last_id, self.clock()
        s.detail = "sent continue (%d)" % s.continues
        why = "was cut off by a restart" if cut else "used up Kilo's 3 summaries" if st.kind == "overflow" else "stopped early"
        self.log("Job %02d %s; sent continue (%d)" % (job.number, why, s.continues))

    def _chats(self, work_session):
        """([(chat title, job file)], [every title the sidebar entry may have]) for one Kilo session, newest first."""
        mine = [(self.records.session(s.session), self.by_number[n].file) for n, s in self.states.items()
                if s.session and s.work_session == work_session]
        return [(x.title, f) for x, f in reversed(mine) if x], self.records.tab_titles(work_session)

    def _fill(self):
        problems = [n for n, s in self.states.items() if s.status == NEEDS_YOU]
        self.held = ("job %02d needs you" % problems[0]) if problems and self.settings.hold_on_problem else ""
        if self.held:
            return
        if self.server_missing():
            self.waiting = "waiting for ninfer"
            return
        if self.more:
            self.more(self)
        for job in self.jobs:
            if len(self.running()) >= self.limit():
                return
            s = self.states[job.number]
            if s.status == PENDING and s.selected and not self.why_waiting(job):
                self._start(job)
                if s.status != RUNNING:
                    return

    def _start(self, job):
        s, srv = self.states[job.number], self.server()
        base = self.project.baseline(job.number)
        model = srv.model if srv and self.settings.model_mode == "ninfer" else ""
        began = int(self.clock() * 1000) - 2000
        known = {x.session for x in self.states.values() if x.session} | set(s.past)
        found = self.records.find_new(job.prompt, s.unsure_since, known) if s.unsure_since else None
        if found:                          # the earlier send did work
            return self._started(job, found, base, model)
        try:
            self.ui.start_job(self.workspace, *self._chats(self.work_session), job.agent or self.settings.agent, model, job.level,
                              job.prompt)
        except (UIUnsure, UIError) as e:
            if self.settings.long_range:
                s.detail = "could not start: %s" % e
                s.unsure_since = s.unsure_since or (began if isinstance(e, UIUnsure) else 0)
                return self._ui_failed(e)
            if isinstance(e, UIUnsure):
                return self._problem(job, str(e))
            s.attempts += 1
            s.detail = "could not start: %s" % e
            self.log("Job %02d %s" % (job.number, s.detail))
            if s.attempts >= 3:
                self._problem(job, s.detail)
            return
        s.attempts = 0
        found = self.ui.wait(lambda: self.records.find_new(job.prompt, began, known), 90)
        if not found and self.settings.long_range:
            s.detail, s.unsure_since = "the prompt was sent but Kilo recorded no new chat for it", s.unsure_since or began
            return self._ui_failed(s.detail)
        if not found:
            return self._problem(job, "the prompt was sent but Kilo recorded no new chat for it")
        self._started(job, found, base, model)

    def _started(self, job, found, base, model):
        s, self.ui_failures = self.states[job.number], 0
        s.began, s.unsure_since = self.clock(), 0
        s.session, s.work_session, s.baseline = found.id, found.work_session, base
        s.last_seen, s.nudged_after_note, s.stall_alerted = "", False, False
        s.shared = any(not r.reads_only for r in self.running())
        s.status, s.detail = RUNNING, "working"
        for r in self.running():
            if r is not job and not job.reads_only:
                self.states[r.number].shared = True
        if Path(found.directory).resolve() != Path(self.project.folder).resolve():
            return self._problem(job, "it started in the wrong folder (%s). Stop it in Kilo and check the workspace name" % found.directory)
        self.work_session = found.work_session
        self.log("Job %02d started: %s, thinking %s" % (job.number, found.model or "?", found.variant or "?"))
        if model and found.model != model:
            self._problem(job, "it started on %s, but ninfer is running %s" % (found.model, model))

    # ---- buttons
    def retry(self, n):
        self.states[n] = State(selected=True)

    def mark(self, n, status):
        self.states[n].status, self.states[n].detail = status, "set by you"

    def resume(self, n):
        """Follow the job's most recently active chat, which may be one you continued by hand."""
        s, found = self.states[n], self.records.latest(self.by_number[n].prompt)
        if found:
            s.session, s.work_session = found.id, found.work_session
            s.baseline = s.baseline or self.project.baseline(n)
            s.shared = True
        if s.session:
            s.status, s.continues, s.attempts, s.last_seen, s.nudged_after_note, s.detail = RUNNING, 0, 0, "", False, "working"
            s.began, s.errors, s.interrupted = self.clock(), 0, ""
