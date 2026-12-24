import json, sqlite3, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from ninfer import Server, Speed
from records import Records

class Combined(unittest.TestCase):
    def feed(self, rows):
        rows = iter(rows); self.t = 0
        def read(srv): self.t, n = next(rows); return n
        return Speed(lambda: Server("m", 2, ""), read, lambda: self.t)
    def test_two_agents_at_60_make_120(self):
        s = self.feed([(0, 5000), (2, 5240), (4, 5480)]); s.sample(); self.assertIsNone(s.now); s.sample(); s.sample(); self.assertEqual(s.now, 120)
    def test_old_samples_drop_out_and_idle_is_0(self):
        s = self.feed([(0, 0), (2, 1000), (8, 1000), (13, 1000)]); [s.sample() for _ in range(4)]; self.assertEqual(s.now, 0)
    def test_restart_and_no_answer(self):
        s = self.feed([(0, 900), (2, 1000), (4, 10), (6, 210), (8, None)]); [s.sample() for _ in range(3)]; self.assertIsNone(s.now)
        s.sample(); self.assertEqual(s.now, 100); s.sample(); self.assertIsNone(s.now)
    def test_server_off(self):
        s = Speed(lambda: None); s.sample(); self.assertIsNone(s.now)

class Agent(unittest.TestCase):
    def test_only_writing_time_counts(self):
        with tempfile.TemporaryDirectory() as t:
            c = sqlite3.connect(t + "/k.db")
            c.execute("create table message(id,session_id,time_created,time_updated,data)"); c.execute("create table part(id,message_id,session_id,time_created,time_updated,data)")
            def msg(i, at, out, think, done=True, sid="s", role="assistant"):
                c.execute("insert into message values(?,?,?,?,?)", (i, sid, at, at, json.dumps({"role": role, "tokens": {"output": out, "reasoning": think}, "time": {"completed": 1} if done else {}})))
            def part(m, at, **d): c.execute("insert into part values('',?,'s',?,?,?)", (m, at, at, json.dumps(d)))
            # 30 s of prompt reading, 10 s of writing, then a tool that runs for 5 minutes
            msg("a", 0, 400, 200); part("a", 0, type="step-start"); part("a", 30000, type="reasoning", time={"start": 30000, "end": 36000})
            part("a", 36000, type="tool", state={"time": {"start": 40000, "end": 340000}}); part("a", 341000, type="step-finish", time={"end": 341000})
            msg("b", 400000, 0, 0, done=False); part("b", 400000, type="reasoning", time={"start": 400000}); msg("u", 390000, 0, 0, role="user"); c.commit()
            r = Records(t + "/k.db"); self.assertEqual(r.speed("s"), 60); self.assertIsNone(r.speed("none"))
            msg("c", 500000, 1000, 0); part("c", 500000, type="text", time={"end": 510000}); c.commit()
            self.assertEqual((r.speed("s"), r.speed("s", 1600)), (100, 80)); c.close()

if __name__ == "__main__": unittest.main()
