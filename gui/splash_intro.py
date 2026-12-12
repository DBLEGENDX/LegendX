"""Pure-white minimal LegendX launch intro synced exactly to assets/resources/audio/intro.mp3."""

import ctypes
import math
from pathlib import Path
import subprocess
import sys
import threading

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QWidget

from .resources import resource_path


def _ease_out_expo(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 if x >= 1.0 else 1.0 - math.pow(2.0, -10.0 * x)


def _ease_out_back(x: float) -> float:
    x = max(0.0, min(1.0, x))
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * math.pow(x - 1.0, 3) + c1 * math.pow(x - 1.0, 2)


def _ease_in_out_cubic(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 4 * x * x * x if x < 0.5 else 1 - math.pow(-2 * x + 2, 3) / 2


def _intro_audio_path() -> Path:
    return Path(resource_path('audio', 'intro.mp3'))


def _probe_mp3_duration_ms(mp3_path: Path, fallback_ms: int = 1524) -> int:
    if sys.platform != 'win32' or not mp3_path.is_file():
        return fallback_ms
    try:
        winmm = ctypes.windll.winmm
        buf = ctypes.create_unicode_buffer(256)
        alias = 'lgx_probe_sfx'
        p = str(mp3_path.resolve())
        winmm.mciSendStringW(f'close {alias}', buf, 255, 0)
        if winmm.mciSendStringW(f'open "{p}" type mpegvideo alias {alias}', buf, 255, 0) != 0:
            return fallback_ms
        winmm.mciSendStringW(f'set {alias} time format milliseconds', buf, 255, 0)
        winmm.mciSendStringW(f'status {alias} length', buf, 255, 0)
        raw = buf.value.strip()
        winmm.mciSendStringW(f'close {alias}', buf, 255, 0)
        val = int(raw)
        if 400 <= val <= 15000:
            return val
    except Exception:
        pass
    return fallback_ms


def play_intro_mp3(mp3_path: Path, duration_ms: int):
    """Play intro.mp3 asynchronously on Windows (winmm), macOS (afplay), and Linux."""
    if not mp3_path.is_file():
        return
    if sys.platform == 'darwin':
        try:
            subprocess.Popen(
                ['afplay', str(mp3_path.resolve())],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass
        return
    if sys.platform != 'win32':
        for cmd in (['ffplay', '-nodisp', '-autoexit', '-loglevel', 'quiet'], ['mpg123', '-q']):
            try:
                subprocess.Popen(cmd + [str(mp3_path.resolve())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                continue
        return

    def _run():
        try:
            import time
            winmm = ctypes.windll.winmm
            buf = ctypes.create_unicode_buffer(256)
            alias = 'lgx_intro_sfx'
            p = str(mp3_path.resolve())
            winmm.mciSendStringW(f'close {alias}', buf, 255, 0)
            if winmm.mciSendStringW(f'open "{p}" type mpegvideo alias {alias}', buf, 255, 0) == 0:
                winmm.mciSendStringW(f'play {alias} from 0', buf, 255, 0)
                time.sleep(max(0.5, (duration_ms + 300) / 1000.0))
                winmm.mciSendStringW(f'close {alias}', buf, 255, 0)
        except Exception:
            pass

    threading.Thread(target=_run, name='LegendXIntroAudio', daemon=True).start()


class LegendXSplashIntro(QWidget):
    """Pure Ceramic White minimal LegendX intro synced to the exact length of intro.mp3."""

    finished = pyqtSignal()

    def __init__(self, duration_ms: int = None, play_audio: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(620, 360)

        self._audio_path = _intro_audio_path()
        self._duration_ms = (
            int(duration_ms)
            if duration_ms is not None
            else _probe_mp3_duration_ms(self._audio_path, fallback_ms=1524)
        )
        self._elapsed_ms = 0
        self._play_audio = play_audio
        self._done = False

        self._logo = QPixmap(resource_path('icons', 'LegendX_logo.png'))
        if self._logo.isNull():
            self._logo = QPixmap(resource_path('icons', 'LegendX.png'))

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def _center_on_screen(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(
                geo.center().x() - self.width() // 2,
                geo.center().y() - self.height() // 2,
            )

    def start(self):
        self._center_on_screen()
        self.show()
        self.raise_()
        self.activateWindow()
        if self._play_audio:
            play_intro_mp3(self._audio_path, self._duration_ms)
        self._timer.start()

    def mousePressEvent(self, event):
        self._finish()

    def _tick(self):
        self._elapsed_ms += 16
        self.update()
        if self._elapsed_ms >= self._duration_ms:
            self._finish()

    def _finish(self):
        if self._done:
            return
        self._done = True
        self._timer.stop()
        self.hide()
        self.close()
        self.finished.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = float(self.width()), float(self.height())
        cx, cy = w * 0.5, h * 0.5
        t = min(1.0, self._elapsed_ms / max(1.0, float(self._duration_ms)))

        # Crisp fade-in (0 -> 0.08) and smooth white-out zoom (0.80 -> 1.0) synced to SFX tail
        if t < 0.08:
            master_alpha = t / 0.08
            master_scale = 0.96 + 0.04 * _ease_out_expo(t / 0.08)
        elif t > 0.80:
            zt = _ease_in_out_cubic((t - 0.80) / 0.20)
            master_alpha = max(0.0, 1.0 - zt)
            master_scale = 1.0 + 0.10 * zt
        else:
            master_alpha = 1.0
            master_scale = 1.0

        p.setOpacity(master_alpha)

        # Pure Ceramic White rounded card
        card = QRectF(12, 12, w - 24, h - 24)
        clip = QPainterPath()
        clip.addRoundedRect(card, 28, 28)
        p.setClipPath(clip)

        bg = QLinearGradient(0, 0, w, h)
        bg.setColorAt(0.0, QColor(255, 255, 255, 255))
        bg.setColorAt(1.0, QColor(242, 245, 251, 255))
        p.fillRect(card, QBrush(bg))

        p.save()
        p.translate(cx, cy)
        p.scale(master_scale, master_scale)
        p.translate(-cx, -cy)

        # 1) Minimalist instant-snap shockwave ring (0.04 -> 0.65)
        if 0.04 <= t <= 0.75:
            rt = (t - 0.04) / 0.71
            r_ease = _ease_out_expo(rt)
            ring_r = 34.0 + 185.0 * r_ease
            ring_alpha = int(85 * (1.0 - rt))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(12, 14, 18, ring_alpha), max(1.0, 3.0 * (1.0 - rt))))
            p.drawEllipse(QPointF(cx, cy - 22), ring_r, ring_r)

        # Soft pearlescent studio glow behind logo
        glow = QRadialGradient(cx, cy - 22, 140)
        glow.setColorAt(0.0, QColor(47, 101, 245, 24))
        glow.setColorAt(1.0, QColor(47, 101, 245, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy - 22), 140, 140)

        # 2) LegendX Logo Emblem snap-in (0.02 -> 0.42)
        et = min(1.0, max(0.0, (t - 0.02) / 0.40))
        e_scale = 0.55 + 0.45 * _ease_out_back(et)
        p.save()
        p.translate(cx, cy - 30.0)
        p.scale(e_scale, e_scale)

        tile = QRectF(-46, -46, 92, 92)
        p.setBrush(QBrush(QColor(255, 255, 255)))
        p.setPen(QPen(QColor(220, 226, 236), 1.5))
        p.drawRoundedRect(tile, 24, 24)

        if not self._logo.isNull():
            scaled = self._logo.scaled(
                58,
                58,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(int(-scaled.width() / 2), int(-scaled.height() / 2), scaled)
        p.restore()

        # 3) All-Black Crisp LEGENDX Wordmark Reveal (0.20 -> 0.65)
        if t >= 0.20:
            wt = min(1.0, (t - 0.20) / 0.42)
            w_ease = _ease_out_expo(wt)
            y_off = 12.0 * (1.0 - w_ease)
            p.save()
            p.setOpacity(master_alpha * min(1.0, wt / 0.35))
            font = QFont('Segoe UI', 28, QFont.Weight.Black)
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 7.5)
            p.setFont(font)
            p.setPen(QColor(12, 14, 18))
            p.drawText(QRectF(0, cy + 34.0 + y_off, w, 46), Qt.AlignmentFlag.AlignCenter, 'LEGENDX')
            p.restore()

        p.restore()

        # Crisp subtle ceramic border
        p.setClipping(False)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(218, 224, 234, 220), 1.5))
        p.drawRoundedRect(card, 28, 28)
