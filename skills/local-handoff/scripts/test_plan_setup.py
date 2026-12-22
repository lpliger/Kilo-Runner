"""python test_plan_setup.py : checks plan_setup.py and the splitter's wording for different setups."""
import json, subprocess, sys, tempfile, unittest
from pathlib import Path
import plan_setup as p

HERE = Path(__file__).resolve().parent

class Plan(unittest.TestCase):
    def test_answers_are_understood(self):
        for text, want in {
            "3x bonsai 75k": (3, ["bonsai"], 75000), "2x qwen4 35b a3b 200k": (2, ["qwen4", "35b", "a3b"], 200000),
            "1x Qwen4 35B A3B 500K": (1, ["qwen4", "35b", "a3b"], 500000), "bonsai 75k x3": (3, ["bonsai"], 75000),
            "qwen4 35b a3b at 200k, 2 agents": (2, ["qwen4", "35b", "a3b"], 200000), "4 x glm 1m": (4, ["glm"], 1000000),
            "bonsai 75k": (None, ["bonsai"], 75000), "2x bonsai2.5-27b": (2, ["bonsai2.5", "27b"], None)}.items():
            self.assertEqual(p.parse(text), want, text)
    def test_limits_follow_the_room(self):
        a, b, c = p.limits(75000, 16000, 16000), p.limits(200000, 81920, 16000), p.limits(500000, 81920, 16000)
        self.assertEqual((a["room"], b["room"]), (43000, 152000)); self.assertLess(a["reading"], b["reading"]); self.assertEqual(b["reading"], c["reading"])
        self.assertEqual((a["highest"], b["highest"]), ("high", "xhigh")); self.assertEqual(p.limits(24000, 8000, 16000)["highest"], None)
    def run_plan(self, answer, *more):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "a.ini").write_text("; Tested: short chat 60 tok/s\nmodel-id = foo-7b\nmax-context = 200000\nmax-concurrency = 1\nkv-capacity = 200000\n")
            (t / "k.jsonc").write_text('{"models": {"foo-7b": {"id": "foo-7b", "limit": {"context": 100000, "output": 32000}}}}')
            r = subprocess.run([sys.executable, str(HERE / "plan_setup.py"), answer, "--servers", str(t), "--tool", str(t / "k.jsonc"), *more], capture_output=True, text=True, encoding="utf-8")
            return r.stdout + r.stderr
    def test_warnings(self):
        out = self.run_plan("2x foo 200k"); [self.assertIn(w, out) for w in ("set to 1 at once, not 2", "NOT proven", "gives this model 100000", "GUESSED")]
        self.assertIn("NO SERVER SETUP", self.run_plan("1x foo 500k")); self.assertIn("speed unknown", self.run_plan("1x bar 32k"))
        self.assertIn("AT 1: 50 tokens", self.run_plan("1x bar 64k", "--speed", "50")); self.assertIn("ASK", self.run_plan("foo"))
        self.assertNotIn("proven", self.run_plan("1x foo 200k"))
    def test_prompts_name_the_setup(self):
        for n, want in ((1, "one at a time"), (2, "up to 2 at once"), (5, "up to 5 at once")):
            with tempfile.TemporaryDirectory() as t:
                src = Path(t) / "s.txt"; src.write_text("=== FILE: job.json ===\n%s\n=== FILE: 01-a.md ===\n# Job 01: a\n**Time:** about 5 minutes\n" % json.dumps({"agents": n, "setup": "%dx foo 9k" % n}))
                subprocess.run([sys.executable, str(HERE / "split_jobs.py"), str(src), t + "/out", "X"], check=True, capture_output=True)
                text = (Path(t) / "out/PROMPTS.md").read_text(encoding="utf-8"); self.assertIn(want, text); self.assertIn("%dx foo 9k" % n, text)

if __name__ == "__main__": unittest.main()
