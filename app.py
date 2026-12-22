"""Kilo Runner: works through a /local-handoff queue in the visible Kilo desktop app."""
import ctypes
import hashlib
import json
import math
import os
import sqlite3
import sys
import threading
import time
import traceback
from dataclasses import asdict, fields
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QPalette
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QStyle, QSystemTrayIcon, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import engine
import estimate
import ninfer
import queue_file
import sweep
from evidence import Project
from notice import Notice
from records import Records

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "settings.json"
COLORS = {engine.PENDING: "#9aa4b2", engine.RUNNING: "#5cb3ff", engine.DONE: "#5fd38d", engine.NEEDS_YOU: "#ffb454",
          engine.SKIPPED: "#6b7280"}
AGENTS = ["Local", "Code", "Plan", "Ask", "Debug", "Local Debug", ""]


def load_config():
    try:
        d = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        d = {}
    known = {f.name for f in fields(engine.Settings)}
    return (engine.Settings(**{k: v for k, v in d.get("settings", {}).items() if k in known}),
            d.get("last", ""), d.get("workspaces", {}))


class Signals(QObject):
    changed = Signal()
    log = Signal(str)
    alert = Signal(str)
    ended = Signal(str)
    notice = Signal(int)


class Worker(threading.Thread):
    """Owns the engine and the only KiloUI while the queue runs."""

    def __init__(self, eng, lock, signals, settings):
        super().__init__(daemon=True)
        self.eng, self.lock, self.signals, self.settings = eng, lock, signals, settings
        self.stop = threading.Event()

    def run(self):
        why = "stopped"
        try:
            from kilo_ui import KiloUI
            self.eng.ui = KiloUI(lambda: self.settings.user_idle_seconds, self.signals.log.emit, self.stop.is_set,
                                 lambda: self.settings.warn_seconds, self.signals.notice.emit,
                                 lambda: self.settings.switch_back)
            failures = 0
            while not self.stop.is_set():
                if self.settings.keep_awake:   # system + display, so the screen does not lock from idling
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 1 | 2)
                try:
                    with self.lock:
                        self.eng.tick()
                        over = self.eng.finished()
                    failures = 0
                except Exception as e:         # e.g. Kilo's database busy for a moment
                    failures += 1
                    self.signals.log.emit("Problem (%d of 5): %s" % (failures, e))
                    if failures >= 5:
                        traceback.print_exc()
                        why = "stopped after repeated problems: %s" % e
                        self.signals.alert.emit(why)
                        break
                    over = False
                self.signals.changed.emit()
                if over:
                    why = "finished"
                    break
                self.stop.wait(3)
        except Exception as e:
            traceback.print_exc()
            why = "could not start: %s" % e
        finally:
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            self.signals.ended.emit(why)


class SettingsDialog(QDialog):
    def __init__(self, s, parent):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.s, form = s, QFormLayout()

        def combo(items, value):
            c = QComboBox()
            for label, data in items:
                c.addItem(label, data)
            c.setCurrentIndex(max(0, c.findData(value)))
            return c

        def spin(lo, hi, value, suffix=""):
            b = QSpinBox()
            b.setRange(lo, hi)
            b.setValue(value)
            b.setSuffix(suffix)
            return b

        def check(text, value):
            b = QCheckBox(text)
            b.setChecked(value)
            return b

        agents = AGENTS if s.agent in AGENTS else [s.agent] + AGENTS
        self.w = {
            "concurrency_mode": combo([("Follow ninfer's parallel tasks", "ninfer"), ("Use my number", "manual")], s.concurrency_mode),
            "concurrency": spin(1, 8, s.concurrency),
            "override_speed_alone": check('Override "run alone" notes that are only about speed', s.override_speed_alone),
            "model_mode": combo([("The model ninfer is running", "ninfer"), ("Whatever Kilo has selected", "kilo")], s.model_mode),
            "agent": combo([(a or "Leave as Kilo has it", a) for a in agents], s.agent),
            "max_continues": spin(0, 100, s.max_continues, " times per job"),
            "settle_seconds": spin(5, 300, s.settle_seconds, " s"),
            "stall_minutes": spin(5, 600, s.stall_minutes, " min"),
            "user_idle_seconds": spin(0, 60, s.user_idle_seconds, " s"),
            "warn_seconds": spin(0, 15, s.warn_seconds, " s before"),
            "switch_back": check("Go back to my app after sending", s.switch_back),
            "hold_on_problem": check("Start no new jobs while one needs me", s.hold_on_problem),
            "sweeps": spin(0, 5, s.sweeps, " sweeps by the Local Debug agent"),
            "keep_awake": check("Keep the PC and screen awake while running", s.keep_awake),
            "alerts": check("Show a Windows notification when a job needs me", s.alerts),
        }
        labels = {"concurrency_mode": "Concurrent tasks", "concurrency": "My number (also used if ninfer is off)",
                  "model_mode": "Model", "agent": "Agent mode", "max_continues": 'Send "continue" at most',
                  "settle_seconds": "Agent counts as stopped after",
                  "stall_minutes": "Alert me after no activity for", "user_idle_seconds": "Wait until I have not typed for",
                  "sweeps": "Look for bugs when every job is done",
                  "warn_seconds": "Warn me that Kilo is coming to the front"}
        for k, w in self.w.items():
            form.addRow(labels.get(k, ""), w)
        b = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept)
        b.rejected.connect(self.reject)
        v = QVBoxLayout(self)
        v.addLayout(form)
        v.addWidget(b)

    def apply(self):
        for k, w in self.w.items():
            setattr(self.s, k, w.currentData() if isinstance(w, QComboBox) else
                    w.isChecked() if isinstance(w, QCheckBox) else w.value())


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Kilo Runner")
        self.resize(1080, 760)
        self.settings, last, self.workspaces = load_config()
        self.eng = self.worker = self.sweep = None
        self.path = ""
        self.lock = threading.Lock()       # held by the worker during a step
        self.filling = False
        self.pending_actions = []
        self.server_cache = (0, None)
        self.took = {}                     # chat of a finished job -> minutes
        self.parts = (-1, 0)               # (jobs done when counted, parts of one bug sweep)
        self.counting = False
        self.sig = Signals()
        self.sig.changed.connect(self.refresh)
        self.sig.log.connect(self.add_log)
        self.sig.alert.connect(self.show_alert)
        self.sig.ended.connect(self.ended)
        self.notice = Notice()
        self.sig.notice.connect(self.notice.tell)

        self.queue_box = QComboBox()
        self.queue_box.setMinimumWidth(420)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        self.workspace = QLineEdit()
        self.workspace.setPlaceholderText("name shown in Kilo")
        self.workspace.editingFinished.connect(self.save_config)
        top = QHBoxLayout()
        for w, stretch in ((QLabel("Queue"), 0), (self.queue_box, 1), (browse, 0), (QLabel("Kilo workspace"), 0), (self.workspace, 0)):
            top.addWidget(w, stretch)

        self.start_b, self.pause_b, self.stop_b, set_b = (QPushButton(t) for t in ("Start", "Pause", "Stop", "Settings"))
        self.pause_b.setCheckable(True)
        self.start_b.clicked.connect(self.start)
        self.pause_b.clicked.connect(self.pause)
        self.stop_b.clicked.connect(self.stop)
        set_b.clicked.connect(self.edit_settings)
        self.pause_b.setToolTip('Start no new agents and send no "continue". Agents already working carry on.')
        self.stop_b.setToolTip("Stop the runner. Agents already working in Kilo carry on; Start picks them up again.")
        self.info = QLabel()
        buttons = QHBoxLayout()
        for w in (self.start_b, self.pause_b, self.stop_b, set_b):
            buttons.addWidget(w)
        buttons.addSpacing(16)
        buttons.addWidget(self.info, 1)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Run", "Job", "Thinking", "Needs", "Status", "Continues", "Detail"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        h = self.table.horizontalHeader()
        for i in range(6):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
        h.setStretchLastSection(True)
        for i, w in enumerate((44, 370, 74, 74, 90, 74)):
            self.table.setColumnWidth(i, w)
        self.table.itemChanged.connect(self.toggled)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)

        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(2000)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.log)
        split.setSizes([540, 150])
        body = QWidget()
        v = QVBoxLayout(body)
        v.addLayout(top)
        v.addLayout(buttons)
        v.addWidget(split, 1)
        self.setCentralWidget(body)

        self.tray = QSystemTrayIcon(self.style().standardIcon(QStyle.SP_MediaPlay), self)
        self.tray.setToolTip("Kilo Runner")
        self.tray.show()

        found = sorted(HERE.parent.glob("*/local-jobs/PROMPTS.md"))
        for p in found:
            self.queue_box.addItem(p.parent.parent.name, str(p))
        if last and self.queue_box.findData(last) < 0 and Path(last).is_file():
            self.queue_box.addItem(Path(last).parent.parent.name, last)
        self.queue_box.setCurrentIndex(max(0, self.queue_box.findData(last)))
        self.queue_box.currentIndexChanged.connect(self.load_queue)
        self.load_queue()
        self.timer = QTimer(self, interval=5000, timeout=self.refresh)
        self.timer.start()

    # ---- queue
    def browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose a PROMPTS.md", str(HERE.parent), "Prompts (PROMPTS*.md);;Markdown (*.md)")
        if p:
            p = str(Path(p))
            if self.queue_box.findData(p) < 0:
                self.queue_box.addItem(Path(p).parent.parent.name, p)
            self.queue_box.setCurrentIndex(self.queue_box.findData(p))

    def server(self):
        t, s = self.server_cache
        if time.time() - t > 4:
            s = ninfer.running()
            self.server_cache = (time.time(), s)
        return s

    def load_queue(self):
        path = self.queue_box.currentData()
        self.eng = self.sweep = None
        self.parts = (-1, 0)
        self.table.setRowCount(0)
        if not path:
            self.info.setText("Choose a PROMPTS.md made by /local-handoff")
            return
        try:
            jobs = queue_file.load(path)
        except (OSError, ValueError) as e:
            self.info.setText("Could not read this queue")
            QMessageBox.warning(self, "Kilo Runner", str(e))
            return
        self.path, project = path, Project(path)
        self.workspace.setText(self.workspaces.get(path, project.folder.name))
        # the prompts are part of the key, so a rewritten queue starts with fresh progress
        key = hashlib.sha1((path + "\0".join(j.title + j.prompt for j in jobs)).encode()).hexdigest()[:12]
        state = HERE / "state" / ("%s-%s.json" % (project.folder.name, key))
        fresh = not state.is_file()
        self.eng = engine.Engine(jobs, project, Records(), None, self.settings, self.server, self.workspace.text(), state,
                                 log=self.sig.log.emit, alert=self.sig.alert.emit)
        self.eng.mark_finished_earlier()
        stop = queue_file.check_point(path)
        if fresh and stop:
            for n, s in self.eng.states.items():
                s.selected = n <= stop
            self.add_log("This queue says to stop for a Check after job %02d, so later jobs are not ticked." % stop)
        self.build_table()
        self.save_config()
        self.refresh()

    def build_table(self):
        self.filling = True
        self.table.setRowCount(len(self.eng.jobs))
        for r, j in enumerate(self.eng.jobs):
            box = QTableWidgetItem()
            box.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(r, 0, box)
            for c, t in enumerate(("%02d  %s" % (j.number, j.title), j.level or "as is", " ".join("%02d" % n for n in sorted(j.needs)), "", "", ""), 1):
                it = QTableWidgetItem(t)
                it.setToolTip(t)
                self.table.setItem(r, c, it)
        self.filling = False

    def refresh(self):
        if not self.eng:
            return
        while self.pending_actions and self.lock.acquire(blocking=False):
            try:
                self.pending_actions.pop(0)()
                self.eng.save()
            finally:
                self.lock.release()
        self.filling = True
        for r, j in enumerate(self.eng.jobs):
            s = self.eng.states[j.number]
            self.table.item(r, 0).setCheckState(Qt.Checked if s.selected else Qt.Unchecked)
            self.table.item(r, 4).setText(s.status)
            self.table.item(r, 4).setForeground(QColor(COLORS[s.status]))
            self.table.item(r, 5).setText(str(s.continues or ""))
            d = s.detail or (self.eng.why_waiting(j) if s.status == engine.PENDING else "")
            self.table.item(r, 6).setText(d)
            self.table.item(r, 6).setToolTip(d)
        self.filling = False
        srv, st = self.server(), [s.status for s in self.eng.states.values()]
        parts = ["%d of %d done" % (st.count(engine.DONE), len(st)), "%d running (limit %d)" % (st.count(engine.RUNNING), self.eng.limit()),
                 "ninfer: " + srv.model if srv else "ninfer is off"]
        left, why = self.time_left()
        parts += [left] if left else []
        parts += [x for x in (self.eng.waiting, self.eng.held and "held: " + self.eng.held) if x]
        self.info.setText("   ·   ".join(parts))
        self.info.setToolTip(why)
        on = bool(self.worker)
        self.start_b.setEnabled(not on)
        self.pause_b.setEnabled(on)
        self.stop_b.setEnabled(on)
        self.queue_box.setEnabled(not on)
        self.workspace.setEnabled(not on)

    def time_left(self):
        """(text for the top line, how it was worked out)."""
        eng, took, so_far = self.eng, {}, {}
        states = [(n, s) for n, s in eng.states.items() if s.session and s.status in (engine.DONE, engine.RUNNING)]
        try:
            for n, s in states:
                if s.status == engine.RUNNING or s.session not in self.took:
                    span = eng.records.span(s.session)
                    if not span:
                        continue
                    if s.status == engine.RUNNING:
                        so_far[n] = (time.time() - span[0]) / 60
                        continue
                    self.took[s.session] = (span[1] - span[0]) / 60
                took[n] = self.took[s.session]
        except sqlite3.Error:
            return "", ""
        jobs = estimate.minutes_left(eng, took, so_far)
        sweeps, status = 0, [s.status for s in eng.states.values()]
        done = status.count(engine.DONE)
        if self.settings.sweeps and not self.sweep and all(
                s.selected or s.status in (engine.DONE, engine.SKIPPED) for s in eng.states.values()):
            self.count_parts(done)
            if self.parts[1]:              # the jobs still to come add code too
                parts = math.ceil(self.parts[1] * len(status) / max(1, self.parts[0]))
                sweeps = estimate.sweep_minutes(parts, self.settings.sweeps, eng.limit())
        if not jobs and (not sweeps or not self.worker):
            return "", ""
        text = "about %s left" % estimate.words(jobs + sweeps)
        if self.worker and not eng.held and not eng.paused:
            text += ", done around " + time.strftime("%H:%M", time.localtime(time.time() + 60 * (jobs + sweeps)))
        why = "%s: %s" % ("Bug sweep" if self.sweep else "Jobs", estimate.words(jobs) if jobs else "done")
        why += "\nBug sweeps after the jobs: %s (rough until the first parts are done)" % estimate.words(sweeps) if sweeps else ""
        k = estimate.pace(eng.jobs, took)
        return text, why + ("\nFinished ones took %.1f times their planned time, which is counted in" % k if len(took) > 1 else "")

    def count_parts(self, done):
        """How many parts one sweep has now. It asks git about every job, so not in the window's own thread."""
        if self.counting or not done or self.parts[0] == done:
            return
        self.counting, project, jobs = True, self.eng.project, self.eng.jobs

        def count():
            try:
                self.parts = (done, len(sweep.make_jobs(project, jobs, 1)[0]))
            except Exception:
                self.parts = (done, 0)
            self.counting = False
        threading.Thread(target=count, daemon=True).start()

    def act(self, f):
        """Change engine state between the worker's steps, never during one."""
        self.pending_actions.append(f)
        self.refresh()

    def toggled(self, item):
        if self.filling or item.column() or not self.eng:
            return
        on, picked = item.checkState() == Qt.Checked, {i.row() for i in self.table.selectedItems()}
        rows = picked if item.row() in picked else {item.row()}
        nums = [self.eng.jobs[r].number for r in rows]
        self.act(lambda: [setattr(self.eng.states[n], "selected", on) for n in nums])

    def menu(self, pos):
        rows = sorted({i.row() for i in self.table.selectedItems()})
        if not rows or not self.eng:
            return
        nums, m = [self.eng.jobs[r].number for r in rows], QMenu(self)

        def add(text, f):
            a = QAction(text, m)
            a.triggered.connect(lambda: self.act(lambda: [f(n) for n in nums]))
            m.addAction(a)
        add("Keep going in the same chat", self.eng.resume)
        add("Start again in a new agent", self.eng.retry)
        add("Mark as done", lambda n: self.eng.mark(n, engine.DONE))
        add("Skip", lambda n: self.eng.mark(n, engine.SKIPPED))
        m.exec(self.table.viewport().mapToGlobal(pos))

    # ---- running
    def start(self):
        if not self.eng:
            return
        srv, notes = self.server(), []
        if not srv and "ninfer" in (self.settings.model_mode, self.settings.concurrency_mode):
            notes.append("ninfer is not running. The runner would use whatever model Kilo has selected, %d at a time."
                         % self.settings.concurrency)
        if self.eng.project.dirty() and not self.eng.running():
            notes.append("The project has uncommitted changes. The agents would work on top of them.")
        if notes and QMessageBox.question(self, "Kilo Runner", "\n\n".join(notes) + "\n\nStart anyway?") != QMessageBox.Yes:
            return
        self.save_config()
        self.eng.workspace, self.eng.paused = self.workspace.text().strip(), False
        self.pause_b.setChecked(False)
        self.add_log("Started on branch %s" % (self.eng.project.branch() or "(no git)"))
        self.run_worker()

    def run_worker(self):
        self.worker = Worker(self.eng, self.lock, self.sig, self.settings)
        self.worker.start()
        self.refresh()

    def pause(self):
        self.eng.paused = self.pause_b.isChecked()
        self.add_log("Paused: agents already working carry on" if self.eng.paused else "Resumed")

    def stop(self):
        self.worker.stop.set()
        self.stop_b.setEnabled(False)

    def ended(self, why):
        self.worker = None
        self.notice.hide()
        self.add_log("Runner " + why)
        if why == "finished" and self.sweep:
            self.show_report()
        elif why == "finished" and self.settings.sweeps and all(
                s.status in (engine.DONE, engine.SKIPPED) for s in self.eng.states.values()):
            self.start_sweeps()
        elif why == "finished":
            left = [n for n, s in self.eng.states.items() if s.selected and s.status != engine.DONE]
            self.show_alert("All selected jobs are done" if not left else "Finished what it could. Not done: "
                            + ", ".join("%02d" % n for n in left))
        self.refresh()

    # ---- bug sweeps
    def start_sweeps(self):
        """The queue is done: show the sweep's parts in the table and run them like jobs."""
        try:
            jobs, lines = sweep.make_jobs(self.eng.project, self.eng.jobs, self.settings.sweeps)
            if not jobs:
                self.show_alert("All jobs are done. No bug sweep: no added code was found")
                return self.add_log("Bug sweep skipped: no added code was found")
            self.sweep = sweep.SweepProject(self.eng.project, self.eng.records, jobs, lines, self.settings.sweeps, HERE / "state")
        except Exception as e:
            traceback.print_exc()
            self.show_alert("All jobs are done, but the bug sweep could not start")
            return self.add_log("Bug sweep could not start: %s" % e)
        self.add_log("All jobs are done. Bug sweep: %d sweeps over %d files, %d agents" % (self.settings.sweeps, len(lines), len(jobs)))
        self.eng = engine.Engine(jobs, self.sweep, self.eng.records, None, self.settings, self.server, self.eng.workspace,
                                 self.sweep.state_file, log=self.sig.log.emit, alert=self.sig.alert.emit)
        self.build_table()
        self.run_worker()

    def show_report(self):
        try:
            lines, _ = self.sweep.report()
        except Exception as e:
            traceback.print_exc()
            lines = ["The bug sweep report could not be made: %s" % e]
        self.load_queue()
        for l in lines:
            self.add_log(l)
        self.show_alert(lines[0].capitalize())

    # ---- the rest
    def edit_settings(self):
        d = SettingsDialog(self.settings, self)
        if d.exec():
            d.apply()                      # the running engine shares this object
            self.save_config()
            self.refresh()

    def save_config(self):
        if self.path:
            self.workspaces[self.path] = self.workspace.text().strip()
        CONFIG.write_text(json.dumps({"settings": asdict(self.settings), "last": self.path, "workspaces": self.workspaces},
                                     indent=1), encoding="utf-8")

    def add_log(self, t):
        self.log.appendPlainText(time.strftime("%H:%M:%S  ") + t)

    def show_alert(self, t):
        if self.settings.alerts:
            self.tray.showMessage("Kilo Runner", t, QSystemTrayIcon.Information, 15000)
            QApplication.alert(self)

    def closeEvent(self, e):
        if self.worker:
            self.worker.stop.set()
            self.worker.join(20)
        self.tray.hide()
        e.accept()


def dark(app):
    app.setStyle("Fusion")
    p, C = QPalette(), QPalette.ColorRole
    for role, c in ((C.Window, "#17191d"), (C.Base, "#1d2025"), (C.AlternateBase, "#22262c"), (C.Button, "#2a2f36"),
                    (C.WindowText, "#e6e9ee"), (C.Text, "#e6e9ee"), (C.ButtonText, "#e6e9ee"), (C.ToolTipBase, "#2a2f36"),
                    (C.ToolTipText, "#e6e9ee"), (C.PlaceholderText, "#7d8692"), (C.Highlight, "#34506e"), (C.HighlightedText, "#ffffff")):
        p.setColor(role, QColor(c))
    for role in (C.Text, C.ButtonText, C.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6b7280"))
    app.setPalette(p)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    mutex = k32.CreateMutexW(None, False, "KiloRunnerSingle")
    if ctypes.get_last_error() == 183:     # already exists
        QMessageBox.information(None, "Kilo Runner", "Kilo Runner is already open.")
        sys.exit()
    dark(app)
    w = Main()
    w.show()
    sys.exit(app.exec())
