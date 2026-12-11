"""Luxury 2026 Minimal Pure-White License Activation, Sign In & Reset dialog."""

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QSettings, QTimer, Qt
import time
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from utils import license_client
from .ambient_orbs import FloatingOrbsOverlay


DIALOG_QSS = """
QDialog#MinimalLicenseDialog {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #e7ebf2, stop:1 #f4f6fa);
}
QFrame#FloatingCard {
    background: #ffffff;
    border: 1px solid #dce1ea;
    border-radius: 26px;
}
QFrame#FloatingCard QStackedWidget, QWidget#FormPage {
    background: #ffffff;
}
QLabel#BrandMark {
    background: #0d0f12;
    color: #ffffff;
    border-radius: 13px;
    font-size: 14pt;
    font-weight: 800;
}
QLabel#MinTitle {
    color: #0d0f12;
    font-size: 21pt;
    font-weight: 700;
}
QLabel#MinSubtitle {
    color: #7a8190;
    font-size: 10pt;
    font-weight: 400;
}
QFrame#SegmentTrack {
    background: #f2f3f6;
    border: 0;
    border-radius: 12px;
}
QPushButton#SegmentBtn {
    background: transparent;
    border: 0;
    border-radius: 9px;
    color: #6d7482;
    font-size: 9.5pt;
    font-weight: 600;
    min-height: 36px;
    padding: 0 18px;
}
QPushButton#SegmentBtn:hover {
    color: #0d0f12;
}
QPushButton#SegmentBtn:checked {
    background: #ffffff;
    border: 1px solid #e4e7ed;
    color: #0d0f12;
    font-weight: 700;
}
QLineEdit#MinInput {
    background: #f6f7f9;
    border: 1px solid #eceef2;
    border-radius: 12px;
    color: #0d0f12;
    font-size: 10pt;
    min-height: 44px;
    padding: 0 16px;
}
QLineEdit#MinInput:hover {
    background: #f0f2f5;
    border-color: #dfe2e8;
}
QLineEdit#MinInput:focus {
    background: #ffffff;
    border: 1.5px solid #0d0f12;
}
QPushButton#MinPrimary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #232730, stop:1 #0c0e12);
    border: 1px solid #0c0e12;
    border-radius: 13px;
    color: #ffffff;
    font-size: 10.5pt;
    font-weight: 700;
    min-height: 48px;
}
QPushButton#MinPrimary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #323744, stop:1 #161920);
}
QPushButton#MinPrimary:pressed {
    background: #000000;
}
QPushButton#MinPrimary:disabled {
    background: #d9dde5;
    color: #8f96a3;
}
QPushButton#MinLink {
    background: transparent;
    border: 0;
    color: #646b78;
    font-size: 9pt;
    font-weight: 600;
    min-height: 26px;
    padding: 0 6px;
}
QPushButton#MinLink:hover {
    color: #0d0f12;
}
QLabel#MinFeedback {
    font-size: 9pt;
    font-weight: 600;
}
QLabel#MinFooter {
    color: #9ba2af;
    font-size: 8.5pt;
}
"""


class LicenseDialog(QDialog):
    """Elevated 2026 minimal white dialog with Activate, Sign In, and Forgot Password."""

    def __init__(self, initial_error: str = '', default_tab: int = None, parent=None):
        super().__init__(parent)
        self.license_info = None
        self.setObjectName('MinimalLicenseDialog')
        self.setWindowTitle('LegendX')
        from .resources import icon as _res_icon, resource_path as _res_path
        self.setWindowIcon(_res_icon('app'))
        self.setModal(True)
        self.setFixedSize(900, 580)
        self.setStyleSheet(DIALOG_QSS)
        self.orbs = FloatingOrbsOverlay(self, count=18, opacity_scale=1.25)
        self.orbs.lower()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 28, 0, 20)
        outer.setSpacing(14)

        outer.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        card = QFrame()
        card.setObjectName('FloatingCard')
        card.setFixedWidth(480)
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(42)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(15, 23, 42, 24))
        card.setGraphicsEffect(shadow)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(40, 34, 40, 32)
        layout.setSpacing(12)

        # LegendX earthquake-X brand mark
        mark_row = QHBoxLayout()
        mark_row.addStretch(1)
        mark = QLabel()
        mark.setFixedSize(54, 54)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        from PyQt6.QtGui import QPixmap
        lx_png = _res_path('icons', 'LegendX_logo.png')
        pix = QPixmap(lx_png)
        if not pix.isNull():
            mark.setPixmap(pix.scaled(52, 52, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            mark.setStyleSheet('background: transparent; border: none;')
        else:
            mark.setText('X')
            mark.setObjectName('BrandMark')
        mark_row.addWidget(mark)
        mark_row.addStretch(1)
        layout.addLayout(mark_row)

        layout.addSpacing(2)

        self.title_label = QLabel('Activate license')
        self.title_label.setObjectName('MinTitle')
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel('Enter your key and create your account')
        self.subtitle_label.setObjectName('MinSubtitle')
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.subtitle_label)

        layout.addSpacing(6)

        # Minimal pill segment control
        self.track = QFrame()
        self.track.setObjectName('SegmentTrack')
        track_layout = QHBoxLayout(self.track)
        track_layout.setContentsMargins(4, 4, 4, 4)
        track_layout.setSpacing(4)

        self.tab_activate_btn = QPushButton('Activate Key')
        self.tab_activate_btn.setObjectName('SegmentBtn')
        self.tab_activate_btn.setCheckable(True)
        self.tab_activate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tab_activate_btn.clicked.connect(lambda: self._switch_tab(0))

        self.tab_login_btn = QPushButton('Sign In')
        self.tab_login_btn.setObjectName('SegmentBtn')
        self.tab_login_btn.setCheckable(True)
        self.tab_login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tab_login_btn.clicked.connect(lambda: self._switch_tab(1))

        track_layout.addWidget(self.tab_activate_btn)
        track_layout.addWidget(self.tab_login_btn)
        layout.addWidget(self.track)

        layout.addSpacing(4)

        self.stack = QStackedWidget()

        # Tab 0: Activate Key
        act_page = QWidget()
        act_page.setObjectName('FormPage')
        act_layout = QVBoxLayout(act_page)
        act_layout.setContentsMargins(0, 0, 0, 0)
        act_layout.setSpacing(11)

        self.act_key = QLineEdit()
        self.act_key.setObjectName('MinInput')
        self.act_key.setPlaceholderText('License key  (LGX-XXXXX-XXXXX-XXXXX-XXXXX)')

        self.act_email = QLineEdit()
        self.act_email.setObjectName('MinInput')
        self.act_email.setPlaceholderText('Email address')

        self.act_pass = QLineEdit()
        self.act_pass.setObjectName('MinInput')
        self.act_pass.setPlaceholderText('Create password  (min 6 characters)')
        self.act_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.act_pass.returnPressed.connect(self._do_activate)

        self.act_submit = QPushButton('Activate')
        self.act_submit.setObjectName('MinPrimary')
        self.act_submit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.act_submit.clicked.connect(self._do_activate)

        act_layout.addWidget(self.act_key)
        act_layout.addWidget(self.act_email)
        act_layout.addWidget(self.act_pass)
        act_layout.addSpacing(4)
        act_layout.addWidget(self.act_submit)
        self.stack.addWidget(act_page)

        # Tab 1: Sign In
        login_page = QWidget()
        login_page.setObjectName('FormPage')
        login_layout = QVBoxLayout(login_page)
        login_layout.setContentsMargins(0, 0, 0, 0)
        login_layout.setSpacing(11)

        self.login_email = QLineEdit()
        self.login_email.setObjectName('MinInput')
        self.login_email.setPlaceholderText('Email address')

        self.login_pass = QLineEdit()
        self.login_pass.setObjectName('MinInput')
        self.login_pass.setPlaceholderText('Password')
        self.login_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.login_pass.returnPressed.connect(self._do_login)

        self.login_submit = QPushButton('Continue')
        self.login_submit.setObjectName('MinPrimary')
        self.login_submit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.login_submit.clicked.connect(self._do_login)

        self.forgot_link = QPushButton('Forgot password?')
        self.forgot_link.setObjectName('MinLink')
        self.forgot_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.forgot_link.clicked.connect(self._open_forgot)

        login_layout.addWidget(self.login_email)
        login_layout.addWidget(self.login_pass)
        login_layout.addSpacing(4)
        login_layout.addWidget(self.login_submit)
        login_layout.addWidget(self.forgot_link, 0, Qt.AlignmentFlag.AlignCenter)
        login_layout.addStretch(1)
        self.stack.addWidget(login_page)

        # Tab 2: Forgot Password (Email 6-digit code + New Password)
        reset_page = QWidget()
        reset_page.setObjectName('FormPage')
        reset_layout = QVBoxLayout(reset_page)
        reset_layout.setContentsMargins(0, 0, 0, 0)
        reset_layout.setSpacing(10)

        email_row = QHBoxLayout()
        email_row.setSpacing(8)
        self.reset_email = QLineEdit()
        self.reset_email.setObjectName('MinInput')
        self.reset_email.setPlaceholderText('Registered email address')
        self.send_code_btn = QPushButton('Send code')
        self.send_code_btn.setObjectName('MinPrimary')
        self.send_code_btn.setFixedWidth(112)
        self.send_code_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_code_btn.clicked.connect(self._do_send_code)
        email_row.addWidget(self.reset_email, 1)
        email_row.addWidget(self.send_code_btn)

        self.reset_code = QLineEdit()
        self.reset_code.setObjectName('MinInput')
        self.reset_code.setPlaceholderText('6-digit code from email')

        self.reset_new_pass = QLineEdit()
        self.reset_new_pass.setObjectName('MinInput')
        self.reset_new_pass.setPlaceholderText('New password  (min 6 characters)')
        self.reset_new_pass.setEchoMode(QLineEdit.EchoMode.Password)
        self.reset_new_pass.returnPressed.connect(self._do_confirm_reset)

        self.reset_submit = QPushButton('Update Password')
        self.reset_submit.setObjectName('MinPrimary')
        self.reset_submit.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_submit.clicked.connect(self._do_confirm_reset)

        self.back_login_link = QPushButton('← Back to Sign In')
        self.back_login_link.setObjectName('MinLink')
        self.back_login_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_login_link.clicked.connect(lambda: self._switch_tab(1))

        reset_layout.addLayout(email_row)
        reset_layout.addWidget(self.reset_code)
        reset_layout.addWidget(self.reset_new_pass)
        reset_layout.addWidget(self.reset_submit)
        reset_layout.addWidget(self.back_login_link, 0, Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(reset_page)

        layout.addWidget(self.stack)

        self.error_label = QLabel(initial_error)
        self.error_label.setObjectName('MinFeedback')
        self.error_label.setWordWrap(True)
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._set_feedback(initial_error, ok=False)
        layout.addWidget(self.error_label)

        center_row.addWidget(card)
        center_row.addStretch(1)
        outer.addLayout(center_row)

        outer.addStretch(1)

        footer = QLabel(f'Device  •  {license_client.get_hwid()[:16]}')
        footer.setObjectName('MinFooter')
        footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(footer)

        self._lock_settings = QSettings('LegendX', 'LegendX')
        self._lockout_timer = QTimer(self)
        self._lockout_timer.setInterval(1000)
        self._lockout_timer.timeout.connect(self._refresh_key_lockout)
        self._refresh_key_lockout()

        saved = license_client.load_saved_session().get('license') or {}
        if saved.get('email'):
            self.login_email.setText(str(saved['email']))
        if default_tab in (0, 1):
            self._switch_tab(default_tab)
        elif saved.get('email'):
            self._switch_tab(1)
        else:
            self._switch_tab(0)

    def _set_feedback(self, text: str, ok: bool = False):
        color = '#0b7a4b' if ok else '#d92632'
        self.error_label.setStyleSheet(f'color: {color}; font-size: 9pt; font-weight: 600;')
        self.error_label.setText(text or '')

    def _switch_tab(self, index: int):
        changed = self.stack.currentIndex() != index
        self.stack.setCurrentIndex(index)
        self.track.setVisible(index in (0, 1))
        self.tab_activate_btn.setChecked(index == 0)
        self.tab_login_btn.setChecked(index == 1)
        if index == 0:
            self.title_label.setText('Activate license')
            self.subtitle_label.setText('Enter your key and create your account')
        elif index == 1:
            self.title_label.setText('Welcome back')
            self.subtitle_label.setText('Sign in with your registered email')
        else:
            self.title_label.setText('Reset password')
            self.subtitle_label.setText('We will email you a 6-digit verification code')
        if changed and self.isVisible():
            w = self.stack.currentWidget()
            eff = QGraphicsOpacityEffect(w)
            w.setGraphicsEffect(eff)
            anim = QPropertyAnimation(eff, b'opacity', self)
            anim.setDuration(220)
            anim.setStartValue(0.25)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(lambda: w.setGraphicsEffect(None))
            self._tab_anim = anim
            anim.start()

    def _open_forgot(self):
        self._set_feedback('')
        if self.login_email.text().strip() and not self.reset_email.text().strip():
            self.reset_email.setText(self.login_email.text().strip())
        self._switch_tab(2)

    def _key_lockout_remaining(self) -> int:
        try:
            until = float(self._lock_settings.value('auth/key_locked_until', 0.0) or 0.0)
        except (TypeError, ValueError):
            until = 0.0
        rem = int(until - time.time())
        return max(0, rem)

    def _apply_key_lockout(self, seconds: int):
        secs = max(60, int(seconds or 1800))
        self._lock_settings.setValue('auth/key_locked_until', time.time() + secs)
        self._lock_settings.setValue('auth/key_attempts', 5)
        self._lock_settings.sync()
        self._refresh_key_lockout()

    def _clear_key_lockout(self):
        self._lock_settings.setValue('auth/key_locked_until', 0.0)
        self._lock_settings.setValue('auth/key_attempts', 0)
        self._lock_settings.sync()
        self._refresh_key_lockout()

    def _refresh_key_lockout(self):
        rem = self._key_lockout_remaining()
        locked = rem > 0
        self.act_key.setEnabled(not locked)
        self.act_submit.setEnabled(not locked)
        if locked:
            mins, secs = divmod(rem, 60)
            self.act_submit.setText(f'Locked ({mins:02d}:{secs:02d})')
            if self.stack.currentIndex() == 0:
                self._set_feedback(f'Too many invalid key attempts. Locked for {mins}m {secs:02d}s.', ok=False)
            if not self._lockout_timer.isActive():
                self._lockout_timer.start()
        else:
            self.act_submit.setText('Activate && Continue')
            if self._lockout_timer.isActive():
                self._lockout_timer.stop()
                self._lock_settings.setValue('auth/key_attempts', 0)
                self._lock_settings.sync()
                if self.stack.currentIndex() == 0:
                    self._set_feedback('')

    def _set_busy(self, busy: bool):
        for btn in (self.login_submit, self.send_code_btn, self.reset_submit):
            btn.setEnabled(not busy)
        if busy:
            self.act_submit.setEnabled(False)
        else:
            self._refresh_key_lockout()

    def _do_activate(self):
        rem = self._key_lockout_remaining()
        if rem > 0:
            self._refresh_key_lockout()
            return
        self._set_feedback('')
        self._set_busy(True)
        try:
            res = license_client.activate_key(
                self.act_key.text(),
                self.act_email.text(),
                self.act_pass.text(),
            )
            if res.get('ok'):
                self._clear_key_lockout()
                self.license_info = res.get('license') or {}
                self.accept()
                return
            locked_secs = int(res.get('locked_seconds') or 0)
            if locked_secs > 0:
                self._apply_key_lockout(locked_secs)
                return
            err_msg = str(res.get('error') or 'Activation failed.')
            if 'invalid license key' in err_msg.lower() or 'not found' in err_msg.lower():
                attempts = int(self._lock_settings.value('auth/key_attempts', 0) or 0) + 1
                self._lock_settings.setValue('auth/key_attempts', attempts)
                self._lock_settings.sync()
                if attempts >= 5:
                    self._apply_key_lockout(30 * 60)
                    return
            self._set_feedback(err_msg, ok=False)
        finally:
            self._set_busy(False)

    def _do_login(self):
        self._set_feedback('')
        self._set_busy(True)
        try:
            res = license_client.login_account(
                self.login_email.text(),
                self.login_pass.text(),
            )
            if res.get('ok'):
                self.license_info = res.get('license') or {}
                self.accept()
                return
            self._set_feedback(str(res.get('error') or 'Login failed.'), ok=False)
        finally:
            self._set_busy(False)

    def _do_send_code(self):
        self._set_feedback('')
        self._set_busy(True)
        try:
            res = license_client.request_password_reset(self.reset_email.text())
            if res.get('ok'):
                self._set_feedback(str(res.get('message') or 'Reset code sent! Check your email.'), ok=True)
            else:
                self._set_feedback(str(res.get('error') or 'Could not send reset code.'), ok=False)
        finally:
            self._set_busy(False)

    def _do_confirm_reset(self):
        self._set_feedback('')
        self._set_busy(True)
        try:
            res = license_client.confirm_password_reset(
                self.reset_email.text(),
                self.reset_code.text(),
                self.reset_new_pass.text(),
            )
            if res.get('ok'):
                self.login_email.setText(self.reset_email.text().strip())
                self.login_pass.clear()
                self.reset_code.clear()
                self.reset_new_pass.clear()
                self._switch_tab(1)
                self._set_feedback(str(res.get('message') or 'Password updated! Sign in now.'), ok=True)
            else:
                self._set_feedback(str(res.get('error') or 'Reset failed.'), ok=False)
        finally:
            self._set_busy(False)


def ensure_licensed(app, force_prompt: bool = False, default_tab: int = None) -> dict:
    """Validate saved license or show Activation/Login dialog. Returns license dict or None."""
    cfg = license_client.load_license_config()
    if not cfg.get('enabled', True):
        return {'status': 'bypassed', 'remaining_text': 'Unlimited'}

    initial_err = ''
    if not force_prompt:
        check = license_client.validate_saved_session()
        if check.get('ok'):
            return check.get('license') or {}
        if license_client.load_saved_session().get('token'):
            initial_err = str(check.get('error') or '')

    dlg = LicenseDialog(initial_error=initial_err, default_tab=default_tab)
    if dlg.exec() == QDialog.DialogCode.Accepted and dlg.license_info is not None:
        return dlg.license_info
    return None
