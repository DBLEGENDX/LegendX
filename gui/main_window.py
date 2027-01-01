from datetime import datetime
import os
from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QSettings, QSignalBlocker, QSize, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QAbstractButton, QButtonGroup, QComboBox, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSplitter, QStackedWidget, QTableWidget, QVBoxLayout, QWidget
from . i18n import SUPPORTED_LANGUAGES
from . i18n import normalize_language
from . i18n import tr
from . i18n import tr_source
from . pages import AccountInfoDialog
from . pages import AccountsPage
from . pages import FarmPage
from . pages import HomePage
from . multifarm_page import MultiFarmPage
from . pages import MissionsPage
from . pages import SettingsPage
from . pages import SummonsPage
from . pages import VisualTeamsPage
from . resources import icon
from . resources import resource_path
from . widgets import LogPanel
from . ambient_orbs import FloatingOrbsOverlay
from . discord_rpc import DiscordRPCClient
from . game_hub import GameHubView

I18N_SKIP = '_i18n_skip'


class _DraggableTopBar(QFrame):
    """Frameless top bar supporting drag-to-move and double-click maximize/restore."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._win = window
        self._drag_pos = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if self._win.isMaximized():
                self._win.showNormal()
                self._drag_pos = event.position().toPoint()
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._win.isMaximized():
                self._win.showNormal()
            else:
                self._win.showMaximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class _DailyLogFile:
    """Buffered daily log file: one open/append per flush instead of per line."""
    def __init__(self, directory):
        self._directory = directory
        self._pending = []

    def write(self, level, message):
        stamp = datetime.now()
        self._pending.append((stamp, '[{}] [{}] {}\n'.format(stamp.strftime('%H:%M:%S'), level.upper(), message)))
        if len(self._pending) >= 500:
            self.flush()

    def flush(self):
        if not self._pending:
            return None
        pending, self._pending = self._pending, []
        try:
            os.makedirs(self._directory, exist_ok=True)
            by_day = {}
            for stamp, line in pending:
                by_day.setdefault(stamp.strftime('%Y-%m-%d'), []).append(line)
            for day, lines in by_day.items():
                path = os.path.join(self._directory, 'dbl-{}.log'.format(day))
                with open(path, 'a', encoding='utf-8') as stream:
                    stream.writelines(lines)
        except OSError:
            pass


class MainWindow(QMainWindow):
    license_logout_requested = pyqtSignal()
    switch_game_requested = pyqtSignal()
    subscription_info_requested = pyqtSignal()
    FARM_ACTIONS = {'automissions', 'run_all_farm', 'run_auto_missions', 'run_boss_rush', 'run_coop_auto', 'run_events', 'run_gems_farm', 'run_raid_auto', 'run_stage_repeated', 'run_story'}
    ACCOUNT_LOAD_ACTIONS = frozenset({'create_fresh_account', 'load_account', 'load_ecd_file', 'login_bandai', 'login_google'})
    # (internal key, icon, page class, translation key)
    PAGE_DEFINITIONS = (('home', 'home', HomePage, 'nav.home'), ('accounts', 'account', AccountsPage, 'nav.accounts'), ('farm', 'farm', FarmPage, 'nav.farm'), ('multifarm', 'farm', MultiFarmPage, 'nav.multifarm'), ('missions', 'mission', MissionsPage, 'nav.missions'), ('teams', 'team', VisualTeamsPage, 'nav.teams'), ('summons', 'summon', SummonsPage, 'nav.summons'), ('settings', 'settings', SettingsPage, 'nav.settings'))
    LANGUAGE_ORDER = ('en', 'fr', 'it', 'es')
    PAGE_MAX_WIDTH = 1180

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.language = 'en'
        self._connected = False
        self._busy = False
        self._ready = False
        self._status_key = 'status.engine_waiting'
        self._language_sync = False
        self._centred_once = False
        self._account_info_dialog = None
        self._summary_pending = False
        self._summary_refresh_requested = False
        self._account_hydrated_during_load = False
        self._roster_request_pending = False
        self._roster_request_attempted = False
        self._settings = QSettings('LegendX', 'LegendX')
        self._log_file = _DailyLogFile(os.path.join(os.getcwd(), 'logs'))
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setWindowTitle('LegendX')
        self.setWindowIcon(icon('app'))
        self.resize(1280, 820)
        self.setMinimumSize(960, 600)
        root = QWidget()
        root.setObjectName('AppRoot')
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # 1. Sleek Frameless Draggable Top Bar (no native Windows titlebar!)
        outer.addWidget(self._build_topbar())
        # 2. Single-window stack: Index 0 = Ultra-Minimal Game Hub, Index 1 = Full Cockpit
        self.mode_stack = QStackedWidget()
        self.hub_view = GameHubView(self)
        self.hub_view.game_selected.connect(self._on_hub_game_selected)
        self.mode_stack.addWidget(self.hub_view)

        cockpit_host = QWidget()
        cockpit_layout = QVBoxLayout(cockpit_host)
        cockpit_layout.setContentsMargins(0, 0, 0, 0)
        cockpit_layout.setSpacing(0)
        # Split Tesla Cockpit Body (Left Telemetry Pane + Right App Viewport)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_telemetry_panel())
        right = QWidget()
        right.setObjectName('ContentArea')
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self.stack = QStackedWidget()
        self.pages = {}
        for key, _icon_name, page_class, _label_key in self.PAGE_DEFINITIONS:
            page = page_class()
            page.action_requested.connect(self._on_page_action)
            page.setMaximumWidth(self.PAGE_MAX_WIDTH)
            self.pages[key] = page
            host = QWidget()
            host.setObjectName('PageHost')
            host_layout = QHBoxLayout(host)
            host_layout.setContentsMargins(0, 0, 0, 0)
            host_layout.setSpacing(0)
            host_layout.addStretch(1)
            host_layout.addWidget(page, 100)
            host_layout.addStretch(1)
            scroll = QScrollArea()
            scroll.setObjectName('PageScroll')
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(host)
            self.stack.addWidget(scroll)
        self.pages['farm'].stop_requested.connect(self.controller.stop_farm)
        self.pages['multifarm'].log_message.connect(self._on_log_message)
        if getattr(self.controller, 'is_cloud', False):
            self.pages['multifarm'].bind_cloud_controller(self.controller)
            try:
                from . import cloud_controller as _cc_mod, local_saves as _ls_mod
                _local_cfg = _cc_mod.load_local_settings()
                self.pages['settings'].set_settings(_local_cfg)
                if _local_cfg.get('gui_language'):
                    self.language = str(_local_cfg['gui_language'])
                _initial_saves = _ls_mod.list_local_saves()
                self.pages['accounts'].set_accounts(_initial_saves)
                self.pages['multifarm'].set_accounts(_initial_saves)
            except Exception:
                pass
        self.pages['accounts'].info_button.clicked.connect(self._show_account_info)
        if hasattr(self.pages['farm'], 'dokkan_shop_requested') and hasattr(self.pages['teams'], 'open_shop_dialog'):
            self.pages['farm'].dokkan_shop_requested.connect(self.pages['teams'].open_shop_dialog)
        self.pages['farm'].monitor.setProperty(I18N_SKIP, True)
        self.pages['home'].player.setProperty(I18N_SKIP, True)
        self.splitter.addWidget(self.stack)
        self.log_panel = LogPanel()
        self.log_panel.setMinimumHeight(80)
        self.splitter.addWidget(self.log_panel)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([580, 150])
        right_layout.addWidget(self.splitter, 1)
        body.addWidget(right, 1)
        cockpit_layout.addLayout(body, 1)
        # 3. Iconic Tesla Bottom Dock
        cockpit_layout.addWidget(self._build_tesla_dock())
        self.mode_stack.addWidget(cockpit_host)
        self.mode_stack.setCurrentIndex(1)
        outer.addWidget(self.mode_stack, 1)
        self.orbs = FloatingOrbsOverlay(root, count=16, opacity_scale=0.85)
        self.orbs.raise_()
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._update_clock)
        self._clock_timer.start()
        self._update_clock()
        self._translate_timer = QTimer(self)
        self._translate_timer.setSingleShot(True)
        self._translate_timer.setInterval(120)
        self._translate_timer.timeout.connect(lambda: self._translate_widget_tree(self))
        self._log_flush_timer = QTimer(self)
        self._log_flush_timer.setInterval(1000)
        self._log_flush_timer.timeout.connect(self._log_file.flush)
        self._log_flush_timer.start()
        self._restore_layout()
        self._connect_controller()
        self.nav_buttons[0].setChecked(True)
        self._navigate(0)
        self._apply_language('en', persist=False)
        self._account_timer = QTimer(self)
        self._account_timer.setInterval(30000)
        self._account_timer.timeout.connect(self._refresh_account_idle)
        self._account_timer.start()
        self._discord_rpc = DiscordRPCClient()
        self._discord_rpc.start_async()

    # ------------------------------------------------------------------ layout
    def _build_telemetry_panel(self):
        """Left Tesla-style driving/telemetry panel (speedometer CC + battery stamina + Autopilot)."""
        panel = QFrame()
        panel.setObjectName('TelemetryPanel')
        panel.setFixedWidth(258)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_pixmap = QPixmap(resource_path('icons', 'LegendX_logo.png'))
        if logo_pixmap.isNull():
            logo_pixmap = QPixmap(resource_path('icons', 'LegendX.png'))
        if not logo_pixmap.isNull():
            logo.setPixmap(logo_pixmap.scaled(58, 58, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            layout.addWidget(logo)
        brand = QLabel('LEGENDX')
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand.setProperty(I18N_SKIP, True)
        brand.setStyleSheet('font-size: 13pt; font-weight: 900; letter-spacing: 2px; color: #0c0e12;')
        layout.addWidget(brand)

        # Speedometer-style CC & Account card (elevated ceramic card with soft shadow)
        card = QFrame()
        card.setObjectName('TelemetryCard')
        card_shadow = QGraphicsDropShadowEffect(card)
        card_shadow.setBlurRadius(28)
        card_shadow.setOffset(0, 8)
        card_shadow.setColor(QColor(15, 23, 42, 22))
        card.setGraphicsEffect(card_shadow)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 14, 14, 14)
        card_layout.setSpacing(6)

        self.tele_player = QLabel('No account')
        self.tele_player.setObjectName('TelemetryPlayer')
        self.tele_player.setProperty(I18N_SKIP, True)
        self.tele_player.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.tele_player)

        self.tele_meta = QLabel('Select a save to connect')
        self.tele_meta.setObjectName('TelemetryEyebrow')
        self.tele_meta.setProperty(I18N_SKIP, True)
        self.tele_meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.tele_meta)

        card_layout.addSpacing(8)
        self.tele_cc = QLabel('0')
        self.tele_cc.setObjectName('TelemetrySpeed')
        self.tele_cc.setProperty(I18N_SKIP, True)
        self.tele_cc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.tele_cc)

        self.tele_cc_unit = QLabel('CHRONO CRYSTALS')
        self.tele_cc_unit.setObjectName('TelemetryUnit')
        self.tele_cc_unit.setProperty(I18N_SKIP, True)
        self.tele_cc_unit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.tele_cc_unit)

        card_layout.addSpacing(10)
        stamina_row = QHBoxLayout()
        stamina_row.setContentsMargins(0, 0, 0, 0)
        self.tele_stamina_lbl = QLabel('ENERGY')
        self.tele_stamina_lbl.setObjectName('TelemetryEyebrow')
        self.tele_stamina_lbl.setProperty(I18N_SKIP, True)
        self.tele_stamina_text = QLabel('— / —')
        self.tele_stamina_text.setObjectName('TelemetrySubValue')
        self.tele_stamina_text.setProperty(I18N_SKIP, True)
        stamina_row.addWidget(self.tele_stamina_lbl)
        stamina_row.addStretch(1)
        stamina_row.addWidget(self.tele_stamina_text)
        card_layout.addLayout(stamina_row)

        self.tele_stamina_bar = QProgressBar()
        self.tele_stamina_bar.setObjectName('StaminaGauge')
        self.tele_stamina_bar.setRange(0, 10)
        self.tele_stamina_bar.setValue(0)
        self.tele_stamina_bar.setTextVisible(False)
        card_layout.addWidget(self.tele_stamina_bar)

        card_layout.addSpacing(4)
        self.tele_zeni = QLabel('Zeni: —')
        self.tele_zeni.setObjectName('TelemetrySubValue')
        self.tele_zeni.setProperty(I18N_SKIP, True)
        self.tele_zeni.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_layout.addWidget(self.tele_zeni)
        layout.addWidget(card)

        self.tele_full_farm_btn = QPushButton('Full Farm')
        self.tele_full_farm_btn.setObjectName('AutopilotButton')
        self.tele_full_farm_btn.setProperty('accent', True)
        self.tele_full_farm_btn.setIcon(icon('farm'))
        self.tele_full_farm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tele_full_farm_btn.clicked.connect(lambda: self.controller.submit('run_all_farm'))
        layout.addWidget(self.tele_full_farm_btn)

        self.tele_multifarm_btn = QPushButton('Multi-Farm')
        self.tele_multifarm_btn.setObjectName('AutopilotButton')
        self.tele_multifarm_btn.setIcon(icon('farm'))
        self.tele_multifarm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tele_multifarm_btn.clicked.connect(self._open_multifarm)
        layout.addWidget(self.tele_multifarm_btn)

        self.tele_stop_btn = QPushButton('STOP AUTOPILOT')
        self.tele_stop_btn.setObjectName('AutopilotButton')
        self.tele_stop_btn.setProperty('danger', True)
        self.tele_stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tele_stop_btn.setEnabled(False)
        self.tele_stop_btn.clicked.connect(self.controller.stop_farm)
        layout.addWidget(self.tele_stop_btn)

        layout.addStretch(1)
        self.version_label = QLabel('')
        self.version_label.setObjectName('MutedLabel')
        self.version_label.setProperty(I18N_SKIP, True)
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.version_label.setWordWrap(True)
        layout.addWidget(self.version_label)
        return panel

    def _build_tesla_dock(self):
        """Floating rounded ceramic Tesla/macOS capsule dock with drop shadow."""
        host = QWidget()
        host.setObjectName('DockHost')
        host_layout = QHBoxLayout(host)
        host_layout.setContentsMargins(18, 8, 18, 12)
        host_layout.setSpacing(0)

        dock = QFrame()
        dock.setObjectName('TeslaDock')
        dock.setFixedHeight(60)
        dock_shadow = QGraphicsDropShadowEffect(dock)
        dock_shadow.setBlurRadius(30)
        dock_shadow.setOffset(0, 8)
        dock_shadow.setColor(QColor(15, 23, 42, 26))
        dock.setGraphicsEffect(dock_shadow)

        layout = QHBoxLayout(dock)
        layout.setContentsMargins(16, 6, 14, 6)
        layout.setSpacing(6)

        dock_brand = QLabel('LEGENDX')
        dock_brand.setObjectName('DockBrand')
        dock_brand.setProperty(I18N_SKIP, True)
        layout.addWidget(dock_brand)
        layout.addStretch(1)

        self.nav_buttons = []
        group = QButtonGroup(self)
        group.setExclusive(True)
        for index, (_key, icon_name, _page_class, label_key) in enumerate(self.PAGE_DEFINITIONS):
            button = QPushButton(tr(label_key, self.language))
            button.setObjectName('NavButton')
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIcon(icon(icon_name))
            button.setIconSize(QSize(18, 18))
            button.setProperty(I18N_SKIP, True)
            button.clicked.connect((lambda _checked=False, i=index: self._navigate(i)))
            group.addButton(button, index)
            self.nav_buttons.append(button)
            layout.addWidget(button)

        layout.addStretch(1)
        self.orbs_toggle_button = QPushButton('Orbs')
        self.orbs_toggle_button.setObjectName('DockToggleButton')
        self.orbs_toggle_button.setProperty(I18N_SKIP, True)
        self.orbs_toggle_button.setCheckable(True)
        self.orbs_toggle_button.setChecked(True)
        self.orbs_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.orbs_toggle_button.clicked.connect(self._toggle_orbs)
        layout.addWidget(self.orbs_toggle_button)
        self.log_toggle_button = QPushButton('Console ▾')
        self.log_toggle_button.setObjectName('DockToggleButton')
        self.log_toggle_button.setProperty(I18N_SKIP, True)
        self.log_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.log_toggle_button.clicked.connect(self._toggle_log_panel)
        layout.addWidget(self.log_toggle_button)

        host_layout.addWidget(dock, 1)
        return host

    def _toggle_orbs(self):
        enabled = bool(self.orbs_toggle_button.isChecked())
        if hasattr(self, 'orbs'):
            self.orbs.set_orbs_enabled(enabled)

    def _toggle_log_panel(self):
        visible = not self.log_panel.isVisible()
        self.log_panel.setVisible(visible)
        self.log_toggle_button.setText('Console ▾' if visible else 'Console ▴')

    def _open_multifarm(self):
        for index, (key, *_rest) in enumerate(self.PAGE_DEFINITIONS):
            if key == 'multifarm':
                self._navigate(index)
                return None

    def _update_clock(self):
        if hasattr(self, 'clock_label'):
            self.clock_label.setText(datetime.now().strftime('%H:%M'))

    def _build_topbar(self):
        bar = _DraggableTopBar(self)
        bar.setObjectName('TopBar')
        bar.setFixedHeight(44)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(16, 0, 10, 0)
        layout.setSpacing(8)
        self.clock_label = QLabel('', bar)
        self.clock_label.setObjectName('TeslaClock')
        self.clock_label.setProperty(I18N_SKIP, True)
        self.clock_label.hide()
        self.connection_badge = QLabel('', bar)
        self.connection_badge.setObjectName('ConnectionBadge')
        self.connection_badge.setProperty('connected', False)
        self.connection_badge.setProperty(I18N_SKIP, True)
        self.connection_badge.hide()
        self.region_pill = QLabel('', bar)
        self.region_pill.setObjectName('RegionPill')
        self.region_pill.setProperty(I18N_SKIP, True)
        self.region_pill.hide()
        self.top_title = QLabel('', bar)
        self.top_title.setObjectName('TopTitle')
        self.top_title.setProperty(I18N_SKIP, True)
        self.top_title.hide()
        self.status_text = QLabel('', bar)
        self.status_text.setObjectName('MutedLabel')
        self.status_text.setProperty(I18N_SKIP, True)
        self.status_text.hide()
        self.account_info_button = QPushButton(tr('account.info_title', self.language), bar)
        self.account_info_button.setObjectName('TopAccountButton')
        self.account_info_button.setIcon(icon('account'))
        self.account_info_button.setProperty(I18N_SKIP, True)
        self.account_info_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account_info_button.clicked.connect(self._show_account_info)
        self.account_info_button.hide()
        self.logout_button = QPushButton('Log Out')
        self.logout_button.setObjectName('TopAccountButton')
        self.logout_button.setProperty(I18N_SKIP, True)
        self.logout_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logout_button.clicked.connect(self.license_logout_requested.emit)
        self.language_combo = QComboBox()
        self.language_combo.setObjectName('LanguageSelector')
        self.language_combo.setProperty(I18N_SKIP, True)
        self.language_combo.setToolTip('Language')
        self.language_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.language_combo.setMinimumWidth(118)
        self.language_combo.setFixedHeight(30)
        display_codes = {'en': 'English', 'it': 'Italiano', 'fr': 'Français', 'es': 'Español'}
        for code in self.LANGUAGE_ORDER:
            if code in SUPPORTED_LANGUAGES:
                self.language_combo.addItem(display_codes.get(code, code.upper()), code)
        self.topbar_brand = QLabel('LEGENDX', bar)
        self.topbar_brand.setProperty(I18N_SKIP, True)
        self.topbar_brand.setStyleSheet(
            'color: #000000; font-size: 14px; font-weight: 900; letter-spacing: 2.5px; padding-right: 6px;'
        )
        self.game_badge = QLabel('DB LEGENDS', bar)
        self.game_badge.setProperty(I18N_SKIP, True)
        self.game_badge.setStyleSheet(
            'background: #e0f2fe; color: #0369a1; border: 1px solid #7dd3fc;'
            'border-radius: 999px; padding: 3px 12px; font-size: 11px; font-weight: 800;'
        )
        self.switch_game_button = QPushButton('Switch Game', bar)
        self.switch_game_button.setObjectName('TopAccountButton')
        self.switch_game_button.setProperty(I18N_SKIP, True)
        self.switch_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.switch_game_button.clicked.connect(self.switch_game_requested.emit)
        self.subscription_info_button = QPushButton('Account Info', bar)
        self.subscription_info_button.setObjectName('TopAccountButton')
        self.subscription_info_button.setProperty(I18N_SKIP, True)
        self.subscription_info_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.subscription_info_button.clicked.connect(self.subscription_info_requested.emit)
        self.language_combo.currentIndexChanged.connect(self._on_language_selected)
        layout.addWidget(self.topbar_brand, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.game_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.switch_game_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addStretch(1)
        layout.addWidget(self.subscription_info_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.logout_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.language_combo, 0, Qt.AlignmentFlag.AlignVCenter)

        # Minimal frameless window controls (minimize / maximize / close)
        win_btn_qss = (
            'QPushButton { background: transparent; border: none; border-radius: 7px;'
            ' color: #64748b; font-size: 13px; font-weight: 700; min-width: 30px; min-height: 28px; }'
            'QPushButton:hover { background: rgba(15, 23, 42, 0.08); color: #0c0e12; }'
        )
        close_btn_qss = (
            'QPushButton { background: transparent; border: none; border-radius: 7px;'
            ' color: #64748b; font-size: 14px; font-weight: 700; min-width: 30px; min-height: 28px; }'
            'QPushButton:hover { background: #ef4444; color: #ffffff; }'
        )
        btn_min = QPushButton('—', bar)
        btn_min.setProperty(I18N_SKIP, True)
        btn_min.setStyleSheet(win_btn_qss)
        btn_min.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_min.clicked.connect(self.showMinimized)

        btn_max = QPushButton('□', bar)
        btn_max.setProperty(I18N_SKIP, True)
        btn_max.setStyleSheet(win_btn_qss)
        btn_max.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_max.clicked.connect(lambda: self.showNormal() if self.isMaximized() else self.showMaximized())

        btn_close = QPushButton('×', bar)
        btn_close.setProperty(I18N_SKIP, True)
        btn_close.setStyleSheet(close_btn_qss)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.close)

        layout.addSpacing(6)
        layout.addWidget(btn_min, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(btn_max, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(btn_close, 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    def _reset_account_ui(self):
        """Clear loaded-account, busy, and roster/catalog UI state."""
        self._account_hydrated_during_load = False
        self._summary_pending = False
        self._summary_refresh_requested = False
        self._roster_request_pending = False
        self._roster_request_attempted = False
        self._on_busy(False)
        self._set_connected(False)
        self._apply_account_summary({'loaded': False})
        if hasattr(self.pages.get('accounts'), 'bandai_status'):
            self.pages['accounts'].bandai_status.clear()
        visual = self._teams_visual()
        if visual is not None:
            visual.training_status.clear()
            visual._roster_loaded = False
            visual._roster_rows = []
            visual._selected_ids = []
            visual._render_roster()
            visual._render_selected()

    def show_game_hub(self):
        """Show the embedded Game Hub WITHOUT unloading active farms so DBL & Dokkan run together!"""
        if hasattr(self.controller, 'set_polling_paused'):
            self.controller.set_polling_paused(True)
        self.game_badge.hide()
        self.switch_game_button.hide()
        self.logout_button.show()
        self.language_combo.hide()
        self.mode_stack.setCurrentIndex(0)
        if hasattr(self, '_discord_rpc'):
            self._discord_rpc.update('Dragon Ball Legends & Dokkan Bot', 'legendx.site')
        # Refresh live running badges on the LEGENDS / DOKKAN Hub tiles asynchronously
        if hasattr(self.controller, 'fetch_shared_quota') and hasattr(self, 'hub_view'):
            import threading as _th
            def _fetch_hub_badges():
                try:
                    q = self.controller.fetch_shared_quota()
                    if isinstance(q, dict) and q:
                        QTimer.singleShot(0, lambda data=q: self.hub_view.update_live_status(data))
                except Exception:
                    pass
            _th.Thread(target=_fetch_hub_badges, name='LegendXHubBadges', daemon=True).start()

    def _on_hub_game_selected(self, game: str):
        self._reset_account_ui()
        if hasattr(self.controller, 'set_game'):
            self.controller.set_game(game)
        self.apply_game_mode(game)
        if hasattr(self.controller, 'set_polling_paused'):
            self.controller.set_polling_paused(False)
        self.game_badge.show()
        self.switch_game_button.show()
        self.logout_button.show()
        self.language_combo.show()
        self.mode_stack.setCurrentIndex(1)

    def apply_game_mode(self, game: str):
        """Adapt cockpit branding, telemetry units, and local saves for DBL vs Dokkan."""
        is_dokkan = str(game or 'dbl').strip().lower() == 'dokkan'
        if is_dokkan:
            self.setWindowTitle('LegendX Hub — DBZ Dokkan Battle')
            self.tele_cc_unit.setText('DRAGON STONES')
            self.tele_stamina_lbl.setText('ACT')
            self.game_badge.setText('DBZ DOKKAN BATTLE')
            self.game_badge.setStyleSheet(
                'background: #fef3c7; color: #b45309; border: 1px solid #fcd34d;'
                'border-radius: 999px; padding: 3px 12px; font-size: 11px; font-weight: 800;'
            )
        else:
            self.setWindowTitle('LegendX Hub — Dragon Ball Legends')
            self.tele_cc_unit.setText('CHRONO CRYSTALS')
            self.tele_stamina_lbl.setText('ENERGY')
            self.game_badge.setText('DRAGON BALL LEGENDS')
            self.game_badge.setStyleSheet(
                'background: #e0f2fe; color: #0369a1; border: 1px solid #7dd3fc;'
                'border-radius: 999px; padding: 3px 12px; font-size: 11px; font-weight: 800;'
            )
        # Refresh local saves & settings for the active game
        try:
            from . import cloud_controller as _cc_mod, local_saves as _ls_mod
            _ls_mod.set_active_game('dokkan' if is_dokkan else 'dbl')
            saves = _ls_mod.list_local_saves()
            self.pages['accounts'].set_accounts(saves)
            if hasattr(self.pages['accounts'], 'set_game_mode'):
                self.pages['accounts'].set_game_mode('dokkan' if is_dokkan else 'dbl')
            if hasattr(self.pages['farm'], 'set_game_mode'):
                self.pages['farm'].set_game_mode('dokkan' if is_dokkan else 'dbl')
            if hasattr(self.pages['teams'], 'set_game_mode'):
                self.pages['teams'].set_game_mode('dokkan' if is_dokkan else 'dbl')
            if hasattr(self.pages['multifarm'], 'set_game_mode'):
                self.pages['multifarm'].set_game_mode('dokkan' if is_dokkan else 'dbl')
            self.pages['multifarm'].set_accounts(saves)
            cfg = _cc_mod.load_local_settings('dokkan' if is_dokkan else 'dbl')
            self.pages['settings'].set_settings(cfg)
        except Exception:
            pass
        if hasattr(self, '_discord_rpc'):
            self._discord_rpc.update(
                'Dragon Ball Legends & Dokkan Bot',
                'DBZ Dokkan Battle • legendx.site' if is_dokkan else 'Dragon Ball Legends • legendx.site',
            )
        self._reset_account_ui()

    def _restore_layout(self):
        try:
            geometry = self._settings.value('window/geometry')
            if geometry:
                self.restoreGeometry(geometry)
                self._centred_once = True
            state = self._settings.value('window/splitter')
            if state:
                self.splitter.restoreState(state)
        except Exception:
            pass

    def _save_layout(self):
        try:
            self._settings.setValue('window/geometry', self.saveGeometry())
            self._settings.setValue('window/splitter', self.splitter.saveState())
        except Exception:
            pass

    def _current_page(self):
        index = self.stack.currentIndex()
        if 0 <= index < len(self.PAGE_DEFINITIONS):
            return self.pages.get(self.PAGE_DEFINITIONS[index][0])
        return None

    # -------------------------------------------------------------- controller
    def _connect_controller(self):
        self.controller.ready.connect(self._on_ready)
        self.controller.busy_changed.connect(self._on_busy)
        self.controller.action_started.connect(self._on_action_started)
        self.controller.action_finished.connect(self._on_action_finished)
        self.controller.action_failed.connect(self._on_action_failed)
        self.controller.log_message.connect(self._on_log_message)
        if hasattr(self.controller, 'dokkan_captcha_requested'):
            self.controller.dokkan_captcha_requested.connect(self._on_dokkan_captcha_requested)
        if hasattr(self.controller, 'session_rehydrated'):
            self.controller.session_rehydrated.connect(self._on_session_rehydrated)
        self.controller.backend_event.connect(self._on_backend_event)

    def _on_session_rehydrated(self, state):
        """Restore live connected account, farming status, and active Multi-Farm rows after Switch Game."""
        if not isinstance(state, dict):
            return None
        active_game = str(getattr(self.controller, 'game', 'dbl') or 'dbl').strip().lower()
        if str(state.get('game') or '').strip().lower() != active_game:
            return None
        sname = str(state.get('save_name') or '').strip()
        loaded = bool(state.get('loaded'))
        busy = bool(state.get('busy'))
        summary = state.get('summary') if isinstance(state.get('summary'), dict) else None
        if sname:
            self._loaded_save_name = sname
        if loaded:
            self._set_connected(True)
            if summary:
                self._apply_account_summary(summary)
            elif not busy:
                self._request_account_summary()
        self._on_busy(busy)
        act = str(state.get('current_action') or '').strip()
        if busy and act in self.FARM_ACTIONS:
            self._status_key = 'status.farming'
            self._refresh_status_text()
            self.pages['farm'].begin_tracking(act, account_name=sname, partner_name='', partner_cc=0)
        mf = self.pages.get('multifarm')
        if mf is not None:
            if hasattr(mf, 'sync_cloud_state'):
                mf.sync_cloud_state(state.get('mf_workers'), state.get('mf_queued'))
            if busy and sname and hasattr(mf, 'set_single_farm_status'):
                mf.set_single_farm_status(sname, state='running', status_text='Farming', activity=f'Running {act or "Farming"}…')

    def _on_log_message(self, level, message):
        """Show every engine line and retain it for the next diagnosis."""
        level = str((level or 'info'))
        message = str((message or '')).rstrip()
        if not message:
            return None
        self.log_panel.append(level, message)
        self._log_file.write(level, message)
        self._maybe_show_guidance_popup(message)

    def _maybe_show_guidance_popup(self, message: str):
        """Show clear, actionable popups when buyers hit common DBL/Bandai/Co-Op setup mistakes."""
        import time as _time
        low = str(message or '').lower()
        now = _time.monotonic()
        last_map = getattr(self, '_guidance_popup_ts', None)
        if last_map is None:
            last_map = {}
            self._guidance_popup_ts = last_map

        def _can_show(key: str, cooldown: float = 20.0) -> bool:
            if (now - float(last_map.get(key, 0.0))) < cooldown:
                return False
            last_map[key] = now
            return True

        import re as _re
        msg_str = str(message or '')
        m_partner = _re.search(r'partner account "([^"]+)" connected', msg_str, _re.IGNORECASE)
        if m_partner:
            p_name = m_partner.group(1).strip()
            h_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
            self._active_coop_partner = p_name
            p_cc = int(getattr(self.controller, '_last_partner_cc', 0) or 0) if str(getattr(self.controller, '_last_partner_save', '') or '').strip().lower() == p_name.lower() else 0
            try:
                self.pages['farm'].set_active_accounts(h_name, p_name, p_cc)
                mf = self.pages.get('multifarm')
                if mf is not None and hasattr(mf, 'set_single_farm_status'):
                    if h_name:
                        mf.set_single_farm_status(h_name, state='running', status_text=f'Co-Op (+ {p_name})', activity=f'Running Co-Op/Raid with partner "{p_name}"')
                    mf.set_single_farm_status(p_name, state='running', status_text='Co-Op Partner', stage='Co-Op/Raid', cc=(p_cc or None), activity=f'Paired with "{h_name or "host"}"')
            except Exception:
                pass
        m_logout = _re.search(r'partner account "([^"]+)" logged out', msg_str, _re.IGNORECASE)
        if m_logout:
            p_name = m_logout.group(1).strip()
            h_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
            self._active_coop_partner = ''
            try:
                self.pages['farm'].set_active_accounts(h_name, '', 0)
                mf = self.pages.get('multifarm')
                if mf is not None and hasattr(mf, 'clear_single_farm_status'):
                    mf.clear_single_farm_status(p_name, activity='Logged out after Co-Op/Raid')
                    if h_name and self._busy:
                        mf.set_single_farm_status(h_name, state='running', status_text='Farming', activity='Continuing solo farm…')
            except Exception:
                pass

        if '[stone_wipe_blocked:' in low and _can_show('stone_wipe_blocked', cooldown=3.0):
            m_os = _re.search(r'\[stone_wipe_blocked:([A-Z]+)\]', str(message or ''), _re.IGNORECASE)
            actual_os = m_os.group(1).upper() if m_os else 'the matching OS'
            QTimer.singleShot(0, lambda os_name=actual_os: QMessageBox.warning(
                self,
                'Transfer Stopped — Dragon Stones Protected!',
                f'LegendX STOPPED this transfer BEFORE moving your account so your Dragon Stones were NOT wiped!\n\n'
                f'Why:\n'
                f'• Dokkan reported this Google account is currently on {os_name}, which did not match the Platform you selected.\n'
                f'• Transferring between Android ↔ iOS wipes ALL Dragon Stones to 0.\n\n'
                f'What to do now:\n'
                f'1. Your stones are 100% safe (no transfer happened).\n'
                f'2. Set Platform to {os_name} in Accounts.\n'
                f'3. Click "Import with Google" again!',
            ))
        elif '[dokkan_fresh_ios_only]' in low and _can_show('dokkan_fresh_ios_only', cooldown=3.0):
            QTimer.singleShot(0, lambda: QMessageBox.information(
                self,
                'Android Dokkan Fresh Accounts — Keep 100% of Your Stones',
                'Fresh Dokkan accounts created directly in LegendX are registered as iOS accounts on Bandai\'s server '
                '(Bandai requires Google Play Integrity hardware attestation for Android signup).\n\n'
                'If you play on Android and want to farm a fresh account with ZERO stones wiped:\n'
                '1. Create a Lv 1 starter account inside Dokkan Battle on your Android phone or LDPlayer.\n'
                '2. Link it to Google in-game.\n'
                '3. In LegendX Accounts, choose Platform = Android and click "Import with Google" — '
                'LegendX will farm natively on Android and keep 100% of your Dragon Stones!',
            ))
        elif ('status=1003' in low and 'bandai' in low) and _can_show('bandai_1003'):
            QTimer.singleShot(0, lambda: QMessageBox.warning(
                self,
                'Bandai Namco ID — Save Not Found (Error 1003)',
                'Bandai returned Error 1003: no DB Legends Data Transfer save was found for this login.\n\n'
                'How to fix this:\n'
                '1. Web Store link ≠ Data Transfer link!\n'
                '   Open DBL on your phone → Menu → Other → Data Transfer Settings → Bandai Namco ID\n'
                '   and make sure it is linked there (if it already says linked, unlink & re-link once).\n'
                '2. Check your Region (Global vs Japan) and OS (Android vs iOS) match your phone.\n'
                '3. Check the browser popup did not auto-sign into a different/old Bandai email.\n'
                '4. If 2FA took >60s, the login token expired — click Import again to retry.\n\n'
                'Tip (Android): You can also import directly with your ECD file in Accounts (no Bandai ID or 24h cooldown!).',
            ))
        elif '[online_restricted:cr031400]' in low and _can_show('online_restricted_31400'):
            QTimer.singleShot(0, lambda: QMessageBox.warning(
                self,
                'Online Matchmaking Restricted (CR031400)',
                'Bandai returned Error CR031400 (online matchmaking restriction on Raids / Co-Op / PvP).\n\n'
                'LegendX stopped Raid/Co-Op immediately and logged out the partner account to keep both saves safe.\n\n'
                'What to do:\n'
                '• Do NOT keep retrying Raids, Co-Op, or PvP right now.\n'
                '• Wait at least 24 hours (or until daily/PvP reset) and check in-game News/PvP.\n'
                '• Keep Raid sessions moderate (25–100 clears with breaks) — Safe Raid Guard is now active automatically.',
            ))
        elif '[coop_locked:' in low and _can_show('coop_locked_32764'):
            m_acct = _re.search(r'\[coop_locked:([^\]]+)\]', str(message or ''), _re.IGNORECASE)
            locked_acct = (
                m_acct.group(1).strip()
                if m_acct
                else (str(getattr(self, '_loaded_save_name', '') or '').strip() or 'your loaded save')
            )
            QTimer.singleShot(0, lambda acct=locked_acct: QMessageBox.warning(
                self,
                f'Co-Op / Raid Locked on "{acct}"',
                f'DBL refused Co-Op/Raid (status=32764) because account "{acct}" has not unlocked Hyperdimensional Co-Op yet.\n\n'
                f'Account that still needs Story missions:\n'
                f'  →  {acct}\n\n'
                f'How to fix:\n'
                f'• Load "{acct}" in Accounts and run Story Normal (Parts 1–3) until Co-Op/Raid is unlocked.\n'
                f'• Then run Raid Auto / Co-Op Auto with 2 unlocked accounts!',
            ))
        elif '[raid_partner_needed]' in low and _can_show('raid_partner_needed', cooldown=60.0):
            QTimer.singleShot(0, lambda: QMessageBox.information(
                self,
                'Bonus +1,500–2,000 CC Tip — Create a 2nd Save for Raid Auto!',
                'Your account just cleared Story Parts 1–3 and is STILL under DBL\'s 20,000 CC Exchange Shop cap!\n\n'
                'To get MAXIMUM Chrono Crystals (57k+ CC) from Shared-Boss Raid & Co-Op Medal Shops before going over 20,000 CC:\n'
                '1. Click STOP on this account right now.\n'
                '2. Go to Accounts and create (or import) a 2nd DBL save.\n'
                '3. Farm the 2nd save through Story Part 3 — once both saves are unlocked, LegendX will automatically pair them to run Raid & Co-Op together and exchange all Raid Medals for extra CC!\n\n'
                '(If you prefer to keep farming solo, just click OK and Full Farm will continue normally.)',
            ))
        elif ('requires at least 2 dbl saves' in low or 'no second dbl save found' in low) and _can_show('raid_need_2_saves'):
            QTimer.singleShot(0, lambda: QMessageBox.warning(
                self,
                '2 DBL Saves Required for Raid / Co-Op Auto',
                'Raid Auto and Co-Op Auto play together using 2 of your own DBL saves (Host + Partner).\n\n'
                'How to fix:\n'
                '1. Go to Accounts and create or import a second DBL save.\n'
                '2. Make sure both saves have Story Part 1–2 cleared (so Co-Op/Raid is unlocked).\n'
                '3. Click Raid Auto / Co-Op Auto again — LegendX will automatically pair your loaded save with your second save!',
            ))
        elif (
            ('status=903' in low or 'already done the login' in low)
            and 'retrying' not in low
            and 'reconnect ' not in low
            and '[rpc]' not in low
            and _can_show('dbl_903', cooldown=60.0)
        ):
            QTimer.singleShot(0, lambda: QMessageBox.warning(
                self,
                'Account Already Logged In (Error 903)',
                'DBL says this account is already logged in somewhere else (status=903).\n\n'
                'How to fix:\n'
                '• Close Dragon Ball Legends on your phone if it is open.\n'
                '• Do not run the same save in Single Farm and Multi-Farm at the same time.\n'
                '• Wait 30–60 seconds and try again.',
            ))

    def _animate_page_in(self, widget):
        """Silky 220ms OutCubic fade-in when switching pages."""
        if widget is None:
            return None
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b'opacity', self)
        anim.setDuration(220)
        anim.setStartValue(0.35)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(lambda: widget.setGraphicsEffect(None))
        self._page_fade_anim = anim
        anim.start()

    def _navigate(self, index):
        changed = self.stack.currentIndex() != index
        self.stack.setCurrentIndex(index)
        key, _icon_name, _page_class, label_key = self.PAGE_DEFINITIONS[index]
        self.top_title.setText(tr(label_key, self.language))
        self.nav_buttons[index].setChecked(True)
        if changed and self.isVisible():
            self._animate_page_in(self.stack.currentWidget())
        if key == 'teams':
            self._ensure_teams_roster_loaded()
            return None

    def _ensure_teams_roster_loaded(self):
        """Hydrate the visual box once the connection is idle.

        Farm, roster and training requests share one DBL socket.  Queue exactly
        one read when the Teams page is visible and the worker is idle; this
        keeps the transport serialized while making the normal workflow
        automatic.
        """
        if (not self._connected or self._busy or self._roster_request_pending or self._roster_request_attempted or self._current_page() is not self.pages.get('teams')):
            return None
        page = self.pages.get('teams')
        visual = getattr(page, '_visual_page', None)
        if visual is None or getattr(visual, '_roster_loaded', False):
            return None
        self._roster_request_pending = True
        self._roster_request_attempted = True
        self._on_log_message('info', 'Loading your character box automatically…')
        self.controller.submit('list_roster')

    def _show_account_info(self):
        self._navigate(0)
        if self._account_info_dialog is None:
            self._account_info_dialog = AccountInfoDialog(self)
            self._account_info_dialog.refresh_requested.connect(self._request_account_summary)
        self._account_info_dialog.set_language(self.language)
        self._account_info_dialog.set_summary(self.pages['home']._last_summary)
        self._account_info_dialog.set_busy(self._busy)
        self._account_info_dialog.show()
        self._account_info_dialog.raise_()
        self._request_account_summary()

    def _request_account_summary(self):
        summary = self.pages['home']._last_summary or {}
        if not self._connected and not summary.get('player_id'):
            return None
        if self._summary_pending:
            return None
        self._summary_pending = True
        self._summary_refresh_requested = False
        self.controller.submit('account_summary')

    def _refresh_account_idle(self):
        info_visible = (self._account_info_dialog is not None and self._account_info_dialog.isVisible())
        if self._connected and ((not self._busy and self._current_page() is self.pages.get('home')) or info_visible):
            self._request_account_summary()

    def _apply_account_summary(self, summary):
        self.pages['home'].set_summary(summary)
        if self._account_info_dialog is not None:
            self._account_info_dialog.set_summary(summary)
        data = dict(summary or {})
        loaded = bool(data.get('loaded'))
        if loaded:
            name = str(data.get('player_name') or data.get('name') or 'PLAYER')
            rank = data.get('rank')
            region = str(data.get('region') or '').upper()
            plat = str(data.get('platform') or '')
            cc = int(data.get('cc') or 0)
            zeni = int(data.get('zeni') or 0)
            stamina = int(data.get('stamina') or 0)
            stamina_max = max(1, int(data.get('stamina_max') or 10))
            self.tele_player.setText(name)
            self.tele_meta.setText(f'Z-LV {rank}' if rank is not None else 'CONNECTED')
            self.tele_cc.setText(format(cc, ',').replace(',', ' '))
            self.tele_stamina_text.setText(f'{stamina} / {stamina_max}')
            self.tele_stamina_bar.setRange(0, stamina_max)
            target_val = max(0, min(stamina, stamina_max))
            st_anim = QPropertyAnimation(self.tele_stamina_bar, b'value', self)
            st_anim.setDuration(350)
            st_anim.setStartValue(self.tele_stamina_bar.value())
            st_anim.setEndValue(target_val)
            st_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._stamina_anim = st_anim
            st_anim.start()
            self.tele_zeni.setText('Zeni: ' + format(zeni, ',').replace(',', ' '))
            self.region_pill.setText(f'{region} · {plat}'.strip(' ·') or 'ONLINE')
            save_key = str(getattr(self, '_loaded_save_name', '') or '').strip()
            if save_key:
                try:
                    from . import local_saves as _ls_stats
                    _ls_stats.update_local_save_stats(save_key, cc=cc, rank=rank)
                    mf = self.pages.get('multifarm')
                    if mf is not None and hasattr(mf, 'set_single_farm_status'):
                        if self._busy:
                            p_act = str(getattr(self, '_active_coop_partner', '') or '').strip()
                            st_lbl = f'Co-Op (+ {p_act})' if p_act else 'Farming'
                            mf.set_single_farm_status(save_key, state='running', status_text=st_lbl, cc=cc)
                        else:
                            mf.set_single_farm_status(save_key, state='idle', status_text='Loaded', cc=cc)
                except Exception:
                    pass
        else:
            self.tele_player.setText('No account')
            self.tele_meta.setText('Select a save to connect')
            self.tele_cc.setText('0')
            self.tele_stamina_text.setText('— / —')
            self.tele_stamina_bar.setRange(0, 10)
            self.tele_stamina_bar.setValue(0)
            self.tele_zeni.setText('Zeni: —')
            self.region_pill.setText('OFFLINE')

    def _on_ready(self):
        self._ready = True
        self._status_key = 'status.engine_ready'
        self._refresh_status_text()
        self.controller.submit('list_accounts')
        self.controller.submit('get_settings')

    def _on_busy(self, busy):
        self._busy = bool(busy)
        self._status_key = 'status.busy' if busy else 'status.ready'
        self._refresh_status_text()
        for page in self.pages.values():
            page.set_busy(busy)
        if hasattr(self, 'tele_full_farm_btn'):
            can_act = self._connected and not self._busy
            self.tele_full_farm_btn.setEnabled(can_act)
            self.tele_stop_btn.setEnabled(self._busy)
        if self._account_info_dialog is not None:
            self._account_info_dialog.set_busy(busy)
        if not busy and self._summary_refresh_requested:
            self._request_account_summary()
        if not busy:
            self._ensure_teams_roster_loaded()
            return None

    def _teams_visual(self):
        return getattr(self.pages.get('teams'), '_visual_page', None)

    def _on_action_started(self, action):
        visual = self._teams_visual()
        if action == 'dokkan_import_emulator':
            try:
                self._start_dokkan_import()
            except Exception as exc:
                self._on_log_message('error', f'Dokkan import init failed: {exc}')
            return None
        if action == 'link_bandai':
            self.pages['accounts'].bandai_status.setText('Linking the account to Bandai ID…')
        if action == 'link_google':
            self.pages['accounts'].bandai_status.setText('Opening Google Sign-In to link this account…')
        if action == 'unlink_google':
            self.pages['accounts'].bandai_status.setText('Unlinking Google from this Dokkan account…')
        if action == 'autotraining' and visual is not None:
            visual.training_status.setText('Reading the box and training items…')
        if action == 'list_summon_portals':
            self.pages['summons'].invalidate_catalog()
        if action == 'list_roster':
            self._roster_request_pending = True
            self._roster_request_attempted = True
        if action in self.ACCOUNT_LOAD_ACTIONS:
            self.pages['accounts'].bandai_status.clear()
            self._account_hydrated_during_load = False
            self._summary_pending = False
            self._summary_refresh_requested = False
            self._set_connected(False)
            self._apply_account_summary({'loaded': False})
            self._roster_request_pending = False
            self._roster_request_attempted = False
            if visual is not None:
                visual.training_status.clear()
                visual._roster_loaded = False
                visual._roster_rows = []
                visual._selected_ids = []
                visual._render_roster()
                visual._render_selected()
        if action in self.FARM_ACTIONS:
            self._status_key = 'status.farming'
            self._refresh_status_text()
            host_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
            self._active_coop_partner = ''
            self._single_cleared_count = 0
            # Show ONLY the solo farming account initially; partner appears live ONLY while Co-Op/Raid connects!
            self.pages['farm'].begin_tracking(action, account_name=host_name, partner_name='', partner_cc=0)
            if hasattr(self, '_discord_rpc'):
                is_dk = str(getattr(self.controller, 'game', 'dbl')).lower() == 'dokkan'
                pretty_map = {
                    'run_all_farm': 'Full Auto Farm',
                    'run_story': 'Story Farm',
                    'run_events': 'Events Farm',
                    'run_boss_rush': 'Boss Rush / EZA',
                    'run_raid_auto': 'Shared-Boss Raid Auto',
                    'run_coop_auto': 'Co-Op Auto',
                    'run_gems_farm': 'Incredible Gems Farm',
                    'run_stage_repeated': 'Stage Repeat Farm',
                    'run_auto_missions': 'Missions Farm',
                    'automissions': 'Missions Farm',
                }
                self._discord_rpc.update(
                    'Dragon Ball Legends & Dokkan Bot',
                    f"{'Dokkan' if is_dk else 'DB Legends'} • {pretty_map.get(action, 'Auto Farming')}",
                )
            mf = self.pages.get('multifarm')
            if mf is not None and hasattr(mf, 'set_single_farm_status') and host_name:
                mf.set_single_farm_status(host_name, state='running', status_text='Farming', stage='Starting…', cleared=0, activity=f'Running {action}')
            return None

    def _set_connected(self, connected):
        self._connected = bool(connected)
        if not connected:
            self.pages['summons'].invalidate_catalog(clear_result=True)
        self.connection_badge.setText(tr('status.connected' if connected else 'status.offline', self.language))
        self.connection_badge.setProperty('connected', bool(connected))
        self.connection_badge.style().unpolish(self.connection_badge)
        self.connection_badge.style().polish(self.connection_badge)
        if hasattr(self, 'tele_full_farm_btn'):
            can_act = bool(connected) and not self._busy
            self.tele_full_farm_btn.setEnabled(can_act)

    def _on_action_finished(self, action, result):
        if action in self.FARM_ACTIONS:
            self.pages['farm'].finish_tracking(result, failed=self._farm_result_failed(result))
            host_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
            mf = self.pages.get('multifarm')
            if mf is not None and hasattr(mf, 'clear_single_farm_status'):
                if host_name:
                    mf.clear_single_farm_status(host_name, activity='Finished')
                p_old = str(getattr(self, '_active_coop_partner', '') or '').strip()
                if p_old:
                    mf.clear_single_farm_status(p_old, activity='Logged out after Co-Op/Raid')
            self._active_coop_partner = ''
            if hasattr(self, '_discord_rpc'):
                is_dk = str(getattr(self.controller, 'game', 'dbl')).lower() == 'dokkan'
                self._discord_rpc.update(
                    'Dragon Ball Legends & Dokkan Bot',
                    'DBZ Dokkan Battle • legendx.site' if is_dk else 'Dragon Ball Legends • legendx.site',
                )
        if action == 'list_accounts':
            self.pages['accounts'].set_accounts(result)
            self.pages['multifarm'].set_accounts(result)
        elif action == 'save_current_account':
            if result:
                self.controller.submit('list_accounts')
                self.log_panel.append('success', 'Account saved.')
        elif action in self.ACCOUNT_LOAD_ACTIONS:
            cancelled = (isinstance(result, dict) and result.get('cancelled'))
            if result and not cancelled:
                self._set_connected(True)
                self.controller.submit('list_accounts')
                if not self._account_hydrated_during_load:
                    self._summary_refresh_requested = True
                    self._request_account_summary()
                self.log_panel.append('success', tr('account.connected_success', self.language))
            elif not cancelled:
                self._set_connected(False)
                self._apply_account_summary({'loaded': False})
        elif action == 'account_summary':
            self._summary_pending = False
            if isinstance(result, dict):
                self._apply_account_summary(result)
                self._set_connected(bool(result.get('loaded', True)))
                self._on_log_message('info', 'Account information refreshed.' if result.get('refresh_confirmed') is not False else 'Refresh incomplete: keeping the last known information.')
        elif action == 'link_bandai':
            message = 'Account linked to Bandai ID — confirmed by DBL.' if result is True else 'Bandai ID link not confirmed. Check the log for the reason.'
            self.pages['accounts'].bandai_status.setText(message)
            self._on_log_message('success' if result is True else 'warning', message)
            self._summary_refresh_requested = False
        elif action == 'link_google':
            ok = bool(result is True or (isinstance(result, dict) and result.get('linked')))
            message = 'Account linked to Google successfully!' if ok else 'Google link not confirmed. Check the log.'
            self.pages['accounts'].bandai_status.setText(message)
            self._on_log_message('success' if ok else 'warning', message)
            self._summary_refresh_requested = False
        elif action == 'unlink_google':
            ok = bool(result is True or (isinstance(result, dict) and result.get('unlinked')))
            message = 'Dokkan account unlinked from Google successfully!' if ok else 'Google unlink not confirmed. Check the log.'
            self.pages['accounts'].bandai_status.setText(message)
            self._on_log_message('success' if ok else 'warning', message)
            self._summary_refresh_requested = False
        elif action == 'list_teams':
            self.pages['teams'].set_teams(result)
        elif action == 'list_roster':
            self._roster_request_pending = False
            self.pages['teams'].set_roster(result)
        elif action == 'list_dokkan_shop':
            if hasattr(self.pages['teams'], 'set_shop_data'):
                self.pages['teams'].set_shop_data(result)
            if isinstance(result, dict):
                self.log_panel.append(
                    'info',
                    f"Dokkan Shop loaded: Box {result.get('box_used', 0)}/{result.get('box_max', 0)} • "
                    f"Green Gems: {result.get('green_gems', 0):,} • Blue Gems: {result.get('blue_gems', 0):,}",
                )
        elif action in ('buy_dokkan_shop_item', 'expand_box_storage'):
            if isinstance(result, dict) and isinstance(result.get('account'), dict):
                self._apply_account_summary(result['account'])
            self.log_panel.append('success', 'Dokkan Shop purchase completed!')
            self.controller.submit('list_dokkan_shop')
        elif action in ('sell_cards', 'auto_sell_fodder'):
            sold = int((result or {}).get('sold', 0)) if isinstance(result, dict) else 0
            visual = self._teams_visual()
            if visual is not None:
                visual.clear_selection()
            self.log_panel.append('success' if sold > 0 else 'info', f'Sold {sold} unit(s) from Dokkan Box.')
            if sold > 0:
                self.controller.submit('list_roster')
                self._summary_refresh_requested = True
        elif action == 'auto_build_team' and isinstance(result, dict):
            if result.get('applied'):
                selected = ', '.join((str(value) for value in result.get('character_ids', [])))
                self.log_panel.append('success', tr('teams.auto_applied', self.language, characters=selected))
                self.pages['teams'].apply_team_ids(result)
            elif result.get('safe_fallback'):
                reason = str((result.get('reason') or tr('teams.roster_opaque', self.language)))
                self.log_panel.append('warning', tr('teams.auto_kept', self.language, reason=reason))
        elif action == 'list_summon_portals':
            self.pages['summons'].set_portals(result)
        elif action == 'execute_summons':
            self.pages['summons'].set_result(result)
            self.controller.submit('list_summon_portals')
        elif action == 'list_event_catalog':
            self.pages['missions'].set_events(result)
        elif action == 'list_active_raids':
            raids = result if isinstance(result, list) else []
            self.pages['farm'].set_active_raids(raids)
            if raids:
                self.log_panel.append('success', f'Found {len(raids)} active Shared-Boss Raid(s) — select one in Farm → Shared-Boss Raid Auto!')
            else:
                self.log_panel.append('warning', 'No active Shared-Boss Raid found right now.')
        elif action in frozenset({'get_settings', 'save_settings'}):
            self.pages['settings'].set_settings(result)
            settings = result.get('settings', result) if isinstance(result, dict) else {}
            if isinstance(settings, dict) and settings.get('gui_language'):
                self._apply_language(settings['gui_language'], persist=False)
        if action in frozenset({'accept_all_gifts', 'accept_all_missions', 'auto_build_team', 'automissions', 'autotraining', 'build_team', 'execute_summons', 'run_all_farm', 'run_auto_missions', 'run_boss_rush', 'run_coop_auto', 'run_events', 'run_gems_farm', 'run_raid_auto', 'run_stage_repeated', 'run_story'}):
            self._summary_refresh_requested = (not (result is False or self._farm_result_failed(result) or (isinstance(result, dict) and (result.get('cancelled') or result.get('stopped')))))
            if action == 'autotraining':
                self._summary_refresh_requested = False
            if isinstance(result, dict) and result.get('cancelled'):
                self.log_panel.append('warning', tr('common.action_cancelled', self.language))
            elif action == 'auto_build_team' and isinstance(result, dict) and not result.get('applied'):
                pass
            elif (
                result is False
                or (action in self.FARM_ACTIONS and self._farm_result_failed(result))
                or (action == 'autotraining' and isinstance(result, dict) and result.get('error'))
            ):
                detail = self._result_error_message(result)
                if detail:
                    self._on_log_message('error', detail)
                else:
                    self._on_log_message('warning', tr('common.action_unconfirmed', self.language))
            else:
                self._on_log_message('success', tr('common.action_finished', self.language))
        if self.language != 'en':
            self._schedule_translation()

    @staticmethod
    def _result_error_message(result):
        if not isinstance(result, dict):
            return ''
        detail = result.get('error')
        if isinstance(detail, dict):
            message = str((detail.get('message') or '')).strip()
            phase = detail.get('phase')
            status = detail.get('status')
            context = []
            if phase:
                context.append('phase={}'.format(phase))
            if status not in (None, ''):
                context.append('status={}'.format(status))
            if context and message:
                return '{} [{}]'.format(message, ', '.join(context))
            return (message or ', '.join(context))
        return str((detail or '')).strip()

    @staticmethod
    def _farm_result_failed(result):
        """Interpret structured farm results without hiding partial failures."""
        if result is False:
            return True
        if not isinstance(result, dict):
            return False
        if result.get('cancelled') or result.get('stopped'):
            return False
        if result.get('failed') is not None:
            return bool(result.get('failed'))
        if result.get('success') is not None:
            return (not bool(result.get('success')))
        results = result.get('results')
        return (isinstance(results, dict) and any((value is False for value in results.values())))

    def _on_action_failed(self, action, message):
        visual = self._teams_visual()
        if action == 'dokkan_import_emulator':
            try:
                self._start_dokkan_import()
            except Exception as exc:
                self._on_log_message('error', f'Dokkan import init failed: {exc}')
            return None
        if action == 'link_bandai':
            self.pages['accounts'].bandai_status.setText('Bandai ID link not confirmed: {}'.format((message or 'see the log')))
            self._summary_refresh_requested = False
        if action in ('link_google', 'unlink_google'):
            self.pages['accounts'].bandai_status.setText('Google action failed: {}'.format((message or 'see the log')))
            self._summary_refresh_requested = False
        if action == 'autotraining':
            if visual is not None:
                visual.training_status.setText('Training stopped: {}'.format((message or 'see the log')))
            self._summary_refresh_requested = False
        if action == 'account_summary':
            self._summary_pending = False
            summary = dict((self.pages['home']._last_summary or {}))
            summary['refresh_confirmed'] = False
            self._apply_account_summary(summary)
        if action in self.ACCOUNT_LOAD_ACTIONS:
            self._account_hydrated_during_load = False
            self._set_connected(False)
            self._apply_account_summary({'loaded': False})
            self._roster_request_pending = False
            self._roster_request_attempted = False
        if action == 'list_roster':
            self._roster_request_pending = False
        self._status_key = 'status.error'
        self._refresh_status_text()
        if action in self.FARM_ACTIONS:
            self._summary_refresh_requested = False
            self.pages['farm'].finish_tracking({'error': str((message or ''))}, failed=True)
            host_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
            mf = self.pages.get('multifarm')
            if mf is not None and hasattr(mf, 'clear_single_farm_status'):
                if host_name:
                    mf.clear_single_farm_status(host_name, activity='Stopped / Error')
                p_old = str(getattr(self, '_active_coop_partner', '') or '').strip()
                if p_old:
                    mf.clear_single_farm_status(p_old, activity='Logged out')
            self._active_coop_partner = ''
            if hasattr(self, '_discord_rpc'):
                is_dk = str(getattr(self.controller, 'game', 'dbl')).lower() == 'dokkan'
                self._discord_rpc.update(
                    'Dragon Ball Legends & Dokkan Bot',
                    'DBZ Dokkan Battle • legendx.site' if is_dk else 'Dragon Ball Legends • legendx.site',
                )
        err_text = str(message or '')
        user_account_actions = self.FARM_ACTIONS | {
            'accept_all_gifts', 'accept_all_missions', 'auto_build_team',
            'auto_sell_fodder', 'autotraining', 'build_team', 'buy_dokkan_shop_item',
            'execute_summons', 'expand_box_storage', 'link_bandai',
            'link_google', 'list_dokkan_shop', 'sell_cards', 'unlink_google',
        }
        if 'no account loaded' in err_text.lower():
            if action in user_account_actions:
                QTimer.singleShot(0, self._prompt_choose_account)
            return None
        if 'client_transferred' in err_text.lower():
            QTimer.singleShot(0, self._prompt_dokkan_transferred)
        self._on_log_message('error', '{}: {}'.format(action, (message or 'no details')))

    def _prompt_dokkan_transferred(self):
        import sys as _sys
        emu_label = 'MuMu Player' if _sys.platform == 'darwin' else 'LDPlayer 14'
        QMessageBox.warning(
            self,
            'Account Already Transferred',
            'This Dokkan account was already transferred to another phone/device.\n\n'
            'In Dokkan Battle, only ONE device can hold an account at a time.\n\n'
            'To use it in LegendX again:\n'
            f'1. Open Dokkan Battle inside {emu_label}.\n'
            '2. Tap Data Transfer -> Google / Bandai Namco ID so the emulator becomes the active device and loads the home screen.\n'
            f'3. Click "Import from {emu_label}" in LegendX to pull the fresh active session.',
        )

    def _prompt_choose_account(self):
        if getattr(self, '_no_account_popup_open', False) or not self.isVisible():
            return None
        self._no_account_popup_open = True
        try:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Information)
            box.setWindowTitle('Choose an Account')
            box.setText('Please choose or load an account first.')
            box.setInformativeText('Open the Accounts tab to select one of your saves before starting this action.')
            go_btn = box.addButton('Go to Accounts', QMessageBox.ButtonRole.AcceptRole)
            box.addButton('OK', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is go_btn:
                for idx, (key, *_rest) in enumerate(self.PAGE_DEFINITIONS):
                    if key == 'accounts':
                        self._navigate(idx)
                        break
        finally:
            self._no_account_popup_open = False

    def _on_dokkan_captcha_requested(self, challenge_id: str, url: str):
        """Show an unmissable Ceramic White modal owned by LegendX to confirm Dokkan CAPTCHA."""
        import webbrowser
        from PyQt6.QtWidgets import QDialog
        dlg = QDialog(self)
        dlg.setWindowTitle('LegendX — Dokkan CAPTCHA')
        dlg.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        dlg.setModal(True)
        dlg.setFixedWidth(460)
        dlg.setStyleSheet(
            'QDialog { background: #ffffff; border: 1.5px solid #cbd5e1; border-radius: 20px; }'
            'QLabel { color: #0c0e12; }'
            'QPushButton#ConfirmBtn { background: #0c0e12; color: #ffffff; border: none; border-radius: 11px; padding: 12px 18px; font-size: 13px; font-weight: 800; }'
            'QPushButton#ConfirmBtn:hover { background: #1f2937; }'
            'QPushButton#GhostBtn { background: #f1f5f9; color: #0c0e12; border: 1px solid #dbe2ec; border-radius: 11px; padding: 10px 14px; font-size: 12.5px; font-weight: 700; }'
            'QPushButton#GhostBtn:hover { background: #e2e8f0; }'
        )
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(26, 24, 26, 22)
        lay.setSpacing(14)

        t = QLabel('Complete Dokkan CAPTCHA', dlg)
        t.setStyleSheet('font-size: 17px; font-weight: 900; color: #000000;')
        lay.addWidget(t)

        body = QLabel(
            '1. Complete the puzzle in your browser until you see:\n'
            '    "Verification completed."\n\n'
            '2. Return here and click the button below to finish creating your account.',
            dlg,
        )
        body.setWordWrap(True)
        body.setStyleSheet('font-size: 13px; color: #475569; line-height: 1.45;')
        lay.addWidget(body)

        btn_confirm = QPushButton('I Completed the CAPTCHA — Continue', dlg)
        btn_confirm.setObjectName('ConfirmBtn')
        btn_confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_confirm.clicked.connect(dlg.accept)
        lay.addWidget(btn_confirm)

        row = QHBoxLayout()
        row.setSpacing(10)
        btn_reopen = QPushButton('Open CAPTCHA Again', dlg)
        btn_reopen.setObjectName('GhostBtn')
        btn_reopen.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reopen.clicked.connect(lambda: webbrowser.open(url))
        btn_cancel = QPushButton('Cancel', dlg)
        btn_cancel.setObjectName('GhostBtn')
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(dlg.reject)
        row.addWidget(btn_reopen, 1)
        row.addWidget(btn_cancel, 1)
        lay.addLayout(row)

        self.raise_()
        self.activateWindow()
        accepted = (dlg.exec() == QDialog.DialogCode.Accepted)
        if hasattr(self.controller, 'respond_challenge'):
            if accepted:
                self.controller.respond_challenge(challenge_id, token='solved')
            else:
                self.controller.respond_challenge(challenge_id, token='', error='Captcha was cancelled by user.')

    def _on_backend_event(self, event):
        if not isinstance(event, dict):
            return None
        event_type = str((event.get('type') or event.get('event') or ''))
        if event_type in ('training_progress', 'training_finished'):
            visual = self._teams_visual()
            if visual is None:
                return None
            if event_type == 'training_progress':
                visual.training_status.setText(str((event.get('message') or 'Training in progress…')))
                if event.get('phase') in ('confirmed', 'maxed', 'already_max'):
                    if visual.update_character_level(event.get('character_id'), event.get('level')):
                        visual._render_selected()
                return None
            reasons = {'completed': 'completed', 'no_items': 'out of items', 'stopped': 'stop requested', 'request_limit': 'safety limit reached', 'error': 'stopped on error'}
            text = 'Auto-training: {} — {} character(s) trained, {} maxed, {} remaining.'.format(reasons.get(event.get('reason'), 'completed'), event.get('trained', 0), event.get('maxed', 0), event.get('pending', 0))
            if event.get('error'):
                text += ' ' + str(event['error'])
            visual.training_status.setText(text)
            self._on_log_message('warning' if event.get('error') else 'info', text)
            return None
        if event_type in frozenset({'battle_rewards', 'reward', 'rewards'}):
            payload = event.get('data', event)
            if isinstance(payload, dict):
                self.pages['home'].apply_reward_payload(payload)
                self.pages['farm'].apply_battle_rewards(payload)
                summary = dict((self.pages['home']._last_summary or {}))
                if summary and summary.get('loaded') is not False:
                    for key in ('cc', 'zeni'):
                        if summary.get(key) is not None and payload.get(key) is not None:
                            try:
                                summary[key] = int(summary[key]) + int(payload[key])
                            except (TypeError, ValueError):
                                pass
                    self._apply_account_summary(summary)
        elif event_type == 'reward_artwork':
            items = (event.get('items') or [])
            self.pages['home'].apply_reward_artwork(items)
            self.pages['farm'].monitor.apply_artwork(items)
        elif event_type == 'roster_artwork':
            self.pages['teams'].apply_roster_artwork((event.get('characters') or []))
        elif event_type == 'item_reward':
            payload = event.get('data', event)
            self.pages['home'].add_reward(payload)
            self.pages['farm'].apply_battle_rewards({'items': [payload]})
        elif event_type in frozenset({'account', 'account_created', 'account_loaded', 'account_summary'}):
            summary = (event.get('account') or event.get('data') or event)
            if isinstance(summary, dict):
                self._apply_account_summary(summary)
                self._set_connected(bool(summary.get('loaded', True)))
                if event_type in frozenset({'account_created', 'account_loaded'}):
                    self._account_hydrated_during_load = bool(summary.get('loaded'))
        elif event_type == 'zenkai_missing':
            z_sum = str(event.get('summary') or '').strip()
            z_lines = event.get('lines') or []
            try:
                if hasattr(self.pages['farm'].monitor, 'set_zenkai_missing'):
                    self.pages['farm'].monitor.set_zenkai_missing(z_sum, z_lines)
                host_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
                mf = self.pages.get('multifarm')
                if mf is not None and hasattr(mf, 'set_single_farm_status') and host_name and z_sum:
                    p_act = str(getattr(self, '_active_coop_partner', '') or '').strip()
                    st_lbl = f'Co-Op (+ {p_act})' if p_act else 'Farming'
                    mf.set_single_farm_status(host_name, state='running' if self._busy else 'idle', status_text=st_lbl if self._busy else 'Idle', activity=z_sum)
            except Exception:
                pass
        if event_type in frozenset({'farm_error', 'farm_finished', 'farm_stopped', 'overall_progress', 'progress', 'repeat_finished', 'stage_cleared', 'stage_failed', 'stage_progress', 'stage_started', 'stop_requested'}):
            self.pages['farm'].handle_farm_event(event)
            host_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
            mf = self.pages.get('multifarm')
            if mf is not None and hasattr(mf, 'set_single_farm_status') and host_name and self._busy:
                p_act = str(getattr(self, '_active_coop_partner', '') or '').strip()
                st_lbl = f'Co-Op (+ {p_act})' if p_act else 'Farming'
                if event_type == 'stage_started':
                    sid = event.get('stage_id')
                    mf.set_single_farm_status(host_name, state='running', status_text=st_lbl, stage=f'#{sid}' if sid else 'Active', activity=str(event.get('stage_name') or event.get('difficulty') or 'Farming…'))
                elif event_type == 'stage_cleared':
                    self._single_cleared_count = int(getattr(self, '_single_cleared_count', 0) or 0) + 1
                    mf.set_single_farm_status(host_name, state='running', status_text=st_lbl, cleared=self._single_cleared_count)
                elif event_type == 'overall_progress':
                    phase = str(event.get('phase') or '').strip()
                    if phase:
                        mf.set_single_farm_status(host_name, state='running', status_text=st_lbl, activity=phase)
        message = event.get('message')
        if message:
            level = event.get('level')
            if not level and event_type in frozenset({'farm_error', 'stage_failed'}):
                level = 'error'
            self._on_log_message(str((level or 'info')), message)
            return None

    # ---------------------------------------------------------------- language
    def _on_language_selected(self, _index):
        if self._language_sync:
            return None
        self._apply_language(self.language_combo.currentData(), persist=True)

    def _apply_language(self, language, persist=False):
        self.language = normalize_language(language)
        self._language_sync = True
        try:
            index = self.language_combo.findData(self.language)
            if index >= 0:
                blocker = QSignalBlocker(self.language_combo)
                self.language_combo.setCurrentIndex(index)
                del blocker
        finally:
            self._language_sync = False
        for page in self.pages.values():
            setter = getattr(page, 'set_language', None)
            if callable(setter):
                setter(self.language)
        self.log_panel.set_language(self.language)
        self._translate_widget_tree(self)
        for index, button in enumerate(self.nav_buttons):
            button.setText(tr(self.PAGE_DEFINITIONS[index][3], self.language))
        self.account_info_button.setText(tr('account.info_title', self.language))
        if self._account_info_dialog is not None:
            self._account_info_dialog.set_language(self.language)
        self.setWindowTitle('LegendX')
        self._navigate(self.stack.currentIndex())
        self._refresh_status_text()
        self._set_connected(self._connected)
        if persist:
            self.controller.submit('save_settings', {'settings': {'gui_language': self.language}})
            return None

    def _schedule_translation(self):
        """Coalesce bursts of finished actions into one widget-tree pass."""
        self._translate_timer.start()

    @staticmethod
    def _source_text(widget, property_name, current):
        """Return the untranslated label of ``widget``.

        When code changed the text after the last translation pass, the new
        text becomes the source; otherwise dynamic labels would be reverted to
        their very first value on the next pass.
        """
        current = str((current or ''))
        source = widget.property(property_name)
        rendered = widget.property(property_name + '_out')
        if source is None or (rendered is not None and current != str(rendered)):
            source = current
            widget.setProperty(property_name, source)
        return str(source)

    def _set_translated(self, widget, property_name, current, setter):
        source = self._source_text(widget, property_name, current)
        translated = tr_source(source, self.language)
        widget.setProperty(property_name + '_out', translated)
        if translated != current:
            setter(translated)

    def _translate_widget_tree(self, root):
        pending = [root]
        while pending:
            widget = pending.pop()
            if bool(widget.property(I18N_SKIP)):
                continue
            self._translate_widget(widget)
            pending.extend(child for child in widget.children() if isinstance(child, QWidget))

    def _translate_widget(self, widget):
        if isinstance(widget, QGroupBox):
            self._set_translated(widget, '_i18n_title', widget.title(), widget.setTitle)
        if isinstance(widget, QAbstractButton):
            self._set_translated(widget, '_i18n_text', widget.text(), widget.setText)
        elif isinstance(widget, QLabel):
            if widget.pixmap() is None or widget.pixmap().isNull():
                self._set_translated(widget, '_i18n_text', widget.text(), widget.setText)
        if isinstance(widget, QLineEdit):
            self._set_translated(widget, '_i18n_placeholder', widget.placeholderText(), widget.setPlaceholderText)
        if isinstance(widget, QComboBox) and widget is not self.language_combo:
            role = Qt.ItemDataRole.UserRole + 117
            for index in range(widget.count()):
                source = widget.itemData(index, role)
                if source is None:
                    source = widget.itemText(index)
                    widget.setItemData(index, source, role)
                translated = tr_source(source, self.language)
                if widget.itemText(index) != translated:
                    widget.setItemText(index, translated)
        if isinstance(widget, QTableWidget):
            role = Qt.ItemDataRole.UserRole + 118
            for column in range(widget.columnCount()):
                item = widget.horizontalHeaderItem(column)
                if item is None:
                    continue
                source = item.data(role)
                if source is None:
                    source = item.text()
                    item.setData(role, source)
                item.setText(tr_source(source, self.language))

    def _on_page_action(self, action, payload=None):
        """Route page actions; intercept Dokkan 'link_bandai' for headless LDPlayer 14 linking."""
        data = dict(payload or {}) if isinstance(payload, dict) else {}
        if action in ('load_account', 'create_fresh_account', 'save_current_account'):
            sname = str(data.get('save_name') or '').strip()
            if sname:
                self._loaded_save_name = sname
        if action == 'dokkan_import_emulator':
            try:
                self._start_dokkan_import()
            except Exception as exc:
                self._on_log_message('error', f'Dokkan import init failed: {exc}')
            return None
        if action == 'link_bandai':
            try:
                from . import local_saves as _ls_mod
                if _ls_mod.get_active_game() == 'dokkan':
                    self._start_dokkan_link(force_guide=bool(data.get('force_guide')))
                    return None
            except Exception as exc:
                self._on_log_message('error', f'Dokkan link init failed: {exc}')
                return None
        self.controller.submit(action, payload)

    def _ensure_dokkan_linker(self):
        from .dokkan_linker import DokkanLinkManager
        if getattr(self, '_dokkan_linker', None) is None:
            self._dokkan_linker = DokkanLinkManager(self)
            self._dokkan_linker.log_message.connect(self._on_log_message)
            self._dokkan_linker.status_changed.connect(self.pages['accounts'].bandai_status.setText)
            self._dokkan_linker.accounts_updated.connect(lambda: self.controller.submit('list_accounts'))
        return self._dokkan_linker

    def _start_dokkan_import(self):
        from . import local_saves as _ls_mod
        linker = self._ensure_dokkan_linker()
        linker.start_import(_ls_mod.get_saves_dir('dokkan'))

    def _start_dokkan_link(self, force_guide: bool = False):
        import json as _json
        from . import local_saves as _ls_mod

        linker = self._ensure_dokkan_linker()

        # Prefer the currently loaded save; fall back to the selected save in the Accounts list
        save_name = str(getattr(self, '_loaded_save_name', '') or '').strip()
        item = self.pages['accounts'].accounts.currentItem()
        selected = str(item.data(Qt.ItemDataRole.UserRole) or '').strip() if item is not None else ''
        if selected:
            save_name = selected

        saves_dir = _ls_mod.get_saves_dir('dokkan')
        acc_path = (saves_dir / save_name / 'account.json') if save_name else None
        if not acc_path or not acc_path.is_file():
            QMessageBox.information(
                self,
                'Select a Dokkan Save',
                f'Please select or load a Dokkan save from the Accounts list first.\n\n'
                f'Saves folder: {saves_dir}',
            )
            return None

        try:
            save_data = _json.loads(acc_path.read_text(encoding='utf-8-sig'))
        except Exception as exc:
            QMessageBox.critical(self, 'Invalid Save', f'Could not read {acc_path.name}: {exc}')
            return None

        linker.start_link(save_name, save_data, force_guide=force_guide)

    def _refresh_status_text(self):
        self.status_text.setText(tr(self._status_key, self.language))

    # ------------------------------------------------------------------ window
    def showEvent(self, event):
        super().showEvent(event)
        if self._centred_once:
            return None
        screen_fn = getattr(self, 'screen', None)
        screen = screen_fn() if callable(screen_fn) else None
        if screen is not None:
            frame = self.frameGeometry()
            frame.moveCenter(screen.availableGeometry().center())
            self.move(frame.topLeft())
        self._centred_once = True

    def closeEvent(self, event):
        self._account_timer.stop()
        if hasattr(self, '_discord_rpc'):
            self._discord_rpc.stop()
        self._save_layout()
        # Hide first: stopping a running farm can take a few seconds and the
        # window would otherwise look frozen while the worker finishes.
        self.hide()
        multifarm = self.pages.get('multifarm')
        if multifarm is not None and hasattr(multifarm, 'shutdown'):
            multifarm.shutdown()
        shutdown = getattr(self.controller, 'shutdown', None)
        if callable(shutdown):
            shutdown()
        self.log_panel.flush()
        self._log_flush_timer.stop()
        self._log_file.flush()
        super().closeEvent(event)
