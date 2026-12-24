"""python test_job.py : checks job.py in a throwaway repository."""
import json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECK = '"%s" -c "import pathlib,sys;b=[str(p) for p in pathlib.Path(\'src\').glob(\'*.txt\') if \'BAD\' in p.read_text()];print(\'e: \'+str(b)) if b else 0;sys.exit(bool(b))"' % sys.executable

class Jobs(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(t.cleanup)
        self.p = Path(t.name) / "my project"; self.lj = self.p / "local-jobs"; self.lj.mkdir(parents=True)
        self.git("init", "-q", "-b", "work"); self.git("config", "user.email", "t@example.com"); self.git("config", "user.name", "t")
        (self.p / "src").mkdir(); (self.p / "src" / "a.txt").write_text("one\n"); (self.p / ".gitignore").write_text("local-jobs/\nkey.txt\nNOTE.md\n")
        (self.p / "key.txt").write_text("k"); self.git("add", "."); self.git("commit", "-qm", "base")
        shutil.copy2(HERE / "job.py", self.lj); (self.lj / "DONE.md").write_text("# Notes\n")
        (self.lj / "job.json").write_text(json.dumps({"branch": "work", "copies": "../copies", "bring": ["key.txt"], "allowed": ["src/"], "test": CHECK, "all": CHECK, "show": "^e: "}))
        for n in range(1, 5): (self.lj / ("%02d-x.md" % n)).write_text("# Job %02d: title %d\n**Commit message:** `do %d`\n" % (n, n, n))
    def git(self, *a): return subprocess.run(["git", "-C", str(self.p), *a], check=True, capture_output=True, text=True).stdout.strip()
    def cmd(self, *a): return [sys.executable, str(self.lj / "job.py"), *a]
    def job(self, *a, ok=True):
        r = subprocess.run(self.cmd(*a), capture_output=True, text=True); self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr); return r.stdout
    def copy(self, n): return self.p.parent / "copies" / ("%02d" % n)
    def work(self, n, name, text, note="Did: it\n"):
        self.job("start", str(n)); (self.copy(n) / "src" / name).write_text(text); (self.copy(n) / "NOTE.md").write_text(note)
    def log(self): return self.git("log", "--format=%s").splitlines()

    def test_three_at_once_all_land_with_notes(self):
        for n in (1, 2, 3): self.work(n, "f%d.txt" % n, "x", "## Job 99: wrong\nDid: %d\n# more\n" % n)
        self.assertTrue((self.copy(1) / "key.txt").is_file())
        ps = [subprocess.Popen(self.cmd("finish", str(n)), stdout=subprocess.PIPE, text=True) for n in (1, 2, 3)]
        for p in ps: out = p.communicate()[0]; self.assertEqual(p.returncode, 0, out)
        self.assertEqual(sorted(self.log()), ["base", "do 1", "do 2", "do 3"]); self.assertEqual(self.git("status", "--porcelain"), "")
        d = (self.lj / "DONE.md").read_text(); self.assertEqual(d.count("\n## Job 0"), 3); self.assertNotIn("Job 99", d); self.assertNotIn("\n# more", d)
        self.assertFalse(self.copy(1).exists()); self.assertEqual(self.git("branch", "--list", "job-*"), "")
    def test_failing_check_merges_nothing_then_fix_is_one_commit(self):
        self.work(1, "new.txt", "BAD"); self.assertIn("e: ", self.job("finish", "1", ok=False)); self.assertEqual(self.log(), ["base"])
        self.job("test", "1", "Any", ok=False); (self.copy(1) / "src" / "new.txt").write_text("fine"); self.job("test", "1", "Any"); self.job("finish", "1"); self.assertEqual(self.log(), ["do 1", "base"])
    def test_conflict_is_reported_and_stop_writes_a_note(self):
        self.work(1, "a.txt", "mine\n"); self.work(2, "a.txt", "theirs\n"); self.job("finish", "2")
        self.assertIn("src/a.txt", self.job("finish", "1", ok=False)); self.assertEqual(self.log(), ["do 2", "base"])
        self.job("stop", "1"); self.assertIn("## Job 01: title 1\nCommit: none", (self.lj / "DONE.md").read_text()); self.assertTrue(self.copy(1).exists())
    def test_copy_with_very_long_paths_is_deleted(self):
        self.work(1, "b.txt", "x"); deep = "\\\\?\\" + str(self.copy(1) / "src") if sys.platform == "win32" else str(self.copy(1) / "src")
        import os; (self.copy(1) / ".gitignore").write_text("local-jobs/\nkey.txt\nNOTE.md\n")
        d = os.path.join(deep, *["b" * 60] * 5); os.makedirs(d)
        self.assertNotIn("could not", self.job("finish", "1")); self.assertFalse(self.copy(1).exists())
    def test_fresh_saves_the_mess_and_starts_over(self):
        self.work(1, "a.txt", "mess\n"); (self.copy(1) / "src" / "BAD.txt").write_text("BAD"); self.job("finish", "1", ok=False)      # its commit stays in the copy
        (self.copy(1) / "src" / "more.txt").write_text("x"); self.work(2, "b.txt", "b"); self.job("finish", "2"); self.job("fresh", "1")
        self.assertEqual((self.copy(1) / "src" / "a.txt").read_text(), "one\n"); self.assertEqual(sorted(p.name for p in (self.copy(1) / "src").iterdir()), ["a.txt", "b.txt"])
        patch = next((self.lj / "old").glob("job-01-*.patch")); self.assertFalse((self.copy(1) / "NOTE.md").exists()); self.assertTrue(patch.with_suffix(".md").is_file())
        for w in ("mess", "BAD.txt", "more.txt"): self.assertIn(w, patch.read_text())
        self.git("apply", "--check", str(patch)); self.work(1, "c.txt", "good"); self.job("finish", "1"); self.assertEqual(self.log(), ["do 1", "do 2", "base"])
    def test_acceptance_tests_and_fixed_files(self):
        c = json.loads((self.lj / "job.json").read_text()); c["fixed"] = ["src/a.txt"]
        c["test"] = '"%s" -c "import pathlib,sys;sys.exit(not pathlib.Path(\'src/{name}\').exists())"' % sys.executable; (self.lj / "job.json").write_text(json.dumps(c))
        (self.lj / "01-x.md").write_text("# Job 01: t\n**Commit message:** `do 1`\n**Accept:** `one.txt`, `two.txt`\n")
        self.work(1, "one.txt", "x"); self.assertIn("two.txt must pass", self.job("finish", "1", ok=False)); self.assertEqual(self.log(), ["base"])
        (self.copy(1) / "src" / "two.txt").write_text("x"); (self.copy(1) / "src" / "a.txt").write_text("changed"); self.assertIn("src/a.txt", self.job("finish", "1", ok=False))
        (self.copy(1) / "src" / "a.txt").write_text("one\n"); self.job("finish", "1"); self.assertEqual(self.log(), ["do 1", "base"])
    def test_a_test_writing_job_may_write_only_the_fixed_files_it_names_and_they_must_fail(self):
        c = json.loads((self.lj / "job.json").read_text()); c["allowed"] = ["src/", "accept/"]; c["fixed"] = ["accept/"]
        # the stand-in test run: says what the test file says, and fails unless that is "pass"
        c["test"] = '"%s" -c "import pathlib,sys;t=pathlib.Path(\'accept/{name}\').read_text();print(t);sys.exit(t!=\'pass\')"' % sys.executable
        (self.lj / "job.json").write_text(json.dumps(c))
        (self.lj / "01-x.md").write_text("# Job 01: t\n**Commit message:** `do 1`\n**Writes tests:** `accept/t1`\n**Must fail:** `t1`\n")
        self.job("start", "1"); (self.copy(1) / "accept").mkdir(); (self.copy(1) / "NOTE.md").write_text("Did: it\n")
        t = self.copy(1) / "accept" / "t1"
        (self.copy(1) / "accept" / "other").write_text("x"); t.write_text("NotImplementedError")
        self.assertIn("accept/other", self.job("finish", "1", ok=False)); (self.copy(1) / "accept" / "other").unlink()
        t.write_text("pass"); self.assertIn("t1 passed", self.job("finish", "1", ok=False))
        t.write_text("SyntaxError"); self.assertIn("not implemented", self.job("finish", "1", ok=False))
        self.assertEqual(self.log(), ["base"])
        t.write_text("NotImplementedError"); self.job("finish", "1"); self.assertEqual(self.log(), ["do 1", "base"])
        self.work(2, "b.txt", "x"); (self.copy(2) / "accept" / "t1").write_text("pass")
        self.assertIn("accept/t1", self.job("finish", "2", ok=False))
    def test_a_test_writing_job_must_name_a_test_that_fails(self):
        (self.lj / "01-x.md").write_text("# Job 01: t\n**Commit message:** `do 1`\n**Writes tests:** `src/t1`\n")
        self.work(1, "t1", "x"); self.assertIn("Must fail", self.job("finish", "1", ok=False)); self.assertEqual(self.log(), ["base"])
    def test_refusals(self):
        self.work(1, "b.txt", "x"); (self.copy(1) / "other.txt").write_text("x"); self.assertIn("other.txt", self.job("finish", "1", ok=False)); (self.copy(1) / "other.txt").unlink()
        (self.copy(1) / "NOTE.md").unlink(); self.assertIn("write your note", self.job("finish", "1", ok=False))
        self.job("start", "3"); (self.copy(3) / "NOTE.md").write_text("x"); self.assertIn("nothing was changed", self.job("finish", "3", ok=False))
        self.assertIn("started before", self.job("start", "1")); self.job("start", "9", ok=False); self.job("test", "1", 'x" & del y', ok=False)

if __name__ == "__main__": unittest.main()
