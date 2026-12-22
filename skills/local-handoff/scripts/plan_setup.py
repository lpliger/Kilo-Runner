"""Turn "3x bonsai 75k" into the numbers a local-handoff queue is planned with.

    python plan_setup.py --list                      setups that exist on this machine
    python plan_setup.py "2x qwen4 35b a3b 200k"     budgets, times and warnings for one answer
Options: --speed N (tokens a second per agent), --fixed N (the tool's fixed prompt in tokens, default 16000),
         --output N (the tool's output limit), --servers DIR, --tool FILE
The context in an answer is what EACH agent gets.
"""
import argparse
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GENERATED = {"off": 3000, "low": 6500, "medium": 12000, "high": 25000, "xhigh": 35000}
WAITING = {"off": 3, "low": 4, "medium": 5, "high": 6, "xhigh": 8}     # minutes: reading, tool calls, test runs
SHARE = {1: 1, 2: .9, 3: .67}       # speed per agent against one alone; measured on Bonsai x3 only


def servers(folder):
    out = []
    for f in sorted(Path(folder).glob("*.ini")):
        t = f.read_text(encoding="utf-8-sig", errors="replace")

        def get(key):
            m = re.search(r"(?m)^\s*%s\s*=\s*([^\s#;]+)" % key, t)
            return m.group(1) if m else ""
        if not get("model-id") or not get("max-context").isdigit():
            continue
        head = " ".join(l for l in t.splitlines()[:8] if l.startswith(";"))
        m = (re.search(r"~?(\d+(?:\.\d+)?) tok/s alone", head) or re.search(r"short chat ~?(\d+(?:\.\d+)?) tok/s", head)
             or re.search(r"decode ~?(\d+(?:\.\d+)?) tok/s", head))
        n, kv = get("max-concurrency"), get("kv-capacity")
        out.append({"file": f.name, "id": get("model-id"), "context": int(get("max-context")), "agents": int(n) if n.isdigit() else 1,
                    "kv": int(kv) if kv.isdigit() else 0, "alone": float(m.group(1)) if m else None, "fixed": "fixed-concurrency" in head})
    return out


def tool_limits(path):
    try:
        t = Path(path).read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    return {m.group(1): (int(m.group(2)), int(m.group(3))) for m in re.finditer(
        r'"([^"\n]+)"\s*:\s*\{[^{}]*?"limit"\s*:\s*\{\s*"context"\s*:\s*(\d+),\s*"output"\s*:\s*(\d+)', t, re.S)}


def parse(text):
    """'2x qwen4 35b a3b 200k' -> (2, ['qwen4', '35b', 'a3b'], 200000); a part not given is None."""
    s, n = text.lower().replace(",", " "), None
    for pattern in (r"\b(\d+)\s*x(?=\s|$)", r"\bx\s*(\d+)\b", r"\b(\d+)\s*(?:agents?|tasks?|sessions?)\b"):
        m = re.search(pattern, s)
        if m:
            n, s = int(m.group(1)), s[:m.start()] + " " + s[m.end():]
            break
    m = re.search(r"\b(\d+(?:\.\d+)?)\s*([km])\b", s)
    context = int(float(m.group(1)) * (1000 if m.group(2) == "k" else 1000000)) if m else None
    if m:
        s = s[:m.start()] + " " + s[m.end():]
    return n, [w for w in re.findall(r"[a-z0-9.]+", s) if w not in ("context", "ctx", "at", "with", "each", "the")], context


def same_model(words, setup):
    name = re.sub(r"[^a-z0-9]", "", (setup["id"] + setup["file"]).lower())
    return bool(words) and all(re.sub(r"[^a-z0-9]", "", w) in name for w in words)


def close(a, b):
    return abs(a - b) <= .06 * b            # "262k" is 262,144


def limits(context, output, fixed):
    room = context - min(output, 32000) - fixed         # Kilo keeps at most 32,000 back for the answer
    level = [k for k, v in GENERATED.items() if v <= .6 * room]
    r = lambda v, step: int(v // step * step)
    return {"room": room, "reading": r(min(25000, .18 * room), 500), "lines": r(max(0, min(300, room / 215)), 10),
            "files": 3 if room >= 25000 else 1, "highest": level[-1] if level else None}


def minutes(level, speed):
    return math.ceil((GENERATED[level] / speed / 60 + WAITING[level]) / 5) * 5


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("answer", nargs="?")
    a.add_argument("--list", action="store_true")
    a.add_argument("--speed", type=float)
    a.add_argument("--fixed", type=int, default=16000)
    a.add_argument("--output", type=int)
    a.add_argument("--servers", default="F:/AI/ninfer")
    a.add_argument("--tool", default=str(Path.home() / ".config/kilo/kilo.jsonc"))
    o = a.parse_args()
    found, tool = servers(o.servers), tool_limits(o.tool)
    if o.list or not o.answer:
        for s in found:
            print("%dx %s %dk   (%s)" % (s["agents"], s["id"], s["context"] // 1000, s["file"]))
        return
    n, words, context = parse(o.answer)
    missing = [k for k, v in (("how many at once", n), ("model", words), ("context per agent", context)) if not v]
    if missing:
        sys.exit("ASK: the answer does not say " + " or ".join(missing))
    warn = []
    family = [s for s in found if same_model(words, s)]
    size = [s for s in family if close(s["context"], context)]
    exact = [s for s in size if s["agents"] == n]
    more = [s for s in size if s["agents"] > n and s["fixed"]]
    ids = {s["id"] for s in (exact or more or size)}
    if len(ids) > 1:
        # "qwen4 35b a3b" also matches the heretic version; the shortest name is the plain one
        plain = min(ids, key=len)
        warn.append("ASK which one: %s. Planned here with %s." % (", ".join(sorted(ids)), plain))
        exact, more, size = ([s for s in g if s["id"] == plain] for g in (exact, more, size))
    use = (exact or more or size or [None])[0]
    if use is None:
        have = ", ".join("%dx %s %dk" % (s["agents"], s["id"], s["context"] // 1000) for s in family)
        warn.append("NO SERVER SETUP for this model at %dk. %s Do not promise that it will start; ask whether to make and test one, "
                    "or plan for one that exists." % (context // 1000, "Existing: %s." % have if have else "No setup matches that model name."))
    elif not exact and more:
        warn.append("%s runs up to %d agents and its count is fixed. For %d, leave the server as it is and set Kilo Runner to \"Use my number\" = %d." % (use["file"], use["agents"], n, n))
    elif not exact:
        warn.append("%s is set to %d at once, not %d. It would need max-concurrency = %d, and memory for %d conversations of %dk (kv-capacity %d; now %s). Not tested: it may not start."
                    % (use["file"], use["agents"], n, n, n, context // 1000, n * context, use["kv"] or "not set"))
    facts = json.loads((HERE.parent / "setups.json").read_text(encoding="utf-8"))
    fact = facts.get(use["id"], {}) if use else {}
    if n > 1 and fact.get("cache_ok", 0) < n:
        warn.append("Separate prompt caches for %d agents are NOT proven%s. Test before running more than one (SKILL.md 4b)."
                    % (n, "; they FAILED at %d (%s)" % (fact["cache_bad"], fact["note"]) if fact.get("cache_bad", 99) <= n else ""))

    def speed(k):
        if o.speed:
            return o.speed * SHARE.get(k, 2 / k) / SHARE.get(n, 2 / n), "from the speed given"
        if str(k) in fact.get("speed", {}):
            return fact["speed"][str(k)], "measured"
        if use and use["alone"]:
            return use["alone"] * SHARE.get(k, 2 / k), "alone: from the setup file" if k == 1 else "GUESSED from its speed alone"
        return None, ""
    if use and use["id"] in tool:
        shown, output = tool[use["id"]]
        if not close(shown, context):
            warn.append("The tool's config gives this model %d tokens of context, not %d. Make them match." % (shown, context))
    else:
        output = min(32000, context // 4)
        warn.append("The tool's config has no entry for this setup, so its output limit is assumed to be %d." % output)
    output = o.output or output
    share = min(context, use["kv"] // n) if use and use["agents"] >= n and use["kv"] else context
    if share < context:
        warn.append("SHARED MEMORY: %d agents share %d tokens, so jobs are planned for %d each, not %d. An agent past its share makes another wait."
                    % (n, use["kv"], share, context))
    L = limits(share, output, o.fixed)
    print("SETUP: %d at once, %s, %d tokens each%s" % (n, use["id"] if use else " ".join(words), context, " (%s)" % use["file"] if use else ""))
    print("Room for one job: about %d tokens before the tool cuts the conversation down (context - output reserve %d - fixed prompt %d)" % (L["room"], min(output, 32000), o.fixed))
    if not L["highest"] or L["room"] < 8000:
        warn.append("TOO SMALL for coding jobs with this fixed prompt. Use a leaner agent, a lower output limit or a larger context.")
    print("LIMITS PER JOB: files %s | changed lines %d | reading %d tokens | highest thinking level %s (split jobs above it)"
          % ("1" if L["files"] == 1 else "1 to 3", L["lines"], L["reading"], L["highest"]))
    for k in range(n, 0, -1):
        v, source = speed(k)
        if v:
            print("AT %d: %.0f tokens a second each (%s) -> minutes per job: %s" % (k, v, source, ", ".join("%s %d" % (x, minutes(x, v)) for x in GENERATED)))
        else:
            print("AT %d: speed unknown; ask for it and pass --speed" % k)
            break
    print("STAGES: up to %d jobs side by side" % n)
    for w in warn:
        print("! " + w)


if __name__ == "__main__":
    main()
