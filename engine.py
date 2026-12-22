"""Decides what to do next. Knows nothing about windows: ui, records, project and clock are passed in."""
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import queue_file

PENDING, RUNNING, DONE, NEEDS_YOU, SKIPPED = "waiting", "running", "done", "needs you", "skipped"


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
        s = self.states[job.number]
        s.status, s.detail = NEEDS_YOU, why
        self.log("Job %02d needs you: %s" % (job.number, why))
        self.alert("Job %02d needs you: %s" % (job.number, why))

    def _watch(self, job):
        s, now = self.states[job.number], self.clock()
        if any(r is not job and not r.reads_only for r in self.running()):
            s.shared = True
        st = self.records.status(s.session)
        if st.kind == "question":
            if s.detail != "the agent asked you a question":
                s.detail = "the agent asked you a question"
                self.alert("Job %02d: the agent asked you a question in Kilo" % job.number)
            return
        if st.kind == "working" or (s.last_seen and st.last_id == s.last_seen):
            if s.last_seen and st.last_id == s.last_seen:
                if now - s.sent_at > 90:
                    self._problem(job, '"continue" was sent but did not show up in the chat')
                return
            s.last_seen = ""
            idle = now - st.updated_ms / 1000 if st.updated_ms else 0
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
        if st.kind == "aborted":
            return self._problem(job, "it was stopped in Kilo")
        if st.kind == "error":
            return self._problem(job, "error: " + st.detail)
        if ev.note and s.nudged_after_note:
            return self._problem(job, "it wrote its note but no commit was found: " + " ".join(ev.note_text.split())[:200])
        if s.continues >= self.settings.max_continues:
            return self._problem(job, 'still not done after "continue" %d times' % s.continues)
        try:
            self.ui.send_continue((self.records.session(s.session).title, job.file), *self._chats(s.work_session))
        except UIUnsure as e:
            return self._problem(job, str(e))
        except UIError as e:
            s.attempts += 1
            s.detail = "could not reach its chat: %s" % e
            if s.attempts >= 3:
                self._problem(job, s.detail)
            return
        s.attempts = 0
        s.continues += 1
        s.nudged_after_note = s.nudged_after_note or ev.note
        s.last_seen, s.sent_at = st.last_id, self.clock()
        s.detail = "sent continue (%d)" % s.continues
        why = "used up Kilo's 3 summaries" if st.kind == "overflow" else "stopped early"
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
        try:
            self.ui.start_job(self.workspace, *self._chats(self.work_session), job.agent or self.settings.agent, model, job.level,
                              job.prompt)
        except UIUnsure as e:
            return self._problem(job, str(e))
        except UIError as e:
            s.attempts += 1
            s.detail = "could not start: %s" % e
            self.log("Job %02d %s" % (job.number, s.detail))
            if s.attempts >= 3:
                self._problem(job, s.detail)
            return
        s.attempts = 0
        known = {x.session for x in self.states.values() if x.session}
        found = self.ui.wait(lambda: self.records.find_new(job.prompt, began, known), 90)
        if not found:
            return self._problem(job, "the prompt was sent but Kilo recorded no new chat for it")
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
