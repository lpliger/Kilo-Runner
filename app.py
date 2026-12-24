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
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QStyle, QSystemTrayIcon, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

import engine
import estimate
import guard
import ninfer
import phone
import queue_file
import sweep
from evidence import Project, queue_problems
from notice import Notices
from records import Records

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "settings.json"
COLORS = {engine.PENDING: "#9aa4b2", engine.RUNNING: "#5cb3ff", engine.DONE: "#5fd38d", engine.NEEDS_YOU: "#ffb454", engine.ASIDE: "#ff8f70",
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

    def __init__(self, eng, lock, signals, settings, watch, long_step):
        super().__init__(daemon=True)
        self.eng, self.lock, self.signals, self.settings = eng, lock, signals, settings
        self.watch, self.long_step = watch, long_step      # both only used in a long-range run
        self.stop = threading.Event()

    def run(self):
        why = "stopped"
        try:
            from kilo_ui import KiloUI
            self.eng.ui = KiloUI(lambda: self.settings.user_idle_seconds, self.signals.log.emit, self.stop.is_set,
                                 lambda: self.settings.warn_seconds, self.signals.notice.emit,
                                 lambda: self.settings.switch_back, lambda: self.settings.long_range)
            failures = 0
            while not self.stop.is_set():
                if self.settings.keep_awake:   # system + display, so the screen does not lock from idling
                    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 1 | 2)
                try:
                    with self.lock:
                        if self.settings.long_range and not self.eng.paused:
                            self.watch.look(self.eng)
                        self.eng.tick()
                        over = self.eng.finished()
                    if self.settings.long_range:
                        self.long_step(self.eng)
                    failures = 0
                except guard.GiveUp as e:
                    why = "stopped to be safe: %s" % e
                    self.signals.alert.emit("The runner " + why)
                    break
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

        def line(value, hint=""):
            b = QLineEdit(value)
            b.setPlaceholderText(hint)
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
            "backup_dir": line(s.backup_dir, "a folder on another disk; empty = no backup"),
            "ntfy_url": line(s.ntfy_url),
            "ntfy_topic": line(s.ntfy_topic),
            "daily_message": check('Send a quiet "still running" message once a day', s.daily_message),
        }
        self.token = line("", "saved; type to replace" if phone.token() else "none yet")
        self.token.setEchoMode(QLineEdit.Password)
        test = QPushButton("Save login and send a test")
        test.clicked.connect(self.test_phone)
        labels = {"concurrency_mode": "Concurrent tasks", "concurrency": "My number (also used if ninfer is off)",
                  "model_mode": "Model", "agent": "Agent mode", "max_continues": 'Send "continue" at most',
                  "settle_seconds": "Agent counts as stopped after",
                  "stall_minutes": "Alert me after no activity for", "user_idle_seconds": "Wait until I have not typed for",
                  "sweeps": "Look for bugs in what the jobs added",
                  "warn_seconds": "Warn me that Kilo is coming to the front",
                  "backup_dir": "Back up git history after each merge", "ntfy_url": "Phone alerts: ntfy server",
                  "ntfy_topic": "Phone alerts: topic"}
        for k, w in self.w.items():
            if k == "backup_dir":
                form.addRow(QLabel("<b>Only in long-range runs</b>"))
            form.addRow(labels.get(k, ""), w)
        form.addRow("Phone alerts: login token", self.token)
        form.addRow("", test)
        b = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept)
        b.rejected.connect(self.reject)
        v = QVBoxLayout(self)
        v.addLayout(form)
        v.addWidget(b)

    def save_token(self):
        if self.token.text().strip():
            phone.save_token(self.token.text().strip())
            self.token.clear()
            self.token.setPlaceholderText("saved; type to replace")

    def test_phone(self):
        self.save_token()
        s = engine.Settings(ntfy_url=self.w["ntfy_url"].text().strip(), ntfy_topic=self.w["ntfy_topic"].text().strip())
        try:
            phone.post(s, "Kilo Runner", "Test message. Alerts will arrive here.")
            QMessageBox.information(self, "Kilo Runner", "Sent. Check your phone.")
        except Exception as e:
            QMessageBox.warning(self, "Kilo Runner", "Not sent: %s" % e)

    def apply(self):
        self.save_token()
        for k, w in self.w.items():
            setattr(self.s, k, w.currentData() if isinstance(w, QComboBox) else w.text().strip() if isinstance(w, QLineEdit) else
                    w.isChecked() if isinstance(w, QCheckBox) else w.value())


class QueuesDialog(QDialog):
    """Which queues to start, in order, when the current one ends."""

    def __init__(self, paths, known, parent):
        super().__init__(parent)
        self.setWindowTitle("Next queues")
        self.resize(720, 340)
        self.list = QListWidget()
        self.list.setDragDropMode(QListWidget.InternalMove)
        for p in paths:
            self.add(p)
        self.pick = QComboBox()
        for name, p in known:
            self.pick.addItem(name, p)
        add, browse, away = QPushButton("Add"), QPushButton("Browse…"), QPushButton("Remove")
        add.clicked.connect(lambda: self.pick.currentData() and self.add(self.pick.currentData()))
        browse.clicked.connect(self.browse)
        away.clicked.connect(lambda: self.list.takeItem(self.list.currentRow()))
        row = QHBoxLayout()
        for w in (self.pick, add, browse, away):
            row.addWidget(w)
        b = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept)
        b.rejected.connect(self.reject)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("When the current queue ends, these start one after another. Drag to change the order."))
        v.addWidget(self.list)
        v.addLayout(row)
        v.addWidget(b)

    def add(self, path):
        self.list.addItem(path)
        problems = queue_problems(path)
        if problems:
            it = self.list.item(self.list.count() - 1)
            it.setForeground(QColor("#ffb454"))
            it.setToolTip("Not ready now: " + "; ".join(problems))

    def browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Choose a PROMPTS.md", str(HERE.parent), "Prompts (PROMPTS*.md);;Markdown (*.md)")
        if p:
            self.add(str(Path(p)))

    def paths(self):
        return [self.list.item(i).text() for i in range(self.list.count())]


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Kilo Runner")
        self.resize(1080, 760)
        self.settings, last, self.workspaces = load_config()
        self.eng = self.worker = self.sweeps = None
        self.path = ""
        self.lock = threading.Lock()       # held by the worker during a step
        self.filling = self.closing = False
        self.pending_actions = []
        self.server_cache = (0, None)
        self.took = {}                     # chat of a finished job -> minutes
        self.parts = (-1, 0)               # (jobs done when counted, parts of one bug sweep)
        self.counting = False
        self.sig = Signals()
        self.sig.changed.connect(self.refresh)
        self.sig.log.connect(self.add_log)
        self.sig.alert.connect(self.show_alert)
        self.phone = phone.Phone(self.settings, self.sig.log.emit)
        self.watch = None
        self.merged, self.daily, self.stuck = None, time.time(), ("", 0)       # used by long_step
        self.sig.ended.connect(self.ended)
        self.notice = Notices()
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
        self.long_b, self.next_b = QPushButton(), QPushButton()
        self.long_b.setCheckable(True)
        self.long_b.setChecked(self.settings.long_range)
        self.long_b.toggled.connect(self.set_long_range)
        self.long_b.setToolTip("For runs of several days with nobody there: a failed job gets up to 3 fresh chats, then the rest goes on\n"
                               "without it; hung programs are restarted; merges are backed up; trouble goes to your phone.\n"
                               "Turning it off brings your earlier settings back.")
        self.next_b.clicked.connect(self.edit_queues)
        self.pause_b.setCheckable(True)
        self.start_b.clicked.connect(self.start)
        self.pause_b.clicked.connect(self.pause)
        self.stop_b.clicked.connect(self.stop)
        set_b.clicked.connect(self.edit_settings)
        self.pause_b.setToolTip('Start no new agents and send no "continue". Agents already working carry on.')
        self.stop_b.setToolTip("Stop the runner. Agents already working in Kilo carry on; Start picks them up again.")
        self.info, self.speed_l = QLabel(), QLabel()
        self.speed_l.setStyleSheet("color: #5cb3ff; font-weight: bold")
        self.speed_l.setToolTip("Tokens a second ninfer writes for all agents together, averaged over the last 10 seconds.\n"
                                "0 while the agents only read or run tools. The Tok/s column shows each agent's newest finished\n"
                                "replies instead, so the column does not always add up to this number.")
        buttons = QHBoxLayout()
        for w in (self.start_b, self.pause_b, self.stop_b, set_b, self.long_b, self.next_b):
            buttons.addWidget(w)
        buttons.addSpacing(16)
        buttons.addWidget(self.speed_l)
        buttons.addSpacing(12)
        buttons.addWidget(self.info, 1)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(["Run", "Job", "Thinking", "Needs", "Status", "Continues", "Tok/s", "Detail"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        h = self.table.horizontalHeader()
        for i in range(7):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
        h.setStretchLastSection(True)
        self.table.horizontalHeaderItem(6).setToolTip("Tokens a second this agent wrote in its newest finished replies, thinking included")
        for i, w in enumerate((44, 370, 74, 74, 90, 74, 60)):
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
        self.speed = ninfer.Speed(lambda: self.server_cache[1])        # refresh keeps the cache current
        self.speed.start()
        self.speed_timer = QTimer(self, interval=1000, timeout=self.show_speed)
        self.speed_timer.start()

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
        self.eng = self.sweeps = None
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
        records = Records()
        self.sweeps = sweep.Sweeps(project, records, jobs, self.settings, state.with_name(state.stem + "-sweeps.json"), self.sig.log.emit)
        self.eng = engine.Engine(jobs + self.sweeps.jobs, self.sweeps, records, None, self.settings, self.server,
                                 self.workspace.text(), state, log=self.sig.log.emit, alert=self.sig.alert.emit)
        self.eng.more = self.sweeps.more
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
        jobs = self.eng.jobs
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            box = QTableWidgetItem()
            box.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(r, 0, box)
            for c, t in enumerate(("%02d  %s" % (j.number, j.title), j.level or "as is", " ".join("%02d" % n for n in sorted(j.needs)), "", "", "", ""), 1):
                it = QTableWidgetItem(t)
                it.setToolTip(t)
                self.table.setItem(r, c, it)
        self.filling = False

    def refresh(self):
        self.next_b.setText("Next queues (%d)" % len(self.settings.next_queues))
        self.long_b.setText("Long-range jobs: %s" % ("on" if self.settings.long_range else "off"))
        self.long_b.setStyleSheet("color: #7fd18b; font-weight: bold" if self.settings.long_range else "")
        if not self.eng:
            return
        while self.pending_actions and self.lock.acquire(blocking=False):
            try:
                self.pending_actions.pop(0)()
                self.eng.save()
            finally:
                self.lock.release()
        if self.table.rowCount() != len(self.eng.jobs):
            self.build_table()             # sweep parts were added
        self.filling = True
        for r, j in enumerate(self.eng.jobs[:self.table.rowCount()]):
            s = self.eng.states[j.number]
            self.table.item(r, 0).setCheckState(Qt.Checked if s.selected else Qt.Unchecked)
            self.table.item(r, 4).setText(s.status)
            self.table.item(r, 4).setForeground(QColor(COLORS[s.status]))
            self.table.item(r, 5).setText(str(s.continues or ""))
            d = s.detail or (self.eng.why_waiting(j) if s.status == engine.PENDING else "")
            self.table.item(r, 6).setText(self.agent_speed(s))
            self.table.item(r, 7).setText(d)
            self.table.item(r, 7).setToolTip(d)
        self.filling = False
        srv, st = self.server(), {n: s.status for n, s in self.eng.states.items()}
        done = lambda js: (sum(st[j.number] == engine.DONE for j in js), len(js))
        checks = [j for j in self.eng.jobs if j.reads_only]
        parts = ["%d of %d jobs done" % done(self.sweeps.queue), *(["%d of %d sweep parts done" % done(checks)] if checks else []),
                 "%d running (limit %d)" % (len(self.eng.running()), self.eng.limit()),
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

    def show_speed(self):
        now = self.speed.now
        self.speed_l.setText("" if now is None else "%.0f tok/s combined" % now)

    def agent_speed(self, s):
        if s.status != engine.RUNNING or not s.session:
            return ""
        try:
            v = self.eng.records.speed(s.session)
        except sqlite3.Error:              # Kilo's database is busy for a moment
            return ""
        return "%.0f" % v if v else ""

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
        sweeps, mine = 0, [eng.states[j.number] for j in self.sweeps.queue]
        status = [s.status for s in mine]
        done = status.count(engine.DONE)
        if self.settings.sweeps and not self.sweeps.complete and all(
                s.selected or s.status in (engine.DONE, engine.SKIPPED) for s in mine):
            self.count_parts(done)
            if self.parts[1]:              # the jobs still to come add code too
                parts = math.ceil(self.parts[1] * len(status) / max(1, self.parts[0]))
                left = max(0, parts * self.settings.sweeps - len(self.sweeps.jobs))
                sweeps = estimate.sweep_minutes(left, 1, eng.limit())
        if not jobs and (not sweeps or not self.worker):
            return "", ""
        text = "about %s left" % estimate.words(jobs + sweeps)
        if self.worker and not eng.held and not eng.paused:
            text += ", done around " + time.strftime("%H:%M", time.localtime(time.time() + 60 * (jobs + sweeps)))
        why = "In the list: %s" % (estimate.words(jobs) if jobs else "done")
        why += "\nBug sweep parts still to be added: %s (rough until the first parts are done)" % estimate.words(sweeps) if sweeps else ""
        k = estimate.pace(self.sweeps.queue, took)
        return text, why + ("\nFinished jobs took %.1f times their planned time, which is counted in" % k if k != 1 else "")

    def count_parts(self, done):
        """How many parts one sweep has now. It asks git about every job, so not in the window's own thread."""
        if self.counting or not done or self.parts[0] == done:
            return
        self.counting, project, jobs = True, self.sweeps.project, self.sweeps.queue

        def count():
            try:
                self.parts = (done, len(sweep.split(sweep.added(project, jobs)[1])))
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
        for p in self.settings.next_queues:
            notes += ["Next queue %s: %s." % (Path(p).parent.parent.name, "; ".join(x)) for x in [queue_problems(p)] if x]
            stop = queue_file.check_point(p) if Path(p).is_file() else None
            if stop:
                notes.append("Next queue %s says to stop for a Check after job %02d, so only the jobs up to there will run."
                             % (Path(p).parent.parent.name, stop))
        if self.settings.long_range and not self.settings.backup_dir:
            notes.append("No backup folder is set, so merges will not be backed up.")
        if self.settings.long_range and not phone.token():
            notes.append("No phone login is saved, so alerts may not reach your phone. Settings has a test button.")
        if notes and QMessageBox.question(self, "Kilo Runner", "\n\n".join(notes) + "\n\nStart anyway?") != QMessageBox.Yes:
            return
        self.begin()

    def begin(self):
        self.save_config()
        self.eng.workspace, self.eng.paused = self.workspace.text().strip(), False
        self.pause_b.setChecked(False)
        self.add_log("Started on branch %s" % (self.eng.project.branch() or "(no git)"))
        self.run_worker()

    def run_worker(self):
        self.watch = guard.Guard(ninfer.Control(lambda: self.settings.ninfer_script), guard.KiloApp(), self.settings,
                                 log=self.sig.log.emit, alert=self.sig.alert.emit)
        self.merged, self.daily, self.stuck = None, time.time(), ("", time.time())
        self.worker = Worker(self.eng, self.lock, self.sig, self.settings, self.watch, self.long_step)
        self.worker.start()
        self.refresh()

    def long_step(self, eng):
        """After each step of a long-range run, in the worker's thread: backup, daily message, and "it is stuck waiting"."""
        merged = {j.number for j in self.sweeps.queue if eng.states[j.number].status == engine.DONE}
        if self.settings.backup_dir and merged != self.merged:
            try:
                self.sweeps.project.back_up(self.settings.backup_dir)
                if self.merged is None:
                    self.sig.log.emit("Git history backed up to " + self.settings.backup_dir)
            except Exception as e:
                self.sig.alert.emit("The backup failed, the run goes on: %s" % e)
        self.merged = merged
        now, why = time.time(), eng.waiting
        if not why or why != self.stuck[0]:
            self.stuck = (why, now)
        elif self.stuck[1] and now - self.stuck[1] > 3600:
            self.stuck = (why, 0)          # say it once
            self.sig.alert.emit("Nothing could be sent to Kilo for an hour: " + why)
        if self.settings.daily_message and now - self.daily > 24 * 3600:
            self.daily = now
            self.phone.send("Kilo Runner: still running", phone.report(eng, self.sweeps.queue, self.sweeps.project), True)

    def set_long_range(self, on):
        self.settings.set_long_range(on)   # the running engine shares this object
        self.save_config()
        self.add_log("Long-range jobs: %s" % ("on" if on else "off, your earlier settings are back"))
        self.refresh()

    def edit_queues(self):
        known = [(self.queue_box.itemText(i), self.queue_box.itemData(i)) for i in range(self.queue_box.count())]
        d = QueuesDialog(self.settings.next_queues, known, self)
        if d.exec():
            self.settings.next_queues = d.paths()
            self.save_config()
            self.refresh()

    def start_next(self):
        """The current queue has ended: start the first listed queue that is ready."""
        while self.settings.next_queues:
            path = self.settings.next_queues.pop(0)
            self.save_config()
            name, problems = Path(path).parent.parent.name, queue_problems(path)
            if problems:
                self.show_alert("Next queue %s was skipped: %s" % (name, "; ".join(problems)))
                continue
            if self.queue_box.findData(path) < 0:
                self.queue_box.addItem(name, path)
            if self.queue_box.currentData() == path:
                self.load_queue()
            else:
                self.queue_box.setCurrentIndex(self.queue_box.findData(path))      # this loads it
            if not self.eng:
                self.show_alert("Next queue %s was skipped: it could not be loaded" % name)
                continue
            self.add_log("Next queue: " + name)
            return self.begin()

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
        if why == "finished" and self.settings.sweeps and self.sweeps.jobs and self.sweeps.queue_done(self.eng):
            self.show_report()
        elif why == "finished":
            left = [j.number for j in self.sweeps.queue if self.eng.states[j.number].selected
                    and self.eng.states[j.number].status != engine.DONE]
            self.show_alert("All selected jobs are done" if not left else "Finished what it could. Not done: "
                            + ", ".join("%02d" % n for n in left))
        if why == "finished" and not self.closing:
            self.start_next()
        self.refresh()

    def show_report(self):
        try:
            lines, _ = self.sweeps.report()
        except Exception as e:
            traceback.print_exc()
            lines = ["The bug sweep report could not be made: %s" % e]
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
        if self.settings.long_range:       # the window's log is gone after a crash
            try:
                with open(HERE / "state" / "long-range.log", "a", encoding="utf-8") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + t + "\n")
            except OSError:
                pass

    def show_alert(self, t):
        self.add_log("Alert: " + t)
        if self.settings.long_range:
            self.phone.send("Kilo Runner", t + ("\n\n" + phone.report(self.eng, self.sweeps.queue, self.sweeps.project) if self.eng else ""))
        if self.settings.alerts:
            self.tray.showMessage("Kilo Runner", t, QSystemTrayIcon.Information, 15000)
            QApplication.alert(self)

    def closeEvent(self, e):
        self.closing = True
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
