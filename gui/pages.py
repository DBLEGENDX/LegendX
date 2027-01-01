from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import threading
from PyQt6.QtCore import QSignalBlocker, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QInputDialog, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSpinBox, QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget
from . i18n import normalize_language
from . i18n import tr
from . resources import icon
from . resources import resource_path
from . resources import reward_icon_name
from . widgets import ActionButton
from . widgets import FarmMonitor
from . widgets import MetricCard
SAVE_NAME_RE = re.compile('^[A-Za-z0-9]+$')

PAGE_MARGINS = (24, 18, 24, 18)
PAGE_SPACING = 14


def page_heading(title, subtitle):
    """Short page description; the page title itself lives in the top bar."""
    box = QVBoxLayout()
    box.setContentsMargins(0, 0, 0, 2)
    description = QLabel(subtitle)
    description.setObjectName('PageSubtitle')
    description.setWordWrap(True)
    box.addWidget(description)
    return box


def page_root(widget):
    root = QVBoxLayout(widget)
    root.setContentsMargins(*PAGE_MARGINS)
    root.setSpacing(PAGE_SPACING)
    return root


def form_layout(parent=None):
    form = QFormLayout(parent) if parent is not None else QFormLayout()
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(10)
    return form


def row_layout(parent=None, spacing=10):
    row = QHBoxLayout(parent) if parent is not None else QHBoxLayout()
    row.setSpacing(spacing)
    return row


def tile(button):
    """Large, left aligned action button used in action grids."""
    button.setProperty('tile', True)
    button.setIconSize(QSize(20, 20))
    return button

class BasePage(QWidget):
    action_requested = pyqtSignal(str, object)
    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy_sensitive = []
        self.language = 'en'

    def bind_action(self, button, action, payload_factory=None):
        self._busy_sensitive.append(button)
        def trigger():
            payload = payload_factory() if payload_factory else {}
            if payload is not None:
                self.action_requested.emit(action, payload)
                return None

        button.clicked.connect(trigger)
        return button

    def set_busy(self, busy):
        for widget in self._busy_sensitive:
            widget.setEnabled((not busy))

    def set_language(self, language):
        self.language = normalize_language(language)

    @staticmethod
    def show_error(parent, text):
        msg = str(text).strip() if text is not None else ''
        if not msg:
            msg = 'Unknown error (see the log).'
        QMessageBox.warning(parent, 'DBL', msg)

class HomePage(BasePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._last_summary = None
        # {(category_id, item_id): [QListWidgetItem, ...]} mirrors self.rewards.
        self._reward_index = {}
        root = page_root(self)
        # Account banner: who is connected, at a glance.
        hero = QFrame()
        hero.setObjectName('HeroCard')
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(22, 16, 22, 16)
        hero_layout.setSpacing(16)
        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        title = QLabel('DBL LEGENDS BOT')
        title.setObjectName('HeroTitle')
        self.player = QLabel('No account connected')
        self.player.setObjectName('HeroPlayer')
        self.player.setWordWrap(True)
        subtitle = QLabel('Control your account, farming and rewards from one interface.')
        subtitle.setObjectName('HeroText')
        subtitle.setWordWrap(True)
        text_box.addWidget(title)
        text_box.addWidget(self.player)
        text_box.addWidget(subtitle)
        hero_layout.addLayout(text_box, 1)
        refresh = self.bind_action(ActionButton('Refresh', 'refresh'), 'account_summary')
        refresh.setMinimumWidth(120)
        hero_layout.addWidget(refresh, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(hero)
        account_info = QGroupBox('Account information')
        metrics = QGridLayout(account_info)
        metrics.setHorizontalSpacing(10)
        metrics.setVerticalSpacing(10)
        self.metrics = {'rank': MetricCard('exp', 'Z Level'), 'cc': MetricCard('cc', 'Chrono Crystals'), 'zeni': MetricCard('zeni', 'Zeni'), 'energy': MetricCard('energy', 'Energy tank'), 'stamina': MetricCard('stamina', 'Stamina')}
        self._metrics_grid = metrics
        self._metric_columns = 0
        root.addWidget(account_info)
        quick = QGroupBox('Quick actions')
        quick_layout = QGridLayout(quick)
        quick_layout.setHorizontalSpacing(10)
        quick_layout.setVerticalSpacing(10)
        self.bind_action(tile(ActionButton('Farm everything', 'farm', accent=True)), 'run_all_farm')
        buttons = [self._busy_sensitive[-1], self.bind_action(tile(ActionButton('Missions', 'mission')), 'accept_all_missions'), self.bind_action(tile(ActionButton('Gifts', 'gift')), 'accept_all_gifts'), self.bind_action(tile(ActionButton('Reload information', 'refresh')), 'account_summary')]
        self._quick_grid = quick_layout
        self._quick_buttons = buttons
        self._reflow(force=True)
        root.addWidget(quick)
        recent = QGroupBox('Latest rewards')
        recent_layout = QVBoxLayout(recent)
        recent_layout.setSpacing(10)
        reward_cards = QHBoxLayout()
        reward_cards.setSpacing(10)
        self.reward_metrics = {'cc': MetricCard('cc', 'CC earned', 0), 'zeni': MetricCard('zeni', 'Zeni earned', 0), 'exp': MetricCard('exp', 'EXP earned', 0), 'friendship': MetricCard('fp', 'FP earned', 0)}
        for card in self.reward_metrics.values():
            reward_cards.addWidget(card, 1)
        recent_layout.addLayout(reward_cards)
        self.rewards = QListWidget()
        self.rewards.setMinimumHeight(140)
        self.rewards.setUniformItemSizes(True)
        self.rewards.setIconSize(QSize(24, 24))
        self._show_reward_placeholder()
        recent_layout.addWidget(self.rewards, 1)
        root.addWidget(recent, 1)

    MAX_REWARD_ROWS = 300
    WIDE_LAYOUT_MIN_WIDTH = 980

    @staticmethod
    def _place(grid, widgets, columns):
        for widget in widgets:
            grid.removeWidget(widget)
        for column in range(max(grid.columnCount(), columns)):
            grid.setColumnStretch(column, 1 if column < columns else 0)
        for index, widget in enumerate(widgets):
            grid.addWidget(widget, index // columns, index % columns)

    def _reflow(self, force=False):
        """Five metrics / four actions per row when wide, fewer when narrow."""
        wide = self.width() >= self.WIDE_LAYOUT_MIN_WIDTH
        columns = 5 if wide else 3
        if not force and columns == self._metric_columns:
            return None
        self._metric_columns = columns
        self._place(self._metrics_grid, list(self.metrics.values()), columns)
        self._place(self._quick_grid, self._quick_buttons, 4 if wide else 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reflow()

    def _show_reward_placeholder(self):
        self.rewards.clear()
        self._reward_index.clear()
        placeholder = QListWidgetItem(tr('home.reward_placeholder', self.language))
        placeholder.setData(Qt.ItemDataRole.UserRole + 3, True)
        placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
        self.rewards.addItem(placeholder)

    def _has_reward_placeholder(self):
        return self.rewards.count() == 1 and bool(self.rewards.item(0).data(Qt.ItemDataRole.UserRole + 3))

    def set_summary(self, summary):
        summary = summary or {}
        self._last_summary = dict(summary)
        if summary.get('loaded') is False:
            self.player.setText(tr('account.no_account', self.language))
            for card in self.metrics.values():
                card.set_value(None)
                continue
            return None
        name = (summary.get('player_name') or summary.get('name') or tr('account.connected', self.language))
        player_id = (summary.get('player_id') or summary.get('id') or '—')
        region = str((summary.get('region') or '')).upper()
        platform = str((summary.get('platform') or '')).upper()
        self.player.setText(tr('account.connected_detail', self.language, name=name, player_id=player_id, region=region, platform=platform))
        self.metrics['cc'].set_value(summary.get('cc'))
        self.metrics['rank'].set_value(summary.get('rank'))
        self.metrics['zeni'].set_value(summary.get('zeni'))
        self.metrics['energy'].set_value(summary.get('energy'))
        stamina = summary.get('stamina')
        stamina_max = summary.get('stamina_max')
        if stamina is not None and stamina_max is not None:
            self.metrics['stamina'].set_value(f"{stamina}/{stamina_max}")
            return None
        self.metrics['stamina'].set_value('—')

    def add_reward(self, reward):
        reward = reward or {}
        name = (reward.get('name') or reward.get('label') or 'Item')
        count = reward.get('count', 1)
        icon_name = (reward.get('icon') or reward_icon_name(reward.get('category_id'), reward.get('item_id'), name))
        item = QListWidgetItem(icon(str(icon_name)), f"{name}  ×{count}")
        item.setData(Qt.ItemDataRole.UserRole, reward.get('category_id'))
        item.setData(Qt.ItemDataRole.UserRole + 1, reward.get('item_id'))
        item.setData(Qt.ItemDataRole.UserRole + 2, str(name))
        if self._has_reward_placeholder():
            self.rewards.clear()
            self._reward_index.clear()
        self.rewards.insertItem(0, item)
        self._reward_index.setdefault((reward.get('category_id'), reward.get('item_id')), []).append(item)
        # Long farm sessions used to grow this list without limit.
        while self.rewards.count() > self.MAX_REWARD_ROWS:
            self._forget_reward_item(self.rewards.takeItem(self.rewards.count() - 1))

    def _forget_reward_item(self, item):
        if item is None:
            return None
        key = (item.data(Qt.ItemDataRole.UserRole), item.data(Qt.ItemDataRole.UserRole + 1))
        bucket = self._reward_index.get(key)
        if not bucket:
            return None
        bucket[:] = [entry for entry in bucket if entry is not item]
        if not bucket:
            del self._reward_index[key]

    def apply_reward_artwork(self, items):
        for artwork in (items or []):
            if (not isinstance(artwork, dict) or not artwork.get('icon_path')):
                continue
            for item in self._reward_index.get((artwork.get('category_id'), artwork.get('item_id')), ()):
                item.setIcon(icon(artwork['icon_path']))

    def apply_reward_payload(self, payload):
        payload = payload or {}
        for key, card in self.reward_metrics.items():
            card.set_value(payload.get(key, 0))
        for reward in (payload.get('items', []) or []):
            self.add_reward(reward)
        missions = int((payload.get('missions', 0) or 0))
        if missions:
            self.add_reward({'name': tr('home.completed_missions', self.language), 'count': missions, 'icon': 'mission'})
            return None

    def set_language(self, language):
        super().set_language(language)
        if self._has_reward_placeholder():
            self.rewards.item(0).setText(tr('home.reward_placeholder', self.language))
        if self._last_summary is not None:
            self.set_summary(self._last_summary)
            return None
        self.player.setText(tr('account.no_account', self.language))

class AccountInfoDialog(QDialog):
    refresh_requested = pyqtSignal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.language = 'en'
        self._summary = {}
        self.setWindowTitle('Account information')
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(14)
        card = QFrame()
        card.setObjectName('Card')
        form = form_layout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setHorizontalSpacing(24)
        self.values = {}
        self.labels = {}
        for key, label_key in (('name', 'account.player_name'), ('player_id', 'account.player_id'), ('rank', 'account.rank'), ('cc', 'account.cc'), ('zeni', 'account.zeni'), ('energy', 'account.energy'), ('stamina', 'account.stamina'), ('region', 'account.region'), ('platform', 'account.platform')):
            label = QLabel(tr(label_key, self.language))
            label.setObjectName('DialogKey')
            value = QLabel('—')
            value.setObjectName('DialogValue')
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.labels[key] = (label, label_key)
            self.values[key] = value
            form.addRow(label, value)
        layout.addWidget(card)
        self.hint = QLabel()
        self.hint.setObjectName('MutedLabel')
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = row_layout()
        self.refresh_button = ActionButton('Refresh', 'refresh', accent=True)
        self.refresh_button.clicked.connect(self.refresh_requested)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch()
        self.close_button = QPushButton('Close')
        self.close_button.setMinimumWidth(96)
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)
        self.set_language('en')

    def set_summary(self, summary):
        self._summary = dict((summary or {}))
        loaded = bool(self._summary.get('loaded'))
        for key, value in self.values.items():
            current = self._summary.get(key) if loaded else None
            if key == 'name' and loaded:
                current = (self._summary.get('player_name') or current)
            if key == 'stamina' and current is not None:
                current = '{}/{}'.format(current, self._summary.get('stamina_max', '—'))
            elif isinstance(current, int) and key not in frozenset({'player_id', 'rank'}):
                current = format(current, ',').replace(',', ' ')
            value.setText('—' if current is None or current == '' else str(current))
        self.refresh_button.setEnabled(loaded and not getattr(self, '_busy', False))
        self._update_freshness_hint()

    def _update_freshness_hint(self):
        stale = self._summary.get('refresh_confirmed') is False
        self.hint.setText(tr('account.stale_hint' if stale else 'account.live_hint', self.language))

    def set_busy(self, busy):
        self._busy = bool(busy)
        self.refresh_button.setEnabled(bool(self._summary.get('loaded')) and not self._busy)

    def set_language(self, language):
        self.language = normalize_language(language)
        self.setWindowTitle(tr('account.info_title', self.language))
        for label, key in self.labels.values():
            label.setText(tr(key, self.language))
        self.refresh_button.setText(tr('common.refresh', self.language))
        self.close_button.setText(tr('common.close', self.language))
        self._update_freshness_hint()

class AccountsPage(BasePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        root = page_root(self)
        root.addLayout(page_heading('Accounts', 'Load a save or import an account without typing commands.'))
        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(PAGE_SPACING)
        saved = QGroupBox('Saves')
        saved_layout = QVBoxLayout(saved)
        saved_layout.setSpacing(10)
        self.accounts = QListWidget()
        self.accounts.setAlternatingRowColors(True)
        self.accounts.setMinimumHeight(200)
        self.accounts.setIconSize(QSize(26, 26))
        self.accounts.itemDoubleClicked.connect((lambda _item: self._load_selected()))
        saved_layout.addWidget(self.accounts, 1)
        saved_buttons = row_layout()
        load = ActionButton('Load', 'account', accent=True)
        load.clicked.connect(self._load_selected)
        self._busy_sensitive.append(load)
        refresh = self.bind_action(ActionButton('Refresh', 'refresh'), 'list_accounts')
        self.info_button = ActionButton('Account information', 'account')
        self.info_button.setObjectName('AccountInfoButton')
        saved_buttons.addWidget(load, 1)
        saved_buttons.addWidget(refresh, 1)
        saved_buttons.addWidget(self.info_button, 1)
        saved_layout.addLayout(saved_buttons)
        from . import local_saves as _local_saves
        self.saves_dir_label = QLabel(f'Local folder: {_local_saves.get_saves_dir()}')
        self.saves_dir_label.setObjectName('MutedLabel')
        self.saves_dir_label.setProperty('_i18n_skip', True)
        self.saves_dir_label.setWordWrap(True)
        saved_layout.addWidget(self.saves_dir_label)
        folder_buttons = row_layout()
        open_dir_btn = ActionButton('Open Folder', 'save')
        open_dir_btn.clicked.connect(self._open_saves_folder)
        change_dir_btn = ActionButton('Change Folder…', 'settings')
        change_dir_btn.clicked.connect(self._change_saves_folder)
        import_dir_btn = ActionButton('Import Save…', 'plus')
        import_dir_btn.clicked.connect(self._import_save_folder)
        folder_buttons.addWidget(open_dir_btn, 1)
        folder_buttons.addWidget(change_dir_btn, 1)
        folder_buttons.addWidget(import_dir_btn, 1)
        saved_layout.addLayout(folder_buttons)
        left.addWidget(saved, 1)
        ecd_box = QGroupBox('Connect with ECD file')
        ecd_form = form_layout(ecd_box)
        self.ecd_region = self._region_combo()
        self.ecd_platform = self._platform_combo()
        self.ecd_button = ActionButton('Choose and load an ECD file…', 'account')
        self.ecd_button.setObjectName('LoadEcdFileButton')
        self.ecd_button.clicked.connect(self._select_ecd)
        self._busy_sensitive.append(self.ecd_button)
        ecd_form.addRow('Region', self.ecd_region)
        ecd_form.addRow('Platform', self.ecd_platform)
        ecd_form.addRow(self.ecd_button)
        self.save_loaded_button = ActionButton('Save loaded account…', 'account')
        self.save_loaded_button.clicked.connect(self._save_loaded_account)
        self._busy_sensitive.append(self.save_loaded_button)
        ecd_form.addRow(self.save_loaded_button)
        ecd_hint = QLabel('The original file stays unchanged. The account is loaded in memory.')
        ecd_hint.setWordWrap(True)
        ecd_hint.setObjectName('MutedLabel')
        ecd_form.addRow(ecd_hint)
        left.addWidget(ecd_box)
        body.addLayout(left, 5)
        actions = QVBoxLayout()
        actions.setSpacing(PAGE_SPACING)
        fresh = QGroupBox('New account')
        fresh_form = form_layout(fresh)
        self.fresh_name = QLineEdit()
        self.fresh_name.setObjectName('FreshSaveName')
        self.fresh_name.setPlaceholderText('Save name')
        self.fresh_region = self._region_combo()
        self.fresh_platform = self._platform_combo()
        create = ActionButton('Create account', 'plus', accent=True)
        create.clicked.connect(self._create_fresh)
        self._busy_sensitive.append(create)
        fresh_form.addRow('Save name', self.fresh_name)
        fresh_form.addRow('Region', self.fresh_region)
        fresh_form.addRow('Platform', self.fresh_platform)
        fresh_form.addRow(create)
        actions.addWidget(fresh)
        bandai = QGroupBox('Bandai ID (Import or Link Your Own Account)')
        self.bandai_box = bandai
        bandai_form = form_layout(bandai)
        self.bandai_form = bandai_form
        self.bandai_guide = QLabel(
            '• Import: Enter a new save name, pick your account\'s exact Region & Platform, then sign in locally.\n'
            '• Link: Load a save from the left first, then click Link to bind it to a Bandai Namco ID.'
        )
        self.bandai_guide.setObjectName('MutedLabel')
        self.bandai_guide.setProperty('_i18n_skip', True)
        self.bandai_guide.setWordWrap(True)
        bandai_form.addRow(self.bandai_guide)
        self.bandai_name = QLineEdit()
        self.bandai_name.setObjectName('BandaiSaveName')
        self.bandai_name.setPlaceholderText('New save name (e.g. mymain)')
        self.bandai_region = self._region_combo()
        self.bandai_platform = self._platform_combo()
        import_button = ActionButton('Import with Bandai ID', 'bandai', accent=True)
        import_button.clicked.connect(self._import_bandai)
        self._busy_sensitive.append(import_button)
        self.bandai_import_button = import_button
        self.google_import_button = ActionButton('Import with Google (GB / JP)', 'bandai', accent=True)
        self.google_import_button.clicked.connect(self._import_google)
        self.google_import_button.hide()
        self._busy_sensitive.append(self.google_import_button)
        self.google_link_button = self.bind_action(ActionButton('Link loaded account to Google', 'link'), 'link_google')
        self.google_link_button.hide()
        self.google_unlink_button = ActionButton('Unlink Google from loaded account', 'stop')
        self.google_unlink_button.clicked.connect(self._unlink_google)
        self.google_unlink_button.hide()
        self._busy_sensitive.append(self.google_unlink_button)
        self.link_button = self.bind_action(ActionButton('Link loaded account', 'link'), 'link_bandai')
        self.dokkan_import_button = ActionButton('Import from LDPlayer 14', 'bandai')
        self.dokkan_import_button.clicked.connect(
            lambda: self.action_requested.emit('dokkan_import_emulator', {})
        )
        self.dokkan_import_button.hide()
        self.dokkan_guide_button = ActionButton('LDPlayer 14 Setup Guide', 'info')
        self.dokkan_guide_button.clicked.connect(
            lambda: self.action_requested.emit('link_bandai', {'force_guide': True})
        )
        self.dokkan_guide_button.hide()
        bandai_form.addRow('Save name', self.bandai_name)
        bandai_form.addRow('Region', self.bandai_region)
        bandai_form.addRow('Platform', self.bandai_platform)
        bandai_form.addRow(import_button)
        bandai_form.addRow(self.google_import_button)
        bandai_form.addRow(self.google_link_button)
        bandai_form.addRow(self.google_unlink_button)
        bandai_form.addRow(self.dokkan_import_button)
        bandai_form.addRow(self.link_button)
        bandai_form.addRow(self.dokkan_guide_button)
        self.bandai_status = QLabel('')
        self.bandai_status.setProperty('_i18n_skip', True)
        self.bandai_status.setWordWrap(True)
        self.bandai_status.setObjectName('BandaiLinkStatus')
        bandai_form.addRow(self.bandai_status)
        actions.addWidget(bandai)
        actions.addStretch(1)
        body.addLayout(actions, 4)
        root.addLayout(body, 1)

    @staticmethod
    def _region_combo():
        combo = QComboBox()
        combo.addItem('Global', 'gb')
        combo.addItem('Japan', 'jp')
        return combo

    @staticmethod
    def _platform_combo():
        combo = QComboBox()
        combo.addItem('Android', 'android')
        combo.addItem('iOS', 'ios')
        return combo

    def set_accounts(self, accounts):
        selected = self.accounts.currentItem().data(Qt.ItemDataRole.UserRole) if self.accounts.currentItem() else None
        self.accounts.clear()
        for account in (accounts or []):
            name = str((account.get('name') or 'Unnamed'))
            player = (account.get('player') or 'PLAYER')
            player_id = (account.get('id') or '—')
            region = str((account.get('region') or '')).upper()
            platform = str((account.get('platform') or '')).upper()
            item = QListWidgetItem(icon('account'), f"{name}\n{player}  •  {player_id}  •  {region}/{platform}")
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.accounts.addItem(item)
            if name == selected:
                self.accounts.setCurrentItem(item)

    def _load_selected(self):
        if self._busy:
            return None
        item = self.accounts.currentItem()
        save_name = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if item is None or not str(save_name or '').strip():
            return self.show_error(self, 'Select a save.')
        self.action_requested.emit('load_account', {'save_name': str(save_name).strip()})

    def set_busy(self, busy):
        self._busy = bool(busy)
        super().set_busy(busy)

    def _select_ecd(self):
        if self._busy:
            return None
        path, _selected_filter = QFileDialog.getOpenFileName(self, tr('accounts.ecd_select', self.language), '', 'ECD file (ecd* *.ecd *.json);;All files (*)')
        if not path or self._busy:
            return None
        self.action_requested.emit('load_ecd_file', {'path': path, 'region': self.ecd_region.currentData(), 'platform': self.ecd_platform.currentData()})

    def _save_loaded_account(self):
        if self._busy:
            return None
        name, accepted = QInputDialog.getText(self, 'Save account', 'Name (letters and numbers):')
        if not accepted or self._busy:
            return None
        if not SAVE_NAME_RE.fullmatch(name.strip()):
            return self.show_error(self, 'Use a name made of letters and numbers.')
        self.action_requested.emit('save_current_account', {'save_name': name.strip()})

    @staticmethod
    def _valid_name(widget):
        value = widget.text().strip()
        if SAVE_NAME_RE.fullmatch(value):
            return value
        return ''

    def set_game_mode(self, game: str):
        """For Dokkan Battle, restrict fresh account creation to Global only (JP requires device attestation)."""
        is_dokkan = str(game or 'dbl').strip().lower() == 'dokkan'
        self.fresh_region.blockSignals(True)
        self.fresh_region.clear()
        self.fresh_region.addItem('Global', 'gb')
        if not is_dokkan:
            self.fresh_region.addItem('Japan', 'jp')
        self.fresh_region.setCurrentIndex(0)
        self.fresh_region.blockSignals(False)
        self.fresh_platform.blockSignals(True)
        self.fresh_platform.clear()
        if is_dokkan:
            self.fresh_platform.addItem('iOS (Fresh signup is iOS only — Android: import via Google)', 'ios')
        else:
            self.fresh_platform.addItem('Android', 'android')
            self.fresh_platform.addItem('iOS', 'ios')
        self.fresh_platform.setCurrentIndex(0)
        self.fresh_platform.blockSignals(False)
        self._current_game_mode = 'dokkan' if is_dokkan else 'dbl'
        try:
            from . import local_saves as _local_saves
            self.saves_dir_label.setText(f'Local folder: {_local_saves.get_saves_dir("dokkan" if is_dokkan else "dbl")}')
        except Exception:
            pass
        if is_dokkan:
            import sys as _sys
            emu_label = 'MuMu Player' if _sys.platform == 'darwin' else 'LDPlayer 14'
            self.bandai_box.setTitle('Google Sign-In & Emulator Transfer (Global 6.7.5 & Japan 6.7.6 LIVE)')
            self.bandai_guide.setText(
                '• Dokkan Global (6.7.5) & Japan (6.7.6) are BOTH live! Pick Region = Global or Japan below to import via Google or File.\n'
                '• Google Import: Enter a save name, pick your phone\'s EXACT Region (Global/Japan) & Platform (Android vs iOS), then sign in with Google.\n'
                '• IMPORTANT: Switching Android ↔ iOS resets Dragon Stones to 0! LegendX automatically blocks OS mismatches before transferring.\n'
                '• Fresh JP or Android starter? Create a Lv 1 account in Dokkan on your phone/emulator, link Google, then Import with Google here.\n'
                f'• Emulator ({emu_label}): You can also pull/push saves via {emu_label} below.'
            )
            self.google_import_button.show()
            self.google_link_button.show()
            self.google_unlink_button.show()
            self.dokkan_import_button.setText(f'Import from {emu_label}')
            self.dokkan_import_button.show()
            self.link_button.setText(f'Link loaded account ({emu_label})')
            self.dokkan_guide_button.setText(f'{emu_label} Setup Guide')
            self.dokkan_guide_button.show()
            for w in (self.bandai_name, self.bandai_region, self.bandai_platform):
                self.bandai_form.setRowVisible(w, True)
            self.bandai_form.setRowVisible(self.bandai_import_button, False)
            self.bandai_form.setRowVisible(self.google_import_button, True)
            self.bandai_form.setRowVisible(self.google_link_button, True)
            self.bandai_form.setRowVisible(self.google_unlink_button, True)
        else:
            self.bandai_box.setTitle('Bandai ID & Google Sign-In (Import or Link Your Account)')
            self.bandai_guide.setText(
                '• Import (Bandai ID / Google): Enter a new save name, pick your account\'s exact Region & Platform, then sign in locally.\n'
                '• Link: Load a save from the left first, then bind it to Bandai Namco ID or Google Play Games.'
            )
            self.google_import_button.show()
            self.google_link_button.show()
            self.google_unlink_button.hide()
            self.dokkan_import_button.hide()
            self.link_button.setText('Link loaded account (Bandai ID)')
            self.dokkan_guide_button.hide()
            for w in (self.bandai_name, self.bandai_region, self.bandai_platform, self.bandai_import_button):
                self.bandai_form.setRowVisible(w, True)
            self.bandai_form.setRowVisible(self.google_import_button, True)
            self.bandai_form.setRowVisible(self.google_link_button, True)
            self.bandai_form.setRowVisible(self.google_unlink_button, False)
            self.bandai_form.setRowVisible(self.google_unlink_button, False)

    def _create_fresh(self):
        if self._busy:
            return None
        save_name = self._valid_name(self.fresh_name)
        if not save_name:
            return self.show_error(self, 'The name may only contain letters and numbers.')
        self.action_requested.emit('create_fresh_account', {'save_name': save_name, 'region': self.fresh_region.currentData(), 'platform': self.fresh_platform.currentData()})

    def _import_bandai(self):
        if self._busy:
            return None
        save_name = self._valid_name(self.bandai_name)
        if not save_name:
            return self.show_error(self, "Choose a valid save name (letters and numbers only) before importing.")
        region_label = self.bandai_region.currentText()
        platform_label = self.bandai_platform.currentText()
        msg = (
            f"Save name: {save_name}\n"
            f"Region: {region_label}   |   Platform: {platform_label}\n\n"
            "Before continuing, please double-check:\n"
            "• Region & Platform MUST match your account (switching Android ↔ iOS resets Chrono Crystals in DB Legends!).\n"
            "• 24-Hour Transfer Cooldown: Bandai only allows transferring the same account once every 24 hours. "
            "Once imported, your save is stored locally in LegendXSAVES — just click Load next time instead of re-importing.\n"
            "• 100% Local Login: The Bandai Namco sign-in window opens locally on your PC. Your email and password are never sent to LegendX.\n\n"
            "Continue and open Bandai Namco ID login?"
        )
        answer = QMessageBox.question(self, 'Import Account with Bandai ID', msg, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes or self._busy:
            return None
        self.action_requested.emit('login_bandai', {'save_name': save_name, 'region': self.bandai_region.currentData(), 'platform': self.bandai_platform.currentData(), 'code': None})

    def _import_google(self):
        if self._busy:
            return None
        save_name = self._valid_name(self.bandai_name)
        if not save_name:
            return self.show_error(self, 'Enter a valid save name (letters and numbers only) first.')
        reg = self.bandai_region.currentData() or 'gb'
        plat = self.bandai_platform.currentData() or 'ios'
        reg_label = self.bandai_region.currentText()
        plat_label = self.bandai_platform.currentText()
        is_dokkan = getattr(self, '_current_game_mode', 'dbl') == 'dokkan'
        currency = 'Dragon Stones' if is_dokkan else 'Chrono Crystals'
        msg = (
            f"Save name: {save_name}\n"
            f"Region: {reg_label}   |   Platform: {plat_label}\n\n"
            "IMPORTANT — CHECK YOUR PLATFORM BEFORE CONTINUING:\n"
            f"• Platform ({plat_label}) MUST match the phone OS your account is currently on.\n"
            f"• Transferring between Android ↔ iOS wipes ALL {currency} to 0!\n"
            + (
                "• Stone-Wipe Guard is ON: LegendX will automatically cancel the transfer if Dokkan reports an OS mismatch.\n"
                if is_dokkan
                else "• Note: DB Legends Google Play Games linking is Android-only.\n"
            )
            + "\nContinue and open Google Sign-In?"
        )
        answer = QMessageBox.question(
            self,
            'Confirm Platform — Import with Google',
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes or self._busy:
            return None
        self.action_requested.emit('login_google', {'save_name': save_name, 'region': reg, 'platform': plat})

    def _unlink_google(self):
        if self._busy:
            return None
        answer = QMessageBox.warning(
            self,
            'Unlink Google Account',
            'Are you sure you want to unlink Google from the currently loaded Dokkan Battle account?\n\n'
            'Keep your local save file safe — after unlinking, you can only access this account via your save file or another link.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes and not self._busy:
            self.action_requested.emit('unlink_google', {})

    def _open_saves_folder(self):
        from . import local_saves as _local_saves
        try:
            _local_saves.open_saves_folder()
        except Exception as exc:
            self.show_error(self, f'Could not open folder: {exc}')

    def _change_saves_folder(self):
        from . import local_saves as _local_saves
        current = str(_local_saves.get_saves_dir())
        chosen = QFileDialog.getExistingDirectory(self, 'Choose Local Saves Folder', current)
        if not chosen:
            return None
        try:
            new_dir = _local_saves.set_saves_dir(chosen)
            self.saves_dir_label.setText(f'Local folder: {new_dir}')
            self.action_requested.emit('list_accounts', {})
        except Exception as exc:
            self.show_error(self, f'Could not update saves folder: {exc}')

    def _import_save_folder(self):
        from . import local_saves as _local_saves
        chosen = QFileDialog.getExistingDirectory(self, 'Import Existing Save Folder into LegendXSAVES', str(Path.home()))
        if not chosen:
            return None
        try:
            imported_name = _local_saves.import_save_folder(chosen)
            self.action_requested.emit('list_accounts', {})
            QMessageBox.information(
                self,
                'Save Imported',
                f"Save '{imported_name}' was copied into your local saves folder:\n{_local_saves.get_saves_dir()}",
            )
        except Exception as exc:
            self.show_error(self, str(exc))

class FarmPage(BasePage):
    stop_requested = pyqtSignal()
    dokkan_shop_requested = pyqtSignal()
    def __init__(self, parent=None):
        super().__init__(parent)
        root = page_root(self)
        root.addLayout(page_heading('Farm', 'Story, events and specific stages with automatic recovery.'))
        self.content_stack = QStackedWidget()
        self.controls_page = QWidget()
        controls_root = QVBoxLayout(self.controls_page)
        controls_root.setContentsMargins(0, 0, 0, 0)
        controls_root.setSpacing(PAGE_SPACING)
        modes_card = QFrame()
        modes_card.setObjectName('Card')
        modes = QGridLayout(modes_card)
        modes.setContentsMargins(14, 14, 14, 14)
        modes.setHorizontalSpacing(10)
        modes.setVerticalSpacing(10)
        story_normal = self.bind_action(tile(ActionButton('Normal story', 'story')), 'run_story', (lambda: {'hard': False}))
        story_hard = self.bind_action(tile(ActionButton('Hard story', 'story')), 'run_story', (lambda: {'hard': True}))
        events_normal = self.bind_action(tile(ActionButton('Normal events', 'event')), 'run_events', (lambda: {'hard': False}))
        events_hard = self.bind_action(tile(ActionButton('Hard events', 'event')), 'run_events', (lambda: {'hard': True}))
        farm_all = self.bind_action(tile(ActionButton('Farm everything', 'farm', accent=True)), 'run_all_farm')
        boss_rush = self.bind_action(tile(ActionButton('Farm Boss Rush', 'event')), 'run_boss_rush')
        auto_missions = self.bind_action(tile(ActionButton('Farm remaining missions', 'mission')), 'run_auto_missions')
        self._raid_tile = self.bind_action(tile(ActionButton('Raid Auto (2-Acc + CC)', 'event')), 'run_raid_auto', self._raid_payload)
        self._coop_tile = self.bind_action(tile(ActionButton('Co-Op Auto (2-Acc + CC)', 'event')), 'run_coop_auto')
        # Primary action on its own row, then pairs: normal | hard.
        modes.addWidget(farm_all, 0, 0, 1, 2)
        modes.addWidget(story_normal, 1, 0)
        modes.addWidget(story_hard, 1, 1)
        modes.addWidget(events_normal, 2, 0)
        modes.addWidget(events_hard, 2, 1)
        modes.addWidget(boss_rush, 3, 0)
        modes.addWidget(auto_missions, 3, 1)
        modes.addWidget(self._raid_tile, 4, 0)
        modes.addWidget(self._coop_tile, 4, 1)
        modes.setColumnStretch(0, 1)
        modes.setColumnStretch(1, 1)
        controls_root.addWidget(modes_card)
        self.raid_box = QGroupBox('Shared-Boss Raid Auto (Safe Raid Guard — Select Raid)')
        raid_layout = row_layout(self.raid_box)
        self.raid_selector = QComboBox()
        self.raid_selector.addItem('All Active Raids (Auto)', None)
        self.raid_scan_btn = self.bind_action(ActionButton('Scan Raids', 'refresh'), 'list_active_raids')
        self.raid_runs = QSpinBox()
        self.raid_runs.setRange(1, 150)
        self.raid_runs.setValue(25)
        self.raid_continuous = QCheckBox('Safe Continuous (max 150)')
        self.raid_continuous.setToolTip(
            'Safe Raid Guard active: 18–30s realistic combat duration, randomized damage, '
            'clean room teardown, automatic 2-min cooldown breaks every 25 clears, and a 150-clear session cap '
            'to protect both accounts from Bandai online/PvP restrictions.'
        )
        self.raid_continuous.toggled.connect(lambda on: self.raid_runs.setEnabled(not on))
        raid_start_btn = self.bind_action(ActionButton('Start Raid', 'play', accent=True), 'run_raid_auto', self._raid_payload)
        raid_layout.addWidget(QLabel('Raid'))
        raid_layout.addWidget(self.raid_selector, 2)
        raid_layout.addWidget(self.raid_scan_btn)
        raid_layout.addWidget(QLabel('Runs'))
        raid_layout.addWidget(self.raid_runs)
        raid_layout.addWidget(self.raid_continuous)
        raid_layout.addWidget(raid_start_btn)
        controls_root.addWidget(self.raid_box)
        self.gems_box = QGroupBox('Incredible Gems Farm (Green & Blue — Dokkan Quest)')
        gems_layout = row_layout(self.gems_box)
        self.gems_color = QComboBox()
        self.gems_color.addItem('Both Green & Blue Gems (Auto)', 'both')
        self.gems_color.addItem('Green Gems (Area 31-4 / 32-2)', 'green')
        self.gems_color.addItem('Blue Gems (Area 34-4 / 38-7)', 'blue')
        self.gems_runs = QSpinBox()
        self.gems_runs.setRange(1, 500)
        self.gems_runs.setValue(20)
        self.gems_start_btn = self.bind_action(
            ActionButton('Farm Gems', 'play', accent=True),
            'run_gems_farm',
            lambda: {'gem_color': self.gems_color.currentData(), 'runs': int(self.gems_runs.value())},
        )
        self.gems_shop_btn = ActionButton('Shop & Storage', 'summon')
        self.gems_shop_btn.clicked.connect(self.dokkan_shop_requested.emit)
        self._busy_sensitive.append(self.gems_shop_btn)
        gems_layout.addWidget(QLabel('Gem Type'))
        gems_layout.addWidget(self.gems_color, 2)
        gems_layout.addWidget(QLabel('Runs'))
        gems_layout.addWidget(self.gems_runs)
        gems_layout.addWidget(self.gems_start_btn)
        gems_layout.addWidget(self.gems_shop_btn)
        self.gems_box.setVisible(False)
        controls_root.addWidget(self.gems_box)
        part_box = QGroupBox('Specific story part')
        part_layout = row_layout(part_box)
        self.part = QSpinBox()
        self.part.setRange(1, 99)
        self.part.setValue(1)
        self.part_difficulty = QComboBox()
        self.part_difficulty.addItem('Normal', False)
        self.part_difficulty.addItem('Hard', True)
        part_button = self.bind_action(ActionButton('Farm this part', 'story'), 'run_story', (lambda: {'hard': self.part_difficulty.currentData(), 'part_filter': self.part.value()}))
        part_layout.addWidget(QLabel('Part'))
        part_layout.addWidget(self.part)
        part_layout.addWidget(self.part_difficulty)
        part_layout.addWidget(part_button, 1)
        controls_root.addWidget(part_box)
        stage = QGroupBox('Specific stage')
        stage_layout = row_layout(stage)
        self.stage_id = QSpinBox()
        self.stage_id.setRange(1, 999999999)
        self.stage_id.setValue(10010101)
        self.stage_difficulty = QComboBox()
        self.stage_difficulty.addItem('Normal', 'NORMAL')
        self.stage_difficulty.addItem('Hard', 'HARD')
        self.stage_count = QSpinBox()
        self.stage_count.setRange(1, 9999)
        run = self.bind_action(ActionButton('Start', 'play', accent=True), 'run_stage_repeated', (lambda: {'stage_id': self.stage_id.value(), 'difficulty': self.stage_difficulty.currentData(), 'count': self.stage_count.value()}))
        stage_layout.addWidget(QLabel('ID'))
        stage_layout.addWidget(self.stage_id, 2)
        stage_layout.addWidget(QLabel('Difficulty'))
        stage_layout.addWidget(self.stage_difficulty, 1)
        stage_layout.addWidget(QLabel('Count'))
        stage_layout.addWidget(self.stage_count, 1)
        stage_layout.addWidget(run)
        controls_root.addWidget(stage)
        controls_root.addStretch(1)
        self.monitor_page = QWidget()
        monitor_root = QVBoxLayout(self.monitor_page)
        monitor_root.setContentsMargins(0, 0, 0, 0)
        monitor_root.setSpacing(8)
        self.monitor = FarmMonitor()
        self.monitor.setMinimumHeight(400)
        self.monitor.stop_button.clicked.connect(self.stop_requested)
        self.progress = self.monitor.progress
        self.return_button = ActionButton('Back to controls', 'farm')
        self.return_button.clicked.connect(self.show_controls)
        self.return_button.setEnabled(False)
        monitor_root.addWidget(self.monitor, 1)
        monitor_root.addWidget(self.return_button, 0, Qt.AlignmentFlag.AlignRight)
        self.content_stack.addWidget(self.controls_page)
        self.content_stack.addWidget(self.monitor_page)
        root.addWidget(self.content_stack, 1)

    def _raid_payload(self):
        continuous = bool(self.raid_continuous.isChecked())
        runs_val = int(self.raid_runs.value())
        if continuous or runs_val > 50:
            ans = QMessageBox.question(
                self,
                'Safe Raid Guard — Account Protection Notice',
                'You are starting a high-volume Shared-Boss Raid session '
                f'({"Safe Continuous up to 150 clears" if continuous else f"{runs_val} clears"}).\n\n'
                'Safe Raid Guard is ON automatically:\n'
                '• 18–30s realistic combat timing + randomized boss damage\n'
                '• Clean FriendMatch room teardown (no server spam)\n'
                '• Automatic ~2 min cooldown break every 25 clears\n'
                '• Hard safety stop at 150 clears per session\n\n'
                'Tip: Avoid marathon Raid sessions on your main account — split farming across days/sessions.\n\n'
                'Continue?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return None
        rid = self.raid_selector.currentData()
        return {
            'raid_id': rid,
            'max_battles': 0 if continuous else runs_val,
            'continuous': continuous,
            'auto_exchange_cc': True,
        }

    def set_active_raids(self, raids):
        prev = self.raid_selector.currentData()
        self.raid_selector.blockSignals(True)
        self.raid_selector.clear()
        self.raid_selector.addItem('All Active Raids (Auto)', None)
        restore_idx = 0
        for row in (raids or []):
            if not isinstance(row, dict):
                continue
            smid = int(row.get('story_master_id') or 0)
            if smid <= 0:
                continue
            title = str(row.get('title') or f'Raid #{smid}').strip()
            daily = int(row.get('today_left') or 0)
            pts = int(row.get('fighting_point') or 0)
            label = f"{title} [#{smid}] • Daily left: {daily} • Pts: {pts:,}"
            self.raid_selector.addItem(label, smid)
            if prev == smid:
                restore_idx = self.raid_selector.count() - 1
        self.raid_selector.setCurrentIndex(restore_idx)
        self.raid_selector.blockSignals(False)

    def set_game_mode(self, game: str):
        is_dokkan = str(game or 'dbl').strip().lower() == 'dokkan'
        self._raid_tile.setVisible(not is_dokkan)
        self._coop_tile.setVisible(not is_dokkan)
        self.raid_box.setVisible(not is_dokkan)
        if hasattr(self, 'gems_box'):
            self.gems_box.setVisible(is_dokkan)

    def set_busy(self, busy):
        super().set_busy(busy)
        if not busy and hasattr(self, 'raid_runs') and hasattr(self, 'raid_continuous'):
            self.raid_runs.setEnabled(not self.raid_continuous.isChecked())

    def set_active_accounts(self, primary_name='', partner_name='', partner_cc=None):
        if hasattr(self.monitor, 'set_active_accounts'):
            self.monitor.set_active_accounts(primary_name, partner_name, partner_cc)

    def begin_tracking(self, action, account_name='', partner_name='', partner_cc=None):
        labels = {'run_story': tr('farm.tracking_story', self.language), 'run_events': tr('farm.tracking_events', self.language), 'run_all_farm': tr('farm.tracking_all', self.language), 'run_stage_repeated': tr('farm.tracking_stage', self.language), 'automissions': tr('action.auto_missions', self.language), 'run_auto_missions': tr('action.auto_missions', self.language), 'run_boss_rush': tr('action.boss_rush', self.language), 'run_raid_auto': 'Raid Auto (2-Account)', 'run_coop_auto': 'Co-Op Auto (2-Account)', 'run_gems_farm': 'Incredible Gems Farm (Green & Blue)', 'run_daily_spin': 'Daily Spin Wheel'}
        self.monitor.begin_session(labels.get(action, 'Farm DB Legends'))
        self.set_active_accounts(account_name, partner_name, partner_cc)
        self.return_button.setEnabled(False)
        self.content_stack.setCurrentWidget(self.monitor_page)

    def show_controls(self):
        self.content_stack.setCurrentWidget(self.controls_page)

    def set_language(self, language):
        super().set_language(language)
        self.monitor.set_language(self.language)
        self.return_button.setText(tr('live.back_to_controls', self.language))

    def handle_farm_event(self, event):
        event_type = str(((event or {}).get('type') or (event or {}).get('event') or ''))
        if event_type == 'stage_started':
            self.monitor.stage_started(event)
            return None
        if event_type == 'stage_cleared':
            self.monitor.stage_cleared(event)
            return None
        if event_type == 'overall_progress':
            self.monitor.update_overall_progress(event.get('percent', 0), event.get('phase', ''), event.get('detail', ''))
            return None
        if event_type in frozenset({'progress', 'stage_progress'}):
            self.monitor.update_progress(event.get('current', 0), event.get('total', 0), event.get('label', 'Farm'))
            return None
        if event_type in frozenset({'farm_stopped', 'stop_requested'}):
            self.monitor.finish_session(stopped=True)
            return None
        if event_type in frozenset({'farm_error', 'stage_failed'}):
            self.monitor.finish_session(failed=True, error_message=(event.get('message') or event.get('error')))
            return None
        if event_type in frozenset({'farm_finished', 'repeat_finished'}):
            if getattr(self.monitor, '_explicit_overall', False):
                return None
            self.monitor.finish_session(stopped=bool(event.get('stopped')), final=False)
            return None

    def apply_battle_rewards(self, payload):
        self.monitor.apply_rewards(payload)

    def finish_tracking(self, result=None, failed=False):
        result = result or {}
        stopped = bool((result.get('stopped') or result.get('cancelled'))) if isinstance(result, dict) else False
        error_message = None
        if isinstance(result, dict):
            detail = result.get('error')
            if isinstance(detail, dict):
                error_message = detail.get('message')
            elif detail:
                error_message = str(detail)
        self.monitor.finish_session(stopped=stopped, failed=failed, error_message=error_message, final=True)
        self.return_button.setEnabled(True)

class MissionsPage(BasePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = page_root(self)
        root.addLayout(page_heading('Missions', "Claim rewards or target an event stage for battle missions."))
        grid = QGridLayout()
        grid.setHorizontalSpacing(PAGE_SPACING)
        cards = [('Claim missions', 'Claim every available reward.', 'accept_all_missions', 'mission'), ('Claim gifts', 'Empty all receivable gifts from the gift box.', 'accept_all_gifts', 'gift')]
        for index, (title, description, action, icon_name) in enumerate(cards):
            card = QFrame()
            card.setObjectName('Card')
            layout = QHBoxLayout(card)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(14)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            heading = QLabel(title)
            heading.setObjectName('SectionTitle')
            text = QLabel(description)
            text.setObjectName('MutedLabel')
            text.setWordWrap(True)
            texts.addWidget(heading)
            texts.addWidget(text)
            button = self.bind_action(ActionButton('Start', icon_name, accent=True), action)
            button.setMinimumWidth(110)
            layout.addLayout(texts, 1)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(card, 0, index)
            grid.setColumnStretch(index, 1)
        root.addLayout(grid)
        detection = QGroupBox('Automatically farm remaining missions')
        detection_layout = QVBoxLayout(detection)
        detection_layout.setSpacing(10)
        explanation = QLabel('Detects active unfinished battle missions, checks progress after each battle, then claims rewards. Other mission types are skipped.')
        explanation.setObjectName('MutedLabel')
        explanation.setWordWrap(True)
        detection_layout.addWidget(explanation)
        detection_controls = row_layout()
        self.auto_mission_limit = QSpinBox()
        self.auto_mission_limit.setRange(1, 10000)
        self.auto_mission_limit.setValue(500)
        self.auto_mission_limit.setMinimumWidth(90)
        detection_controls.addWidget(QLabel('Maximum battles'))
        detection_controls.addWidget(self.auto_mission_limit)
        detection_controls.addStretch(1)
        detection_controls.addWidget(self.bind_action(ActionButton('Detect and farm missions', 'mission', accent=True), 'run_auto_missions', (lambda: {'max_battles': self.auto_mission_limit.value()})))
        detection_layout.addLayout(detection_controls)
        root.addWidget(detection)
        auto_box = QGroupBox('Targeted auto-missions')
        auto_layout = QVBoxLayout(auto_box)
        auto_layout.setSpacing(10)
        note = QLabel('Choose an active event and stage. The bot automatically claims missions every N battles.')
        note.setObjectName('MutedLabel')
        note.setWordWrap(True)
        auto_layout.addWidget(note)
        selection = row_layout()
        self.event_combo = QComboBox()
        self.event_combo.setMinimumWidth(230)
        self.event_difficulty = QComboBox()
        self.event_difficulty.addItem('Normal', 'NORMAL')
        self.event_difficulty.addItem('Hard', 'HARD')
        self.event_stage = QComboBox()
        self.event_stage.setMinimumWidth(150)
        self.event_combo.currentIndexChanged.connect(self._update_event_stages)
        self.event_difficulty.currentIndexChanged.connect(self._update_event_stages)
        selection.addWidget(QLabel('Event'))
        selection.addWidget(self.event_combo, 2)
        selection.addWidget(QLabel('Difficulty'))
        selection.addWidget(self.event_difficulty)
        selection.addWidget(QLabel('Stage'))
        selection.addWidget(self.event_stage, 1)
        auto_layout.addLayout(selection)
        controls = row_layout()
        self.mission_count = QSpinBox()
        self.mission_count.setRange(1, 10000)
        self.mission_count.setValue(25)
        self.claim_every = QSpinBox()
        self.claim_every.setRange(0, 500)
        self.claim_every.setValue(25)
        refresh = self.bind_action(ActionButton('Refresh events', 'refresh'), 'list_event_catalog')
        launch = self.bind_action(ActionButton('Start auto-missions', 'target', accent=True), 'automissions', self._automissions_payload)
        controls.addWidget(refresh)
        controls.addStretch(1)
        controls.addWidget(QLabel('Battles'))
        controls.addWidget(self.mission_count)
        controls.addWidget(QLabel('Claim every'))
        controls.addWidget(self.claim_every)
        controls.addWidget(launch)
        auto_layout.addLayout(controls)
        root.addWidget(auto_box)
        root.addStretch(1)

    def set_events(self, events):
        selected = (self.event_combo.currentData() or {})
        selected_id = selected.get('event_id', selected.get('id')) if isinstance(selected, dict) else None
        self.event_combo.clear()
        for event in (events or []):
            if isinstance(event, dict):
                event_id = event.get('event_id', event.get('id'))
                title = (event.get('title') or f"Event {event_id}")
                self.event_combo.addItem(str(title), event)
                if event_id == selected_id:
                    self.event_combo.setCurrentIndex(self.event_combo.count() - 1)
        if not self.event_combo.count():
            self.event_combo.addItem('No active event found', {})
        self._update_event_stages()

    def _update_event_stages(self):
        self.event_stage.clear()
        event = (self.event_combo.currentData() or {})
        hard = self.event_difficulty.currentData() == 'HARD'
        key = 'hard_stage_ids' if hard else 'normal_stage_ids'
        for stage_id in (event.get(key, []) or []):
            self.event_stage.addItem(f"#{stage_id}", int(stage_id))
        if not self.event_stage.count():
            self.event_stage.addItem('No stage', None)
            return None

    def _automissions_payload(self):
        stage_id = self.event_stage.currentData()
        if stage_id is None:
            self.show_error(self, "No compatible stage is available for this selection.")
            return None
        return {'stage_id': int(stage_id), 'difficulty': self.event_difficulty.currentData(), 'count': self.mission_count.value(), 'claim_every': self.claim_every.value()}

class DokkanShopDialog(QDialog):
    """Live Dokkan Baba / Treasure / Zeni Shop & Character Box Storage expansion dialog."""
    action_requested = pyqtSignal(str, object)

    _TAB_DEFS = (
        ('Storage Slots', 'storage'),
        ('Green Gems', 'green_gems_shop'),
        ('Blue Gems', 'blue_gems_shop'),
        ('Baba Points', 'baba_shop'),
        ('Zeni Shop', 'zeni_shop'),
        ('Other Treasure', 'other_treasure'),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Dokkan Shop & Box Storage')
        self.resize(860, 580)
        self._busy = False
        self._buy_buttons = []

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel('Dokkan Shop & Character Storage')
        title.setStyleSheet('font-size: 16px; font-weight: 800; color: #0c0e12;')
        self.expand_btn = ActionButton('+5 Storage Slots (1 DS)', 'farm', accent=True)
        self.expand_btn.clicked.connect(self._confirm_expand)
        self.refresh_btn = ActionButton('Refresh Shop', 'refresh')
        self.refresh_btn.clicked.connect(lambda: self.action_requested.emit('list_dokkan_shop', {}))
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.expand_btn)
        header.addWidget(self.refresh_btn)
        root.addLayout(header)

        self.balances_label = QLabel('Loading Dokkan Shop balances & items…')
        self.balances_label.setObjectName('Card')
        self.balances_label.setWordWrap(True)
        self.balances_label.setStyleSheet(
            'padding: 10px 14px; background: #f8fafc; border: 1px solid #e2e8f0;'
            'border-radius: 10px; font-size: 12.5px; font-weight: 700; color: #0f172a;'
        )
        root.addWidget(self.balances_label)

        self.tabs = QTabWidget()
        self._tables = {}
        for label, key in self._TAB_DEFS:
            tbl = QTableWidget(0, 5)
            tbl.setHorizontalHeaderLabels(['Item', 'Price', 'Currency', 'Stock', 'Action'])
            tbl.verticalHeader().setVisible(False)
            tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            tbl.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            tbl.setAlternatingRowColors(True)
            tbl.setShowGrid(False)
            tbl.verticalHeader().setDefaultSectionSize(38)
            tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
            tbl.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
            tbl.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
            self._tables[key] = tbl
            self.tabs.addTab(tbl, label)
        root.addWidget(self.tabs, 1)

        footer = QHBoxLayout()
        self.status_label = QLabel('Buy Character Box Slots with Dragon Stones or Gems, or exchange Gems/Baba Points/Zeni.')
        self.status_label.setObjectName('MutedLabel')
        close_btn = ActionButton('Close', 'stop')
        close_btn.clicked.connect(self.close)
        footer.addWidget(self.status_label, 1)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _confirm_expand(self):
        ans = QMessageBox.question(
            self,
            'Expand Box Storage',
            'Spend 1 Dragon Stone to expand your Dokkan Character Box capacity by +5 slots?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.status_label.setText('Expanding Character Box Storage (+5 slots)…')
            self.action_requested.emit('expand_box_storage', {'times': 1})

    def _confirm_buy(self, entry: dict):
        name = str(entry.get('name') or f"Item #{entry.get('id')}")
        price = int(entry.get('price') or 0)
        currency = str(entry.get('currency') or '')
        shop_type = str(entry.get('shop_type') or 'treasure')
        item_id = int(entry.get('id') or 0)
        ans = QMessageBox.question(
            self,
            'Confirm Dokkan Shop Purchase',
            f'Buy "{name}" for {price:,} {currency}?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.status_label.setText(f'Purchasing {name}…')
            self.action_requested.emit(
                'buy_dokkan_shop_item',
                {'shop_type': shop_type, 'item_id': item_id, 'quantity': 1},
            )

    def set_busy(self, busy: bool):
        self._busy = bool(busy)
        self.expand_btn.setEnabled(not self._busy)
        self.refresh_btn.setEnabled(not self._busy)
        for btn, affordable in self._buy_buttons:
            btn.setEnabled((not self._busy) and affordable)

    def set_shop_data(self, data: dict):
        if not isinstance(data, dict):
            return
        box_used = int(data.get('box_used') or 0)
        box_max = int(data.get('box_max') or 0)
        stones = int(data.get('stones') or 0)
        green = int(data.get('green_gems') or 0)
        blue = int(data.get('blue_gems') or 0)
        baba = int(data.get('exchange_points') or 0)
        zeni = int(data.get('zeni') or 0)
        self.balances_label.setText(
            f'Box Storage: {box_used:,} / {box_max:,}   •   '
            f'Dragon Stones: {stones:,}   •   '
            f'Green Gems: {green:,}   •   '
            f'Blue Gems: {blue:,}   •   '
            f'Baba Points: {baba:,}   •   '
            f'Zeni: {zeni:,}'
        )
        self._buy_buttons = []
        for idx, (label, key) in enumerate(self._TAB_DEFS):
            rows = data.get(key) or []
            self.tabs.setTabText(idx, f'{label} ({len(rows)})')
            tbl = self._tables[key]
            tbl.setRowCount(0)
            for entry in rows:
                if not isinstance(entry, dict):
                    continue
                r = tbl.rowCount()
                tbl.insertRow(r)
                name = str(entry.get('name') or f"Item #{entry.get('id')}")
                price = int(entry.get('price') or 0)
                currency = str(entry.get('currency') or '')
                stock = entry.get('stock')
                stock_txt = '∞' if stock is None else f'{int(stock):,} left'
                affordable = bool(entry.get('affordable'))
                tbl.setItem(r, 0, QTableWidgetItem(name))
                tbl.setItem(r, 1, QTableWidgetItem(f'{price:,}'))
                tbl.setItem(r, 2, QTableWidgetItem(currency))
                tbl.setItem(r, 3, QTableWidgetItem(stock_txt))
                buy_btn = QPushButton('Buy' if affordable else 'Need more')
                buy_btn.setEnabled((not self._busy) and affordable)
                buy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                if affordable:
                    buy_btn.setStyleSheet(
                        'background: #0f172a; color: #ffffff; border: none; border-radius: 6px;'
                        'padding: 5px 12px; font-weight: 700;'
                    )
                else:
                    buy_btn.setStyleSheet(
                        'background: #e2e8f0; color: #64748b; border: none; border-radius: 6px;'
                        'padding: 5px 10px; font-weight: 600;'
                    )
                buy_btn.clicked.connect(lambda _checked=False, item_entry=dict(entry): self._confirm_buy(item_entry))
                tbl.setCellWidget(r, 4, buy_btn)
                self._buy_buttons.append((buy_btn, affordable))
        self.status_label.setText('Dokkan Shop synced live! Tap Buy next to any affordable item or expand Box Storage.')


class _LegacyVisualTeamsPage(BasePage):
    _thumb_ready = pyqtSignal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_busy = False
        self._game_mode = 'dbl'
        self._roster_loaded = False
        self._roster_capacity = 0
        self._roster_rows = []
        self._roster_artwork = {}
        self._thumb_gen = 0
        self._dokkan_shop_dialog = None
        # {char_id: QListWidgetItem} rebuilt by _render_roster for in-place updates.
        self._roster_items_by_id = {}
        self._selected_ids = []
        self._thumb_ready.connect(self._on_dokkan_thumb_ready)
        root = page_root(self)
        root.addLayout(page_heading('Teams', 'View your box, inspect unit names/types, manage teams, sell units, or open Dokkan Shop.'))
        team = QGroupBox('Team to edit')
        layout = QVBoxLayout(team)
        layout.setSpacing(10)
        top = row_layout()
        self.party_id = QSpinBox()
        self.party_id.setRange(0, 5)
        self.party_name = QLineEdit('DBL')
        self.party_name.setMaxLength(10)
        top.addWidget(QLabel('Slot'))
        top.addWidget(self.party_id)
        top.addWidget(QLabel('Name'))
        top.addWidget(self.party_name, 1)
        layout.addLayout(top)
        selected_row = QHBoxLayout()
        selected_label = QLabel(tr('teams.selected_count', self.language, count=0))
        selected_label.setObjectName('SelectedCardsLabel')
        selected_label.setProperty('_i18n_skip', True)
        self.selected_label = selected_label
        self.clear_selection_button = ActionButton('Clear', 'stop')
        self.clear_selection_button.clicked.connect(self.clear_selection)
        selected_row.addWidget(selected_label)
        selected_row.addStretch(1)
        selected_row.addWidget(self.clear_selection_button)
        layout.addLayout(selected_row)
        self.selected_cards = QListWidget()
        self.selected_cards.setObjectName('SelectedCharacterCards')
        self.selected_cards.setViewMode(QListWidget.ViewMode.IconMode)
        self.selected_cards.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.selected_cards.setMovement(QListWidget.Movement.Static)
        self.selected_cards.setWrapping(False)
        self.selected_cards.setIconSize(QSize(58, 58))
        self.selected_cards.setGridSize(QSize(145, 88))
        self.selected_cards.setFixedHeight(102)
        self.selected_cards.itemDoubleClicked.connect(self._remove_selected_item)
        layout.addWidget(self.selected_cards)
        buttons = row_layout()
        refresh = self.bind_action(ActionButton('Load my box', 'refresh'), 'list_roster')
        self.apply_button = self.bind_action(ActionButton('Apply the 6 cards', 'team', accent=True), 'build_team', self._team_payload)
        self.apply_button.setEnabled(False)
        auto = self.bind_action(ActionButton('Build automatically', 'magic'), 'auto_build_team', (lambda: {'party_id': self.party_id.value(), 'party_name': (self.party_name.text().strip() or 'DBL Auto')}))
        self.auto_button = auto
        self.training_button = ActionButton('Auto-training', 'exp', accent=True)
        self.training_button.clicked.connect(self._confirm_training)
        self._busy_sensitive.append(self.training_button)
        buttons.addWidget(refresh)
        buttons.addWidget(auto)
        buttons.addWidget(self.training_button)
        buttons.addStretch(1)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)
        self.training_status = QLabel('')
        self.training_status.setProperty('_i18n_skip', True)
        self.training_status.setWordWrap(True)
        self.training_status.setObjectName('TrainingProgressStatus')
        layout.addWidget(self.training_status)
        root.addWidget(team)
        box = QGroupBox('My box')
        box_layout = QVBoxLayout(box)
        box_layout.setSpacing(10)
        filters = row_layout()
        self.roster_search = QLineEdit()
        self.roster_search.setPlaceholderText('Search for a character, rarity, type (AGL/TEQ/INT/STR/PHY) or ID…')
        self._roster_filter_timer = QTimer(self)
        self._roster_filter_timer.setSingleShot(True)
        self._roster_filter_timer.setInterval(120)
        self._roster_filter_timer.timeout.connect(self._apply_roster_filter)
        self.roster_search.textChanged.connect(self._filter_roster)
        self.rarity_filter = QComboBox()
        self.rarity_filter.setProperty('_i18n_skip', True)
        self.rarity_filter.addItem('All Rarities', '')
        self.rarity_filter.currentIndexChanged.connect(self._apply_roster_filter)
        self.type_filter = QComboBox()
        self.type_filter.setProperty('_i18n_skip', True)
        self.type_filter.addItem('All Types', '')
        for _t in ('AGL', 'TEQ', 'INT', 'STR', 'PHY'):
            self.type_filter.addItem(_t, _t)
        self.type_filter.currentIndexChanged.connect(self._apply_roster_filter)
        self.type_filter.setVisible(False)
        self.roster_count = QLabel(tr('teams.box_hint', self.language))
        self.roster_count.setObjectName('MutedLabel')
        self.roster_count.setProperty('_i18n_skip', True)
        filters.addWidget(self.roster_search, 2)
        filters.addWidget(self.rarity_filter)
        filters.addWidget(self.type_filter)
        filters.addWidget(self.roster_count)
        box_layout.addLayout(filters)

        self.dokkan_box_bar = QWidget()
        dk_row = QHBoxLayout(self.dokkan_box_bar)
        dk_row.setContentsMargins(0, 0, 0, 0)
        dk_row.setSpacing(8)
        self.box_capacity_label = QLabel('Box Storage: —')
        self.box_capacity_label.setProperty('_i18n_skip', True)
        self.box_capacity_label.setStyleSheet('font-weight: 700; color: #334155;')
        self.sell_selected_button = ActionButton('Sell Selected (0)', 'stop')
        self.sell_selected_button.setEnabled(False)
        self.sell_selected_button.clicked.connect(self._confirm_sell_selected)
        self._busy_sensitive.append(self.sell_selected_button)
        self.auto_sell_button = ActionButton('Auto-Sell Statues & N/R', 'magic')
        self.auto_sell_button.clicked.connect(self._confirm_auto_sell)
        self._busy_sensitive.append(self.auto_sell_button)
        self.dokkan_shop_button = ActionButton('Dokkan Shop & Storage', 'summon', accent=True)
        self.dokkan_shop_button.clicked.connect(self.open_shop_dialog)
        self._busy_sensitive.append(self.dokkan_shop_button)
        dk_row.addWidget(self.box_capacity_label)
        dk_row.addStretch(1)
        dk_row.addWidget(self.sell_selected_button)
        dk_row.addWidget(self.auto_sell_button)
        dk_row.addWidget(self.dokkan_shop_button)
        self.dokkan_box_bar.setVisible(False)
        box_layout.addWidget(self.dokkan_box_bar)

        self.roster = QListWidget()
        self.roster.setObjectName('CharacterBox')
        self.roster.setViewMode(QListWidget.ViewMode.IconMode)
        self.roster.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.roster.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.roster.setMovement(QListWidget.Movement.Static)
        self.roster.setWrapping(True)
        self.roster.setIconSize(QSize(92, 92))
        self.roster.setGridSize(QSize(172, 152))
        self.roster.setSpacing(4)
        self.roster.setMinimumHeight(360)
        self.roster.itemClicked.connect(self._toggle_roster_item)
        box_layout.addWidget(self.roster, 1)
        root.addWidget(box, 1)
        self.character_ids = []
        for _index in range(6):
            hidden = QSpinBox(self)
            hidden.setRange(-1, 999999999)
            hidden.setValue(-1)
            hidden.hide()
            self.character_ids.append(hidden)
        self.team_result = QListWidget(self)
        self.team_result.hide()
        self._populate_rarity_filter()

    def _team_payload(self):
        if len(self._selected_ids) != 6:
            self.show_error(self, tr('teams.select_exactly_six', self.language))
            return None
        return {'party_id': self.party_id.value(), 'party_name': (self.party_name.text().strip() or 'DBL'), 'character_ids': list(self._selected_ids)}

    @staticmethod
    def _row_id(row):
        try:
            return int(row.get('character_id', row.get('_characterId')))
        except (TypeError, ValueError, AttributeError):
            return -1

    @staticmethod
    def _row_icon(row):
        if not isinstance(row, dict):
            return icon('account')
        for key in ('card_path', 'image_path', 'icon_path', 'cached_image'):
            path = row.get(key)
            if path:
                candidate = icon(str(path))
                if not candidate.isNull():
                    return candidate
        return icon('account')

    def _populate_rarity_filter(self):
        blocker = QSignalBlocker(self.rarity_filter)
        self.rarity_filter.clear()
        self.rarity_filter.addItem('All Rarities', '')
        if self._game_mode == 'dokkan':
            for r in ('LR', 'UR', 'SSR', 'SR', 'R', 'N'):
                self.rarity_filter.addItem(r, r)
        else:
            for r in ('ULTRA', 'LEGENDS LIMITED', 'SPARKING', 'EXTREME', 'HERO'):
                self.rarity_filter.addItem(r, r)
        del blocker

    def set_game_mode(self, game: str):
        is_dokkan = str(game or 'dbl').strip().lower() == 'dokkan'
        self._game_mode = 'dokkan' if is_dokkan else 'dbl'
        self.type_filter.setVisible(is_dokkan)
        self.dokkan_box_bar.setVisible(is_dokkan)
        self._populate_rarity_filter()
        self.type_filter.setCurrentIndex(0)
        self._apply_roster_filter()

    def open_shop_dialog(self):
        if self._dokkan_shop_dialog is None:
            self._dokkan_shop_dialog = DokkanShopDialog(self)
            self._dokkan_shop_dialog.action_requested.connect(self.action_requested.emit)
        self._dokkan_shop_dialog.set_busy(self._is_busy)
        self._dokkan_shop_dialog.show()
        self._dokkan_shop_dialog.raise_()
        self._dokkan_shop_dialog.activateWindow()
        self.action_requested.emit('list_dokkan_shop', {})

    def set_shop_data(self, data):
        if self._dokkan_shop_dialog is not None:
            self._dokkan_shop_dialog.set_shop_data(data)

    @staticmethod
    def _row_text(row):
        character_id = _LegacyVisualTeamsPage._row_id(row)
        name = str((row.get('name') or row.get('character_name') or f"Card {character_id}"))
        elem = str(row.get('element') or row.get('element_short') or '').strip()
        rar_short = str(row.get('rarity_short') or '').strip().upper()
        level = row.get('level', row.get('_charaLevel'))
        if elem or rar_short:
            flags = []
            if row.get('is_favorite'):
                flags.append('LOCKED')
            elif row.get('in_team'):
                flags.append('TEAM')
            parts = [p for p in (rar_short, elem, f"Lv.{level}" if level not in (None, '') else '', ' '.join(flags)) if p]
            return f"{name}\n{' • '.join(parts)}"
        rarity = str((row.get('rarity') or '')).upper()
        meta = ' • '.join(value for value in (rarity, f"Lv. {level}" if level not in (None, '') else '', f"#{character_id}") if value)
        return f"{name}\n{meta}"

    @staticmethod
    def _row_tooltip(row):
        cid = row.get('card_id') or _LegacyVisualTeamsPage._row_id(row)
        uid = _LegacyVisualTeamsPage._row_id(row)
        name = str(row.get('name') or f'Card {cid}')
        rar = str(row.get('rarity_short') or row.get('rarity') or '')
        elem = str(row.get('element') or row.get('element_short') or '')
        lvl = row.get('level', '')
        status = 'LOCKED (Favorite)' if row.get('is_favorite') else ('IN TEAM' if row.get('in_team') else 'Unlocked (Sellable)')
        lines = [f'{name}', f'Rarity: {rar}']
        if elem:
            lines.append(f'Type: {elem}')
        if lvl not in (None, ''):
            lines.append(f'Level: {lvl}')
        lines.append(f'Card ID: {cid}  |  UID: {uid}')
        if row.get('card_id'):
            lines.append(f'Status: {status}')
        return '\n'.join(lines)

    @staticmethod
    def _row_type_color(row):
        elem = str(row.get('element_short') or '').upper()
        palette = {
            'AGL': '#0369a1',
            'TEQ': '#15803d',
            'INT': '#6d28d9',
            'STR': '#b91c1c',
            'PHY': '#b45309',
        }
        hx = palette.get(elem)
        return QColor(hx) if hx else None

    @staticmethod
    def _thumb_cache_dir() -> Path:
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'LegendX' / 'card_thumbs'
        try:
            base.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return base

    def _on_dokkan_thumb_ready(self, card_id: int, local_path: str):
        if not local_path or not os.path.isfile(local_path):
            return
        pm = QPixmap(local_path)
        if pm.isNull():
            return
        ic = QIcon(pm)
        self.roster.setUpdatesEnabled(False)
        try:
            for index, row in enumerate(self._roster_rows):
                if int(row.get('card_id') or 0) == int(card_id):
                    row['card_path'] = local_path
                    self._roster_artwork.setdefault(self._row_id(row), {})['card_path'] = local_path
            for index in range(self.roster.count()):
                item = self.roster.item(index)
                row = item.data(Qt.ItemDataRole.UserRole) or {}
                if int(row.get('card_id') or 0) == int(card_id):
                    row = dict(row)
                    row['card_path'] = local_path
                    item.setData(Qt.ItemDataRole.UserRole, row)
                    item.setIcon(ic)
        finally:
            self.roster.setUpdatesEnabled(True)
        if any(int((r.get('card_id') or 0)) == int(card_id) and self._row_id(r) in self._selected_ids for r in self._roster_rows):
            self._render_selected()

    def _fetch_dokkan_thumbnails_async(self):
        if self._game_mode != 'dokkan':
            return
        self._thumb_gen += 1
        gen = self._thumb_gen
        cache_dir = self._thumb_cache_dir()
        unique_cids = []
        seen = set()
        for row in self._roster_rows:
            cid = int(row.get('card_id') or 0)
            if cid > 0 and cid not in seen:
                seen.add(cid)
                unique_cids.append(cid)
        missing = []
        for cid in unique_cids[:220]:
            cached = cache_dir / f'{cid}.png'
            if cached.is_file() and cached.stat().st_size > 200:
                self._thumb_ready.emit(cid, str(cached))
            else:
                missing.append(cid)
        if not missing:
            return

        def _worker():
            try:
                from utils import license_client
                cfg = license_client.load_license_config()
                base = str(cfg.get('server_url') or license_client._default_server_url()).rstrip('/')
                if not base:
                    return
                sess = license_client.create_pinned_session()

                def _dl(cid):
                    if gen != self._thumb_gen:
                        return
                    try:
                        resp = sess.get(f'{base}/api/assets/card/{cid}.png', timeout=10)
                        if resp.status_code == 200 and len(resp.content) > 200:
                            out = cache_dir / f'{cid}.png'
                            out.write_bytes(resp.content)
                            if gen == self._thumb_gen:
                                self._thumb_ready.emit(cid, str(out))
                    except Exception:
                        pass

                with ThreadPoolExecutor(max_workers=6) as pool:
                    for cid in missing[:160]:
                        if gen != self._thumb_gen:
                            break
                        pool.submit(_dl, cid)
            except Exception:
                pass

        threading.Thread(target=_worker, name='LegendXDokkanThumbs', daemon=True).start()

    def set_roster(self, result):
        if isinstance(result, dict):
            rows = result.get('characters') or []
            self._roster_capacity = int(result.get('capacity') or 0)
        else:
            rows = result or []
            self._roster_capacity = 0
        self._roster_loaded = True
        self._roster_rows = []
        for row in rows:
            if (not isinstance(row, dict) or self._row_id(row) <= 0):
                continue
            merged = dict(row)
            merged.update(self._roster_artwork.get(self._row_id(row), {}))
            if self._game_mode == 'dokkan' and not merged.get('card_path'):
                cid = int(merged.get('card_id') or 0)
                if cid > 0:
                    cached = self._thumb_cache_dir() / f'{cid}.png'
                    if cached.is_file() and cached.stat().st_size > 200:
                        merged['card_path'] = str(cached)
            self._roster_rows.append(merged)
        valid_ids = {self._row_id(row) for row in self._roster_rows}
        self._selected_ids = [value for value in self._selected_ids if value in valid_ids]
        self._render_roster()
        self._render_selected()
        if self._game_mode == 'dokkan':
            self._fetch_dokkan_thumbnails_async()

    def apply_roster_artwork(self, characters):
        """Merge asynchronous card paths without losing the current selection."""
        changed = False
        updates = {}
        for character in (characters or []):
            if not isinstance(character, dict):
                continue
            character_id = self._row_id(character)
            if character_id <= 0:
                continue
            artwork = {key: character[key] for key in ('card_path', 'card_is_fallback', 'image_path', 'icon_path') if key in character}
            if artwork:
                self._roster_artwork.setdefault(character_id, {}).update(artwork)
                updates[character_id] = artwork
        if not updates:
            return None
        for index, row in enumerate(self._roster_rows):
            artwork = updates.get(self._row_id(row))
            if artwork:
                merged = dict(row)
                merged.update(artwork)
                self._roster_rows[index] = merged
                changed = True
        if not changed:
            return None
        # Artwork arrives in many small batches: patch the existing items in
        # place instead of rebuilding the whole box for every batch.
        self.roster.setUpdatesEnabled(False)
        try:
            for index in range(self.roster.count()):
                item = self.roster.item(index)
                character_id = item.data(Qt.ItemDataRole.UserRole + 1)
                if character_id in updates:
                    row = dict(item.data(Qt.ItemDataRole.UserRole) or {})
                    row.update(updates[character_id])
                    item.setData(Qt.ItemDataRole.UserRole, row)
                    item.setIcon(self._row_icon(row))
        finally:
            self.roster.setUpdatesEnabled(True)
        if any(character_id in updates for character_id in self._selected_ids):
            self._render_selected()

    def _render_roster(self):
        self.roster.setUpdatesEnabled(False)
        try:
            self.roster.clear()
            self._roster_items_by_id = {}
            selected = set(self._selected_ids)
            for row in self._roster_rows:
                text = self._row_text(row)
                character_id = self._row_id(row)
                item = QListWidgetItem(self._row_icon(row), text)
                item.setData(Qt.ItemDataRole.UserRole, row)
                item.setData(Qt.ItemDataRole.UserRole + 1, character_id)
                search_blob = ' '.join(
                    str(v) for v in (
                        text,
                        row.get('rarity'),
                        row.get('rarity_short'),
                        row.get('element'),
                        row.get('element_short'),
                        row.get('card_id'),
                        character_id,
                    ) if v not in (None, '')
                ).casefold()
                item.setData(Qt.ItemDataRole.UserRole + 2, search_blob)
                item.setToolTip(self._row_tooltip(row))
                tcol = self._row_type_color(row)
                if tcol is not None:
                    item.setForeground(tcol)
                item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
                self.roster.addItem(item)
                self._roster_items_by_id[character_id] = item
                if character_id in selected:
                    item.setSelected(True)
        finally:
            self.roster.setUpdatesEnabled(True)
        self._apply_roster_filter()

    def update_character_level(self, char_id, level):
        """Patch one box card after a training step, without rebuilding the box.

        Returns False when the character is not in the loaded box. Falls back to
        a full _render_roster() when the rows exist but the item is not mapped.
        """
        try:
            character_id = int(char_id)
        except (TypeError, ValueError):
            return False
        row = None
        for index, entry in enumerate(self._roster_rows):
            if self._row_id(entry) == character_id:
                row = dict(entry)
                row['level'] = level
                self._roster_rows[index] = row
        if row is None:
            return False
        item = self._roster_items_by_id.get(character_id)
        if item is None:
            self._render_roster()
            return True
        text = self._row_text(row)
        item.setData(Qt.ItemDataRole.UserRole, row)
        item.setText(text)
        item.setData(Qt.ItemDataRole.UserRole + 2, text.casefold())
        return True

    def _apply_roster_filter(self):
        query = self.roster_search.text().strip().casefold()
        want_rarity = str(self.rarity_filter.currentData() or '').strip().upper()
        want_type = str(self.type_filter.currentData() or '').strip().upper() if self._game_mode == 'dokkan' else ''
        shown = 0
        self.roster.setUpdatesEnabled(False)
        try:
            for index in range(self.roster.count()):
                item = self.roster.item(index)
                row = item.data(Qt.ItemDataRole.UserRole) or {}
                hidden = False
                if query and query not in str(item.data(Qt.ItemDataRole.UserRole + 2) or ''):
                    hidden = True
                if not hidden and want_rarity:
                    r_short = str(row.get('rarity_short') or '').strip().upper()
                    r_full = str(row.get('rarity') or '').strip().upper()
                    if r_short:
                        hidden = (r_short != want_rarity)
                    else:
                        hidden = (want_rarity not in r_full)
                if not hidden and want_type:
                    e_short = str(row.get('element_short') or '').strip().upper()
                    e_full = str(row.get('element') or '').strip().upper()
                    hidden = (e_short != want_type and want_type not in e_full)
                item.setHidden(hidden)
                if not hidden:
                    shown += 1
        finally:
            self.roster.setUpdatesEnabled(True)
        if self._roster_loaded:
            total = len(self._roster_rows)
            self.roster_count.setText(tr('teams.box_count', self.language, total=total, shown=shown))
            if self._roster_capacity > 0:
                self.box_capacity_label.setText(f'Box Storage: {total:,} / {self._roster_capacity:,} slots')
            else:
                self.box_capacity_label.setText(f'Box Storage: {total:,} units')
            return None
        self.roster_count.setText(tr('teams.box_hint', self.language))

    def _filter_roster(self, _text):
        # Debounce: each keystroke restarts the 120 ms timer, the filter runs once.
        self._roster_filter_timer.start()

    def _sync_roster_selection(self):
        selected = set(self._selected_ids)
        blocker = QSignalBlocker(self.roster)
        try:
            for index in range(self.roster.count()):
                item = self.roster.item(index)
                wanted = item.data(Qt.ItemDataRole.UserRole + 1) in selected
                if item.isSelected() != wanted:
                    item.setSelected(wanted)
        finally:
            del blocker

    def _toggle_roster_item(self, item):
        character_id = int((item.data(Qt.ItemDataRole.UserRole + 1) or -1))
        max_sel = 20 if self._game_mode == 'dokkan' else 6
        if character_id in self._selected_ids:
            self._selected_ids.remove(character_id)
        elif len(self._selected_ids) < max_sel:
            self._selected_ids.append(character_id)
        else:
            if self._game_mode == 'dokkan':
                self.show_error(self, 'You can select up to 20 units at once (select 6 to save a Team, or up to 20 to sell).')
            else:
                self.show_error(self, tr('teams.maximum_six', self.language))
        self._sync_roster_selection()
        self._render_selected()

    def _remove_selected_item(self, item):
        character_id = int((item.data(Qt.ItemDataRole.UserRole + 1) or -1))
        if character_id in self._selected_ids:
            self._selected_ids.remove(character_id)
        self._sync_roster_selection()
        self._render_selected()

    def clear_selection(self):
        self._selected_ids = []
        self._sync_roster_selection()
        self._render_selected()

    def _render_selected(self):
        by_id = {self._row_id(row): row for row in self._roster_rows}
        self.selected_cards.clear()
        for character_id in self._selected_ids:
            row = by_id.get(character_id, {'character_id': character_id})
            item = QListWidgetItem(self._row_icon(row), self._row_text(row))
            item.setData(Qt.ItemDataRole.UserRole + 1, character_id)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
            self.selected_cards.addItem(item)
        n_sel = len(self._selected_ids)
        self.selected_label.setText(tr('teams.selected_count', self.language, count=n_sel))
        for index, field in enumerate(self.character_ids):
            field.setValue(self._selected_ids[index] if index < len(self._selected_ids) else -1)
        self.apply_button.setEnabled(((not self._is_busy) and n_sel == 6))
        self.sell_selected_button.setText(f'Sell Selected ({n_sel})')
        self.sell_selected_button.setEnabled((not self._is_busy) and n_sel > 0)

    def _confirm_sell_selected(self):
        if not self._selected_ids:
            return
        by_id = {self._row_id(row): row for row in self._roster_rows}
        lines = []
        protected_n = 0
        for uid in self._selected_ids:
            row = by_id.get(uid, {})
            if row.get('is_favorite') or row.get('in_team'):
                protected_n += 1
                continue
            nm = str(row.get('name') or f'Unit #{uid}')
            rar = str(row.get('rarity_short') or '')
            elem = str(row.get('element') or row.get('element_short') or '')
            lines.append(f'• {nm} ({rar} {elem})'.strip())
        if not lines:
            QMessageBox.information(self, 'Protected Units', 'All selected units are either LOCKED (Favorite) or currently in a Team, so none can be sold.')
            return
        preview = '\n'.join(lines[:15])
        if len(lines) > 15:
            preview += f'\n… and {len(lines) - 15} more'
        note = f'\n\n({protected_n} locked/team unit(s) will be kept safe automatically.)' if protected_n else ''
        ans = QMessageBox.question(
            self,
            f'Sell {len(lines)} Selected Unit(s)',
            f'Permanently sell these {len(lines)} Dokkan unit(s) for Zeni?\n\n{preview}{note}',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.action_requested.emit('sell_cards', {'card_ids': list(self._selected_ids)})

    def _confirm_auto_sell(self):
        ans = QMessageBox.question(
            self,
            'Auto-Sell Statues & N/R Fodder',
            'Automatically sell all unlocked Hercule Statues and N/R fodder units? (SSR/UR/LR, locked, and team units are always protected.)',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.action_requested.emit('auto_sell_fodder', {})

    def set_busy(self, busy):
        self._is_busy = bool(busy)
        super().set_busy(busy)
        self.apply_button.setEnabled(((not self._is_busy) and len(self._selected_ids) == 6))
        self.sell_selected_button.setEnabled((not self._is_busy) and len(self._selected_ids) > 0)
        if self._dokkan_shop_dialog is not None:
            self._dokkan_shop_dialog.set_busy(self._is_busy)

    def _confirm_training(self):
        answer = QMessageBox.question(self, tr('teams.auto_training', self.language), tr('teams.training_confirm', self.language), QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.action_requested.emit('autotraining', {})
            return None

    def set_language(self, language):
        super().set_language(language)
        self._render_roster()
        self._render_selected()

    def set_teams(self, result):
        self.team_result.clear()
        teams = result.get('_teams', []) if isinstance(result, dict) else (result or [])
        if isinstance(teams, dict):
            teams = list(teams.values())
        for index, team in enumerate(teams):
            if isinstance(team, dict):
                party_id = team.get('party_id', team.get('_partyId', index))
                name = (team.get('_partyName') or team.get('name') or f"Team {index + 1}")
                chars = (team.get('_partyCharacters') or team.get('characters') or [])
                ids = []
                for char in chars:
                    ids.append(str(char.get('_characterId', -1) if isinstance(char, dict) else char))
                    continue
                self.team_result.addItem(f"{party_id}: {name}  •  {', '.join(ids)}")
        if not self.team_result.count():
            self.team_result.addItem('No decoded team.')
            return None

class TeamsPage(BasePage):
    """Direct six-ID editor.

    The visual roster depended on an opaque 4147 response and made the whole
    page look frozen when that optional field was absent.  Team editing itself
    only needs UpdatePartyInfo, so keep this page deliberately local and
    explicit: six integer IDs go straight to the already proven build action.
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        root = page_root(self)
        root.addLayout(page_heading('Teams', 'Directly configure the six character IDs of your team.'))
        team = QGroupBox('Team to edit')
        layout = QVBoxLayout(team)
        top = QHBoxLayout()
        self.party_id = QSpinBox()
        self.party_id.setRange(0, 5)
        self.party_name = QLineEdit('DBL')
        self.party_name.setMaxLength(10)
        top.addWidget(QLabel('Slot'))
        top.addWidget(self.party_id)
        top.addWidget(QLabel('Name'))
        top.addWidget(self.party_name, 1)
        layout.addLayout(top)
        ids = QGridLayout()
        self.character_ids = []
        defaults = [9000, 6, 41, -1, -1, -1]
        for index, default in enumerate(defaults):
            field = QSpinBox()
            field.setRange(-1, 65534)
            field.setValue(default)
            field.setToolTip('-1 leaves this slot empty')
            self.character_ids.append(field)
            column = index % 3
            row = (index // 3) * 2
            ids.addWidget(QLabel(f"Character {index + 1}"), row, column)
            ids.addWidget(field, row + 1, column)
        layout.addLayout(ids)
        hint = QLabel('Recommended farm IDs: 9000, 6 and 41. Use -1 for empty slots.')
        hint.setObjectName('MutedLabel')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QHBoxLayout()
        reset = ActionButton('Farm team', 'refresh')
        reset.clicked.connect(self._reset_farm_team)
        self._busy_sensitive.append(reset)
        self.auto_button = self.bind_action(ActionButton('Auto-team', 'team'), 'auto_build_team', (lambda: {'party_id': self.party_id.value(), 'party_name': (self.party_name.text().strip() or 'DBL Auto')}))
        self.auto_button.setToolTip('Only picks owned characters, by available power or real level.')
        self.training_button = ActionButton('Auto-training', 'exp')
        self.training_button.clicked.connect(self._confirm_training)
        self._busy_sensitive.append(self.training_button)
        self.apply_button = self.bind_action(ActionButton("Apply team", 'team', accent=True), 'build_team', self._team_payload)
        buttons.addWidget(reset)
        buttons.addWidget(self.auto_button)
        buttons.addWidget(self.training_button)
        buttons.addStretch(1)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)
        root.addWidget(team)
        info = QGroupBox('How it works')
        info_layout = QVBoxLayout(info)
        note = QLabel("Apply only sends the six IDs above. Auto-team reads owned characters without downloading cards, then prepares the team. The log shows the exact DB Legends response.")
        note.setWordWrap(True)
        note.setObjectName('MutedLabel')
        info_layout.addWidget(note)
        root.addWidget(info)
        root.addStretch(1)
        self.team_result = QListWidget(self)
        self.team_result.hide()

    def _reset_farm_team(self):
        for field, value in zip(self.character_ids, [9000, 6, 41, -1, -1, -1]):
            field.setValue(value)

    def _team_payload(self):
        character_ids = [field.value() for field in self.character_ids]
        if 0 in character_ids:
            self.show_error(self, "ID 0 is invalid. Use -1 for an empty slot.")
            return None
        if not any((value > 0 for value in character_ids)):
            self.show_error(self, 'Add at least one character ID.')
            return None
        positive = [value for value in character_ids if value >= 0]
        if len(positive) != len(set(positive)):
            self.show_error(self, 'The same character cannot occupy two slots.')
            return None
        return {'party_id': self.party_id.value(), 'party_name': (self.party_name.text().strip() or 'DBL'), 'character_ids': character_ids}

    def apply_team_ids(self, result):
        """Reflect only server-acknowledged IDs, without another party read."""
        if (not isinstance(result, dict) or not result.get('applied')):
            return None
        if int(result.get('party_id', -1)) != self.party_id.value():
            return None
        values = list((result.get('character_ids') or []))[:6]
        values.extend([-1] * (6 - len(values)))
        for field, value in zip(self.character_ids, values):
            field.setValue(int(value))

    def _confirm_training(self):
        answer = QMessageBox.question(self, tr('teams.auto_training', self.language), tr('teams.training_confirm', self.language), QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.action_requested.emit('autotraining', {})
            return None

    def set_teams(self, result):
        pass

    def set_roster(self, result):
        pass

    def apply_roster_artwork(self, characters):
        pass

class VisualTeamsPage(TeamsPage):
    """Compatibility wrapper exposing the visual box in the main window.

    ``TeamsPage`` remains the small six-ID API used by older integrations and
    tests.  The actual desktop page delegates to the already implemented
    visual roster, while preserving ``isinstance(page, TeamsPage)`` and the
    action/result methods expected by MainWindow.
    """
    def __init__(self, parent=None):
        BasePage.__init__(self, parent)
        self._visual_page = _LegacyVisualTeamsPage(self)
        self._visual_page.action_requested.connect(self._relay_action)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._visual_page)

    def _relay_action(self, action, payload):
        self.action_requested.emit(action, payload)

    @property
    def training_button(self):
        return self._visual_page.training_button

    @property
    def party_id(self):
        return self._visual_page.party_id

    @property
    def party_name(self):
        return self._visual_page.party_name

    @property
    def character_ids(self):
        return self._visual_page.character_ids

    @property
    def apply_button(self):
        return self._visual_page.apply_button

    @property
    def auto_button(self):
        return self._visual_page.auto_button

    def set_busy(self, busy):
        self._visual_page.set_busy(busy)

    def set_language(self, language):
        BasePage.set_language(self, language)
        self._visual_page.set_language(language)

    def set_teams(self, result):
        self._visual_page.set_teams(result)

    def set_roster(self, result):
        self._visual_page.set_roster(result)

    def set_game_mode(self, game: str):
        self._visual_page.set_game_mode(game)

    def set_shop_data(self, data):
        self._visual_page.set_shop_data(data)

    def open_shop_dialog(self):
        self._visual_page.open_shop_dialog()

    def apply_roster_artwork(self, characters):
        self._visual_page.apply_roster_artwork(characters)

    def apply_team_ids(self, result):
        if (not isinstance(result, dict) or not result.get('applied')):
            return None
        if int(result.get('party_id', -1)) != self._visual_page.party_id.value():
            return None
        values = [int(value) for value in (result.get('character_ids') or []) if int(value) > 0][:6]
        self._visual_page._selected_ids = values
        self._visual_page._render_roster()
        self._visual_page._render_selected()

class SummonsPage(BasePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._summon_busy = False
        self._catalog_generation = 0
        root = page_root(self)
        root.addLayout(page_heading('Summons', 'Portals available for the account, read directly from DB Legends. One pack at a time, with cost confirmation.'))
        self.validation_notice = QLabel('Load an account, then refresh the portals.')
        self.validation_notice.setObjectName('WarningBanner')
        self.validation_notice.setWordWrap(True)
        root.addWidget(self.validation_notice)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Portal', 'ID', 'Cost', 'Ends'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setMinimumHeight(220)
        self.table.itemSelectionChanged.connect(self._refresh_validation_state)
        root.addWidget(self.table, 1)
        self.banner = QLabel('Select a portal to display its banner.')
        self.banner.setObjectName('Card')
        self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.banner.setMinimumHeight(120)
        self.banner.setMaximumHeight(190)
        root.addWidget(self.banner)
        self._banner_url = None
        self._banner_reply = None
        self.result_notice = QLabel('')
        self.result_notice.setWordWrap(True)
        self.result_notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.result_notice)
        self._result_dialog = None
        controls = row_layout()
        refresh = self.bind_action(ActionButton('Refresh portals', 'refresh'), 'list_summon_portals')
        self.count = QSpinBox()
        self.count.setRange(1, 1)
        self.count.setValue(1)
        self.summon_button = ActionButton('Summon locked', 'summon', accent=True)
        self.summon_button.setEnabled(False)
        self.summon_button.clicked.connect(self._confirm_summon)
        self._busy_sensitive.append(self.summon_button)
        controls.addWidget(refresh)
        controls.addStretch(1)
        self.count.hide()
        controls.addWidget(QLabel('1 pack per confirmation'))
        controls.addWidget(self.summon_button)
        root.addLayout(controls)

    def set_portals(self, portals):
        self._catalog_generation += 1
        if isinstance(portals, dict):
            portals = (portals.get('portals') or portals.get('gashas') or portals.get('_gashaList') or [])
        self._banner_url = None
        self.table.setRowCount(0)
        for portal in (portals or []):
            if isinstance(portal, dict):
                gasha_id = portal.get('gasha_id', portal.get('id', portal.get('_gashaId')))
                name = (portal.get('name') or portal.get('title') or portal.get('_name') or f"Portal {gasha_id}")
                if portal.get('draw_count'):
                    name += ' · {} draw(s)'.format(portal['draw_count'])
                raw_step = portal.get('step')
                try:
                    step_value = int(raw_step) if raw_step is not None else -1
                except (TypeError, ValueError):
                    step_value = -1
                if step_value > 0:
                    name += ' · step {}'.format(step_value)
                cost = (portal.get('cost') or portal.get('_cost') or '—')
                if isinstance(cost, dict):
                    amount = cost.get('amount', '?')
                    explicit_label = str(cost.get('label') or '').strip()
                    if explicit_label:
                        currency = explicit_label
                    elif cost.get('item_type') == 1 and cost.get('item_id') == 0:
                        currency = 'CC'
                    else:
                        currency = 'resource'
                    cost = f"{amount} {currency}"
                end = (portal.get('end') or portal.get('end_date') or portal.get('_endDatetime') or '—')
                row = self.table.rowCount()
                self.table.insertRow(row)
                name_item = QTableWidgetItem(str(name))
                name_item.setData(Qt.ItemDataRole.UserRole, dict(portal))
                self.table.setItem(row, 0, name_item)
                self.table.setItem(row, 1, QTableWidgetItem(str(gasha_id)))
                self.table.setItem(row, 2, QTableWidgetItem(str(cost)))
                self.table.setItem(row, 3, QTableWidgetItem(str(end)))
        if self.table.rowCount():
            self.table.selectRow(0)
        else:
            self.banner.clear()
            self.banner.setText('No portal loaded for the account.')
        self._refresh_validation_state()

    def invalidate_catalog(self, clear_result=False):
        reply = self._banner_reply
        self._banner_reply = None
        self._banner_url = None
        if reply is not None:
            try:
                reply.abort()
            except RuntimeError:
                pass
        self.set_portals([])
        if clear_result:
            self.result_notice.clear()
            return None

    def _selected_portal(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        if item is not None:
            return item.data(Qt.ItemDataRole.UserRole)

    def _refresh_validation_state(self):
        portal = (self._selected_portal() or {})
        validated = (portal.get('server_validated') is True and portal.get('purchasable') is True)
        self.summon_button.setEnabled((validated and (not self._summon_busy)))
        self.summon_button.setText('Summon' if validated else 'Summon locked')
        self.validation_notice.setText(
            'Pack available live. The price and step will be rechecked before purchase.'
            if validated
            else (
                'Portal received from DBL, but the exact cost is missing from the data: purchase blocked.'
                if portal.get('server_validated')
                else 'Server validation required before any summon.'
            )
            if portal
            else 'Load an account, then refresh the portals.'
        )
        self._load_banner(portal.get('image_url') or portal.get('banner_url'))

    def _load_banner(self, url):
        if not url:
            self._banner_url = None
            if self._banner_reply is not None:
                try:
                    self._banner_reply.abort()
                except RuntimeError:
                    pass
                self._banner_reply = None
            self.banner.clear()
            self.banner.setText('No banner available for this portal.')
            return None
        if url == self._banner_url:
            return None
        self._banner_url = url
        from PyQt6.QtCore import QUrl
        from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
        if not hasattr(self, '_banner_network'):
            self._banner_network = QNetworkAccessManager(self)
        if self._banner_reply is not None:
            try:
                self._banner_reply.abort()
            except RuntimeError:
                pass
        request = QNetworkRequest(QUrl(url))
        request.setRawHeader(b'User-Agent', b'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36')
        reply = self._banner_network.get(request)
        self._banner_reply = reply
        self.banner.setText('Loading banner…')
        def complete():
            if self._banner_reply is reply:
                self._banner_reply = None
                data = bytes(reply.readAll())
                pixmap = QPixmap()
                ok = (reply.error() == QNetworkReply.NetworkError.NoError) and 0 < len(data) <= 8388608
                loaded = ok and pixmap.loadFromData(data)
                if ok and not loaded:
                    # Fallback for .webp when Qt imageformat plugin isn't bundled
                    try:
                        import io
                        from PIL import Image
                        im = Image.open(io.BytesIO(data)).convert('RGBA')
                        buf = io.BytesIO()
                        im.save(buf, format='PNG')
                        loaded = pixmap.loadFromData(buf.getvalue())
                    except Exception:
                        loaded = False
                if loaded and not pixmap.isNull():
                    self.banner.setPixmap(pixmap.scaled(650, 175, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                else:
                    self.banner.setText('Illustration unavailable — the pack availability comes from the live server.')
            reply.deleteLater()

        reply.finished.connect(complete)

        def timeout():
            # The reply is usually finished and deleted long before this fires;
            # touching a deleted QNetworkReply raised and aborted the GUI.
            if self._banner_reply is reply:
                try:
                    reply.abort()
                except RuntimeError:
                    pass

        QTimer.singleShot(6000, timeout)

    def set_result(self, result):
        if (not isinstance(result, dict) or not result.get('executed')):
            return None
        lines = ['Summon confirmed by DBL · pack #{}'.format(result.get('portal_id'))]
        for item in result.get('items', []):
            label = (item.get('name') or item.get('label'))
            rarity = item.get('rarity')
            suffix = ' ({})'.format(rarity) if rarity else ''
            lines.append('×{} — {}{} / ID {}'.format(item.get('count'), (label or 'Reward'), suffix, item.get('item_id')))
        if result.get('warning'):
            lines.append(result['warning'])
        lines.append(('Receipt: ') + (str(result.get('receipt_path', ''))))
        self.result_notice.setText("""
""".join(lines))
        self._show_drop_window(result)

    def _show_drop_window(self, result):
        """Show the confirmed summon drops in a small non-blocking window."""
        dialog = QDialog(self)
        dialog.setObjectName('SummonResultDialog')
        dialog.setWindowTitle("Summon result")
        dialog.setModal(False)
        dialog.resize(880, 580)
        dialog.setStyleSheet("""
            QDialog#SummonResultDialog { background: #f5f6f8; color: #111318; }
            QDialog#SummonResultDialog QLabel { color: #111318; }
            QDialog#SummonResultDialog QLabel#ResultTitle {
                color: #111318; font-size: 16pt; font-weight: 800;
                padding: 4px 2px 10px 2px;
            }
            QDialog#SummonResultDialog QListWidget {
                background: #ffffff; color: #111318;
                border: 1px solid #e4e7ed; border-radius: 12px;
                outline: none;
            }
            QDialog#SummonResultDialog QListWidget::item {
                background: #f5f6f8; color: #111318;
                border: 1px solid #e4e7ed; border-radius: 10px;
                padding: 8px; margin: 4px;
            }
            QDialog#SummonResultDialog QListWidget::item:selected {
                background: #e8eefc; border: 1px solid #3e6ae1;
            }
            QDialog#SummonResultDialog QPushButton {
                background: #171a20; color: #ffffff;
                border: 1px solid #171a20; border-radius: 10px;
                padding: 9px 20px; font-weight: 700;
            }
            QDialog#SummonResultDialog QPushButton:hover { background: #2c313c; }
        """)
        layout = QVBoxLayout(dialog)
        title = QLabel('Summon confirmed · pack #{}'.format(result.get('portal_id')))
        title.setObjectName('ResultTitle')
        layout.addWidget(title)
        drops = QListWidget(dialog)
        drops.setViewMode(QListWidget.ViewMode.IconMode)
        drops.setResizeMode(QListWidget.ResizeMode.Adjust)
        drops.setMovement(QListWidget.Movement.Static)
        drops.setWrapping(True)
        drops.setIconSize(QSize(104, 104))
        drops.setGridSize(QSize(205, 150))
        items = (result.get('items') or [])
        image_jobs = []
        for reward in items:
            if isinstance(reward, dict):
                name = (reward.get('name') or reward.get('label'))
                is_character = (reward.get('kind') == 'character' or int((reward.get('category_id', -1) or -1)) == 18)
                icon_name = (reward.get('icon') or ('account' if is_character else reward_icon_name(reward.get('category_id'), reward.get('item_id'), name)))
                count = reward.get('count', reward.get('quantity', 0))
                item_id = reward.get('item_id', '?')
                rarity = reward.get('rarity')
                text = """×{} {}{}
#{}""".format(count, (name or 'Reward'), ' · {}'.format(rarity) if rarity else '', item_id)
                list_item = QListWidgetItem(icon(str(icon_name)), text)
                drops.addItem(list_item)
                if is_character and reward.get('asset_name'):
                    image_jobs.append((list_item, str(reward['asset_name'])))
        if not drops.count():
            drops.addItem(QListWidgetItem(icon('item'), """No reward decoded
The raw receipt is kept for analysis."""))
        layout.addWidget(drops, 1)
        if not items:
            note = QLabel("DBL confirmed the summon, but this response format does not yet include readable details. The full receipt is kept in cache/summons.")
            note.setWordWrap(True)
            note.setStyleSheet('color: #9a5b00; padding: 4px;')
            layout.addWidget(note)
        close_button = QPushButton('Close')
        close_button.clicked.connect(dialog.close)
        layout.addWidget(close_button, 0, Qt.AlignmentFlag.AlignRight)
        self._result_dialog = dialog
        dialog.finished.connect((lambda _code: setattr(self, '_result_dialog', None)))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        if image_jobs:
            from PyQt6.QtCore import QUrl
            from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkRequest
            network = QNetworkAccessManager(dialog)
            dialog._result_network = network
            def fetch(item, asset_name, index=0):
                if not dialog.isVisible():
                    return None
                if index >= 2:
                    return None
                directory = 'card_m_icons' if index == 0 else 'card_icons'
                prefix = 'MChaIco_' if index == 0 else 'BChaIco_'
                url = QUrl('https://dblegends.net/assets/{}/{}{}.webp'.format(directory, prefix, asset_name))
                request = QNetworkRequest(url)
                request.setRawHeader(b'User-Agent', b'DBL/1.0')
                reply = network.get(request)
                def complete():
                    try:
                        if not dialog.isVisible():
                            reply.deleteLater()
                            return None
                        data = bytes(reply.readAll())
                        pixmap = QPixmap()
                        if reply.error() == 0 and len(data) <= 8388608 and pixmap.loadFromData(data):
                            item.setIcon(QIcon(pixmap))
                        else:
                            fetch(item, asset_name, index + 1)
                    except RuntimeError:
                        pass
                    finally:
                        try:
                            reply.deleteLater()
                        except RuntimeError:
                            pass

                reply.finished.connect(complete)

            for list_item, asset_name in image_jobs:
                fetch(list_item, asset_name)

    def set_busy(self, busy):
        self._summon_busy = bool(busy)
        super().set_busy(busy)
        if not busy:
            self._refresh_validation_state()
            return None

    def _confirm_summon(self):
        if self._summon_busy:
            return None
        row = self.table.currentRow()
        if row < 0:
            return self.show_error(self, "Select a portal first.")
        portal = (self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) or {})
        if (portal.get('server_validated') is not True or portal.get('purchasable') is not True):
            return self.show_error(self, 'Refresh the portals: live availability and an exact cost are required.')
        gasha_id = portal.get('gasha_id', portal.get('id', portal.get('_gashaId')))
        if gasha_id is None:
            return self.show_error(self, "This portal has no valid identifier.")
        name = self.table.item(row, 0).text()
        cost = self.table.item(row, 2).text()
        count = self.count.value()
        catalog_generation = self._catalog_generation
        answer = QMessageBox.question(self, 'Confirmation required', f"Buy 1 pack on “{name}”?\n\nTOTAL cost of this pack: {cost}\nThis action uses the account's resources.\nNo automatic repetition; the next step will need to be confirmed separately.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return None
        if catalog_generation != self._catalog_generation or self._summon_busy:
            return self.show_error(self, 'The account or portals have changed. Confirm the current pack again.')
        portal_cost = portal.get('cost')
        if not isinstance(portal_cost, dict):
            return self.show_error(self, 'Portal cost data is missing; refresh the portals and try again.')
        self._summon_busy = True
        self.summon_button.setEnabled(False)
        self.action_requested.emit('execute_summons', {'gasha_id': int(gasha_id), 'count': count, 'confirmed': True, 'confirmed_cost': dict(portal_cost), 'confirmed_step': portal.get('step', 0)})

class SettingsPage(BasePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = page_root(self)
        root.addLayout(page_heading('Settings', 'All important farming settings without editing settings.json.'))
        box = QGroupBox('Farm and safety')
        box_layout = QVBoxLayout(box)
        box_layout.setSpacing(12)
        self.time = QSpinBox()
        self.time.setRange(2, 600)
        self.time.setSuffix(' s')
        self.time.setMinimumWidth(110)
        self.options = {'fastfarm': QCheckBox('Safe fast farming'), 'stamina': QCheckBox('Automatic stamina refill'), 'item': QCheckBox("Use energy items"), 'autosave': QCheckBox('Automatic save'), 'autoteam': QCheckBox('Automatic team'), 'autoteam_build': QCheckBox("Automatically rebuild team"), 'full_challenge': QCheckBox('Full challenges (direct mode)'), 'daily_checkin': QCheckBox('Daily synchronization')}
        duration = row_layout()
        duration.addWidget(QLabel('Simulated duration'))
        duration.addWidget(self.time)
        duration.addStretch(1)
        box_layout.addLayout(duration)
        checks = QGridLayout()
        checks.setHorizontalSpacing(24)
        checks.setVerticalSpacing(6)
        for index, widget in enumerate(self.options.values()):
            widget.setCursor(Qt.CursorShape.PointingHandCursor)
            checks.addWidget(widget, index // 2, index % 2)
        checks.setColumnStretch(0, 1)
        checks.setColumnStretch(1, 1)
        box_layout.addLayout(checks)
        root.addWidget(box)
        buttons = row_layout()
        refresh = self.bind_action(ActionButton('Reload', 'refresh'), 'get_settings')
        save = self.bind_action(ActionButton('Save', 'save', accent=True), 'save_settings', self._payload)
        buttons.addStretch(1)
        buttons.addWidget(refresh)
        buttons.addWidget(save)
        root.addLayout(buttons)
        root.addStretch(1)

    def _payload(self):
        settings = {key: widget.isChecked() for key, widget in self.options.items()}
        settings['cc'] = False
        settings['time'] = str(self.time.value())
        return {'settings': settings}

    def set_settings(self, settings):
        if isinstance(settings, dict) and 'settings' in settings:
            settings = settings['settings']
        settings = settings or {}
        try:
            self.time.setValue(max(2, int(settings.get('time', 2))))
        except (TypeError, ValueError):
            self.time.setValue(2)
        for key, widget in self.options.items():
            widget.setChecked(bool(settings.get(key, False)))

