"""python test_check_long.py : splits a 105-job queue and checks it. Needs Kilo Runner two folders above skills/, or KILO_RUNNER."""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = os.environ.get("KILO_RUNNER", str(HERE.parents[2]))
SPLIT = HERE.parents[1] / "local-handoff" / "scripts" / "split_jobs.py"

def brief(n, needs="", time=15, parallel="may run beside any job it does not need and that edits none of its files", stuck="**If stuck:** keep the signature.\n", do="1. Do it."):
    return ("=== FILE: %02d-part.md ===\n# Job %02d: part %d\n**Thinking:** low — small\n**Parallel:** %s\n**Time:** about %d minutes\n%s**Goal:** g\n**Where:** `src/f%d.py`\n**Do:** %s\n%s**Commit message:** `add part %d`\n"
            % (n, n, n, parallel, time, "**Needs:** %s\n" % needs if needs else "", n, do, stuck, n))

class CheckLong(unittest.TestCase):
    def run_it(self, briefs, schedule="All jobs run unattended.", fixed=("contract",), dirty=False):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            p = Path(d) / "proj"; p.mkdir(); git = lambda *a: subprocess.run(["git", "-C", str(p), "-c", "user.name=t", "-c", "user.email=t@example.com", *a], check=True, capture_output=True)
            git("init", "-q", "-b", "local-development"); (p / "contract").write_text("x"); (p / ".gitignore").write_text("local-jobs/\n"); git("add", "."); git("commit", "-qm", "a")
            if dirty: (p / "x").write_text("x")
            conf = {"branch": "local-development", "copies": "../c", "agents": 2, "setup": "2x test", "allowed": ["src/"], "fixed": list(fixed), "test": "t {name}", "all": "t", "show": "x"}
            src = Path(d) / "s.txt"; src.write_text("=== FILE: job.json ===\n%s\n=== FILE: SCHEDULE.md ===\n%s\n%s" % (json.dumps(conf), schedule, "".join(briefs)), encoding="utf-8")
            r = subprocess.run([sys.executable, str(SPLIT), str(src), str(p / "local-jobs"), str(p)], capture_output=True, text=True); self.assertEqual(r.returncode, 0, r.stderr)
            self.prompts = (p / "local-jobs" / "PROMPTS.md").read_text(encoding="utf-8")
            r = subprocess.run([sys.executable, str(HERE / "check_long.py"), str(p / "local-jobs" / "PROMPTS.md"), "--agents", "2", "--days", "5", "--runner", RUNNER], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.stderr, ""); return r.returncode, r.stdout

    def test_good_queue_of_105(self):
        code, out = self.run_it([brief(n, "job 01 merged." if n > 90 else "") for n in range(1, 106)])
        self.assertEqual(code, 0, out); self.assertIn("job.py start 105`", self.prompts); self.assertIn("job.py start 07`", self.prompts)
        self.assertIn("2 at once: about 18 hours (0.8 days) for 105 jobs", out); self.assertIn("1 at once: about 36 hours", out); self.assertIn("fills 15% of 5 days", out)
        self.assertIn("job 01: 89 of 105 would still run", out)
    def test_every_trap(self):
        code, out = self.run_it([brief(1, stuck=""), brief(2, "job 01 merged."), brief(3, "job 77 merged."), brief(4, time=60), brief(5, parallel="run alone — it reads everything"),
                                 brief(6, do="1. If unclear, ask the user."), brief(7, "the parser is merged."), brief(8, "job 09 merged."), brief(9)], "jobs 01 to 05, then stop and ask Claude for a Check", ("missing.py",), True)
        self.assertEqual(code, 1)
        for w in ("job 01: 1 jobs wait for it, but it has no If stuck", "job 03: needs [77]", "job 04: planned for 60", "job 05: runs alone", "job 06: tells the agent to ask", "job 07: its Needs line names no job",
                  "job 08: needs a job with a higher number", "after job 05", "missing.py, which does not exist", "uncommitted changes"): self.assertIn(w, out)

if __name__ == "__main__": unittest.main()
