"""Which model ninfer is serving, and how many tasks it takes at once."""
import re
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass
class Server:
    model: str
    concurrency: int
    config: str


def read_ini(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    get = lambda k: (re.search(r"(?m)^\s*%s\s*=\s*([^\s#;]+)" % re.escape(k), text) or [None, ""])[1]
    n = get("max-concurrency")
    return Server(get("model-id"), int(n) if n.isdigit() and int(n) > 0 else 1, str(path))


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
