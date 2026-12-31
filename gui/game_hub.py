"""Ultra-minimal Luxury Ceramic White Game Selector View for LegendX (near-zero text)."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from .resources import resource_path


HUB_VIEW_QSS = """
QWidget#UltraMinimalHub {
    background: transparent;
}
QFrame#MinimalTile {
    background: rgba(255, 255, 255, 0.96);
    border: 1px solid #e2e7f0;
    border-radius: 32px;
}
QFrame#MinimalTile:hover {
    background: #ffffff;
    border: 1.5px solid #0c0e12;
}
QFrame#MinimalHalo {
    background: #f5f7fb;
    border: 1px solid #eaedf4;
    border-radius: 56px;
}
QLabel#MinimalTileLabel {
    color: #0c0e12;
    font-size: 16px;
    font-weight: 800;
    letter-spacing: 3.5px;
}
"""


class _MinimalGameTile(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, game: str, icon_file: str, label: str, parent=None):
        super().__init__(parent)
        self._game = game
        self.setObjectName('MinimalTile')
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setFixedSize(280, 300)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(38)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(15, 23, 42, 20))
        self.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 34, 24, 30)
        lay.setSpacing(24)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        halo = QFrame(self)
        halo.setObjectName('MinimalHalo')
        halo.setFixedSize(112, 112)
        hlay = QVBoxLayout(halo)
        hlay.setContentsMargins(0, 0, 0, 0)
        icon_lbl = QLabel(halo)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap(resource_path('official', icon_file))
        if not pix.isNull():
            icon_lbl.setPixmap(
                pix.scaled(
                    72,
                    72,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        hlay.addWidget(icon_lbl)
        lay.addWidget(halo, alignment=Qt.AlignmentFlag.AlignCenter)

        lbl = QLabel(label, self)
        lbl.setObjectName('MinimalTileLabel')
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(lbl)

        self.status_badge = QLabel('', self)
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_badge.setStyleSheet(
            'background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0;'
            'border-radius: 999px; padding: 3px 12px; font-size: 11px; font-weight: 800;'
        )
        self.status_badge.hide()
        lay.addWidget(self.status_badge, alignment=Qt.AlignmentFlag.AlignCenter)

    def set_status_badge(self, text: str = '', active: bool = False):
        if text:
            self.status_badge.setText(str(text))
            if active:
                self.status_badge.setStyleSheet(
                    'background: #ecfdf5; color: #047857; border: 1px solid #a7f3d0;'
                    'border-radius: 999px; padding: 3px 12px; font-size: 11px; font-weight: 800;'
                )
            else:
                self.status_badge.setStyleSheet(
                    'background: #f1f5f9; color: #475569; border: 1px solid #cbd5e1;'
                    'border-radius: 999px; padding: 3px 12px; font-size: 11px; font-weight: 700;'
                )
            self.status_badge.show()
        else:
            self.status_badge.hide()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._game)
        super().mousePressEvent(event)


class GameHubView(QWidget):
    """Embedded ultra-minimal game selector inside the single frameless LegendX window."""

    game_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('UltraMinimalHub')
        self.setStyleSheet(HUB_VIEW_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 24, 40, 48)
        root.setSpacing(34)

        root.addStretch(1)

        # Single crisp LegendX mark at top (no walls of text)
        logo = QLabel(self)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap(resource_path('icons', 'LegendX_logo.png'))
        if pix.isNull():
            pix = QPixmap(resource_path('icons', 'LegendX.png'))
        if not pix.isNull():
            logo.setPixmap(
                pix.scaled(
                    44,
                    44,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            root.addWidget(logo, alignment=Qt.AlignmentFlag.AlignCenter)

        # Two iconic pure-white tiles: CC -> LEGENDS, DS -> DOKKAN
        tiles = QHBoxLayout()
        tiles.setSpacing(36)
        tiles.addStretch(1)

        dbl_tile = _MinimalGameTile('dbl', 'chrono_crystal.webp', 'LEGENDS', self)
        dbl_tile.clicked.connect(self.game_selected.emit)
        dokkan_tile = _MinimalGameTile('dokkan', 'dragon_stone.png', 'DOKKAN', self)
        dokkan_tile.clicked.connect(self.game_selected.emit)
        self._tiles = {'dbl': dbl_tile, 'dokkan': dokkan_tile}

        tiles.addWidget(dbl_tile)
        tiles.addWidget(dokkan_tile)
        tiles.addStretch(1)
        root.addLayout(tiles)

        self.hint_label = QLabel('Farm both Legends & Dokkan at the same time — switching games keeps active farms running!', self)
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setStyleSheet('color: #64748b; font-size: 12px; font-weight: 600;')
        root.addWidget(self.hint_label)

        root.addStretch(1)

    def update_live_status(self, quota_info: dict):
        if not isinstance(quota_info, dict):
            return
        for game_key in ('dbl', 'dokkan'):
            tile = self._tiles.get(game_key)
            if tile is None:
                continue
            st = quota_info.get(game_key) if isinstance(quota_info.get(game_key), dict) else {}
            used = int(quota_info.get(f'used_{game_key}') or st.get('active_count') or 0)
            busy = bool(st.get('busy'))
            loaded = bool(st.get('loaded'))
            sname = str(st.get('save_name') or '').strip()
            if used > 0 or busy:
                n = max(1, used)
                tile.set_status_badge(f'● FARMING ({n} active)', active=True)
            elif loaded and sname:
                tile.set_status_badge(f'Connected: {sname}', active=False)
            else:
                tile.set_status_badge('', active=False)


class GameHubDialog(QDialog):
    """Fallback frameless dialog wrapper if ever invoked standalone."""

    def __init__(self, license_info: dict = None, quota_info: dict = None, parent=None):
        super().__init__(parent)
        self.selected_game = ''
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setStyleSheet(
            'QDialog { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #e7ebf2, stop:1 #f4f6fa); }'
        )
        self.resize(760, 480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        view = GameHubView(self)
        view.game_selected.connect(self._pick)
        lay.addWidget(view)

    def _pick(self, game: str):
        self.selected_game = game
        self.accept()
