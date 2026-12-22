import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import engine as E, estimate as T, queue_file as qf
from ninfer import Server
from records import Records

def eng(jobs, limit=2): return E.Engine(jobs, None, None, None, E.Settings(), lambda: Server("m", limit, ""), "ws")
def job(n, minutes=10, needs=(), files=None): return qf.Job(n, "t", "p", time="about %d minutes" % minutes, needs=set(needs), files=files or {"f%d.py" % n})

class Estimate(unittest.TestCase):
    def test_planned(self):
        self.assertEqual([T.planned(j) for j in (job(1, 25), qf.Job(2, "", "", level="xhigh"), qf.Job(3, "", ""))], [25, 20, 15])
    def test_two_side_by_side(self):
        js = [job(n) for n in (1, 2, 3, 4)]; self.assertEqual(T.minutes_left(eng(js), {}, {}), 22); self.assertEqual(T.minutes_left(eng(js, 1), {}, {}), 44)
    def test_needs_and_shared_files_wait(self):
        self.assertEqual(T.minutes_left(eng([job(1), job(2, needs=[1])]), {}, {}), 22); self.assertEqual(T.minutes_left(eng([job(1, files={"a.py"}), job(2, files={"a.py"})]), {}, {}), 22)
    def test_real_times_correct_it_and_running_counts_down(self):
        e = eng([job(1), job(2), job(3)]); 
        for n in (1, 2): e.states[n].status = E.DONE
        e.states[3].status = E.RUNNING
        self.assertEqual(T.minutes_left(e, {1: 20, 2: 20}, {3: 5}), 15); self.assertEqual(T.minutes_left(e, {1: 20, 2: 20}, {3: 90}), 5)
        self.assertEqual(T.pace(e.jobs, {1: 20}), 1); self.assertEqual(T.pace(e.jobs, {1: 900, 2: 10}), 2)
    def test_unticked_jobs_do_not_count(self):
        e = eng([job(1), job(2, needs=[1]), job(3)]); e.states[1].selected = False; self.assertEqual(T.minutes_left(e, {}, {}), 11)
        for s in e.states.values(): s.status = E.DONE
        self.assertEqual(T.minutes_left(e, {}, {}), 0)
    def test_sweeps_and_words(self):
        self.assertEqual(T.sweep_minutes(9, 3, 2), 14 * 11); self.assertEqual([T.words(x) for x in (1, 44, 58, 121, 154)], ["5 min", "45 min", "1 h", "2 h", "2 h 35 min"])
    def test_chat_times(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as t:
            c = sqlite3.connect(t + "/k.db"); c.execute("create table message(id,session_id,time_created,time_updated)")
            c.executemany("insert into message values(?,?,?,?)", [(1, "s", 60000, 70000), (2, "s", 70000, 180000), (3, "x", 1, 999999)]); c.commit(); c.close()
            r = Records(t + "/k.db"); self.assertEqual((r.span("s"), r.span("none")), ((60.0, 180.0), None))

if __name__ == "__main__": unittest.main()
