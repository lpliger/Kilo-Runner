"""Which model ninfer is serving, and how many tasks it takes at once."""
import re
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass
class Server:
    model: str
    concurrency: int
    config: str
    port: int = 8090


def read_ini(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    get = lambda k: (re.search(r"(?m)^\s*%s\s*=\s*([^\s#;]+)" % re.escape(k), text) or [None, ""])[1]
    n = get("max-concurrency")
    return Server(get("model-id"), int(n) if n.isdigit() and int(n) > 0 else 1, str(path), int(get("port") or 8090))


def running():
    """The running server, or None."""
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() != "ninfer-serve.exe":
            continue
        try:
            args = p.cmdline()
            s = read_ini(args[args.index("--config") + 1])
            if "--max-concurrency" in args:
                s.concurrency = int(args[args.index("--max-concurrency") + 1])
            return s
        except (ValueError, IndexError, OSError, psutil.Error):
            continue
    return None


class Speed(threading.Thread):
    """Tokens a second the server writes right now, all its tasks together. Its own thread, because a hung server answers late."""
    WINDOW = 10                            # seconds the number is averaged over

    def __init__(self, server, read=None, clock=time.monotonic):
        super().__init__(daemon=True)
        self.server, self.read, self.clock = server, read or self.count, clock
        self.samples, self.now = [], None  # now: None while it is not known

    @staticmethod
    def count(srv):
        """Every token written since the server started, or None when it does not answer."""
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/metrics" % srv.port, timeout=3) as r:
                m = re.search(rb"(?m)^llamacpp:tokens_predicted_total (\S+)", r.read())
            return float(m[1]) if m else None
        except (OSError, ValueError):
            return None

    def sample(self):
        srv = self.server()
        n, t = self.read(srv) if srv else None, self.clock()
        if n is None or self.samples and n < self.samples[-1][1]:      # off, or restarted and counting from 0
            self.samples = []
        if n is not None:
            self.samples = [x for x in self.samples if t - x[0] <= self.WINDOW] + [(t, n)]
        (t0, n0), (t1, n1) = (self.samples[0], self.samples[-1]) if self.samples else ((0, 0), (0, 0))
        self.now = (n1 - n0) / (t1 - t0) if t1 > t0 else None

    def run(self):
        while True:
            self.sample()
            time.sleep(2)


class Control:
    """Asks the server what it is doing, and restarts it with the same settings file."""

    def __init__(self, script):
        self.script, self.last = script, None      # script() is start-ninfer.ps1

    def metrics(self):
        """{name: number} from the server, or None when it does not answer."""
        self.last = running() or self.last
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/metrics" % (self.last.port if self.last else 8090), timeout=10) as r:
                rows = [l.split() for l in r.read().decode("utf-8", "replace").splitlines() if l and l[0] != "#"]
            return {r[0].split(":")[-1]: float(r[1]) for r in rows if len(r) == 2 and "{" not in r[0]}
        except (OSError, ValueError):
            return None

    def name(self):
        """What start-ninfer.ps1 calls the settings file that was running."""
        if not self.last:
            raise RuntimeError("no ninfer server was seen yet, so it is unknown which one to start")
        ini = Path(self.last.config).name
        m = re.search(r"'([\w.-]+)'\s*=\s*@\('%s'" % re.escape(ini), Path(self.script()).read_text(encoding="utf-8-sig"))
        if not m:
            raise RuntimeError("the ninfer start script does not know " + ini)
        return m.group(1)

    def restart(self):
        name = self.name()                 # before stopping anything
        self.stop()
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(self.script()), "-Model", name],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=400,
                           creationflags=0x08000000)
        if r.returncode or self.metrics() is None:
            raise RuntimeError("ninfer did not start")

    @staticmethod
    def stop():
        """End the server and the console window it was started in."""
        found = []
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == "ninfer-serve.exe":
                try:
                    found += [p] + [q for q in p.parents() if q.name().lower() in ("powershell.exe", "cmd.exe")
                                    and "run-no-click-select" in " ".join(q.cmdline())]
                except psutil.Error:
                    found.append(p)
        for p in found:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(found, timeout=30)
        time.sleep(2)                      # the graphics memory is freed a moment later
