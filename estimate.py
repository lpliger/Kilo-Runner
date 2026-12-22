"""How long the rest of a run takes: the queue's own times, corrected by how long finished jobs really took."""
import math
import re

import engine
import queue_file

BY_LEVEL = {"off": 5, "low": 10, "medium": 10, "high": 15, "xhigh": 20, "max": 25}
SWEEP_PART = 10          # minutes; a guess until parts have finished
BETWEEN = 1              # minutes from one agent stopping to the next one working


def planned(job):
    m = re.search(r"\d+", job.time)
    return max(1, int(m.group())) if m else BY_LEVEL.get(job.level, 15)


def pace(jobs, took):
    """Real time against planned time; 1.0 until two jobs have finished. One stuck job must not spoil it."""
    known = [(min(took[j.number], 3 * planned(j)), planned(j)) for j in jobs if took.get(j.number)]
    return max(0.3, sum(t for t, _ in known) / sum(p for _, p in known)) if len(known) > 1 else 1.0


def minutes_left(eng, took, so_far):
    """Play the queue forward with the runner's own rules. took: finished job -> minutes; so_far: running job -> minutes."""
    st, by = eng.states, eng.by_number
    paces = {kind: pace([j for j in eng.jobs if j.reads_only == kind], took) for kind in (False, True)}
    need = lambda j: paces[j.reads_only] * planned(j)
    done = {n for n, s in st.items() if s.status == engine.DONE}
    # a job past its time is assumed to need a quarter of it again
    busy = {j.number: max(need(j) - so_far.get(j.number, 0), need(j) / 4) for j in eng.running()}
    todo = [j for j in eng.jobs if st[j.number].status in (engine.PENDING, engine.NEEDS_YOU) and st[j.number].selected]
    now, limit = 0.0, max(1, eng.limit())
    while True:
        for j in list(todo):
            if len(busy) < limit and j.needs <= done and all(
                    queue_file.may_overlap(j, by[n], eng.settings.override_speed_alone) for n in busy):
                busy[j.number] = now + need(j) + BETWEEN
                todo.remove(j)
        if not busy:
            return now           # what is still in todo waits for a job that is not ticked
        n = min(busy, key=busy.get)
        now = busy.pop(n)
        done.add(n)


def sweep_minutes(parts, sweeps, limit):
    return math.ceil(parts * sweeps / max(1, limit)) * (SWEEP_PART + BETWEEN)


def words(minutes):
    m = max(5, int(5 * round(minutes / 5)))
    return "%d min" % m if m < 60 else "%d h" % (m // 60) if m % 60 == 0 else "%d h %02d min" % divmod(m, 60)
