import json, sqlite3, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import engine as E, queue_file as qf
from evidence import Evidence
from ninfer import Server
from records import Records, Session, Status

class World:
    """Fake ui + records + project + clock."""
    folder = Path("C:/proj")
    def __init__(self):
        self.t = 1000.0; self.st = {}; self.ev = {}; self.started = []; self.continued = []; self.fail = None; self.dir = "C:/proj"; self.model = "m1"; self.late = None
    def clock(self): return self.t
    # ui
    def start_job(self, ws, chats, names, agent, model, level, prompt):
        if self.fail: raise self.fail
        self.started.append((prompt, model, level))
    def send_continue(self, chat, chats, names):
        if self.fail: raise self.fail
        assert chat in chats; self.continued.append(chat)
    def wait(self, f, s): return f()
    # records
    def find_new(self, prompt, since, known):
        sid = "s%d" % len(self.started); self.set(sid, "working", "m0"); self.st[sid + "t"] = prompt
        return Session(sid, prompt, self.dir, "w1", self.model, "ninfer", "high")
    def latest(self, prompt): return self.session(self.late) if self.late else None
    def session(self, sid): return Session(sid, sid, self.dir, "w1", "m1", "ninfer", "high")
    def tab_titles(self, w): return []
    def set(self, sid, kind, mid, detail=""): self.st[sid] = Status(kind, mid, int(self.t * 1000), detail)
    def status(self, sid): return self.st[sid]
    # project
    def baseline(self, n): return {"head": "h", "notes": 0}
    def check(self, job, base, only_one): return self.ev.get(job.number, Evidence(False, False))
    def already_done(self, job): return False

def job(n, needs=(), files=None): return qf.Job(n, "t", "p%d" % n, level="high", needs=set(needs), files={files or "f%d.py" % n}, file="%02d-x.md" % n)

class Base(unittest.TestCase):
    def make(self, jobs, n=1, **kw):
        w = World(); self.srv = Server("m1", n, "")
        e = E.Engine(jobs, w, w, w, E.Settings(**kw), lambda: self.srv, "ws", clock=w.clock, log=lambda t: None); return e, w
    def finish(self, w, sid, n, kind="idle", mid="m9", ok=True):
        w.set(sid, kind, mid); w.t += 60
        if ok: w.ev[n] = Evidence(True, True)

class Flow(Base):
    def test_one_at_a_time_then_next(self):
        e, w = self.make([job(1), job(2)]); e.tick(); e.tick()
        self.assertEqual(w.started, [("p1", "m1", "high")])
        self.finish(w, "s1", 1); e.tick()
        self.assertEqual(e.states[1].status, E.DONE); self.assertEqual(len(w.started), 2)
    def test_three_at_once_respects_needs_and_files(self):
        e, w = self.make([job(1), job(2, needs=[1]), job(3), job(4, files="f1.py"), job(5), job(6)], 3); e.tick()
        self.assertEqual([p for p, *_ in w.started], ["p1", "p3", "p5"])
    def test_concurrency_change_is_picked_up(self):
        e, w = self.make([job(1), job(2)]); e.tick(); self.srv.concurrency = 2; e.tick(); self.assertEqual(len(w.started), 2)
    def test_manual_when_no_server(self):
        e, w = self.make([job(1), job(2), job(3)], concurrency=2); self.srv = None; e.tick()
        self.assertEqual([m for _, m, _ in w.started], ["", ""])
    def test_failed_need_blocks_and_queue_ends(self):
        e, w = self.make([job(1), job(2, needs=[1])]); e.mark(1, E.SKIPPED); e.tick(); self.assertEqual(w.started, []); self.assertTrue(e.finished())
    def test_pause_starts_and_sends_nothing(self):
        e, w = self.make([job(1), job(2)], 2); e.states[2].selected = False; e.tick(); e.states[2].selected = True; e.paused = True
        self.finish(w, "s1", 1, ok=False); e.tick(); self.assertEqual((len(w.started), w.continued), (1, []))

class Continue(Base):
    def test_continue_waits_for_quiet_and_is_not_repeated(self):
        e, w = self.make([job(1)]); e.tick(); w.set("s1", "length", "m5"); e.tick(); self.assertEqual(w.continued, [])
        w.t += 60; e.tick(); e.tick(); self.assertEqual(len(w.continued), 1)
        w.t += 100; e.tick(); self.assertEqual(e.states[1].status, E.NEEDS_YOU)   # it never arrived
    def test_limit(self):
        e, w = self.make([job(1)], max_continues=3); e.tick()
        for i in range(5): self.finish(w, "s1", 1, mid="x%d" % i, ok=False); e.tick()
        self.assertEqual(len(w.continued), 3); self.assertEqual(e.states[1].status, E.NEEDS_YOU)
    def test_note_without_commit_gets_one_continue(self):
        e, w = self.make([job(1)]); e.tick(); w.ev[1] = Evidence(True, False, "Unsure: which?")
        for i in range(2): self.finish(w, "s1", 1, mid="x%d" % i, ok=False); e.tick()
        self.assertEqual(len(w.continued), 1); self.assertIn("Unsure", e.states[1].detail)

class Trouble(Base):
    def test_user_stop_and_error_hold_the_queue(self):
        for kind in ("aborted", "error"):
            e, w = self.make([job(1), job(2)]); e.tick(); self.finish(w, "s1", 1, kind, ok=False); e.tick(); e.tick()
            self.assertEqual(e.states[1].status, E.NEEDS_YOU); self.assertEqual((len(w.started), w.continued), (1, [])); self.assertTrue(e.held)
    def test_overflow_continues_in_the_same_chat_up_to_the_limit(self):
        e, w = self.make([job(1)], max_continues=2); e.tick()
        for i in range(2): self.finish(w, "s1", 1, "overflow", mid="x%d" % i, ok=False); e.tick()
        self.assertEqual((len(w.started), len(w.continued), e.states[1].status), (1, 2, E.RUNNING))
        self.finish(w, "s1", 1, "overflow", mid="x3", ok=False); e.tick()
        self.assertEqual((len(w.continued), e.states[1].status), (2, E.NEEDS_YOU))
    def test_overflow_after_the_work_was_merged_is_done(self):
        e, w = self.make([job(1)]); e.tick(); self.finish(w, "s1", 1, "overflow"); e.tick()
        self.assertEqual((w.continued, e.states[1].status), ([], E.DONE))
    def test_keep_going_follows_the_latest_chat(self):
        e, w = self.make([job(1), job(2)]); w.set("s7", "overflow", "m7"); w.late = "s7"   # job 1 has lost its chat
        e.paused = True; e.resume(1); e.tick(); self.assertEqual((e.states[1].session, e.states[1].status), ("s7", E.RUNNING))
        self.assertTrue(e.states[1].baseline); e.paused = False; w.t += 60; e.tick(); self.assertEqual((w.started, len(w.continued)), ([], 1))
    def test_old_saved_progress_still_loads(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"; p.write_text(json.dumps({"jobs": {"1": {"status": E.NEEDS_YOU, "session": "s1", "restarts": 2}}})); w = World()
            self.assertEqual(E.Engine([job(1)], w, w, w, E.Settings(), lambda: None, "ws", p).states[1].session, "s1")
    def test_unsure_send_is_never_retried(self):
        e, w = self.make([job(1)]); w.fail = E.UIUnsure("?"); e.tick(); w.fail = None; e.tick(); self.assertEqual(w.started, []); self.assertEqual(e.states[1].status, E.NEEDS_YOU)
    def test_busy_waits_forever_error_three_times(self):
        e, w = self.make([job(1)]); w.fail = E.UIBusy("locked")
        for _ in range(9): e.tick()
        self.assertEqual((e.states[1].status, e.waiting), (E.PENDING, "locked"))
        w.fail = E.UIError("x")
        for _ in range(3): e.tick()
        self.assertEqual(e.states[1].status, E.NEEDS_YOU)
    def test_wrong_folder_or_model_stops(self):
        for a, v in (("dir", "C:/other"), ("model", "m2")):
            e, w = self.make([job(1), job(2)]); setattr(w, a, v); e.tick(); e.tick(); self.assertEqual(e.states[1].status, E.NEEDS_YOU); self.assertEqual(len(w.started), 1)
    def test_state_survives_restart(self):
        with tempfile.TemporaryDirectory() as d:
            e, w = self.make([job(1)]); e.state_file = Path(d) / "s.json"; e.tick()
            f = E.Engine([job(1)], w, w, w, E.Settings(), lambda: None, "ws", e.state_file, w.clock, lambda t: None)
            self.assertEqual((f.states[1].status, f.states[1].session, f.work_session), (E.RUNNING, "s1", "w1"))

class Database(unittest.TestCase):
    def test_statuses(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "k.db"; c = sqlite3.connect(p)
            c.executescript("create table session(id,title,directory,model,metadata,parent_id,time_created,time_updated);create table message(id,session_id,time_created,time_updated,data);create table part(id,message_id,session_id,time_created,time_updated,data);")
            c.execute("insert into session values('s','T','F:/x',?,?,null,50,60)", (json.dumps({"id": "m", "providerID": "n", "variant": "low"}), json.dumps({"kilo-desktop": {"workSessionId": "w"}})))
            c.execute("insert into part values('p','u','s',1,1,?)", (json.dumps({"type": "text", "text": "do  it"}),)); c.commit()
            r = Records(p); f = r.find_new("do it", 10); self.assertEqual((f.id, f.work_session, f.variant), ("s", "w", "low"))
            self.assertIsNone(r.find_new("do it", 60)); self.assertEqual(r.latest("do it").id, "s"); self.assertIsNone(r.latest("other")); self.assertEqual(r.tab_titles("w"), ["T"])
            done = {"completed": 1}
            for i, (data, kind) in enumerate([({"role": "user"}, "working"), ({"role": "assistant", "time": {}}, "working"), ({"role": "assistant", "time": done, "finish": "tool-calls"}, "working"),
                ({"role": "assistant", "time": done, "finish": "stop"}, "idle"), ({"role": "assistant", "time": done, "finish": "length"}, "length"),
                ({"role": "assistant", "finish": "tool-calls", "time": done, "error": {"name": "ContextOverflowError"}}, "overflow"), ({"role": "assistant", "error": {"name": "MessageAbortedError"}}, "aborted"), ({"role": "assistant", "error": {"name": "APIError", "data": {"message": "x"}}}, "error")]):
                c.execute("insert into message values(?,?,?,?,?)", ("m%d" % i, "s", i, i, json.dumps(data))); c.commit()
                self.assertEqual(r.status("s").kind, kind, data)
            c.close()

if __name__ == "__main__": unittest.main()
