"""The on-screen notice: a countdown banner before Kilo comes forward, then a small symbol while Kilo is being used."""
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

BANNER, SYMBOL = (372, 76), (44, 44)       # sizes of the two shapes
PAD = 24                                   # room around them for the shadow
ACCENT, INK, SOFT, PANEL = QColor("#f5d547"), QColor("#f4f5f7"), QColor("#a3abb8"), QColor(22, 24, 29)
POINTER = [(0, 0), (0, 15.5), (3.7, 12.2), (6.1, 17.6), (8.7, 16.4), (6.4, 11.2), (11.3, 11.2)]


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


class Notice(QWidget):
    """Always on top; clicks and keys go through it."""

    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.NoDropShadowWindowHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(BANNER[0] + 2 * PAD, BANNER[1] + 2 * PAD)
        self.left, self.total, self.ends = 0, 1, 0.0
        self.alpha = self.shrink = 0.0     # 0..1: how visible, and how far from banner to symbol
        self.closing = False
        self.last = time.monotonic()
        self.timer = QTimer(self, interval=16, timeout=self.step)

    def tell(self, left, area):
        """left: seconds to go; 0 = Kilo is being used now; -1 = over. area: the screen to show it on."""
        if left < 0:
            self.closing = True
            return
        now = time.monotonic()
        if not self.isVisible() or self.closing:
            self.alpha, self.shrink = 0.0, 0.0 if left else 1.0
            self.total, self.ends, self.last = max(left, 1), now + left, now
            self.move(area.center().x() - self.width() // 2, area.top() + 10 - PAD)
        self.left, self.closing = left, False
        self.show()
        self.raise_()
        self.timer.start()

    def step(self):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        self.alpha = max(0.0, self.alpha - dt / 0.2) if self.closing else min(1.0, self.alpha + dt / 0.18)
        if not self.left:
            self.shrink = min(1.0, self.shrink + dt / 0.3)
        if self.closing and not self.alpha:
            self.timer.stop()
            self.hide()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        shown, s = ease(self.alpha), ease(self.shrink)
        p.setOpacity(shown)
        w, h = (a + (b - a) * s for a, b in zip(BANNER, SYMBOL))
        body = QRectF((self.width() - w) / 2, PAD - 8 * (1 - shown), w, h)
        r = 20 + (h / 2 - 20) * s
        p.setPen(Qt.NoPen)
        for i in range(18, 0, -1):         # soft shadow, darker towards the shape
            p.setBrush(QColor(0, 0, 0, 1 + (18 - i) // 5))
            p.drawRoundedRect(body.adjusted(-i, 4 - i, i, 4 + i), r + i, r + i)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1))
        p.setBrush(PANEL)
        p.drawRoundedRect(body, r, r)

        # the ring: runs down during the countdown, turns while Kilo is being used
        d = 48 + (30 - 48) * s
        c = QPointF(body.left() + 14 + d / 2 + (w / 2 - 14 - d / 2) * s, body.center().y())
        ring = QRectF(c.x() - d / 2, c.y() - d / 2, d, d).adjusted(2, 2, -2, -2)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 30), 3))
        p.drawEllipse(ring)
        p.setPen(QPen(ACCENT, 3, Qt.SolidLine, Qt.RoundCap))
        if self.left:
            part = min(1.0, max(0.0, (self.ends - time.monotonic()) / self.total))
            p.drawArc(ring, 90 * 16, int(part * 360 * 16))
        else:
            p.drawArc(ring, int(-(time.monotonic() * 300 % 360) * 16), 100 * 16)

        if self.left:
            p.setPen(INK)
            p.setFont(self.face(19, QFont.DemiBold))
            p.drawText(ring.translated(0, -1), Qt.AlignCenter, str(self.left))
        else:
            k = 0.78                       # a mouse pointer: something else is steering
            path = QPainterPath(QPointF(*POINTER[0]))
            for q in POINTER[1:]:
                path.lineTo(*q)
            path.closeSubpath()
            p.save()
            p.translate(c.x() - 4.4 * k, c.y() - 8.4 * k)
            p.scale(k, k)
            p.setPen(QPen(INK, 1.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(INK)
            p.drawPath(path)
            p.restore()

        words = 1 - min(1.0, s * 7)        # the text is gone before the shape gets narrow
        if words > 0:
            p.setOpacity(shown * words)
            p.setClipRect(body)
            x = (self.width() - BANNER[0]) / 2 + 78
            p.setPen(INK)
            p.setFont(self.face(17, QFont.DemiBold))
            p.drawText(QRectF(x, body.top() + 14, 284, 24), Qt.AlignLeft | Qt.AlignVCenter, "Kilo is coming to the front")
            p.setPen(SOFT)
            p.setFont(self.face(13, QFont.Normal))
            p.drawText(QRectF(x, body.top() + 39, 284, 20), Qt.AlignLeft | Qt.AlignVCenter, "Pause typing and clicking for a moment")

    @staticmethod
    def face(px, weight):
        f = QFont(["Segoe UI Variable Display", "Segoe UI"])
        f.setPixelSize(px)
        f.setWeight(weight)
        return f


class Notices:
    """The same notice on every screen."""

    def __init__(self):
        self.shown = []

    def tell(self, left):
        screens = QApplication.screens()   # asked each time: one may be plugged in or out during a run
        while len(self.shown) < len(screens):
            self.shown.append(Notice())
        for n, s in zip(self.shown, screens):
            n.tell(left, s.availableGeometry())
        for n in self.shown[len(screens):]:
            n.hide()

    def hide(self):
        for n in self.shown:
            n.hide()
