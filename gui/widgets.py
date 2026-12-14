from datetime import datetime
from PyQt6.QtCore import QElapsedTimer, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout
from . i18n import normalize_language
from . i18n import tr
from . resources import icon
from . resources import reward_icon_name

class MetricCard(QFrame):
    def __init__(self, icon_name, name, value='—', parent=None):
        super().__init__(parent)
        self.setObjectName('MetricTile')
        self.setMinimumHeight(64)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(10)
        picture = QLabel()
        picture.setFixedSize(34, 34)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pixmap = icon(icon_name).pixmap(30, 30)
        if not pixmap.isNull():
            picture.setPixmap(pixmap)
        else:
            picture.setText({'cc': '◆', 'zeni': '●', 'energy': 'ϟ', 'stamina': '♥'}.get(icon_name, '•'))
            picture.setStyleSheet('font-size: 22px; color: #ff942f;')
        texts = QVBoxLayout()
        texts.setSpacing(0)
        texts.setContentsMargins(0, 0, 0, 0)
        self.value = QLabel(str(value))
        self.value.setObjectName('MetricValue')
        self.name = QLabel(name)
        self.name.setObjectName('MetricName')
        texts.addStretch(1)
        texts.addWidget(self.value)
        texts.addWidget(self.name)
        texts.addStretch(1)
        layout.addWidget(picture, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(texts, 1)

    def set_value(self, value):
        if isinstance(value, int):
            value = f"{value:,}".replace(',', ' ')
        text = str(value if value not in (None, '') else '—')
        self.value.setStyleSheet('font-size: 12pt;' if len(text) >= 9 else '')
        self.value.setText(text)

    def set_name(self, name):
        self.name.setText(str(name))

class ActionButton(QPushButton):
    def __init__(self, text, icon_name=None, accent=False, danger=False, parent=None):
        super().__init__(text, parent)
        if icon_name:
            self.setIcon(icon(icon_name))
        if accent:
            self.setProperty('accent', True)
        if danger:
            self.setProperty('danger', True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

class FarmMonitor(QFrame):
    """Central, structured view of the currently running farm session."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('FarmMonitor')
        self.setMinimumHeight(245)
        self._elapsed = QElapsedTimer()
        self._cleared = 0
        self._drops = {}
        # {(category_id, item_id): [QListWidgetItem, ...]} mirrors _drops so
        # artwork events do not have to scan every drop row.
        self._artwork_index = {}
        self._running = False
        self.language = 'en'
        self._status_key = 'status.ready'
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        heading = QHBoxLayout()
        titles = QVBoxLayout()
        self.eyebrow = QLabel(tr('live.title', 'en'))
        self.eyebrow.setObjectName('FarmMonitorEyebrow')
        self.account_banner = QLabel('')
        self.account_banner.setObjectName('MutedLabel')
        self.account_banner.setStyleSheet('color: #1D4ED8; font-weight: 700; font-size: 12px;')
        self.account_banner.setVisible(False)
        self.stage_title = QLabel(tr('live.waiting', 'en'))
        self.stage_title.setObjectName('FarmMonitorTitle')
        self.stage_title.setWordWrap(True)
        self.stage_meta = QLabel(tr('live.choose_mode', 'en'))
        self.stage_meta.setObjectName('MutedLabel')
        titles.addWidget(self.eyebrow)
        titles.addWidget(self.account_banner)
        titles.addWidget(self.stage_title)
        titles.addWidget(self.stage_meta)
        heading.addLayout(titles, 1)
        status_box = QVBoxLayout()
        self.status = QLabel(tr('status.ready', 'en').upper())
        self.status.setObjectName('FarmStatusBadge')
        self.status.setProperty('state', 'idle')
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.elapsed = QLabel('0.00 s')
        self.elapsed.setObjectName('FarmElapsed')
        self.elapsed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        status_box.addWidget(self.status)
        status_box.addWidget(self.elapsed)
        heading.addLayout(status_box)
        root.addLayout(heading)
        progress_row = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat(tr('live.stage_count', 'en', count=0))
        self.stop_button = ActionButton(tr('common.stop', 'en'), 'stop', danger=True)
        self.stop_button.setEnabled(False)
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.stop_button)
        root.addLayout(progress_row)

        overall_header = QHBoxLayout()
        self.overall_title = QLabel('Game & Missions Completion')
        self.overall_title.setObjectName('FarmMonitorEyebrow')
        self.overall_phase = QLabel('0%')
        self.overall_phase.setObjectName('MutedLabel')
        overall_header.addWidget(self.overall_title)
        overall_header.addStretch(1)
        overall_header.addWidget(self.overall_phase)
        root.addLayout(overall_header)
        self.overall_progress = QProgressBar()
        self.overall_progress.setRange(0, 100)
        self.overall_progress.setValue(0)
        self.overall_progress.setFormat('%p%')
        self.overall_progress.setFixedHeight(20)
        self.overall_progress.setStyleSheet(
            'QProgressBar { background: #E2E8F0; border: 1px solid #CBD5E1; '
            'border-radius: 10px; color: #0F172A; font-size: 11px; font-weight: 700; text-align: center; } '
            'QProgressBar::chunk { border-radius: 9px; '
            'background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2563EB, stop:0.6 #6366F1, stop:1 #10B981); }'
        )
        root.addWidget(self.overall_progress)
        self.zenkai_missing_box = QLabel('')
        self.zenkai_missing_box.setWordWrap(True)
        self.zenkai_missing_box.setStyleSheet(
            'background: #FEF3C7; color: #92400E; border: 1px solid #FDE68A; '
            'border-radius: 9px; padding: 6px 10px; font-size: 11.5px; font-weight: 700;'
        )
        self.zenkai_missing_box.hide()
        root.addWidget(self.zenkai_missing_box)
        content = QHBoxLayout()
        content.setSpacing(12)
        rewards = QGridLayout()
        rewards.setSpacing(8)
        self.reward_metrics = {'cc': MetricCard('cc', 'CC', 0), 'zeni': MetricCard('zeni', 'Zeni', 0), 'exp': MetricCard('exp', 'EXP', 0), 'friendship': MetricCard('fp', 'FP', 0)}
        for index, card in enumerate(self.reward_metrics.values()):
            card.setMinimumWidth(130)
            rewards.addWidget(card, index // 2, index % 2)
        # Keep the tiles at their natural height instead of stretching them.
        rewards.setRowStretch(2, 1)
        content.addLayout(rewards, 2)
        drops_box = QVBoxLayout()
        self.drops_title = QLabel(tr('live.session_drops', 'en'))
        self.drops_title.setObjectName('FarmMonitorEyebrow')
        self.drops = QListWidget()
        self.drops.setObjectName('FarmDrops')
        self.drops.setViewMode(QListView.ViewMode.IconMode)
        self.drops.setResizeMode(QListView.ResizeMode.Adjust)
        self.drops.setMovement(QListView.Movement.Static)
        self.drops.setWrapping(True)
        self.drops.setSpacing(4)
        self.drops.setGridSize(QSize(185, 72))
        self.drops.setIconSize(QSize(36, 36))
        self.empty_drops = None
        self._show_empty_drop()
        drops_box.addWidget(self.drops_title)
        drops_box.addWidget(self.drops, 1)
        content.addLayout(drops_box, 3)
        root.addLayout(content, 1)
        self._ticker = QTimer(self)
        self._ticker.setInterval(200)
        self._ticker.timeout.connect(self._update_elapsed)

    def _set_status(self, key, state):
        self._status_key = key
        self.status.setText(tr(key, self.language))
        self.status.setProperty('state', state)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def set_active_accounts(self, primary_name='', partner_name='', partner_cc=None):
        primary = str(primary_name or '').strip()
        partner = str(partner_name or '').strip()
        parts = []
        if primary:
            parts.append(f'Playing: {primary}')
        if partner:
            cc_txt = f' ({int(partner_cc):,} CC)' if partner_cc else ''
            parts.append(f'Raid/Co-Op Partner: {partner}{cc_txt}')
        text = '  •  '.join(parts)
        self.account_banner.setText(text)
        self.account_banner.setVisible(bool(text))

    def set_zenkai_missing(self, summary='', lines=None):
        text = str(summary or '').strip()
        if not text:
            self.zenkai_missing_box.hide()
            return
        self.zenkai_missing_box.setText(text)
        if lines:
            self.zenkai_missing_box.setToolTip('\n'.join(str(x) for x in lines))
        if 'COMPLETE' in text.upper():
            self.zenkai_missing_box.setStyleSheet(
                'background: #DCFCE7; color: #166534; border: 1px solid #86EFAC; '
                'border-radius: 9px; padding: 6px 10px; font-size: 11.5px; font-weight: 700;'
            )
        else:
            self.zenkai_missing_box.setStyleSheet(
                'background: #FEF3C7; color: #92400E; border: 1px solid #FDE68A; '
                'border-radius: 9px; padding: 6px 10px; font-size: 11.5px; font-weight: 700;'
            )
        self.zenkai_missing_box.show()

    def begin_session(self, label='Farm'):
        self._running = True
        self._cleared = 0
        self.zenkai_missing_box.hide()
        self._drops.clear()
        self._artwork_index.clear()
        self._elapsed.invalidate()
        self._ticker.stop()
        self.stage_title.setText(label)
        self.stage_meta.setText(tr('live.preparing_session', self.language))
        self._set_status('live.preparing', 'running')
        self.elapsed.setText('0.00 s')
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat(tr('live.stage_count', self.language, count=0))
        self.overall_progress.setRange(0, 100)
        self.overall_progress.setValue(0)
        self.overall_progress.setFormat('0%')
        self.overall_phase.setText('0%  •  Starting...')
        self._explicit_overall = False
        self.stop_button.setEnabled(True)
        for card in self.reward_metrics.values():
            card.setProperty('farmTotal', 0)
            card.set_value(0)
        self._show_empty_drop()

    def stage_started(self, event):
        event = event or {}
        self._running = True
        self._elapsed.start()
        self._ticker.start()
        stage_id = event.get('stage_id', '—')
        title = (event.get('stage_name') or event.get('title') or tr('live.stage', self.language, stage_id=stage_id))
        difficulty = str((event.get('difficulty') or 'NORMAL')).upper()
        leader = event.get('leader_id')
        party = event.get('party_id')
        details = [difficulty]
        if leader is not None:
            details.append(tr('live.leader', self.language, leader_id=leader))
        if party is not None:
            details.append(tr('live.team', self.language, party_id=party))
        self.stage_title.setText(str(title))
        self.stage_meta.setText('  •  '.join(details))
        self._set_status('live.running', 'running')
        self.progress.setRange(0, 0)
        self.progress.setFormat(tr('live.battle_running', self.language, count=self._cleared))
        self.stop_button.setEnabled(True)

    def stage_cleared(self, event):
        event = event or {}
        self._ticker.stop()
        self._cleared += 1
        elapsed = event.get('elapsed')
        if elapsed is None and self._elapsed.isValid():
            elapsed = self._elapsed.elapsed() / 1000
        try:
            elapsed_text = f"{float(elapsed):.2f} s"
        except (TypeError, ValueError):
            elapsed_text = '—'
        self.elapsed.setText(elapsed_text)
        self._set_status('live.completed', 'success')
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        self.progress.setFormat(tr('live.stage_count', self.language, count=self._cleared))

    def apply_rewards(self, payload):
        payload = payload or {}
        for key, card in self.reward_metrics.items():
            current = card.property('farmTotal') or 0
            try:
                current = int(current) + int(payload.get(key, 0) or 0)
            except (TypeError, ValueError):
                pass
            card.setProperty('farmTotal', current)
            card.set_value(current)
        for drop in (payload.get('items', []) or []):
            if isinstance(drop, dict):
                category_id = drop.get('category_id')
                item_id = drop.get('item_id')
                name = str(drop.get('name') or drop.get('label') or 'Item')
                key = (category_id, item_id, name)
                try:
                    count = int(drop.get('count', 1) or 0)
                except (TypeError, ValueError):
                    count = 1
                if key not in self._drops:
                    if self.drops.count() == 1 and self.drops.item(0).data(Qt.ItemDataRole.UserRole + 1):
                        self.drops.clear()
                    item = QListWidgetItem(icon(reward_icon_name(category_id, item_id, name)), f"×{count}  {name}")
                    item.setData(Qt.ItemDataRole.UserRole, count)
                    self._drops[key] = item
                    self._artwork_index.setdefault((category_id, item_id), []).append(item)
                    self.drops.addItem(item)
                else:
                    item = self._drops[key]
                    total = (int((item.data(Qt.ItemDataRole.UserRole) or 0))) + count
                    item.setData(Qt.ItemDataRole.UserRole, total)
                    item.setText(f"×{total}  {name}")

    def apply_artwork(self, items):
        for artwork in (items or []):
            if (not isinstance(artwork, dict) or not artwork.get('icon_path')):
                continue
            for item in self._artwork_index.get((artwork.get('category_id'), artwork.get('item_id')), ()):
                item.setIcon(icon(artwork['icon_path']))

    def _show_empty_drop(self):
        self.drops.clear()
        self.empty_drops = QListWidgetItem(icon('item'), tr('live.no_drop', self.language))
        self.empty_drops.setData(Qt.ItemDataRole.UserRole + 1, True)
        self.empty_drops.setFlags(Qt.ItemFlag.NoItemFlags)
        self.drops.addItem(self.empty_drops)

    def update_progress(self, current, total, label='Farm'):
        try:
            current, total = int(current), int(total)
        except (TypeError, ValueError):
            return
        if total <= 0:
            return
        self.progress.setRange(0, total)
        self.progress.setValue(max(0, min(current, total)))
        self.progress.setFormat(f"{current}/{total}  •  {label}")
        if not getattr(self, '_explicit_overall', False):
            pct = max(0, min(100, int(round((current / total) * 100))))
            self.overall_progress.setValue(pct)
            self.overall_progress.setFormat(f"{pct}%")
            self.overall_phase.setText(f"{pct}%  •  {label}")

    def update_overall_progress(self, percent, phase='', detail=''):
        self._explicit_overall = True
        try:
            pct_f = max(0.0, min(100.0, float(percent)))
        except (TypeError, ValueError):
            return
        pct_i = int(round(pct_f))
        self.overall_progress.setRange(0, 1000)
        self.overall_progress.setValue(int(round(pct_f * 10)))
        pct_text = f"{pct_f:.1f}%" if pct_f not in (0.0, 100.0) else f"{pct_i}%"
        self.overall_progress.setFormat(f"{pct_text}  •  {detail}" if detail else pct_text)
        parts = [pct_text]
        if detail:
            parts.append(str(detail))
        if phase:
            parts.append(str(phase))
        self.overall_phase.setText('  •  '.join(parts))

    def finish_session(self, stopped=False, failed=False, error_message=None, final=False):
        self._running = False
        self._ticker.stop()
        self.stop_button.setEnabled(False)
        if self.progress.minimum() == 0 and self.progress.maximum() == 0:
            self.progress.setRange(0, 100)
            self.progress.setValue(0 if (failed or stopped) else 100)
        if failed:
            self._set_status('live.failed', 'error')
            if error_message:
                self.stage_meta.setText(str(error_message).strip())
                return None
            self.stage_meta.setText(tr('live.farm_error', self.language))
            return None
        if stopped:
            self._set_status('live.stopped', 'warning')
            self.stage_meta.setText(tr('live.clean_stop', self.language))
            return None
        self._set_status('live.session_finished', 'success')
        self.stage_meta.setText(tr('live.session_summary', self.language, count=self._cleared))

    def set_language(self, language):
        self.language = normalize_language(language)
        self.eyebrow.setText(tr('live.title', self.language))
        self.drops_title.setText(tr('live.session_drops', self.language))
        self.stop_button.setText(tr('common.stop', self.language))
        self.status.setText(tr(self._status_key, self.language))
        if not self._running and self._cleared == 0:
            self.stage_title.setText(tr('live.waiting', self.language))
            self.stage_meta.setText(tr('live.choose_mode', self.language))
            self.progress.setFormat(tr('live.stage_count', self.language, count=0))
        if self.drops.count() == 1 and self.drops.item(0).data(Qt.ItemDataRole.UserRole + 1):
            self.drops.item(0).setText(tr('live.no_drop', self.language))

    def _update_elapsed(self):
        if self._elapsed.isValid():
            self.elapsed.setText(f"{self._elapsed.elapsed() / 1000:.2f} s")
            return None

class LogPanel(QFrame):
    """Activity log fed in small batches so bursts of engine output stay cheap."""
    COLORS = {'info': '#111318', 'success': '#0b7a4b', 'warning': '#9a5b00', 'error': '#cc1f2c', 'debug': '#646b78'}
    MAX_LINES = 2000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('LogPanel')
        self.setProperty('_i18n_skip', True)
        self._pending = []
        self._formats = {}
        for level, color in self.COLORS.items():
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color))
            self._formats[level] = fmt
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 10)
        layout.setSpacing(6)
        header = QHBoxLayout()
        self.title = QLabel(tr('log.title', 'en'))
        self.title.setObjectName('LogTitle')
        self.clear_button = QPushButton(tr('common.clear', 'en'))
        self.clear_button.setObjectName('SmallButton')
        self.clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_button.setMinimumWidth(80)
        self.clear_button.clicked.connect(self.clear)
        header.addWidget(self.title)
        header.addStretch(1)
        header.addWidget(self.clear_button)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setUndoRedoEnabled(False)
        self.output.setMaximumBlockCount(self.MAX_LINES)
        self.output.setObjectName('ActivityLog')
        self.output.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        layout.addLayout(header)
        layout.addWidget(self.output, 1)
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(60)
        self._flush_timer.timeout.connect(self.flush)

    def set_language(self, language):
        self.title.setText(tr('log.title', language))
        self.clear_button.setText(tr('common.clear', language))

    def clear(self):
        self._pending.clear()
        self.output.clear()

    def append(self, level, message):
        stamp = datetime.now().strftime('%H:%M:%S')
        self._pending.append((level, f"[{stamp}] {str(message).rstrip()}"))
        if len(self._pending) > self.MAX_LINES:
            del self._pending[:-self.MAX_LINES]
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def flush(self):
        if not self._pending:
            return None
        pending, self._pending = self._pending, []
        scrollbar = self.output.verticalScrollBar()
        follow = scrollbar.value() >= scrollbar.maximum() - 4
        cursor = QTextCursor(self.output.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.beginEditBlock()
        for level, line in pending:
            if not self.output.document().isEmpty():
                cursor.insertBlock()
            cursor.insertText(line, self._formats.get(level, self._formats['info']))
        cursor.endEditBlock()
        if follow:
            scrollbar.setValue(scrollbar.maximum())

