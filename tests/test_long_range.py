"""Long-range runs: tries, setting aside, the watchdog, backups, alerts, the preset and queue chaining."""
import json, os, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).parents[1])); sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import engine as E, guard as G, ninfer, phone
from evidence import Evidence, Project, queue_problems
from ninfer import Server
from test_engine import Base, World, job

class LongWorld(World):
    def __init__(self): super().__init__(); self.stopped = []; self.tool = False; self.lost = False
    def find_new(self, prompt, since, known):
        if self.lost: return None
        return super().find_new(prompt, since, known)
    def stop_agent(self, chat, chats, names):
        if self.fail: raise self.fail
        assert chat in chats; self.stopped.append(chat[0]); self.set(chat[0], "aborted", "stop")
    def tool_running(self, sid): return self.tool

class LongBase(Base):
    def make(self, jobs, n=1, **kw):
        w = LongWorld(); self.srv = Server("m1", n, ""); s = E.Settings(**kw); s.set_long_range(True); self.alerts = []
        return E.Engine(jobs, w, w, w, s, lambda: self.srv, "ws", clock=w.clock, log=lambda t: None, alert=self.alerts.append), w

class Tries(LongBase):
    def test_three_fresh_chats_then_aside_and_the_rest_goes_on(self):
        e, w = self.make([job(1), job(2, needs=[1]), job(3)]); e.tick()
        for i in (1, 2, 3): self.finish(w, "s%d" % i, 1, "aborted", ok=False); e.tick()
        self.assertEqual([p for p, *_ in w.started], ["p1", "p1", "p1", "p3"]); self.assertEqual(e.states[1].status, E.ASIDE)
        self.assertEqual(e.states[1].past, ["s1", "s2", "s3"]); self.assertEqual(len(self.alerts), 1); self.assertIn("Waiting for it: 02", self.alerts[0])
        self.finish(w, "s4", 3); e.tick(); self.assertTrue(e.finished()); self.assertEqual(e.states[2].status, E.PENDING)
    def test_overflow_is_not_a_try(self):
        e, w = self.make([job(1)]); e.tick()
        for i in range(6): self.finish(w, "s1", 1, "overflow", "x%d" % i, ok=False); e.tick()
        self.assertEqual((len(w.started), len(w.continued), e.states[1].tries), (1, 6, 0))
    def test_a_question_stops_the_agent_before_a_fresh_try(self):
        e, w = self.make([job(1)]); e.tick(); w.set("s1", "question", "q"); w.t += 60; e.tick()
        self.assertEqual((w.stopped, len(w.started), e.states[1].tries), (["s1"], 2, 1))
    def test_no_fresh_try_while_the_old_agent_cannot_be_stopped(self):
        e, w = self.make([job(1)]); e.tick(); w.set("s1", "question", "q"); w.fail = E.UIError("no window")
        for _ in range(3): e.tick()
        self.assertEqual((len(w.started), e.states[1].tries, e.states[1].status), (1, 0, E.RUNNING)); self.assertTrue(e.kilo_trouble)
    def test_two_hours(self):
        e, w = self.make([job(1)]); e.tick(); w.t += E.TRY_SECONDS + 5; w.set("s1", "working", "m5"); e.tick()
        self.assertEqual((w.stopped, e.states[1].tries), (["s1"], 1))
    def test_quiet_chat_fails_but_a_build_gets_longer(self):
        e, w = self.make([job(1)]); e.tick(); w.t += 31 * 60; w.tool = True; e.tick(); self.assertEqual(e.states[1].tries, 0)
        w.tool = False; e.tick(); self.assertEqual(e.states[1].tries, 1)
    def test_errors_continue_then_fail(self):
        e, w = self.make([job(1)]); e.tick()
        for i in range(E.ERRORS): self.finish(w, "s1", 1, "error", "e%d" % i, ok=False); e.tick()
        self.assertEqual((len(w.continued), e.states[1].tries), (E.ERRORS, 0))
        self.finish(w, "s1", 1, "error", "e9", ok=False); e.tick(); self.assertEqual(e.states[1].tries, 1)
    def test_work_finished_despite_trouble_is_done(self):
        e, w = self.make([job(1)]); e.tick(); w.set("s1", "question", "q"); w.ev[1] = Evidence(True, True); e.tick()
        self.assertEqual((e.states[1].status, len(w.started)), (E.DONE, 1))
    def test_window_errors_are_not_tries(self):
        e, w = self.make([job(1)]); w.fail = E.UIError("x")
        for _ in range(3): e.tick()
        self.assertEqual((e.states[1].status, e.states[1].tries, e.kilo_trouble), (E.PENDING, 0, "x"))
        w.fail = None; e.tick(); self.assertEqual(e.states[1].status, E.RUNNING)
    def test_a_prompt_that_did_arrive_is_not_sent_twice(self):
        e, w = self.make([job(1)]); w.lost = True; e.tick(); self.assertEqual(e.states[1].status, E.PENDING)
        w.lost = False; e.tick(); self.assertEqual((len(w.started), e.states[1].status), (1, E.RUNNING))
    def test_waits_for_ninfer(self):
        e, w = self.make([job(1), job(2)], 2); e.states[2].selected = False; e.tick(); e.states[2].selected = True; self.srv = None
        self.finish(w, "s1", 1, "error", ok=False); e.tick(); self.assertEqual((w.continued, len(w.started)), ([], 1)); self.assertFalse(e.finished())
        self.srv = Server("m1", 2, ""); e.tick(); self.assertEqual((len(w.continued), len(w.started)), (1, 2))
    def test_cut_off_by_a_restart_continues_and_resends(self):
        e, w = self.make([job(1)]); e.tick(); w.set("s1", "working", "m4"); w.t += 60; e.interrupt(); e.tick(); self.assertEqual(len(w.continued), 1)
        w.t += 100; e.tick(); e.tick(); self.assertEqual(len(w.continued), 2)      # it was lost, so once more
        w.set("s1", "working", "m6"); w.t += 60; e.tick(); self.assertEqual((len(w.continued), e.states[1].tries), (2, 0))

class Preset(unittest.TestCase):
    def test_on_and_off(self):
        s = E.Settings(max_continues=4, alerts=False, keep_awake=False); s.set_long_range(True); s.set_long_range(True)
        self.assertEqual((s.max_continues, s.hold_on_problem, s.alerts, s.keep_awake), (20, False, True, True))
        s.set_long_range(False); self.assertEqual((s.max_continues, s.hold_on_problem, s.alerts, s.keep_awake), (4, True, False, False))

class Part:
    def __init__(self): self.n = 0; self.m = {"requests_processing": 1, "n_decode_total": 0}; self.s = "ok"; self.broken = False
    def restart(self):
        self.n += 1
        if self.broken: raise RuntimeError("no")
    def metrics(self): return self.m
    def state(self): return self.s

class Watchdog(LongBase):
    def setUp(self):
        self.e, self.w = self.make([job(1), job(2)]); self.e.tick(); self.srvr, self.kilo = Part(), Part(); self.told = []
        self.g = G.Guard(self.srvr, self.kilo, self.e.settings, self.w.clock, lambda t: None, self.told.append)
    def run_for(self, minutes, work=False):
        for _ in range(minutes):
            self.w.t += 61
            if work: self.srvr.m = {**self.srvr.m, "n_decode_total": self.w.t}
            self.g.look(self.e)
    def test_quiet_while_tokens_flow(self):
        self.run_for(60, True); self.assertEqual((self.srvr.n, self.kilo.n), (0, 0))
    def test_frozen_ninfer_is_restarted_once(self):
        self.run_for(9); self.assertEqual(self.srvr.n, 0); self.run_for(4); self.assertEqual(self.srvr.n, 1); self.assertEqual(len(self.told), 1)
    def test_dead_ninfer(self):
        self.srvr.m = None; self.run_for(3); self.assertEqual(self.srvr.n, 0); self.run_for(2); self.assertEqual(self.srvr.n, 1)
    def test_closed_kilo_comes_back_and_the_job_goes_on(self):
        self.kilo.s = "gone"; self.run_for(1, True); self.assertEqual(self.kilo.n, 1); self.kilo.s = "ok"
        self.w.t += 60; self.e.tick(); self.assertEqual((len(self.w.continued), self.e.states[1].tries), (1, 0))
    def test_hung_window_needs_three_looks(self):
        self.kilo.s = "hung"; self.run_for(2, True); self.assertEqual(self.kilo.n, 0); self.run_for(1, True); self.assertEqual(self.kilo.n, 1)
    def test_agent_waiting_for_nothing(self):
        self.srvr.m = {"requests_processing": 0}; self.w.tool = True; self.run_for(20); self.assertEqual(self.kilo.n, 0)      # a build
        self.w.tool = False; self.run_for(1); self.assertEqual(self.kilo.n, 1); self.run_for(1); self.assertEqual(self.kilo.n, 1)
    def test_gives_up_after_three_restarts_without_progress(self):
        self.srvr.m, self.srvr.broken = None, True
        with self.assertRaises(G.GiveUp): self.run_for(60)
        self.assertEqual(self.srvr.n, G.RESTARTS)
    def test_progress_resets_the_count(self):
        self.g.look(self.e); self.g.restarts = [self.w.t] * 3; self.e.states[2].status = E.DONE; self.kilo.s = "gone"; self.run_for(1, True); self.assertEqual(self.kilo.n, 1)
    def test_sleeping_pc_is_not_a_hang(self):
        self.run_for(5); self.w.t += 8 * 3600; self.g.look(self.e); self.run_for(5); self.assertEqual(self.srvr.n, 0)

class NinferName(unittest.TestCase):
    def test_finds_the_menu_name(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.ps1"; p.write_text("$Models = @{\n 'big-one' = @('big.ini', 'x')\n 'small' = @('small.ini')\n}")
            c = ninfer.Control(lambda: p); self.assertRaises(RuntimeError, c.name); c.last = Server("m", 1, r"C:\x\small.ini"); self.assertEqual(c.name(), "small")
            c.last = Server("m", 1, r"C:\x\other.ini"); self.assertRaises(RuntimeError, c.restart)

def git(d, *a): return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@example.com", *a], check=True, capture_output=True, text=True).stdout.strip()
QUEUE = "## Job 01: a\n\nThinking effort: low\n\n```\nread local-jobs/01-a.md\n```\n"
def project(d, name):
    p = Path(d) / name; (p / "local-jobs").mkdir(parents=True); git(p, "init", "-q", "-b", "work")
    (p / "local-jobs/PROMPTS.md").write_text(QUEUE); (p / "local-jobs/job.json").write_text('{"branch": "work"}'); (p / "local-jobs/01-a.md").write_text("x")
    git(p, "add", "."); git(p, "commit", "-qm", "one"); return p

class Git(unittest.TestCase):
    def test_backup_and_preflight(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            p = project(d, "proj"); q = p / "local-jobs/PROMPTS.md"; pr = Project(q); to = Path(d) / "backup dir"
            pr.back_up(to); (p / "b").write_text("b"); git(p, "add", "b"); git(p, "commit", "-qm", "two"); pr.back_up(to); pr.back_up(to)
            self.assertEqual(git(to / "proj.git", "log", "--format=%s", "work"), "two\none"); self.assertEqual(git(p, "remote"), "")
            self.assertEqual(queue_problems(q), []); (p / "b").write_text("c"); self.assertIn("uncommitted", queue_problems(q)[0])
            git(p, "checkout", "-q", "--", "b"); git(p, "checkout", "-qb", "other"); self.assertIn("branch other", queue_problems(q)[0])
            git(p, "commit", "-q", "--amend", "-m", "rewritten"); git(p, "branch", "-qf", "work", "other"); git(p, "checkout", "-q", "work")
            self.assertRaises(RuntimeError, pr.back_up, to); self.assertEqual(git(to / "proj.git", "log", "-1", "--format=%s", "work"), "two")
            self.assertTrue(queue_problems(Path(d) / "none/local-jobs/PROMPTS.md"))

class PhoneTest(unittest.TestCase):
    def test_retries_until_sent_in_order(self):
        got, fails = [], [1, 1]
        def send(s, title, text, quiet):
            if fails: fails.pop(); raise OSError("down")
            got.append((text, quiet))
        logs = []; p = phone.Phone(None, logs.append, send, 0.01); p.send("t", "a"); p.send("t", "b", True); p.waiting.join()
        self.assertEqual((got, len(logs)), ([("a", False), ("b", True)], 1))
    def test_request(self):
        with mock.patch.object(phone, "token", lambda: "tk"), mock.patch.object(phone.urllib.request, "urlopen") as u:
            phone.post(E.Settings(ntfy_topic="top"), "T", "é"); r = u.call_args[0][0]
        self.assertEqual((json.loads(r.data)["topic"], json.loads(r.data)["message"], r.get_header("Authorization")), ("top", "é", "Bearer tk"))

class Window(unittest.TestCase):
    """The real window, offscreen, with a worker that only says it has finished."""
    def test_chain_and_button(self):
        import app
        from PySide6.QtWidgets import QApplication
        qt = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            a, b, c = (project(d, n) for n in "abc"); (b / "local-jobs/01-a.md").write_text("changed")
            q = [str(x / "local-jobs" / "PROMPTS.md") for x in (a, b, c)]; (Path(d) / "state").mkdir()
            conf = Path(d) / "settings.json"; conf.write_text(json.dumps({"settings": {"next_queues": q[1:], "max_continues": 7, "sweeps": 0}, "last": q[0]}))
            begun = []
            class FakeWorker:
                def __init__(self, eng, *x): self.eng, self.stop = eng, threading.Event()
                def start(self): begun.append(self.eng.project.folder.name)
                def join(self, t): pass
            with mock.patch.object(app, "HERE", Path(d)), mock.patch.object(app, "CONFIG", conf), mock.patch.object(app, "Worker", FakeWorker), \
                 mock.patch.object(phone, "post", lambda *x: None), mock.patch.object(app.QMessageBox, "question", lambda *x: app.QMessageBox.Yes):
                m = app.Main()
                if m.queue_box.findData(q[0]) < 0: m.queue_box.addItem("a", q[0])
                m.queue_box.setCurrentIndex(m.queue_box.findData(q[0])); m.long_b.setChecked(True)
                self.assertEqual(json.loads(conf.read_text())["settings"]["max_continues"], 20)
                m.start(); m.ended("finished"); self.assertEqual(begun, ["a", "c"]); self.assertEqual(m.settings.next_queues, [])
                self.assertIn("b was skipped", m.log.toPlainText())
                m.settings.next_queues = [q[0]]; m.ended("stopped"); self.assertEqual(len(begun), 2)      # Stop does not go on
                m.worker = None; m.long_b.setChecked(False); self.assertEqual((m.settings.max_continues, m.settings.long_range), (7, False))
                app.SettingsDialog(m.settings, m).apply(); app.QueuesDialog(q, [], m); m.close()

if __name__ == "__main__": unittest.main()
