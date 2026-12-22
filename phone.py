"""Alerts to the phone through an ntfy server. The login token is kept in Windows Credential Manager, never in a file."""
import json
import queue
import threading
import time
import urllib.error
import urllib.request

import pywintypes
import win32cred

CREDENTIAL = "Kilo Runner ntfy"


def token():
    try:
        return win32cred.CredRead(CREDENTIAL, win32cred.CRED_TYPE_GENERIC)["CredentialBlob"].decode("utf-16-le")
    except pywintypes.error:
        return ""


def save_token(text):
    win32cred.CredWrite({"Type": win32cred.CRED_TYPE_GENERIC, "TargetName": CREDENTIAL, "UserName": "ntfy",
                         "CredentialBlob": text, "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE}, 0)


def post(settings, title, text, quiet=False):
    """Send one message now; raises OSError when that fails."""
    body = {"topic": settings.ntfy_topic, "title": title, "message": text, "priority": 2 if quiet else 4}
    head, t = {"Content-Type": "application/json"}, token()
    if t:
        head["Authorization"] = "Bearer " + t
    r = urllib.request.Request(settings.ntfy_url.rstrip("/"), json.dumps(body).encode("utf-8"), head)
    urllib.request.urlopen(r, timeout=10).close()


class Phone:
    """Sends in the background and keeps trying, so an alert survives a server that is down for a while."""

    def __init__(self, settings, log=print, send=post, wait=60):
        self.settings, self.log, self.post, self.wait, self.told = settings, log, send, wait, False
        self.waiting = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def send(self, title, text, quiet=False):
        self.waiting.put((time.time(), title, text, quiet))

    def _run(self):
        while True:
            at, title, text, quiet = self.waiting.get()
            while time.time() - at < 24 * 3600:
                try:
                    self.post(self.settings, title, text, quiet)
                    self.told = False
                    break
                except Exception as e:
                    if not self.told:
                        self.told = True
                        self.log("Phone alert not sent (%s); trying again every minute" % e)
                    time.sleep(self.wait)
            self.waiting.task_done()


def report(eng, queue_jobs, project):
    """Where the run stands, in a few lines."""
    of = lambda s: ["%02d" % j.number for j in queue_jobs if eng.states[j.number].status == s]
    out = ["%d of %d jobs done, %d running" % (len(of("done")), len(queue_jobs), len(of("running")))]
    if of("set aside"):
        out.append("Set aside: " + ", ".join(of("set aside")))
    last = project.last_commit()
    return "\n".join(out + (["Last commit: " + last] if last else []))
