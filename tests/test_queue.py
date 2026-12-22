import subprocess, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import evidence, ninfer, queue_file as qf

HEAD = "# Prompts\n\nPhase A, jobs 01 to 02: x. Then stop and ask Claude for a Check.\n\n"
def section(n, extra=""):
    return f"## Job {n:02d}: Title {n}\n\nModel: Qwen4 — why\n\nThinking effort: high — why\n\n{extra}```\nread local-jobs/{n:02d}-x.md .\n```\n\n"
def brief(files, msg="add thing"):
    return "# Job\n**Where:** " + " and ".join(f"`{f}`" for f in files) + "\n**Do:**\n1. see `other.py`\n**Commit message:** `" + msg + "`\n"

class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.root = Path(t.name); self.jobs = self.root / "local-jobs"; self.jobs.mkdir()
    def write(self, sections, briefs=()):
        (self.jobs / "PROMPTS.md").write_text(HEAD + "".join(sections), encoding="utf-8")
        for n, b in briefs: (self.jobs / f"{n:02d}-x.md").write_text(b, encoding="utf-8")
        return self.jobs / "PROMPTS.md"

class Parse(Base):
    def test_fields(self):
        p = self.write([section(1), section(2, "Needs: job 01 committed (port 8090 open).\n\n")], [(2, brief(["a/b.py"], "msg here"))])
        a, b = qf.load(p)
        self.assertEqual((a.number, a.title, a.level, a.prompt), (1, "Title 1", "high", "read local-jobs/01-x.md ."))
        self.assertEqual((b.needs, b.files, b.commit_message), ({1}, {"a/b.py"}, "msg here"))
        self.assertEqual(qf.check_point(p), 2)
    def test_needs_forms(self):
        every = set(range(1, 20)); f = lambda t: qf.parse_needs(t, 19, every)
        self.assertEqual(f("jobs 02, 03, 06, 11, 12 committed (x)."), {2, 3, 6, 11, 12})
        self.assertEqual(f("jobs 01 and 02 committed."), {1, 2})
        self.assertEqual(f("jobs 05 to 07 committed."), {5, 6, 7})
        self.assertEqual(f("every earlier job committed (or listed as not done)."), set(range(1, 19)))
        self.assertEqual(f("job 05 committed. The server at 127.0.0.1:8090."), {5})
    def test_duplicate_number_refused(self):
        with self.assertRaises(ValueError): qf.load(self.write([section(1), section(1)]))
    def test_missing_prompt_refused(self):
        with self.assertRaises(ValueError): qf.load(self.write(["## Job 01: t\n\nno block\n"]))

class Overlap(unittest.TestCase):
    J = staticmethod(lambda n, files, par="": qf.Job(n, "t", "p", parallel=par, files=set(files)))
    def test_speed_reason_is_overridable_other_reasons_are_not(self):
        a = self.J(1, ["a.py"], "run alone — one session at a time on this server"); b = self.J(2, ["b.py"])
        self.assertTrue(qf.may_overlap(a, b)); self.assertFalse(qf.may_overlap(a, b, override_speed=False))
        c = self.J(3, ["c.py"], "run alone — it times the model, so nothing else may be using the model server")
        self.assertFalse(qf.may_overlap(c, b))
    def test_shared_or_unknown_files_never_overlap(self):
        self.assertFalse(qf.may_overlap(self.J(1, ["src/cli.py"]), self.J(2, ["cli.py"])))
        self.assertFalse(qf.may_overlap(self.J(1, []), self.J(2, ["b.py"])))
    def test_partner_list(self):
        a = self.J(29, ["a.py"], "may run at the same time as one of these jobs: 32 to 34. Never with any other job.")
        self.assertTrue(qf.may_overlap(a, self.J(33, ["b.py"]))); self.assertFalse(qf.may_overlap(a, self.J(30, ["b.py"])))

class Evidence(Base):
    def setUp(self):
        super().setUp(); self.g("init", "-q"); self.g("config", "user.email", "t@example.com"); self.g("config", "user.name", "t")
        self.commit("start", "z.txt"); self.p = evidence.Project(self.jobs / "PROMPTS.md")
        self.done = self.jobs / "DONE.md"; self.done.write_text("# Notes\n", encoding="utf-8")
        self.job = qf.Job(1, "t", "p", files={"a.py"}, commit_message="Add the thing")
    def g(self, *a): subprocess.run(["git", "-C", str(self.root), *a], check=True, capture_output=True)
    def commit(self, msg, f):
        (self.root / f).write_text(msg); self.g("add", f); self.g("commit", "-qm", msg)
    def note(self, t): self.done.write_text(self.done.read_text(encoding="utf-8") + t, encoding="utf-8")
    def test_note_and_commit(self):
        b = self.p.baseline(1); e = self.p.check(self.job, b, False); self.assertFalse(e.note or e.commit)
        self.note("\n## Job 01: t\nDid: x\n"); self.commit("unrelated", "q.txt")
        e = self.p.check(self.job, b, False); self.assertTrue(e.note); self.assertFalse(e.commit)
        self.commit("add the thing", "r.txt"); self.assertTrue(self.p.check(self.job, b, False).commit)
    def test_old_note_or_other_job_does_not_count(self):
        self.note("\n## Job 01: t\nold\n## Job 10: t\nother\n"); b = self.p.baseline(1)
        self.assertEqual(b["notes"], 1); self.assertFalse(self.p.check(self.job, b, True).note)
    def test_already_done(self):
        self.note("\n## Job 01: t\nCommit: deadbee\n"); self.assertFalse(self.p.already_done(self.job))
        self.commit("Add the thing", "a.py"); self.assertTrue(self.p.already_done(self.job))

class Ini(Base):
    def test_ini(self):
        f = self.root / "m.ini"; f.write_text("; max-concurrency = 9\nmodel-id = m1\nmax-concurrency  = 3 ; note\n")
        s = ninfer.read_ini(f); self.assertEqual((s.model, s.concurrency), ("m1", 3))

if __name__ == "__main__": unittest.main()
