"""Minimal Ceramic White Subscription & Account Info modal for LegendX."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QCursor
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)


SUB_DIALOG_QSS = """
QDialog#SubInfoDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #e7ebf2, stop:1 #f4f6fa);
    color: #0c0e12;
}
QFrame#SubCard {
    background: #ffffff;
    border: 1px solid #dce1ea;
    border-radius: 22px;
}
QLabel#SubTitle {
    color: #000000;
    font-size: 17px;
    font-weight: 900;
    letter-spacing: 2px;
}
QLabel#SubFieldLabel {
    color: #64748b;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.8px;
}
QLabel#SubFieldVal {
    color: #0c0e12;
    font-size: 13.5px;
    font-weight: 700;
}
QLabel#StatusPill {
    background: #ecfdf5;
    color: #059669;
    border: 1px solid #a7f3d0;
    border-radius: 999px;
    padding: 3px 11px;
    font-size: 11px;
    font-weight: 800;
}
QFrame#TierBox {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 14px;
}
QFrame#TierBoxActive {
    background: #0c0e12;
    border: 1.5px solid #0c0e12;
    border-radius: 14px;
}
QPushButton#PrimaryBtn {
    background: #0c0e12;
    color: #ffffff;
    border: none;
    border-radius: 11px;
    padding: 10px 16px;
    font-size: 12.5px;
    font-weight: 700;
}
QPushButton#PrimaryBtn:hover { background: #1f2937; }
QPushButton#GhostBtn {
    background: #f1f5f9;
    color: #0c0e12;
    border: 1px solid #dbe2ec;
    border-radius: 11px;
    padding: 10px 16px;
    font-size: 12.5px;
    font-weight: 700;
}
QPushButton#GhostBtn:hover { background: #e2e8f0; }
"""


class SubscriptionInfoDialog(QDialog):
    """Shows buyer email, remaining days, shared plan, HWID, key, and upgrade/renew action."""

    upgrade_requested = pyqtSignal()

    def __init__(self, license_info: dict = None, quota_info: dict = None, parent=None):
        super().__init__(parent)
        self.setObjectName('SubInfoDialog')
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setFixedWidth(500)
        self.setStyleSheet(SUB_DIALOG_QSS)

        lic = license_info or {}
        quota = quota_info or {}
        email = str(lic.get('email') or '—')
        status = str(lic.get('status') or 'active').upper()
        rem_text = str(lic.get('remaining_text') or '—')
        expires_at = str(lic.get('expires_at') or '—')
        max_c = int(quota.get('max_concurrent') or lic.get('max_concurrent') or 10)
        used_dbl = int(quota.get('used_dbl') or 0)
        used_dok = int(quota.get('used_dokkan') or 0)
        total_used = int(quota.get('total_used') or (used_dbl + used_dok))
        key_raw = str(lic.get('license_key') or '')
        key_masked = (key_raw[:9] + '•••••' + key_raw[-5:]) if len(key_raw) > 14 else (key_raw or '—')
        hwid_raw = str(lic.get('hwid') or '')
        hwid_short = (hwid_raw[:16] + '…') if len(hwid_raw) > 16 else (hwid_raw or '—')
        hwid_cd = str(lic.get('hwid_cooldown_text') or 'Ready')

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)

        card = QFrame(self)
        card.setObjectName('SubCard')
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(15, 23, 42, 26))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)

        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 22, 24, 22)
        lay.setSpacing(16)

        # Header row
        hdr = QHBoxLayout()
        title = QLabel('ACCOUNT INFO', card)
        title.setObjectName('SubTitle')
        hdr.addWidget(title)
        pill = QLabel(status, card)
        pill.setObjectName('StatusPill')
        hdr.addSpacing(8)
        hdr.addWidget(pill)
        hdr.addStretch(1)
        close_x = QPushButton('×', card)
        close_x.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        close_x.setStyleSheet(
            'QPushButton { background: transparent; border: none; color: #64748b; font-size: 18px; font-weight: 700; min-width: 28px; }'
            'QPushButton:hover { color: #0c0e12; }'
        )
        close_x.clicked.connect(self.reject)
        hdr.addWidget(close_x)
        lay.addLayout(hdr)

        # Details grid
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(12)

        def _add_field(row: int, col: int, lbl: str, val: str):
            box = QVBoxLayout()
            box.setSpacing(2)
            l = QLabel(lbl, card)
            l.setObjectName('SubFieldLabel')
            v = QLabel(val, card)
            v.setObjectName('SubFieldVal')
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(l)
            box.addWidget(v)
            grid.addLayout(box, row, col)

        _add_field(0, 0, 'Email', email)
        _add_field(0, 1, 'Remaining Time', rem_text)
        _add_field(1, 0, 'Expires', expires_at)
        _add_field(1, 1, 'Shared Pool Active', f'{total_used} / {max_c}  (DBL {used_dbl} · Dokkan {used_dok})')
        _add_field(2, 0, 'License Key', key_masked)
        _add_field(2, 1, 'Device Lock', f'{hwid_short} ({hwid_cd})')
        lay.addLayout(grid)

        # Subscription tiers visual row (10 / 25 / 50 shared slots)
        tier_hdr = QLabel('SUBSCRIPTION PLANS (SHARED LEGENDS + DOKKAN)', card)
        tier_hdr.setObjectName('SubFieldLabel')
        lay.addWidget(tier_hdr)

        tiers_row = QHBoxLayout()
        tiers_row.setSpacing(10)
        for t_val, t_name in ((10, 'Starter'), (25, 'Pro'), (50, 'Ultra')):
            is_cur = (max_c == t_val)
            tb = QFrame(card)
            tb.setObjectName('TierBoxActive' if is_cur else 'TierBox')
            tl = QVBoxLayout(tb)
            tl.setContentsMargins(12, 10, 12, 10)
            tl.setSpacing(2)
            fg = '#ffffff' if is_cur else '#0c0e12'
            sub_fg = '#cbd5e1' if is_cur else '#64748b'
            a = QLabel(f'{t_val} Slots', tb)
            a.setStyleSheet(f'color: {fg}; font-size: 14px; font-weight: 800;')
            a.setAlignment(Qt.AlignmentFlag.AlignCenter)
            b = QLabel('Current Plan' if is_cur else t_name, tb)
            b.setStyleSheet(f'color: {sub_fg}; font-size: 11px; font-weight: 600;')
            b.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tl.addWidget(a)
            tl.addWidget(b)
            tiers_row.addWidget(tb, 1)
        lay.addLayout(tiers_row)

        # Action buttons
        btns = QHBoxLayout()
        btns.setSpacing(10)
        if key_raw:
            copy_btn = QPushButton('Copy Key', card)
            copy_btn.setObjectName('GhostBtn')
            copy_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(key_raw))
            btns.addWidget(copy_btn)

        upgrade_btn = QPushButton('Upgrade / Activate New Key', card)
        upgrade_btn.setObjectName('PrimaryBtn')
        upgrade_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        upgrade_btn.clicked.connect(self._on_upgrade)
        btns.addWidget(upgrade_btn, 1)
        lay.addLayout(btns)

    def _on_upgrade(self):
        self.upgrade_requested.emit()
        self.accept()
