"""By hand, with Kilo open: does everything a job needs except pressing Send, then tidies up. Sends nothing."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
import win32api, win32con
import kilo_ui as K
from records import Records
ui = K.KiloUI(user_idle=lambda: 0); r = Records(); T = time.time()
def clear():
    ui.message_box().SetFocus(); time.sleep(.2)
    assert ui.uia.GetFocusedElement().CurrentName == "Message input" and K.win32gui.GetForegroundWindow() == ui.hwnd
    for k, u in ((0x11, 0), (0x41, 0), (0x41, 2), (0x11, 2), (0x08, 0), (0x08, 2)): win32api.keybd_event(k, 0, u, 0)
    time.sleep(.4); assert not ui.box_text().strip()
def level():
    ui.expand("Select model", K.BUTTON); e = ui.wait(lambda: ui.find("Effort", K.COMBO), 3); v = e and ui.pat(e, "value").CurrentValue
    ui.expand("Select model", K.BUTTON, False); return v
ws, workspace, job_title, marker = sys.argv[1:5]
P = "Runner check, not sent. F:\\A B\\c . read local-jobs/99-x.md 'Done when' @a /b"
ui._ready(); start = len(ui.tabs())
row = next(x for x in r._all("select id from session where title=?", (job_title,)))
s = r.session(row[0]); chat, names = (s.title, marker), r.tab_titles(s.work_session)
ui.prepare_job(ws, [chat], names, "Local", "qwen4-35b-a3b-heretic", "medium", P)
print("new agent page: text ok, level", level(), "tabs", [t[0] for t in ui.tabs()], round(time.time() - T, 1), "s")
clear(); ui._choose_model_and_level("", "max"); print("level restored to", level())
new = [n for n, s, _ in ui.tabs() if s][0]; assert new != job_title
ui.press(ui.need("Close " + new, K.BUTTON)); time.sleep(.8); print("closed", new, "->", [t[0] for t in ui.tabs()])
ui.open_page(workspace, [], []); print("new session page in", workspace, "ok"); ui._choose_workspace(ws); print("workspace back to", ws)
ui.show_chat(chat, [chat], names); print("found chat", s.title, "by", marker)
try: ui.show_chat((s.title, "99-nope.md"), [], names); print("BAD: accepted the wrong chat")
except K.UIError as e: print("wrong chat refused:", e)
print("total", round(time.time() - T, 1), "s")
