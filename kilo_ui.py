"""Presses Kilo's real on-screen controls through Windows accessibility (UI Automation).

Create and use one KiloUI on one thread. Every step checks its result; nothing is typed unless Kilo's
message box has the keyboard, and nothing is sent unless the box holds exactly the intended text.
"""
import ctypes
import re
import time

import comtypes
import comtypes.client
import win32api
import win32clipboard
import win32con
import win32gui

from engine import UIBusy, UIError, UIUnsure

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

BUTTON, COMBO, EDIT, LIST, LISTITEM, MENUITEM, RADIO, TAB, TEXT = 50000, 50003, 50004, 50008, 50007, 50011, 50013, 50019, 50020
NAME, TYPE, DESCENDANTS = 30005, 30003, 4
PATTERNS = {"invoke": (10000, U.IUIAutomationInvokePattern), "value": (10002, U.IUIAutomationValuePattern),
            "expand": (10005, U.IUIAutomationExpandCollapsePattern), "select": (10010, U.IUIAutomationSelectionItemPattern),
            "toggle": (10015, U.IUIAutomationTogglePattern)}
LEVEL_NAMES = {"off": "None", "low": "Low", "medium": "Med", "high": "High", "xhigh": "xHigh", "max": "Max"}
LEVEL_ORDER = ["None", "Low", "Med", "High", "xHigh", "Max"]
UNNAMED = re.compile(r"New session - \d{4}-\d{2}-\d{2}T")
AGENT_TAB = re.compile(r"Agent( \d+)?\Z")
STATUS_PREFIX = re.compile(r"^(Unread|Working|Requires approval|Requires input|Needs your attention)\s+")
user32 = ctypes.windll.user32


def plain(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def same_text(a, b):
    return " ".join(a.split()) == " ".join(b.split())


def idle_seconds():
    return (win32api.GetTickCount() - win32api.GetLastInputInfo()) / 1000


def screen_locked():
    h = user32.OpenInputDesktop(0, False, 0x0100)  # fails on the lock screen
    if h:
        user32.CloseDesktop(h)
    return not h


class KiloUI:
    def __init__(self, user_idle=lambda: 3, log=print, stopping=lambda: False, warn=lambda: 0,
                 notice=lambda seconds: None, switch_back=lambda: False, alone=lambda: False):
        comtypes.CoInitialize()
        self.uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        self.user_idle, self.log, self.stopping = user_idle, log, stopping
        self.warn, self.switch_back = warn, switch_back
        self.alone = alone                 # nobody is there: clear text left in the message box
        self.notice = notice               # seconds left; 0 = Kilo is being used now; -1 = over
        self.root = None
        self.before = None                 # (window the user was in, was Kilo minimized)

    # ---- finding things
    def _window(self):
        found = []
        win32gui.EnumWindows(lambda h, _: found.append(h) if win32gui.GetWindowText(h) == "Kilo"
                             and win32gui.GetClassName(h).startswith("Chrome_WidgetWin") and win32gui.IsWindowVisible(h) else None, None)
        return found[0] if found else 0

    def _ready(self):
        """Kilo is there, restored, and the user is not in the middle of typing."""
        if screen_locked():
            raise UIBusy("the screen is locked")
        self.hwnd = self._window()
        if not self.hwnd:
            raise UIBusy("Kilo is not open")
        need = self.user_idle()
        if idle_seconds() < need:
            raise UIBusy("waiting for you to pause typing or moving the mouse")
        self._countdown()
        minimized = bool(win32gui.IsIconic(self.hwnd))
        self.before = (win32gui.GetForegroundWindow(), minimized)
        if minimized:
            win32gui.ShowWindow(self.hwnd, win32con.SW_RESTORE)
        self.root = self.uia.ElementFromHandle(self.hwnd)
        if not self.wait(lambda: self.find("New session", BUTTON) or self.find("Message input", EDIT), 15):
            raise UIError("Kilo's controls are not readable")

    def _countdown(self):
        """Warn before taking the screen, then let the user finish what their hands are doing."""
        for left in range(self.warn(), 0, -1):
            self.notice(left)
            time.sleep(1)
            if self.stopping():
                raise UIBusy("stopping")
        if self.warn():
            self.notice(0)
            end = time.time() + 10
            while idle_seconds() < 0.7:
                if time.time() > end or self.stopping():
                    raise UIBusy("waiting for you to pause typing or moving the mouse")
                time.sleep(0.1)

    def _give_back(self):
        """Hide the warning and return to the user's window, unless they already went elsewhere."""
        before, self.before = self.before, None
        try:
            if not before or not self.switch_back():
                return
            window, minimized = before
            if win32gui.GetForegroundWindow() != self.hwnd:
                return
            if minimized:
                win32gui.ShowWindow(self.hwnd, win32con.SW_MINIMIZE)
            if window in (0, self.hwnd) or not win32gui.IsWindow(window) or win32gui.IsIconic(window):
                return
            if win32gui.GetClassName(window) in ("Shell_TrayWnd", "Progman", "WorkerW"):
                return                     # taskbar or desktop: there is no app to go back to
            there = lambda: win32gui.GetForegroundWindow() == window
            for go in (lambda: win32gui.SetForegroundWindow(window),
                       lambda: self.uia.ElementFromHandle(window).SetFocus()):
                try:
                    go()
                except (win32gui.error, comtypes.COMError):
                    pass
                if self.wait(there, 1):
                    return
            self.log("Windows did not allow switching back to your app")
        finally:
            self.notice(-1)

    def all(self, name=None, kind=None):
        c = self.uia.CreateTrueCondition()
        if name is not None:
            c = self.uia.CreateAndCondition(c, self.uia.CreatePropertyCondition(NAME, name))
        if kind:
            c = self.uia.CreateAndCondition(c, self.uia.CreatePropertyCondition(TYPE, kind))
        try:
            a = self.root.FindAll(DESCENDANTS, c)
            return [a.GetElement(i) for i in range(a.Length)]
        except comtypes.COMError:
            return []

    def find(self, name=None, kind=None):
        r = self.all(name, kind)
        return r[-1] if r else None

    def need(self, name, kind, seconds=8):
        e = self.wait(lambda: self.find(name, kind), seconds)
        if not e:
            raise UIError('"%s" is not on screen' % name)
        return e

    def wait(self, f, seconds):
        end = time.time() + seconds
        while True:
            try:
                r = f()
            except comtypes.COMError:     # the page redrew under us
                r = None
            if r or time.time() > end or self.stopping():
                return r
            time.sleep(0.15)

    @staticmethod
    def pat(e, name):
        i, cls = PATTERNS[name]
        p = e.GetCurrentPattern(i)
        if not p:
            raise UIError('"%s" cannot be used that way' % e.CurrentName)
        return p.QueryInterface(cls)

    def press(self, e):
        self.pat(e, "invoke").Invoke()

    def expand(self, name, kind, open_=True):
        p = self.pat(self.need(name, kind), "expand")
        if (p.CurrentExpandCollapseState == 1) != open_:
            p.Expand() if open_ else p.Collapse()
            time.sleep(0.3)

    # ---- tabs and sessions
    def tabs(self):
        return [(STATUS_PREFIX.sub("", (e.CurrentName or "").strip(), count=1), bool(self.pat(e, "select").CurrentIsSelected), e) for e in self.all(kind=TAB)]

    def _tab_label(self, title):
        """Kilo shows an unnamed chat as 'Agent' or 'Agent 2'."""
        return AGENT_TAB if UNNAMED.match(title) or not title.strip() else re.compile(re.escape(title.strip()) + r"\Z")

    def _show_tab(self, chats):
        """Bring forward a tab holding one of these (title, job file) chats, proven by the job file on its page."""
        markers = [m for _, m in chats]
        mine = lambda: any(m in (e.CurrentName or "") for e in self.all(kind=TEXT) for m in markers)
        labels = [self._tab_label(t) for t, _ in chats]
        fits = [(not sel, i) for i, (n, sel, _) in enumerate(self.tabs()) if any(l.match(n) for l in labels)]
        for hidden, i in sorted(fits):     # the tab already open first
            now = self.tabs()
            if i >= len(now):
                break
            if hidden:
                e = now[i][2]
                self.press(e) if e.GetCurrentPattern(10000) else self.pat(e, "select").Select()
                self.wait(lambda: i < len(self.tabs()) and self.tabs()[i][1], 3)
            if self.wait(mine, 4 if hidden else 1.5):
                return True
        return False

    def _go_to_work_session(self, chats, names):
        """Show the Kilo session that holds these chats, through its sidebar entry when needed."""
        if not chats:
            return False
        if self._show_tab(chats):
            return True
        entry = lambda: [e for e in self.all(kind=BUTTON) if e.GetCurrentPattern(10000)
                         and STATUS_PREFIX.sub("", e.CurrentName or "", count=1) in names]
        for i in range(min(len(entry()), 6)):
            rows = entry()
            if i < len(rows):
                old = [n for n, *_ in self.tabs()]
                self.press(rows[i])
                self.wait(lambda: self.tabs() and [n for n, *_ in self.tabs()] != old, 1.5)
                if self._show_tab(chats):
                    return True
        return False

    def message_box(self):
        return self.need("Message input", EDIT)

    def box_text(self):
        return self.pat(self.message_box(), "value").CurrentValue or ""

    # ---- choices under the message box
    def _choose_agent(self, agent):
        if not agent:
            return
        self.expand("Select agent", BUTTON)
        item = self.wait(lambda: self.find(agent, RADIO), 4)
        if not item:
            self.expand("Select agent", BUTTON, False)
            raise UIError('Kilo has no agent called "%s". If its file is in ~/.config/kilo/agents, restart Kilo' % agent)
        if self.pat(item, "select").CurrentIsSelected:
            self.expand("Select agent", BUTTON, False)
        else:
            self.press(item) if item.GetCurrentPattern(10000) else self.pat(item, "select").Select()
        self.wait(lambda: not self.find(agent, RADIO), 4)

    def _choose_model_and_level(self, model, level):
        self.expand("Select model", BUTTON)
        try:
            self.need("Suggestions", LIST, 5)
            if model:
                rows = lambda: [e for e in self.all(kind=LISTITEM) if (e.CurrentName or "").startswith(model + " (")]
                if not rows():
                    rail = self.need("NInfer (local)", BUTTON, 3)
                    self.pat(rail, "toggle").Toggle()
                row = self.wait(rows, 5)
                if not row:
                    raise UIError('Kilo does not list the model "%s". Restart Kilo so it reloads its models' % model)
                self.press(row[0])
                time.sleep(0.5)
                self.expand("Select model", BUTTON)
            if level:
                self._choose_level(level)
        finally:
            try:
                self.expand("Select model", BUTTON, False)
            except (UIError, comtypes.COMError):
                pass

    def _choose_level(self, level):
        combo = self.wait(lambda: self.find("Effort", COMBO), 3)
        if not combo:
            self.log("This model has no thinking levels; leaving it as it is")
            return
        want = LEVEL_NAMES[level]
        value = lambda: self.pat(self.find("Effort", COMBO), "value").CurrentValue
        if value() == want:
            return
        self.expand("Effort", COMBO)
        offered = self.wait(lambda: {e.CurrentName: e for e in self.all(kind=LISTITEM) if e.CurrentName in LEVEL_ORDER}, 4) or {}
        i = LEVEL_ORDER.index(want)
        pick = next((n for n in reversed(LEVEL_ORDER[:i + 1]) if n in offered), None) or next(
            (n for n in LEVEL_ORDER[i:] if n in offered), None)
        if not pick:
            raise UIError("Kilo's thinking levels could not be read")
        if pick != want:
            self.log("Thinking %s is not offered; using %s" % (want, pick))
        self.press(offered[pick])
        if not self.wait(lambda: value() == pick, 4):
            raise UIError("the thinking level did not change to " + pick)

    # ---- typing and sending
    def _type(self, text):
        if self.box_text().strip() and self.alone():
            self._clear_box()
        if self.box_text().strip():
            raise UIError("the message box already has text in it; send or clear it")
        old = None
        box = self.message_box()
        box.SetFocus()
        focused = lambda: (win32gui.GetForegroundWindow() == self.hwnd
                           and self.uia.GetFocusedElement().CurrentName == "Message input")
        if not self.wait(focused, 2):
            try:
                win32gui.SetForegroundWindow(self.hwnd)
            except win32gui.error:
                pass
            box.SetFocus()
            if not self.wait(focused, 2):
                raise UIBusy("Windows would not give Kilo the keyboard")
        try:
            old = self._clipboard(text)
            if not focused():
                raise UIBusy("the keyboard moved to another window")
            for key, up in ((win32con.VK_CONTROL, 0), (0x56, 0), (0x56, 2), (win32con.VK_CONTROL, 2)):
                win32api.keybd_event(key, 0, up, 0)
            ok = self.wait(lambda: same_text(self.box_text(), text), 4)
        finally:
            if old is not None:
                self._clipboard(old)
        if not ok:
            raise UIUnsure("the message box does not hold the right text; nothing was sent. Clear it in Kilo, then retry")

    def _clear_box(self):
        self.message_box().SetFocus()
        if not self.wait(lambda: win32gui.GetForegroundWindow() == self.hwnd
                         and self.uia.GetFocusedElement().CurrentName == "Message input", 2):
            return
        for key, up in ((win32con.VK_CONTROL, 0), (0x41, 0), (0x41, 2), (win32con.VK_CONTROL, 2), (win32con.VK_BACK, 0), (win32con.VK_BACK, 2)):
            win32api.keybd_event(key, 0, up, 0)
        self.wait(lambda: not self.box_text().strip(), 2)

    @staticmethod
    def _clipboard(text):
        """Put text on the clipboard; return the text that was there."""
        for _ in range(20):
            try:
                win32clipboard.OpenClipboard()
                break
            except win32clipboard.error:
                time.sleep(0.05)
        else:
            raise UIBusy("another program is holding the clipboard")
        try:
            has = win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT)
            old = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT) if has else None
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
            return old
        finally:
            win32clipboard.CloseClipboard()

    def _send(self):
        b = self.need("Send message", BUTTON)
        if not self.wait(lambda: b.CurrentIsEnabled, 3):
            raise UIUnsure("Kilo's send button is off; the prompt is in the message box but was not sent")
        try:
            self.press(b)
        except comtypes.COMError:
            pass                           # the button can vanish while being pressed
        if not self.wait(lambda: not self.box_text().strip(), 10):
            raise UIUnsure("the message may not have been sent; look at Kilo")

    # ---- what the engine calls
    def open_page(self, workspace, chats, names):
        """A new empty Agent page: in the runner's own session if it is there, else in a new session."""
        self._ready()
        if self._go_to_work_session(chats, names):
            before = len(self.tabs())
            self.expand("Agents", BUTTON)
            self.press(self.need("New agent", MENUITEM, 4))
            if not self.wait(lambda: len(self.tabs()) == before + 1 and self.box_text() is not None
                             and not any(m in (e.CurrentName or "") for e in self.all(kind=TEXT) for _, m in chats), 8):
                raise UIError("the new agent page did not open")
        else:
            self.press(self.need("New session", BUTTON))
            self.need("Select workspace", COMBO)
            self._choose_workspace(workspace)
            if not self.wait(lambda: self.find("Local repository", TEXT), 3):
                raise UIError('the new session is not set to "Local repository"')
        self.message_box()

    def _choose_workspace(self, workspace):
        heading = lambda: next((e.CurrentName for e in self.all(kind=TEXT)
                                if (e.CurrentName or "").startswith("What should we work on in ")), "")
        shown = lambda: plain(heading()[len("What should we work on in "):]) == plain(workspace)
        if self.wait(shown, 2):
            return
        self.expand("Select workspace", COMBO)
        tail = " Workspace actions for "
        row = self.wait(lambda: [e for e in self.all(kind=LISTITEM) if tail in (e.CurrentName or "")
                                 and plain(e.CurrentName.split(tail)[0]) == plain(workspace)], 4)
        if not row:
            self.expand("Select workspace", COMBO, False)
            raise UIError('Kilo has no workspace called "%s"' % workspace)
        self.press(row[0])
        if not self.wait(shown, 5):
            raise UIError('the workspace did not change to "%s"' % workspace)

    def prepare_job(self, workspace, chats, names, agent, model, level, prompt):
        """Everything except pressing Send."""
        try:
            self.open_page(workspace, chats, names)
            self._choose_agent(agent)
            if model or level:
                self._choose_model_and_level(model, level)
            self._type(prompt)
        except comtypes.COMError as e:
            raise UIError("Kilo's window changed while it was being used (%s)" % (e.text or e.hresult))

    def start_job(self, workspace, chats, names, agent, model, level, prompt):
        try:
            self.prepare_job(workspace, chats, names, agent, model, level, prompt)
            self._send()
        finally:
            self._give_back()

    def show_chat(self, chat, chats, names):
        """Bring one job's chat forward and prove it is the right one by its job file name."""
        self._ready()
        if self._show_tab([chat]):
            return
        if not self._go_to_work_session([chat] + [c for c in chats if c != chat], names):
            raise UIError("its session was not found in Kilo's sidebar")
        if not self._show_tab([chat]):
            raise UIError("no open tab shows " + chat[1])

    def stop_agent(self, chat, chats, names):
        """Press Stop in one job's chat. An agent that has already stopped has no such button."""
        try:
            self.show_chat(chat, chats, names)
            b = self.wait(lambda: self.find("Stop generating", BUTTON), 3)
            if b:
                self.press(b)
                if not self.wait(lambda: not self.find("Stop generating", BUTTON), 15):
                    raise UIError("the agent did not stop")
        except comtypes.COMError as e:
            raise UIError("Kilo's window changed while it was being used (%s)" % (e.text or e.hresult))
        finally:
            self._give_back()

    def send_continue(self, chat, chats, names):
        try:
            try:
                self.show_chat(chat, chats, names)
                self._type("continue")
            except comtypes.COMError as e:
                raise UIError("Kilo's window changed while it was being used (%s)" % (e.text or e.hresult))
            self._send()                   # outside: an error here must not read as "nothing was sent"
        finally:
            self._give_back()
