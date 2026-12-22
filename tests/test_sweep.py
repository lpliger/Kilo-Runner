import subprocess, sys, tempfile, unittest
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
        self.assertEqual(S.make_jobs(self.p, [qf.Job(9, "z", "p")], 2)[0], [])
    def run_all(self):
        jobs, lines = S.make_jobs(self.p, self.q, 2); w = World(); w.dir = str(self.d); w.model = "m1"; agents, says = [], {}
        class R:   # Kilo's records
            session = staticmethod(lambda sid: Session(sid, sid, str(self.d), "w1", "m1", "ninfer", "high"))
            latest = staticmethod(lambda prompt: next((R.session(s[:-1]) for s, p in w.st.items() if p == prompt), None))
            last_text = staticmethod(lambda sid: says.get(sid, "")); find_new, status, tab_titles = w.find_new, w.status, w.tab_titles
        start = w.start_job; w.start_job = lambda ws, c, n, agent, *a: (agents.append(agent), start(ws, c, n, agent, *a))
        p = S.SweepProject(self.p, R, jobs, lines, 2, Path(self.tmp.name) / "state")
        e = E.Engine(jobs, p, R, w, E.Settings(), lambda: Server("m1", 2, ""), "ws", p.state_file, w.clock, lambda t: None); e.tick()
        return e, w, p, says, agents
    def test_two_sweeps_and_the_report(self):
        e, w, p, says, agents = self.run_all(); self.assertEqual((agents, len(e.jobs)), (["Local Debug", "Local Debug"], 2))   # same files, side by side
        says["s1"] = "still thinking"; says["s2"] = REPORT.replace("a.py:12", "one.py:2")
        for s in ("s1", "s2"): w.set(s, "idle", "m1")
        w.t += 60; e.tick(); self.assertEqual((len(w.continued), e.states[2].detail), (1, "2 possible bugs")); self.assertFalse(e.finished())
        says["s1"] = "SWEEP REPORT\nBUG | low | one.py:3 | same spot\nNOT READ | two.py\nEND OF REPORT"; w.set("s1", "idle", "m2"); w.t += 60; e.tick(); self.assertTrue(e.finished())
        out, path = p.report(); text = "\n".join(out); self.assertIn("2 possible bugs in 2 files (7 added lines)", out[0]); self.assertIn("sweep 1 found 1, sweep 2 found 2", text)
        self.assertIn("1 reported by more than one sweep", text); self.assertIn("NOT READ by its agent: two.py (sweep-1-part-01)", text); self.assertNotIn("WARNING", text); self.assertIn("one.py", path.read_text(encoding="utf-8")); self.assertNotIn("WARNING", "\n".join(p.report()[0]))
        (self.d / "one.py").write_text("changed"); self.assertIn("WARNING", "\n".join(p.report()[0]))
    def test_a_missing_report_is_said(self):
        _, _, p, _, _ = self.run_all(); self.assertIn("NOT CHECKED: sweep-1-part-01, sweep-2-part-01", "\n".join(p.report()[0]))

if __name__ == "__main__": unittest.main()
