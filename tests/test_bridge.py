import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge
from records import Records

NOW = 1_797_000_000.0


class Bridge(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.moon = self.root / "moon"
        (self.moon / "local-jobs").mkdir(parents=True)
        (self.moon / "PROJECT.md").write_text("# Moon\n\n## Goal\nA base on\nthe moon.\n\n## Scope\nx\n- [ ] **A1:** snap\n", encoding="utf-8")
        (self.moon / "local-jobs" / "PROMPTS.md").write_text("".join("## Job 0%d: Part %d\n```\ndo %d\n```\n" % (n, n, n) for n in (1, 2, 3, 4)), encoding="utf-8")
        self.db = self.root / "kilo.db"
        c = sqlite3.connect(self.db)
        c.executescript("create table session(id,title,directory,parent_id,time_archived,time_updated,time_created,model,metadata);"
                        "create table message(id,session_id,data,time_created,time_updated);create table part(id,message_id,session_id,data,time_created,time_updated);"
                        "create table todo(session_id,content,status,position);create table credential(secret); insert into credential values('TOPSECRET')")
        self.c = c
        for name, value in (("HERE", self.root), ("SCRATCH", set())):      # the test's own folder is a temporary one
            m = mock.patch.object(bridge, name, value)
            m.start()
            self.addCleanup(m.stop)
        self.addCleanup(c.close)

    def chat(self, sid, title, ago, text="", finish="stop", completed=True, directory=None, parent=None, error=None):
        ms = int((NOW - ago) * 1000)
        data = {"role": "assistant", "time": {"completed": ms} if completed else {}, "finish": finish}
        if error:
            data["error"] = {"name": "APIError", "data": {"message": error}}
        self.c.execute("insert into session values(?,?,?,?,null,?,?,'{}','{}')", (sid, title, str(directory or self.moon), parent, ms, ms))
        self.c.execute("insert into message values(?,?,?,?,?)", ("m" + sid, sid, json.dumps(data), ms, ms))
        self.c.execute("insert into part values(?,?,?,?,?,?)", ("p" + sid, "m" + sid, sid, json.dumps({"type": "text", "text": text}), ms, ms))
        self.c.commit()

    def get(self, **k):
        return bridge.digest(Records(self.db), NOW, **k)["projects"]

    def test_chats_and_their_states(self):
        self.chat("1", "Doors", 60, "Now the inner door", completed=False)
        self.chat("2", "Old", 3600, "was cut", completed=False)
        self.chat("3", "New session - 2026", 120, "All done. Key sk-abcdefgh12345678", directory=self.moon / "sub")
        self.chat("4", "Broken", 200, error="No model loaded")
        self.chat("5", "Helper", 10, parent="1")
        self.chat("6", "Ancient", 30 * 86400)
        self.chat("7", "Elsewhere", 10, directory=self.root / "no-project")
        self.c.executemany("insert into todo values('1',?,?,?)", [("outer", "completed", 0), ("inner", "in_progress", 1), ("no", "cancelled", 2)])
        self.c.commit()
        p, = self.get()
        self.assertEqual([("Doors", "working"), ("A chat without a name", "finished"), ("Broken", "needs you"), ("Old", "stopped")],
                         [(c["title"], c["state"]) for c in p["chats"]])
        self.assertEqual([{"name": "outer", "done": True}, {"name": "inner", "done": False}], p["chats"][0]["todo"])
        self.assertEqual("All done. Key (hidden)", p["chats"][1]["note"])
        self.assertEqual("No model loaded", p["chats"][2]["note"])
        self.assertEqual("A base on the moon.", p["goal"])
        self.assertNotIn("TOPSECRET", json.dumps(p))
        self.assertEqual([], self.get(skip=["Moon"]))

    def test_plan_from_the_pathway_or_the_tick_boxes(self):
        self.assertEqual([{"name": "A1: snap", "done": False}], bridge.steps(self.moon))
        (self.moon / "PATHWAY.md").write_text("### Step 1: Shop (DONE 2026-12-22)\n### Step 2: Spike, go or no-go (go/no-go)\n**DONE 2026-12-22: go.**\n"
                                              "### Step 3: Core (FOUNDATION DONE 2026)\ntext\n### Step 4: Food\n", encoding="utf-8")
        self.assertEqual([("Step 1: Shop", True), ("Step 2: Spike, go or no-go (go/no-go)", True), ("Step 3: Core", False), ("Step 4: Food", False)],
                         [(s["name"], s["done"]) for s in bridge.steps(self.moon)])

    def test_plan_from_a_table(self):
        (self.moon / "APP-PLAN.md").write_text("# Plan\n\n| Step | State |\n|---|---|\n| 9.1 mail | Built. Needs a key |\n| 9.2 model | Waits for Q9 |\n\nend\n", encoding="utf-8")
        self.assertEqual([("9.1 mail", True), ("9.2 model: Waits for Q9", False)], [(s["name"], s["done"]) for s in bridge.steps(self.moon)])

    def test_queue_from_the_runners_progress(self):
        prompts = self.moon / "local-jobs" / "PROMPTS.md"
        self.chat("new", "a", 60), self.chat("old", "b", 9000)
        (self.root / "settings.json").write_text(json.dumps({"workspaces": {str(prompts): "moon"}}), encoding="utf-8")
        jobs = bridge.queue_file.load(prompts)
        name = "moon-%s.json" % bridge.hashlib.sha1((str(prompts) + "\0".join(j.title + j.prompt for j in jobs)).encode()).hexdigest()[:12]
        (self.root / "state").mkdir()
        (self.root / "state" / name).write_text(json.dumps({"jobs": {"1": {"status": "done"}, "2": {"status": "running", "session": "new"}, "4": {"status": "running", "session": "old"}, "3": {"status": "needs you", "detail": "asks"}}}), encoding="utf-8")
        p, = self.get()
        self.assertEqual({"done": 1, "total": 4, "running": ["02 Part 2"], "stuck": [{"title": "03 Part 3", "why": "asks"}, {"title": "04 Part 4", "why": "stopped halfway"}], "next": []}, p["queue"])

    def test_the_runner_still_uses_the_same_words(self):
        text = (Path(bridge.__file__).parent / "engine.py").read_text(encoding="utf-8")
        for word in bridge.DONE + bridge.NEEDS_YOU + ("running",):
            self.assertIn('"%s"' % word, text)

    def test_only_with_the_key_and_only_the_digest(self):
        made = []
        s = bridge.server("127.0.0.1", 0, "k1", lambda: made.append(1) or {"v": 1, "projects": []})
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)

        def ask(path, key):
            r = urllib.request.Request("http://127.0.0.1:%d%s" % (s.server_port, path), headers={"Authorization": key} if key else {})
            try:
                with urllib.request.urlopen(r, timeout=5) as a:
                    return a.status, a.read()
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.read()
        self.assertEqual([401, 401, 401, 404], [ask(p, k)[0] for p, k in [("/digest", None), ("/digest", "Bearer k2"), ("/", "k1"), ("/../bridge.json", "Bearer k1")]])
        self.assertEqual([], made)
        self.assertEqual((200, {"v": 1, "projects": []}), (lambda a: (a[0], json.loads(a[1])))(ask("/digest", "Bearer k1")))
        ask("/digest", "Bearer k1")
        self.assertEqual([1], made, "asked twice at once, read once")

    def test_who_may_ask(self):
        self.assertEqual([True, True, True, True, False, False], [bridge.at_home(a) for a in ("127.0.0.1", "192.168.1.9", "100.101.2.3", "::ffff:10.0.0.2", "8.8.8.8", "2001:4860::1")])


if __name__ == "__main__":
    unittest.main()
