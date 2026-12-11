"""Relaxing rising ambient orbs overlay for Ceramic White 2026 UI.

Completely click-through (WA_TransparentForMouseEvents), GPU-light, and
pauses automatically when hidden or minimized.
"""

import math
import random

from PyQt6.QtCore import QEvent, QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QRadialGradient
from PyQt6.QtWidgets import QWidget


# Soft pearlescent / Zen pastels tuned for the Ceramic White canvas
ORB_PALETTE = (
    (47, 101, 245),   # soft electric sky
    (99, 132, 248),   # calm periwinkle
    (16, 185, 129),   # gentle mint
    (139, 152, 184),  # cool silver pearl
    (124, 108, 240),  # whisper lavender
)


class _Orb:
    __slots__ = ('x', 'y', 'radius', 'vy', 'sway_amp', 'sway_freq', 'phase', 'rgb', 'alpha')

    def __init__(self, width: float, height: float, start_bottom: bool = False):
        self.radius = random.uniform(16.0, 56.0)
        self.x = random.uniform(self.radius, max(self.radius + 1.0, width - self.radius))
        if start_bottom:
            self.y = height + self.radius + random.uniform(0.0, 80.0)
        else:
            self.y = random.uniform(-self.radius, max(1.0, height + self.radius))
        # Larger orbs rise slightly slower for natural parallax depth
        self.vy = random.uniform(0.28, 0.72) * (42.0 / max(20.0, self.radius))
        self.sway_amp = random.uniform(6.0, 22.0)
        self.sway_freq = random.uniform(0.008, 0.020)
        self.phase = random.uniform(0.0, math.tau)
        self.rgb = random.choice(ORB_PALETTE)
        self.alpha = random.uniform(0.11, 0.22)


class FloatingOrbsOverlay(QWidget):
    """Smooth, relaxing orbs gently floating upwards across the parent widget."""

    def __init__(self, parent, count: int = 16, opacity_scale: float = 1.0):
        super().__init__(parent)
        self._count = max(4, int(count))
        self._opacity_scale = max(0.1, min(2.0, float(opacity_scale)))
        self._orbs = []
        self._tick_count = 0
        self._enabled = True

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        if parent is not None:
            self.setGeometry(parent.rect())
            parent.installEventFilter(self)

        self._timer = QTimer(self)
        self._timer.setInterval(20)  # ~50 FPS, silky smooth & low CPU
        self._timer.timeout.connect(self._step)
        self._seed_orbs()
        self._timer.start()

    def _seed_orbs(self):
        w = max(400.0, float(self.width() or 900))
        h = max(300.0, float(self.height() or 600))
        self._orbs = [_Orb(w, h, start_bottom=False) for _ in range(self._count)]

    def set_orbs_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        self.setVisible(self._enabled)
        if self._enabled:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def eventFilter(self, obj, event):
        if obj is self.parent() and event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return super().eventFilter(obj, event)

    def _step(self):
        if not self._enabled or not self.isVisible():
            return
        w = max(1.0, float(self.width()))
        h = max(1.0, float(self.height()))
        self._tick_count += 1
        for orb in self._orbs:
            orb.y -= orb.vy
            if orb.y < -orb.radius - 10.0:
                orb.__init__(w, h, start_bottom=True)
        self.update()

    def paintEvent(self, _event):
        if not self._enabled or not self._orbs:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        t = float(self._tick_count)
        for orb in self._orbs:
            cx = orb.x + math.sin(t * orb.sway_freq + orb.phase) * orb.sway_amp
            cy = orb.y
            r = orb.radius
            # Soft pearlescent sphere radial gradient (off-center highlight for 3D bubble feel)
            grad = QRadialGradient(QPointF(cx - r * 0.28, cy - r * 0.28), r * 1.15)
            red, green, blue = orb.rgb
            peak = int(min(255, 255 * orb.alpha * self._opacity_scale))
            mid = int(peak * 0.65)
            grad.setColorAt(0.0, QColor(255, 255, 255, min(255, int(peak * 1.1))))
            grad.setColorAt(0.45, QColor(red, green, blue, mid))
            grad.setColorAt(1.0, QColor(red, green, blue, 0))
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(cx, cy), r, r)
        painter.end()
