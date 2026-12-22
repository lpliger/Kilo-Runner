"""By hand, with Kilo open and ninfer OFF: three real chats in Kilo against a stand-in model on port 8090.

usage: python tests/live_end_to_end.py WORKSPACE_NAME WORKSPACE_FOLDER MODEL_ID
The stand-in stops early twice, then "does" each job in a temporary git repository. It never calls tools,
so the workspace itself is not changed. It leaves one session with three chats in Kilo.
"""
import json, re, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import engine, queue_file
from evidence import Project
from kilo_ui import KiloUI
from ninfer import Server
from records import Records

ws, ws_folder, model = sys.argv[1:4]
tmp = Path(tempfile.mkdtemp(prefix="kilo-runner-test-")); jobs_dir = tmp / "local-jobs"; jobs_dir.mkdir()
git = lambda *a: subprocess.run(["git", "-C", str(tmp), *a], check=True, capture_output=True)
git("init", "-q"); git("config", "user.email", "t@example.com"); git("config", "user.name", "t")
(tmp / "a.txt").write_text("a"); git("add", "a.txt"); git("commit", "-qm", "start")
(jobs_dir / "DONE.md").write_text("# Notes\n")
out = []
for n, lvl, needs in ((1, "low", ""), (2, "high", ""), (3, "off", "Needs: jobs 01 and 02 committed.\n\n")):
    f = "%02d-selftest.md" % n
    (jobs_dir / f).write_text("**Where:** `f%d.txt`\n**Commit message:** `job %d`\n" % (n, n))
    out.append("## Job %02d: self-test\n\nThinking effort: %s — x\n\nParallel: run alone — one session at a time\n\n%s```\nKilo Runner self-test, please ignore. read local-jobs/%s .\n```\n" % (n, lvl, needs, f))
(jobs_dir / "PROMPTS.md").write_text("\n".join(out), encoding="utf-8")
lock, seen = threading.Lock(), []

def text(m):
    c = m.get("content") or ""
    return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c)

class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = json.dumps({"object": "list", "data": [{"id": model, "object": "model"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        r = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); ms = r["messages"]
        users = [text(m) for m in ms if m["role"] == "user"]; tag = re.search(r"local-jobs/0(\d)-selftest", " ".join(users))
        title = not r.get("tools"); n = int(tag.group(1)) if tag else 0; fin, say, wait = "stop", "Runner self-test", 0
        if not title and n:
            cont = any(re.search(r"(?m)^\s*continue\s*$", u) for u in users)   # Kilo adds its own text around it
            with lock: seen.append((n, cont, r.get("reasoning_effort"), r["model"]))
            if cont or n == 3:
                with lock:
                    (tmp / ("f%d.txt" % n)).write_text("x"); git("add", "f%d.txt" % n); git("commit", "-qm", "job %d" % n)
                    with open(jobs_dir / "DONE.md", "a") as f: f.write("\n## Job %02d: self-test\nok\n" % n)
                say = "Self-test job %d finished." % n
            else: say, fin, wait = "Self-test job %d stopping early on purpose." % n, "length" if n == 1 else "stop", 8
        time.sleep(wait)
        one = lambda d, f=None: {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": r["model"], "choices": [{"index": 0, "delta": d, "finish_reason": f}]}
        self.send_response(200)
        if r.get("stream"):
            self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            for c in (one({"role": "assistant", "content": say}), one({}, fin)): self.wfile.write(b"data: " + json.dumps(c).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            b = json.dumps({"id": "x", "object": "chat.completion", "created": 1, "model": r["model"], "choices": [{"index": 0, "finish_reason": fin, "message": {"role": "assistant", "content": say}}]}).encode()
            self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

srv = ThreadingHTTPServer(("127.0.0.1", 8090), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
T = time.time(); log = lambda t: print("%5.1f " % (time.time() - T), t, flush=True)
project = Project(jobs_dir / "PROMPTS.md")
real = project.folder
import evidence                             # evidence from the temp repo, chats in the Kilo workspace
_git = evidence.git; evidence.git = lambda folder, *a: _git(real, *a); project.folder = Path(ws_folder)
rec = Records(); eng = engine.Engine(queue_file.load(jobs_dir / "PROMPTS.md"), project, rec, KiloUI(lambda: 2, log), engine.Settings(settle_seconds=5, max_continues=2),
                    lambda: Server(model, 2, ""), ws, log=log, alert=lambda t: log("ALERT " + t))
most, last = 0, ""
while time.time() - T < 90 and not eng.finished() and not eng.held:
    eng.tick(); most = max(most, len(eng.running()))
    if eng.waiting != last: last = eng.waiting; last and log("(" + last + ")")
    time.sleep(1.5)
for n, s in eng.states.items():
    x = rec.session(s.session) if s.session else None
    print(n, s.status, "continues", s.continues, "|", s.detail, "|", x and (x.title, x.model, x.variant))
print("most at once", most, "| model calls", seen); srv.shutdown()
# Kilo itself continues a chat cut off by the output limit (job 1), so only job 2 must need the runner's "continue"
ok = all(s.status == "done" for s in eng.states.values()) and most == 2 and {(1, True), (2, True)} <= {x[:2] for x in seen} and eng.states[2].continues == 1
print("PASS" if ok else "FAIL"); sys.exit(not ok)
