"""Session status from Kilo's own database. Read-only; only the session, message and part tables."""
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

DB = Path.home() / ".local" / "share" / "kilo" / "kilo.db"


@dataclass
class Status:
    kind: str                 # working | idle | length | overflow | aborted | error | question
    last_id: str = ""         # newest message
    updated_ms: int = 0       # last time anything in the session changed
    detail: str = ""


@dataclass
class Session:
    id: str
    title: str
    directory: str
    work_session: str
    model: str
    provider: str
    variant: str


class Records:
    def __init__(self, path=DB):
        self.path = Path(path)

    def _all(self, sql, args=()):
        c = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            return c.execute(sql, args).fetchall()
        finally:
            c.close()

    def _session(self, row):
        model, meta = json.loads(row[3] or "{}"), json.loads(row[4] or "{}")
        return Session(row[0], row[1], row[2], (meta.get("kilo-desktop") or {}).get("workSessionId", ""),
                       model.get("id", ""), model.get("providerID", ""), model.get("variant", ""))

    def session(self, sid):
        r = self._all("select id,title,directory,model,metadata from session where id=?", (sid,))
        return self._session(r[0]) if r else None

    def find_new(self, prompt, since_ms, known=()):
        """The session started after since_ms whose first text is this prompt."""
        for row in self._all("select id,title,directory,model,metadata from session where time_created>=? "
                             "and parent_id is null order by time_created", (since_ms,)):
            if row[0] in known:
                continue
            for (d,) in self._all("select data from part where session_id=? order by time_created limit 5", (row[0],)):
                if " ".join(json.loads(d).get("text", "").split()) == " ".join(prompt.split()):
                    return self._session(row)
        return None

    def latest(self, prompt):
        """The most recently active session whose first text is this prompt."""
        want = " ".join(prompt.split())
        for row in self._all("select id,title,directory,model,metadata from session where parent_id is null "
                             "order by time_updated desc limit 200"):
            for (d,) in self._all("select data from part where session_id=? order by time_created limit 5", (row[0],)):
                if " ".join(json.loads(d).get("text", "").split()) == want:
                    return self._session(row)
        return None

    def span(self, sid):
        """(first, last) moment of a chat in seconds, or None."""
        a, b = self._all("select min(time_created),max(time_updated) from message where session_id=?", (sid,))[0]
        return (a / 1000, b / 1000) if a else None

    def speed(self, sid, enough=1000):
        """Tokens a second (thinking included) while writing its newest finished replies, or None. Reading the prompt
        and running tools do not count. Goes back until it has enough tokens, because short replies measure badly."""
        tokens = ms = 0
        for mid, n in self._all(
                "select id, coalesce(json_extract(data,'$.tokens.output'),0)+coalesce(json_extract(data,'$.tokens.reasoning'),0) "
                "from message where session_id=? and json_extract(data,'$.role')='assistant' "
                "and json_extract(data,'$.time.completed') is not null order by time_created desc, id desc limit 10", (sid,)):
            a, b = self._all(
                "select min(time_created), max(case json_extract(data,'$.type') when 'tool' then json_extract(data,'$.state.time.start') "
                "else json_extract(data,'$.time.end') end) from part where message_id=? "
                "and json_extract(data,'$.type') in ('reasoning','text','tool')", (mid,))[0]
            if n and a and b and b > a:
                tokens, ms = tokens + n, ms + b - a
            if tokens >= enough:
                break
        return 1000 * tokens / ms if ms else None

    def tool_running(self, sid):
        """True while a tool of the newest message has not finished, e.g. a build."""
        m = self._all("select id from message where session_id=? order by time_created desc, id desc limit 1", (sid,))
        rows = self._all("select data from part where message_id=?", m[0]) if m else []
        return any(p.get("type") == "tool" and (p.get("state") or {}).get("status") in ("running", "pending")
                   for p in (json.loads(d) for (d,) in rows))

    def last_text(self, sid):
        """What the newest message says, without the thinking; '' unless the agent wrote it."""
        m = self._all("select id,data from message where session_id=? order by time_created desc, id desc limit 1", (sid,))
        if not m or json.loads(m[0][1]).get("role") != "assistant":
            return ""
        parts = [json.loads(d) for (d,) in self._all("select data from part where message_id=? order by time_created, id", (m[0][0],))]
        return "\n".join(p.get("text", "") for p in parts if p.get("type") == "text")

    def tab_titles(self, work_session):
        return [r[0] for r in self._all(
            "select title from session where parent_id is null and json_extract(metadata,'$.\"kilo-desktop\".workSessionId')=? "
            "order by time_created", (work_session,))] if work_session else []

    def status(self, sid):
        m = self._all("select id,data,time_updated from message where session_id=? order by time_created desc, id desc limit 1", (sid,))
        if not m:
            return Status("working")
        mid, d, upd = m[0][0], json.loads(m[0][1]), m[0][2]
        upd = max(upd, self._all("select coalesce(max(time_updated),0) from part where message_id=?", (mid,))[0][0])
        s = Status("working", mid, upd)
        if d.get("role") != "assistant":
            return s
        err = d.get("error")
        if err:
            name = err.get("name", "")
            s.detail = str((err.get("data") or {}).get("message") or name)[:300]
            s.kind = {"MessageAbortedError": "aborted", "ContextOverflowError": "overflow",
                      "MessageOutputLengthError": "length"}.get(name, "error")
            return s
        if not (d.get("time") or {}).get("completed"):
            for (p,) in self._all("select data from part where message_id=?", (mid,)):
                p = json.loads(p)
                if p.get("type") == "tool" and p.get("tool") == "question" and (p.get("state") or {}).get("status") == "running":
                    s.kind = "question"
            return s
        fin = d.get("finish")
        if fin == "tool-calls":
            return s                      # Kilo starts the next step by itself
        s.kind = "length" if fin == "length" else "idle"
        return s
