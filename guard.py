"""The watchdog of a long-range run: are tokens really being produced, and is Kilo alive? Restarts what hangs."""
import os
import time

import psutil
import win32con
import win32gui

EVERY = 60               # seconds between looks
SILENT = 180             # ninfer does not answer at all; a start takes about a minute
FROZEN = 600             # requests in progress, but not one token read or written. 150,000 tokens are read in about 150 s
IDLE = 900               # an agent "works" while ninfer has nothing to do and no build or test is running
RESTARTS, WITHIN = 3, 2 * 3600


class GiveUp(Exception):
    """Too many restarts in a row: stop instead of going round in circles."""


class Guard:
    def __init__(self, server, kilo, settings, clock=time.time, log=print, alert=lambda t: None):
        self.server, self.kilo, self.settings, self.clock, self.log, self.alert = server, kilo, settings, clock, log, alert
        self.last = self.silent = self.moved = self.hung = 0
        self.count, self.restarts, self.done = None, [], -1

    def look(self, eng):
        now = self.clock()
        if self.last and now - self.last < EVERY and not eng.kilo_trouble:
            return
        if not self.last or now - self.last > 5 * EVERY:
            self.silent, self.moved, self.count, self.hung = 0, now, None, 0      # first look, or the PC slept
        self.last = now
        done = sum(s.status == "done" for s in eng.states.values())
        if done > self.done >= 0:
            self.restarts = []             # work gets finished, so earlier trouble is over
        self.done = done
        busy = self._ninfer(eng, now) if self.settings.model_mode == "ninfer" else None
        if busy is not False:
            self._kilo(eng, now, busy)

    def _ninfer(self, eng, now):
        """How many requests it is working on, or False when it is not usable now."""
        m = self.server.metrics()
        if m is None:
            self.silent = self.silent or now
            if now - self.silent >= SILENT:
                self._restart("ninfer", self.server, "it stopped answering", now)
            return False
        self.silent = 0
        busy = m.get("requests_processing", 0)
        count = [m.get(k) for k in ("prompt_tokens_total", "tokens_predicted_total", "n_decode_total", "paced_prefill_steps_total")]
        if not busy or count != self.count:
            self.count, self.moved = count, now
        elif now - self.moved >= FROZEN:
            self._restart("ninfer", self.server, "it produced nothing for %d minutes" % ((now - self.moved) // 60), now)
            return False
        return busy

    def _kilo(self, eng, now, busy):
        state = self.kilo.state()
        self.hung = self.hung + 1 if state == "hung" else 0
        why = eng.kilo_trouble or ("it was closed or crashed" if state == "gone" else "its window hangs" if self.hung >= 3 else "")
        if not why and busy == 0:
            for j in eng.running():
                sid = eng.states[j.number].session
                st = eng.records.status(sid)
                if (st.kind == "working" and st.updated_ms and now - st.updated_ms / 1000 >= IDLE
                        and not eng._cut(eng.states[j.number]) and not eng.records.tool_running(sid)):
                    why = "job %02d has waited %d minutes for an answer that is not coming" % (j.number, (now - st.updated_ms / 1000) // 60)
        if why:
            eng.kilo_trouble = ""
            self._restart("Kilo", self.kilo, why, now)
            eng.interrupt()

    def _restart(self, name, what, why, now):
        self.restarts = [t for t in self.restarts if now - t < WITHIN] + [now]
        if len(self.restarts) > RESTARTS:
            raise GiveUp("%s failed again (%s) after %d restarts without a finished job" % (name, why, RESTARTS))
        self.log("%s: %s. Restarting it" % (name, why))
        self.silent, self.moved, self.count, self.hung = 0, now, None, 0
        try:
            what.restart()
        except Exception as e:             # the next look finds it still down and tries again
            self.log("%s could not be restarted: %s" % (name, e))
            self.alert("%s: %s. Restarting it failed: %s" % (name, why, e))
        else:
            self.alert("%s: %s. It was restarted and the jobs go on" % (name, why))
        self.last = self.moved = self.clock()


class KiloApp:
    """Kilo's own program: is it there, and closing and opening it."""
    LINK = r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Kilo.lnk"
    HOME = r"%LOCALAPPDATA%\KiloDesktop"

    @staticmethod
    def window():
        found = []
        win32gui.EnumWindows(lambda h, _: found.append(h) if win32gui.GetWindowText(h) == "Kilo"
                             and win32gui.GetClassName(h).startswith("Chrome_WidgetWin") and win32gui.IsWindowVisible(h) else None, None)
        return found[0] if found else 0

    def state(self):
        h = self.window()
        if not h:
            return "gone"
        try:
            win32gui.SendMessageTimeout(h, win32con.WM_NULL, 0, 0, win32con.SMTO_ABORTIFHUNG, 5000)
            return "ok"
        except win32gui.error:
            return "hung"

    def _processes(self):
        home, out = os.path.expandvars(self.HOME).lower(), []
        for p in psutil.process_iter(["name", "exe"]):
            if (p.info["name"] or "").lower().startswith("kilo") and (p.info["exe"] or "").lower().startswith(home):
                out.append(p)
        return out

    def restart(self):
        h = self.window()
        if h:
            win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
        _, left = psutil.wait_procs(self._processes(), timeout=15)
        for p in left:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(left, timeout=10)
        os.startfile(os.path.expandvars(self.LINK))
        end = time.time() + 60
        while not self.window():
            if time.time() > end:
                raise RuntimeError("Kilo's window did not come back")
            time.sleep(1)
        time.sleep(10)                     # it loads its sessions after showing the window
