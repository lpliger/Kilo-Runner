import subprocess, sys, tempfile, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import engine as E, queue_file as qf, sweep as S
from evidence import Project
from ninfer import Server
from records import Session
from test_engine import World

REPORT = """Done.
SWEEP REPORT
BUG | High | `src/a.py:12` | Snooze is lost when two taps arrive
- **BUG** | low | nonsense
BUG | medium | src/b.py | empty list crashes | always
END OF REPORT"""

class Report(unittest.TestCase):
    def test_reading(self):
        f = S.read_report(REPORT); self.assertEqual([(x.severity, x.file, x.line) for x in f], [("high", "src/a.py", 12), ("medium", "src/b.py", 0)])
        self.assertEqual(f[1].text, "empty list crashes | always"); self.assertEqual(S.read_report("SWEEP REPORT\nEND OF REPORT"), [])
        for bad in ("", "no bugs", "SWEEP REPORT\nBUG | high | a:1 | cut off"): self.assertIsNone(S.read_report(bad))
    def test_the_prompts_own_example_is_not_a_bug(self):
        self.assertEqual(S.read_report("SWEEP REPORT\nBUG | <high, medium or low> | <file path>:<line> | <what>\nEND OF REPORT"), [])
    def test_files_not_read(self):
        t = "NOT READ | early.kt\nSWEEP REPORT\nBUG | low | a.kt:1 | x\nNOT READ | `m/B.kt`\nEND OF REPORT"
        self.assertEqual(S.unread(t), ["m/B.kt"]); self.assertEqual(len(S.read_report(t)), 1)
        self.assertEqual(S.unread("SWEEP REPORT\nNOT READ | <file path>   (only)\nEND OF REPORT"), [])
    def test_line_ranges(self): self.assertEqual([x.line for x in S.read_report("SWEEP REPORT\nBUG | low | a.kt:12-15 | x\nBUG | low | a.kt:7, 9 | y\nEND OF REPORT")], [12, 7])
    def test_merging(self):
        F = S.Finding; m = S.merge({1: [F("low", "src/a.py", 10, "x"), F("low", "src/a.py", 12, "y")], 2: [F("high", "a.py", 11, "z"), F("low", "b.py", 10, "w")]})
        self.assertEqual([(f.severity, f.file, sorted(f.sweeps)) for f in m], [("high", "src/a.py", [1, 2]), ("low", "b.py", [2]), ("low", "src/a.py", [1])])
    def test_a_file_stays_with_its_test(self):
        self.assertEqual(S.split({"m/A.kt": 200, "t/ATest.kt": 200, "m/B.kt": 100, "t/test_b.py": 50}), [["m/A.kt", "t/ATest.kt"], ["m/B.kt", "t/test_b.py"]])

class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.d = Path(self.tmp.name) / "proj"; (self.d / "local-jobs").mkdir(parents=True); self.git("init", "-q")
        (self.d / ".git/info/exclude").write_text("local-jobs/\n"); self.commit("old.py", 5, "before the queue")
        self.h1 = self.commit("one.py", 3, "job one"); self.commit("two.py", 4, "job two"); self.commit("notes.md", 9, "words")
        (self.d / "local-jobs/DONE.md").write_text("## Job 01: a\nCommit: %s\n\n## Job 02: b\nCommit: later\n" % self.h1[:8])
        self.p = Project(self.d / "local-jobs/PROMPTS.md"); self.q = [qf.Job(1, "a", "p", file="01-a.md"), qf.Job(2, "b", "p", file="02-b.md", commit_message="job two")]
    def tearDown(self): self.tmp.cleanup()
    def git(self, *a): return subprocess.run(["git", "-C", str(self.d), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True, text=True).stdout.strip()
    def commit(self, f, n, msg):
        (self.d / f).write_text("x\n" * n); self.git("add", f); self.git("commit", "-qm", msg); return self.git("rev-parse", "HEAD")
    def test_only_code_added_by_the_jobs(self):
        _, lines, briefs = S.added(self.p, self.q); self.assertEqual(lines, {"one.py": 3, "two.py": 4}); self.assertEqual(briefs["two.py"], ["02-b.md"])
        self.assertEqual(S.added(self.p, [qf.Job(9, "z", "p")]), ("", {}, {}))
    def engine(self, limit=2, reopen=None, **kw):
        """An engine as the app builds it; reopen: the World of an earlier one."""
        if reopen: w = reopen
        else:
            w = World(); w.dir = str(self.d); w.agents, w.says, w.prompts, w.born = [], {}, {}, {}; start = w.start_job
            w.start_job = lambda ws, c, n, agent, *a: (w.agents.append(agent), start(ws, c, n, agent, *a))
        class R:   # Kilo's records
            session = staticmethod(lambda sid: Session(sid, sid, str(self.d), "w1", "m1", "ninfer", "high"))
            latest = staticmethod(lambda prompt: next((R.session(s) for s, p in reversed(w.prompts.items()) if p == prompt), None))
            last_text = staticmethod(lambda sid: w.says.get(sid, "")); span = staticmethod(lambda sid: w.born[sid]); status, tab_titles = w.status, w.tab_titles
            @staticmethod
            def find_new(prompt, since, known):
                s = w.find_new(prompt, since, known); w.prompts[s.id] = prompt; w.born[s.id] = (time.time() + 5, time.time() + 5); return s
        st = E.Settings(**{"sweeps": 2, **kw}); state = Path(self.tmp.name) / "state/q.json"; self.log = []
        p = S.Sweeps(self.p, R, self.q, st, state.with_name("q-sweeps.json"), self.log.append)
        e = E.Engine(self.q + p.jobs, p, R, w, st, lambda: Server("m1", limit, ""), "ws", state, w.clock, self.log.append); e.more = p.more; e.mark_finished_earlier()
        return e, w, p
    def says(self, w, e, text, marker):
        """The agent of that part stops with this last message."""
        s = next(e.states[j.number] for j in reversed(e.jobs) if j.file == marker); w.says[s.session] = text; w.set(s.session, "idle", "m%d" % len(w.says)); w.t += 60
    def parts(self, p): return [(x["marker"], sorted(x["files"])) for x in p.data["parts"]]
    def test_two_sweeps_and_the_report(self):
        e, w, p = self.engine(); e.tick(); self.assertEqual((w.agents, len(e.jobs)), (["Local Debug"] * 2, 4)); self.assertTrue(p.complete)   # same files, side by side
        self.says(w, e, "still thinking", "sweep-1-part-01"); self.says(w, e, REPORT.replace("a.py:12", "one.py:2"), "sweep-2-part-01"); e.tick()
        self.assertEqual((len(w.continued), e.states[4].detail), (1, "2 possible bugs")); self.assertFalse(e.finished())
        self.says(w, e, "SWEEP REPORT\nBUG | low | one.py:3 | same spot\nNOT READ | two.py\nEND OF REPORT", "sweep-1-part-01"); w.set("s1", "idle", "m8"); w.t += 60; e.tick(); self.assertTrue(e.finished())
        out, path = p.report(); text = "\n".join(out); self.assertIn("2 possible bugs in 2 files (7 added lines)", out[0]); self.assertIn("sweep 1 found 1, sweep 2 found 2", text)
        self.assertIn("1 reported by more than one sweep", text); self.assertIn("NOT READ by its agent: two.py (sweep-1-part-01)", text); self.assertNotIn("WARNING", text); self.assertNotIn("read again", text)
        self.assertIn("one.py", path.read_text(encoding="utf-8")); self.assertNotIn("WARNING", "\n".join(p.report()[0]))
        (self.d / "one.py").write_text("changed"); self.assertIn("WARNING", "\n".join(p.report()[0]))
    def test_a_missing_report_is_said(self):
        e, _, p = self.engine(); e.tick(); self.assertIn("NOT CHECKED: sweep-1-part-01, sweep-2-part-01", "\n".join(p.report()[0]))

    # ---- beside the last job
    def last_job(self, n=3, files=("two.py",), needs=()):
        self.q.append(qf.Job(n, "c", "p%d" % n, file="%02d-c.md" % n, files=set(files), commit_message="job %d" % n, needs=set(needs)))
    def finish(self, w, e, n, f="two.py", lines=6):
        h = self.commit(f, lines, "job %d" % n); d = self.d / "local-jobs/DONE.md"; d.write_text(d.read_text() + "\n## Job %02d: c\nCommit: %s\n" % (n, h)); w.set(e.states[n].session, "idle", "z"); w.t += 60
    def test_starts_beside_the_last_job_on_settled_files_only(self):
        self.last_job(); e, w, p = self.engine(sweeps=1); e.tick(); e.tick()
        self.assertEqual((w.agents, self.parts(p)), (["Local", "Local Debug"], [("sweep-1-part-01", ["one.py"])])); self.assertFalse(p.complete); self.assertFalse(e.states[3].shared)
        self.says(w, e, "SWEEP REPORT\nEND OF REPORT", "sweep-1-part-01"); e.tick(); self.assertEqual(len(w.agents), 2); self.assertFalse(e.finished())   # nothing more is settled
        self.finish(w, e, 3); e.tick(); self.assertEqual(self.parts(p)[1:], [("sweep-1-part-02", ["two.py"])]); self.assertTrue(p.complete); self.assertFalse(e.finished())
        self.says(w, e, "SWEEP REPORT\nEND OF REPORT", "sweep-1-part-02"); e.tick(); self.assertTrue(e.finished()); text = "\n".join(p.report()[0])
        for bad in ("WARNING", "NOT CHECKED", "read again"): self.assertNotIn(bad, text)
        self.assertIn("in 2 files (9 added lines)", text)
    def test_a_job_that_still_waits_comes_first(self):
        self.last_job(3); self.last_job(4, ["four.py"], [3]); e, w, p = self.engine(); e.tick(); e.tick(); self.assertEqual((w.agents, p.jobs), (["Local"], []))
        self.finish(w, e, 3); e.tick(); self.assertEqual(w.agents, ["Local", "Local"]); e.tick(); self.assertEqual(w.agents, ["Local", "Local", "Local Debug"])
    def test_no_free_agent_or_sweeps_off(self):
        self.last_job(); e, w, p = self.engine(limit=1); e.tick(); e.tick(); self.assertEqual((w.agents, p.jobs), (["Local"], []))
        self.finish(w, e, 3); e.tick(); self.assertEqual(w.agents, ["Local", "Local Debug"])
        p.settings.sweeps = 1; e.tick(); self.assertEqual([e.states[j.number].selected for j in p.jobs], [True, False])
    def test_sweeps_off(self):
        self.last_job(); e, w, p = self.engine(sweeps=0); e.tick(); self.finish(w, e, 3); e.tick(); self.assertEqual(w.agents, ["Local"]); self.assertTrue(e.finished())
    def test_a_file_the_last_job_changed_unexpectedly_is_read_again(self):
        self.last_job(files=["new.py"]); e, w, p = self.engine(sweeps=1); e.tick(); e.tick(); self.assertEqual(self.parts(p), [("sweep-1-part-01", ["one.py", "two.py"])])
        self.finish(w, e, 3); e.tick(); self.assertEqual(self.parts(p)[1:], [("sweep-1-part-02", ["two.py"])]); self.assertIn("read again (older line numbers may be off): two.py", "\n".join(p.report()[0]))
    def test_a_part_not_started_yet_reads_the_new_version(self):
        self.last_job(files=["new.py"]); e, w, p = self.engine(); e.tick(); e.tick(); self.finish(w, e, 3); e.tick()
        self.assertEqual([m for m, _ in self.parts(p)], ["sweep-1-part-01", "sweep-2-part-01", "sweep-1-part-02"])
    def test_a_strict_run_alone_job_stays_alone(self):
        self.last_job(); self.q[2].parallel = "run alone: it changes the build"; e, w, p = self.engine(); e.tick(); e.tick(); self.assertEqual(w.agents, ["Local"])
    def test_paused_waits_for_the_sweeps(self):
        self.last_job(); e, w, p = self.engine(limit=1); e.tick(); self.finish(w, e, 3); e.paused = True; e.tick(); self.assertFalse(e.finished()); e.paused = False; e.tick(); self.assertEqual(len(w.agents), 2)
    def test_reopening_keeps_the_parts(self):
        e, w, p = self.engine(); e.tick(); self.says(w, e, "SWEEP REPORT\nEND OF REPORT", "sweep-1-part-01"); e.tick(); before = p.data["parts"]
        e, w, p = self.engine(reopen=w); self.assertEqual([e.states[n].status for n in (3, 4)], [E.DONE, E.RUNNING]); e.tick(); self.assertEqual((p.data["parts"], len(w.agents)), (before, 2))
    def test_chats_from_a_run_without_a_plan_are_used(self):
        e, w, p = self.engine(); e.tick(); self.says(w, e, "SWEEP REPORT\nEND OF REPORT", "sweep-1-part-01")
        for f in (Path(self.tmp.name) / "state").iterdir(): f.unlink()
        e, w, p = self.engine(reopen=w); e.tick(); self.assertEqual(([e.states[n].status for n in (3, 4)], len(w.agents)), ([E.DONE, E.RUNNING], 2))
        for f in (Path(self.tmp.name) / "state").iterdir(): f.unlink()
        for s in w.born: w.born[s] = (1, 1)        # older than the code
        e, w, p = self.engine(reopen=w); e.tick(); self.assertEqual(len(w.agents), 4)

if __name__ == "__main__": unittest.main()
