"""Tells your phone what is being built here: python bridge.py

Serves one read-only page, GET /digest, for the Builds screen of the Exec Assistant phone app: per project the chats in
Kilo, the Kilo Runner queue, the steps of the plan and the last commits. No code, no prompts, no settings. It needs the
key this prints, and answers only to this network and Tailscale. Nothing here is ever changed, and nothing goes to the cloud.

  python bridge.py --show       print what the phone would get, and stop
  python bridge.py --skip NAME  never tell about this project (kept; repeat for more)
"""
import argparse
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import socket
import sqlite3
import subprocess
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import queue_file
from records import Records

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "bridge.json"
PORT = 8791
DAYS = 7
MOST_PROJECTS, MOST_CHATS, MOST_COMMITS, MOST_STEPS = 10, 15, 10, 40
SCRATCH = {"appdata"}     # chats in temporary folders are not projects
QUIET = 20 * 60          # a chat that has been silent this long is no longer working
SECRET = re.compile(r"\b(?:sk-|gh[pousr]_|github_pat_|xox[a-z]-|AKIA|AIza)[\w-]{8,}|\b(?=\w*\d)(?=\w*[A-Za-z])[\w-]{40,}")
STEP = re.compile(r"^#{2,4} Step (\S+?):\s*(.+?)\s*$")
DONE = ("done", "skipped")                   # as engine.py writes them; importing it would pull in the whole app
NEEDS_YOU = ("needs you", "set aside")


def clean(text, most):
    """One line, without anything that looks like a key."""
    text = " ".join(SECRET.sub("(hidden)", text or "").split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"


def tail(text, most):
    """What an agent wrote last says how it stands; its beginning rarely does."""
    text = clean(re.sub(r"```.*?(```|\Z)|\*\*|`|^#+ ", " ", text or "", flags=re.S | re.M), 100_000)
    return text if len(text) <= most else "…" + text[-(most - 1):].lstrip()


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def read(path):
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def goal(folder):
    m = re.search(r"^## Goal\s*\n+(.+?)(?:\n\s*\n|\n#|\Z)", read(folder / "PROJECT.md"), re.M | re.S)
    return clean(m.group(1), 400) if m else ""


def steps(folder):
    """The plan: PATHWAY.md's steps, else a "| Step | State |" table in a plan file, else the tick boxes of PROJECT.md."""
    out, lines = [], read(folder / "PATHWAY.md").splitlines()
    for i, line in enumerate(lines):
        if m := STEP.match(line):
            after = next((x for x in lines[i + 1:i + 4] if x.strip()), "")
            name = re.sub(r"\s*\([^()]*\bDONE\b[^()]*\)\s*$", "", m.group(2))
            # "FOUNDATION DONE" is not done: only a mark that begins with it counts
            done = bool(re.search(r"\(\s*DONE\b", m.group(2)) or re.match(r"\**\s*DONE\b", after))
            out.append({"name": clean("Step %s: %s" % (m.group(1), name), 160), "done": done})
    for plan in sorted(folder.glob("*PLAN*.md")) if not out else ():
        rows = re.search(r"^\| *Step *\| *State *\|.*\n\|[-| :]+\|\n((?:\|.*\n?)+)", read(plan), re.M)
        for name, state in re.findall(r"^\|([^|]+)\|([^|]+)\|", rows.group(1), re.M) if rows else ():
            done = bool(re.match(r"\s*(done|built)\b", state, re.I))
            out.append({"name": clean(name if done else name.strip() + ": " + state, 160), "done": done})
    if not out:
        for tick, text in re.findall(r"^\s*- \[([ xX])\] (.+)$", read(folder / "PROJECT.md"), re.M):
            out.append({"name": clean(text.replace("**", ""), 160), "done": tick != " "})
    if len(out) > MOST_STEPS:                 # what is left matters most
        left = [s for s in out if not s["done"]][:MOST_STEPS]
        out = [s for s in out if s["done"]][-(MOST_STEPS - len(left)):] + left if len(left) < MOST_STEPS else left
    return out


def commits(folder):
    if not (folder / ".git").exists():
        return []
    r = subprocess.run(["git", "--no-optional-locks", "-C", str(folder), "log", "--all", "--no-merges", "-%d" % MOST_COMMITS, "--format=%ct%x09%s"],
                       capture_output=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    rows = [x.split("\t", 1) for x in r.stdout.decode("utf-8", "replace").splitlines() if "\t" in x]
    return [{"at": iso(int(t)), "text": clean(s, 160)} for t, s in rows]


def queue(prompts, records, now):
    """The Kilo Runner queue, from its own progress file. None when there is none."""
    try:
        jobs = queue_file.load(prompts)
    except (OSError, ValueError):
        return None
    # the same name app.py gives the file
    key = hashlib.sha1((str(prompts) + "\0".join(j.title + j.prompt for j in jobs)).encode()).hexdigest()[:12]
    path = HERE / "state" / ("%s-%s.json" % (prompts.parent.parent.name, key))
    try:
        state = json.loads(read(path) or "{}").get("jobs", {})
    except ValueError:
        state = {}
    out = {"done": 0, "total": len(jobs), "running": [], "stuck": [], "next": []}
    for j in jobs:
        s = state.get(str(j.number), {})
        status, title = s.get("status", ""), clean("%02d %s" % (j.number, j.title), 160)
        if status in DONE:
            out["done"] += 1
        elif status in NEEDS_YOU:
            out["stuck"].append({"title": title, "why": clean(s.get("detail", ""), 200)})
        elif status == "running":
            if s.get("session") and now - records.status(s["session"]).updated_ms / 1000 > QUIET:
                out["stuck"].append({"title": title, "why": "stopped halfway"})      # the runner was closed meanwhile
            else:
                out["running"].append(title)
        else:
            out["next"].append(title)
    out["next"] = out["next"][:12]
    return out


def chats(records, folders, now):
    """{folder: its chats of the last days}, the newest first. A chat in a folder inside a project belongs to it."""
    out = {f: [] for f in folders}
    rows = records._all("select id,title,directory,time_updated from session where parent_id is null and time_archived is null "
                        "and time_updated>=? order by time_updated desc", (int((now - DAYS * 86400) * 1000),))
    inside = sorted(folders, key=lambda f: -len(str(f)))
    for sid, title, directory, updated in rows:
        d = Path(directory or "")
        f = next((f for f in inside if same(f, d) or any(same(f, p) for p in d.parents)), None)
        if f is None or len(out[f]) >= MOST_CHATS:
            continue
        s = records.status(sid)
        last = max(updated, s.updated_ms) / 1000
        kind = {"question": "needs you", "error": "needs you", "idle": "finished"}.get(s.kind, "stopped")
        if s.kind == "working" and now - last < QUIET:
            kind = "working"
        todo = [{"name": clean(c, 120), "done": st == "completed"} for c, st in
                records._all("select content,status from todo where session_id=? and status<>'cancelled' order by position", (sid,))]
        name = "A chat without a name" if (title or "").startswith("New session") else clean(title, 120)
        note = clean(s.detail, 200) if s.kind == "error" else tail(records.last_text(sid), 500)
        out[f].append({"title": name, "state": kind, "at": iso(last), "note": note, "todo": todo[:20]})
    return out


def same(a, b):
    return str(a).replace("\\", "/").rstrip("/").lower() == str(b).replace("\\", "/").rstrip("/").lower()


def projects(records, now):
    """[(folder, its queue file or None)]: what Kilo Runner knows, and every project folder Kilo worked in lately."""
    found = {}
    try:
        known = json.loads(read(HERE / "settings.json") or "{}").get("workspaces", {})
    except ValueError:
        known = {}
    for p in known:
        found.setdefault(str(Path(p).parent.parent).lower(), (Path(p).parent.parent, Path(p)))
    for (d,) in records._all("select directory from session where parent_id is null and time_updated>=? group by directory "
                             "order by max(time_updated) desc", (int((now - DAYS * 86400) * 1000),)):
        folder = Path(d or "")
        if d and not set(x.lower() for x in folder.parts) & SCRATCH and ((folder / ".git").exists() or (folder / "PROJECT.md").is_file()):
            found.setdefault(str(folder).lower(), (folder, None))
    return [x for x in found.values() if x[0].is_dir()]


def digest(records=None, now=None, skip=()):
    records, now = records or Records(), now or time.time()
    skip = {s.lower() for s in skip}
    try:
        all_ = [x for x in projects(records, now) if x[0].name.lower() not in skip]
        talk = chats(records, [f for f, _ in all_], now)
    except sqlite3.Error:                     # Kilo was never opened here, or changed its records: the rest still counts
        all_, talk = [], {}
    out = []
    for folder, prompts in all_:
        try:
            log = commits(folder)
        except (OSError, ValueError, subprocess.SubprocessError):
            log = []
        out.append({"name": folder.name, "goal": goal(folder), "chats": talk.get(folder, []),
                    "queue": queue(prompts, records, now) if prompts else None, "steps": steps(folder), "commits": log})
    # what moved last comes first
    out.sort(key=lambda p: max([c["at"] for c in p["chats"] + p["commits"]] or [""]), reverse=True)
    return {"v": 1, "made": iso(now), "projects": out[:MOST_PROJECTS]}


def at_home(address):
    """This PC, its own network or Tailscale."""
    ip = ipaddress.ip_address(address)
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback or ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")


def server(host, port, key, make):
    lock, last = threading.Lock(), [0.0, b""]

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version, timeout = "bridge", "", 15

        def do_GET(self):
            given = self.headers.get("Authorization", "").encode()
            if not at_home(self.client_address[0]) or not hmac.compare_digest(given, b"Bearer " + key.encode()):
                return self.answer(401, b"")
            if self.path != "/digest":
                return self.answer(404, b"")
            try:
                with lock:                    # two questions at once read once
                    if time.monotonic() - last[0] > 15 or not last[1]:
                        last[1] = json.dumps(make(), ensure_ascii=False).encode()
                        last[0] = time.monotonic()
                    body = last[1]
            except Exception as e:
                print("could not be read:", type(e).__name__, e)
                return self.answer(500, b"")
            self.answer(200, body)

        def answer(self, code, body):
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer((host, port), Handler)


def addresses():
    try:
        found = {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        found = set()
    return sorted(a for a in found if at_home(a) and not a.startswith("127."))


def config():
    try:
        return json.loads(read(CONFIG) or "{}")
    except ValueError:
        return {}


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--show", action="store_true")
    a.add_argument("--skip", action="append", default=[], metavar="NAME")
    a.add_argument("--host", default="0.0.0.0")
    a.add_argument("--port", type=int, default=PORT)
    a = a.parse_args()
    c = config()
    skip = sorted(set(c.get("skip", [])) | set(a.skip))
    if a.show:
        print(json.dumps(digest(skip=skip), indent=1, ensure_ascii=False))
        return
    if not c.get("key") or a.skip:
        c = {"key": c.get("key") or secrets.token_urlsafe(18), "skip": skip}
        CONFIG.write_text(json.dumps(c, indent=1), encoding="utf-8")
    s = server(a.host, a.port, c["key"], lambda: digest(skip=skip))
    print("Telling your phone what is being built. In the app: Settings > Dev tools > Builds, then Connect.")
    for ip in addresses():
        print("  Address  %s:%d%s" % (ip, a.port, "   (Tailscale: works away from home too)" if ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10") else ""))
    print("  Key      %s\nCtrl+C stops it." % c["key"])
    try:
        s.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    main()
