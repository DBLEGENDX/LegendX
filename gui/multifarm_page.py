"""Multi-Farm GUI page: farm multiple saved accounts in parallel.

Each account runs inside its own isolated ``multi_farm_runner.py`` QProcess so
global module state (``config.region``, ``config.acc_os``, ``config.loaded``)
and DBL TLS sockets never collide across accounts.
"""

import collections
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

from PyQt6.QtCore import QProcess, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .pages import BasePage, page_heading, page_root, row_layout
from .widgets import ActionButton

EVENT_PREFIX = '@@MULTIFARM@@ '

STATUS_COLORS = {
    'idle': '#646b78',
    'queued': '#9a5b00',
    'connecting': '#2563eb',
    'running': '#0b7a4b',
    'stopping': '#b86e00',
    'done': '#0b7a4b',
    'stopped': '#9a5b00',
    'error': '#cc1f2c',
}

MODES = (
    ('full_farm', 'Full Farming (Story + Events)'),
    ('story_normal', 'Story (Normal)'),
    ('story_hard', 'Story (Hard)'),
    ('events_normal', 'Events (Normal)'),
    ('events_hard', 'Events (Hard)'),
    ('boss_rush', 'Boss Rush'),
    ('raid_auto', 'Raid Auto (2-Acc + CC)'),
    ('coop_auto', 'Co-Op Auto (2-Acc + CC)'),
    ('auto_missions', 'Auto-Missions'),
    ('claim_all', 'Claim All Gifts + Missions'),
)


class _WorkerHandle:
    def __init__(self, save_name, mode, process, stop_file, claim_after=False):
        self.save_name = save_name
        self.mode = mode
        self.process = process
        self.stop_file = stop_file
        self.claim_after = claim_after
        self.stdout_buf = ''
        self.cleared = 0
        self.cc_gained = 0
        self.cc = None
        self.finished_seen = False


class MultiFarmPage(BasePage):
    """Run and monitor parallel farming across multiple saved accounts."""

    log_message = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cloud_controller = None
        self._accounts = []
        self._row_by_save = {}
        self._workers = {}
        self._queue = collections.deque()
        self._stagger_slot = 0
        self._stop_dir = Path(tempfile.gettempdir()) / 'dbl_multifarm_stops'
        self._stop_dir.mkdir(parents=True, exist_ok=True)

        root = page_root(self)
        root.addLayout(
            page_heading(
                'Multi-Farm',
                'Farm multiple accounts in parallel in isolated processes (safe across GB/JP and Android/iOS).',
            )
        )

        # --- Controls box ---
        controls_box = QGroupBox('Parallel farming controls')
        controls_layout = QVBoxLayout(controls_box)
        controls_layout.setSpacing(10)

        top_row = row_layout()
        top_row.addWidget(QLabel('Mode'))
        self.mode_combo = QComboBox()
        self.mode_combo.setMinimumWidth(240)
        for key, label in MODES:
            self.mode_combo.addItem(label, key)
        top_row.addWidget(self.mode_combo)

        top_row.addSpacing(14)
        top_row.addWidget(QLabel('Parallel accounts'))
        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(1, 10)
        self.concurrency_spin.setValue(3)
        self.concurrency_spin.setFixedWidth(72)
        top_row.addWidget(self.concurrency_spin)

        self.plan_limit_label = QLabel('Plan limit: 10 max')
        self.plan_limit_label.setObjectName('MutedLabel')
        self.plan_limit_label.setProperty('_i18n_skip', True)
        top_row.addWidget(self.plan_limit_label)

        top_row.addSpacing(14)
        self.claim_after_check = QCheckBox('Claim gifts && missions after Full Farm')
        self.claim_after_check.setChecked(True)
        top_row.addWidget(self.claim_after_check)
        top_row.addStretch(1)
        controls_layout.addLayout(top_row)

        btn_row = row_layout()
        self.select_all_btn = ActionButton('Select all', 'account')
        self.select_all_btn.clicked.connect(lambda: self._set_all_checked(True))
        self.select_none_btn = ActionButton('Select none', 'account')
        self.select_none_btn.clicked.connect(lambda: self._set_all_checked(False))
        self.refresh_btn = ActionButton('Refresh accounts', 'refresh')
        self.refresh_btn.clicked.connect(lambda: self.action_requested.emit('list_accounts', {}))
        self.start_btn = ActionButton('Start Multi-Farm', 'farm', accent=True)
        self.start_btn.clicked.connect(self._start_selected)
        self.stop_all_btn = ActionButton('Stop all', 'stop')
        self.stop_all_btn.setEnabled(False)
        self.stop_all_btn.clicked.connect(self.stop_all)

        btn_row.addWidget(self.select_all_btn)
        btn_row.addWidget(self.select_none_btn)
        btn_row.addWidget(self.refresh_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.start_btn)
        btn_row.addWidget(self.stop_all_btn)
        controls_layout.addLayout(btn_row)

        self.summary_label = QLabel('Select one or more accounts below, then click Start Multi-Farm.')
        self.summary_label.setObjectName('MutedLabel')
        controls_layout.addWidget(self.summary_label)
        root.addWidget(controls_box)

        # --- Accounts table ---
        table_box = QGroupBox('Accounts && live status')
        table_layout = QVBoxLayout(table_box)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ['Use', 'Account', 'Region / OS', 'Status', 'Stage', 'Cleared', 'CC', 'Last activity']
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(300)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        table_layout.addWidget(self.table)

        per_row = row_layout()
        self.stop_selected_btn = QPushButton('Stop highlighted account')
        self.stop_selected_btn.clicked.connect(self._stop_highlighted)
        per_row.addWidget(self.stop_selected_btn)
        per_row.addStretch(1)
        table_layout.addLayout(per_row)
        root.addWidget(table_box, 1)

    # ------------------------------------------------------------------ public
    def set_game_mode(self, game: str):
        """Adapt Multi-Farm table headers, modes, and local view cache when switching DBL <-> Dokkan
        WITHOUT stopping cloud workers running in the other game."""
        is_dokkan = str(game or 'dbl').strip().lower() == 'dokkan'
        self._workers.clear()
        self._queue.clear()
        self._single_active_saves = set()
        hdr_item = self.table.horizontalHeaderItem(6)
        if hdr_item is not None:
            hdr_item.setText('Stones' if is_dokkan else 'CC')
        cur_mode = self.mode_combo.currentData()
        self.mode_combo.blockSignals(True)
        self.mode_combo.clear()
        for key, label in MODES:
            if is_dokkan and key in ('raid_auto', 'coop_auto'):
                continue
            self.mode_combo.addItem(label, key)
        idx = self.mode_combo.findData(cur_mode)
        self.mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.mode_combo.blockSignals(False)
        self._update_summary()

    def sync_cloud_state(self, mf_workers: dict = None, mf_queued: list = None):
        """Rehydrate active Multi-Farm rows from the VPS when switching back into a running game."""
        workers = mf_workers if isinstance(mf_workers, dict) else {}
        queued = list(mf_queued or [])
        for sname in queued:
            save_name = str(sname or '').strip()
            if not save_name:
                continue
            if save_name not in self._workers:
                self._workers[save_name] = _WorkerHandle(save_name, 'cloud', None, '')
            row = self._row_by_save.get(save_name)
            if row is not None:
                self._set_status_cell(row, 'queued', 'Cloud Queued')
                self._set_cell(row, 7, 'Queued on LegendX Cloud…')
        for save_name, info in workers.items():
            if not save_name or not isinstance(info, dict):
                continue
            handle = self._workers.get(save_name)
            if handle is None:
                handle = _WorkerHandle(save_name, 'cloud', None, '')
                self._workers[save_name] = handle
            handle.cleared = int(info.get('cleared') or 0)
            handle.cc_gained = int(info.get('cc_gained') or 0)
            if info.get('cc') is not None:
                handle.cc = info.get('cc')
            row = self._row_by_save.get(save_name)
            if row is not None:
                st_key = str(info.get('status') or 'running')
                self._set_status_cell(row, st_key, 'Farming' if st_key == 'running' else st_key.capitalize())
                self._set_cell(row, 4, str(info.get('stage') or '—'))
                self._set_cell(row, 5, str(handle.cleared))
                self._render_cc_cell(row, handle)
                self._set_cell(row, 7, str(info.get('message') or 'Running on LegendX Cloud…'))
        self._update_summary()

    def set_busy(self, busy):
        # Multi-farm runs in independent subprocesses, so single-account busy
        # state must not lock out Multi-Farm controls.
        return None

    def set_accounts(self, accounts):
        checked_before = {}
        for save_name, row in self._row_by_save.items():
            item = self.table.item(row, 0)
            if item is not None:
                checked_before[save_name] = item.checkState() == Qt.CheckState.Checked

        # Preserve status cells for currently running/queued/single-farm accounts.
        single_active = getattr(self, '_single_active_saves', None) or set()
        preserved = {}
        for save_name, row in self._row_by_save.items():
            if save_name in self._workers or save_name in single_active or any(q[0] == save_name for q in self._queue):
                preserved[save_name] = [
                    self.table.item(row, col).text() if self.table.item(row, col) else ''
                    for col in range(3, 8)
                ]

        self._accounts = list(accounts or [])
        self._row_by_save = {}
        self.table.setRowCount(0)

        for entry in self._accounts:
            if not isinstance(entry, dict):
                continue
            save_name = str(entry.get('name') or '').strip()
            if not save_name:
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._row_by_save[save_name] = row

            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if checked_before.get(save_name, True) else Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, chk)

            player = str(entry.get('player') or '')
            label = f"{save_name} ({player})" if player else save_name
            name_item = QTableWidgetItem(label)
            name_item.setData(Qt.ItemDataRole.UserRole, save_name)
            self.table.setItem(row, 1, name_item)

            region = str(entry.get('region') or '?').upper()
            platform = str(entry.get('platform') or '?')
            self.table.setItem(row, 2, QTableWidgetItem(f"{region} · {platform}"))

            saved_cells = preserved.get(save_name)
            if saved_cells:
                self._set_status_cell(row, 'running', saved_cells[0])
                for offset, text in enumerate(saved_cells[1:], start=1):
                    self.table.setItem(row, 3 + offset, QTableWidgetItem(text))
            else:
                self._set_status_cell(row, 'idle', 'Idle')
                self.table.setItem(row, 4, QTableWidgetItem('—'))
                self.table.setItem(row, 5, QTableWidgetItem('0'))
                cc_saved = int(entry.get('cc') or 0)
                cc_txt = format(cc_saved, ',').replace(',', ' ') if cc_saved > 0 else '—'
                self.table.setItem(row, 6, QTableWidgetItem(cc_txt))
                self.table.setItem(row, 7, QTableWidgetItem('Ready'))

        self._update_summary()

    def set_single_farm_status(self, save_name, state='running', status_text='Farming', stage=None, cleared=None, cc=None, activity=None):
        """Mirror Single Farm & active Co-Op/Raid Partner status live in 'Accounts & live status'."""
        sname = str(save_name or '').strip()
        if not sname:
            return None
        row = self._row_by_save.get(sname)
        if row is None:
            for k, r in self._row_by_save.items():
                if k.lower() == sname.lower():
                    sname = k
                    row = r
                    break
        if row is None:
            return None
        active_set = getattr(self, '_single_active_saves', None)
        if active_set is None:
            active_set = set()
            self._single_active_saves = active_set
        if state in ('running', 'queued', 'stopping'):
            active_set.add(sname)
        else:
            active_set.discard(sname)
        self._set_status_cell(row, state, status_text)
        if stage is not None:
            self._set_cell(row, 4, str(stage))
        if cleared is not None:
            self._set_cell(row, 5, str(cleared))
        if cc is not None and int(cc) > 0:
            self._set_cell(row, 6, format(int(cc), ',').replace(',', ' '))
        if activity is not None:
            self._set_cell(row, 7, str(activity))
        self._update_summary()

    def clear_single_farm_status(self, save_name, activity='Ready'):
        self.set_single_farm_status(save_name, state='idle', status_text='Idle', stage='—', activity=activity)

    def stop_all(self):
        if self._cloud_controller is not None:
            self._cloud_controller.stop_multifarm('')
            for save_name in list(self._workers.keys()):
                row = self._row_by_save.get(save_name)
                if row is not None:
                    self._set_status_cell(row, 'stopping', 'Stopping…')
                    self._set_cell(row, 7, 'Stopping on LegendX Cloud…')
            self._update_summary()
            return None
        self._queue.clear()
        for save_name, handle in list(self._workers.items()):
            self._signal_stop(handle)
        self._update_summary()

    def shutdown(self):
        """Cleanly stop all workers when the main window closes."""
        self.stop_all()
        for handle in list(self._workers.values()):
            proc = handle.process
            if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
                if not proc.waitForFinished(4000):
                    proc.kill()
                    proc.waitForFinished(1500)
            self._cleanup_stop_file(handle.stop_file)
        self._workers.clear()

    # ------------------------------------------------------------------ internals
    def _set_all_checked(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None:
                item.setCheckState(state)

    def _selected_saves(self):
        saves = []
        for row in range(self.table.rowCount()):
            chk = self.table.item(row, 0)
            name_item = self.table.item(row, 1)
            if chk is not None and chk.checkState() == Qt.CheckState.Checked and name_item is not None:
                save_name = name_item.data(Qt.ItemDataRole.UserRole)
                if save_name:
                    saves.append(str(save_name))
        return saves

    def set_max_concurrent(self, limit: int):
        cap = max(1, min(50, int(limit or 10)))
        self.concurrency_spin.setRange(1, cap)
        if self.concurrency_spin.value() > cap:
            self.concurrency_spin.setValue(cap)
        self.plan_limit_label.setText(f'Plan limit: {cap} max')

    def bind_cloud_controller(self, controller):
        self._cloud_controller = controller
        if controller is not None and hasattr(controller, 'multifarm_event'):
            controller.multifarm_event.connect(self.handle_cloud_event)

    def handle_cloud_event(self, ev: dict):
        if not isinstance(ev, dict):
            return
        save_name = str(ev.get('save') or '')
        if not save_name:
            return
        handle = self._workers.get(save_name)
        if handle is None:
            handle = _WorkerHandle(save_name, 'cloud', None, '')
            self._workers[save_name] = handle
        self._handle_event_dict(handle, ev)
        if ev.get('event') == 'finished' or (ev.get('event') == 'status' and ev.get('status') == 'stopped'):
            self._workers.pop(save_name, None)
        self._update_summary()

    def _start_selected(self):
        saves = self._selected_saves()
        mode = str(self.mode_combo.currentData() or 'full_farm')
        if not saves:
            if mode in ('raid_auto', 'coop_auto'):
                QMessageBox.warning(
                    self,
                    'Select 2 Accounts for Raid / Co-Op Auto',
                    'Raid Auto and Co-Op Auto play together using 2 of your own accounts (Host + Partner).\n\n'
                    '1. Check at least 2 saves in the Accounts table below.\n'
                    '2. Both saves must have Story Part 1–2 cleared (to unlock Co-Op/Raid).\n'
                    '3. Do not leave either save connected on the single Farm tab at the same time.',
                )
                return None
            return self.show_error(self, 'Select at least one account to farm.')
        if mode in ('raid_auto', 'coop_auto') and len(saves) < 2:
            QMessageBox.warning(
                self,
                '2 Accounts Required',
                'Raid Auto and Co-Op Auto require 2 accounts (Host + Partner) to create and join a room together.\n\n'
                '• Please check at least 2 saves in the table below.\n'
                '• Both saves must have Story Part 1–2 cleared so Co-Op/Raid is unlocked.\n'
                '• Close DBL on your phone and avoid running the same save on the main tab at the same time.',
            )
            return None
        if mode in ('raid_auto', 'coop_auto') and self.concurrency_spin.value() < 2:
            self.concurrency_spin.setValue(min(2, self.concurrency_spin.maximum()))
        claim_after = bool(self.claim_after_check.isChecked())
        if self._cloud_controller is not None:
            to_start = [s for s in saves if s not in self._workers]
            if not to_start:
                return self.show_error(self, 'All selected accounts are already running on LegendX Cloud.')
            for save_name in to_start:
                self._workers[save_name] = _WorkerHandle(save_name, mode, None, '', claim_after=claim_after)
                row = self._row_by_save.get(save_name)
                if row is not None:
                    self._set_status_cell(row, 'queued', 'Cloud Queued')
                    self._set_cell(row, 4, '—')
                    self._set_cell(row, 5, '0')
                    self._set_cell(row, 7, 'Queued on LegendX Cloud…')
            self.log_message.emit('info', f'[Cloud Multi-Farm] Starting {len(to_start)} account(s) ({mode}).')
            self._cloud_controller.start_multifarm(
                saves=to_start,
                mode=mode,
                concurrency=int(self.concurrency_spin.value()),
                claim_after=claim_after,
            )
            self._update_summary()
            return None
        enqueued = 0
        for save_name in saves:
            if save_name in self._workers or any(q[0] == save_name for q in self._queue):
                continue
            self._queue.append((save_name, mode, claim_after))
            row = self._row_by_save.get(save_name)
            if row is not None:
                self._set_status_cell(row, 'queued', 'Queued')
                self._set_cell(row, 4, '—')
                self._set_cell(row, 5, '0')
                self._set_cell(row, 7, 'Waiting for worker slot…')
            enqueued += 1
        if enqueued == 0:
            return self.show_error(self, 'All selected accounts are already running or queued.')
        self._stagger_slot = 0
        self.log_message.emit('info', f'[Multi-Farm] Queued {enqueued} account(s) ({mode}).')
        self._pump_queue()
        self._update_summary()

    def _stop_highlighted(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        name_item = self.table.item(row, 1)
        if name_item is None:
            return None
        save_name = str(name_item.data(Qt.ItemDataRole.UserRole) or '')
        if not save_name:
            return None
        if self._cloud_controller is not None:
            self._cloud_controller.stop_multifarm(save_name)
            if save_name in self._workers:
                self._set_status_cell(row, 'stopping', 'Stopping…')
                self._set_cell(row, 7, 'Stop requested on LegendX Cloud…')
            else:
                self._set_status_cell(row, 'stopped', 'Stopped')
                self._set_cell(row, 7, 'Stopped')
            self._update_summary()
            return None
        # Remove from queue if waiting
        self._queue = collections.deque(item for item in self._queue if item[0] != save_name)
        handle = self._workers.get(save_name)
        if handle is not None:
            self._signal_stop(handle)
        else:
            self._set_status_cell(row, 'stopped', 'Stopped')
            self._set_cell(row, 7, 'Removed from queue.')
        self._update_summary()

    def _pump_queue(self):
        limit = max(1, int(self.concurrency_spin.value()))
        while self._queue and len(self._workers) < limit:
            save_name, mode, claim_after = self._queue.popleft()
            stagger = self._stagger_slot * 0.7
            self._stagger_slot += 1
            self._launch_worker(save_name, mode, claim_after, stagger=stagger)
        self._update_summary()

    def _runner_script(self):
        return str(Path(__file__).resolve().parents[1] / 'utils' / 'multi_farm_runner.py')

    def _launch_worker(self, save_name, mode, claim_after, stagger=0.0):
        stop_file = str(self._stop_dir / f'stop_{save_name}_{uuid.uuid4().hex[:8]}.flag')
        self._cleanup_stop_file(stop_file)
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        data_dir = str(Path(__file__).resolve().parents[1])
        proc.setWorkingDirectory(data_dir)
        args = [
            '-u',
            self._runner_script(),
            '--save', save_name,
            '--mode', mode,
            '--stop-file', stop_file,
            '--stagger', f'{stagger:.2f}',
        ]
        if claim_after:
            args.append('--claim-after')
        handle = _WorkerHandle(save_name, mode, proc, stop_file, claim_after=claim_after)
        self._workers[save_name] = handle

        proc.readyReadStandardOutput.connect(lambda s=save_name: self._on_worker_output(s))
        proc.finished.connect(lambda code, status, s=save_name: self._on_worker_finished(s, code, status))
        proc.errorOccurred.connect(lambda err, s=save_name: self._on_worker_error(s, err))

        row = self._row_by_save.get(save_name)
        if row is not None:
            self._set_status_cell(row, 'connecting', 'Starting…')
            self._set_cell(row, 7, f'Launching {mode}…')

        proc.start(sys.executable, args)

    def _signal_stop(self, handle):
        try:
            Path(handle.stop_file).write_text('stop', encoding='utf-8')
        except OSError:
            pass
        row = self._row_by_save.get(handle.save_name)
        if row is not None:
            self._set_status_cell(row, 'stopping', 'Stopping…')
            self._set_cell(row, 7, 'Finishing current stage cleanly…')
        self.log_message.emit('warning', f'[{handle.save_name}] Stop requested: finishing current stage cleanly…')

    def _on_worker_output(self, save_name):
        handle = self._workers.get(save_name)
        if handle is None:
            return None
        raw = bytes(handle.process.readAllStandardOutput()).decode('utf-8', errors='replace')
        handle.stdout_buf += raw.replace('\r\n', '\n').replace('\r', '\n')
        while '\n' in handle.stdout_buf:
            line, handle.stdout_buf = handle.stdout_buf.split('\n', 1)
            self._handle_line(handle, line)

    def _handle_line(self, handle, line):
        if not line.strip():
            return None
        row = self._row_by_save.get(handle.save_name)
        if line.startswith(EVENT_PREFIX):
            try:
                ev = json.loads(line[len(EVENT_PREFIX):])
            except ValueError:
                return None
            self._handle_event_dict(handle, ev)
        else:
            if row is not None:
                self._set_cell(row, 7, line.strip()[:120])

    def _handle_event_dict(self, handle, ev):
        row = self._row_by_save.get(handle.save_name)
        etype = ev.get('event')
        if etype == 'status':
            st = str(ev.get('status') or 'running')
            msg = str(ev.get('message') or st)
            if row is not None:
                self._set_status_cell(row, st, st.capitalize())
                self._set_cell(row, 7, msg)
        elif etype == 'account':
            handle.cc = ev.get('cc')
            if row is not None:
                self._render_cc_cell(row, handle)
        elif etype == 'stage_started':
            stage = ev.get('stage_id', '?')
            diff = ev.get('difficulty', '')
            if row is not None:
                self._set_status_cell(row, 'running', 'Farming')
                self._set_cell(row, 4, f'#{stage} {diff}'.strip())
        elif etype == 'stage_cleared':
            handle.cleared = int(ev.get('cleared', handle.cleared) or 0)
            handle.cc_gained = int(ev.get('cc_gained', handle.cc_gained) or 0)
            if row is not None:
                self._set_cell(row, 5, str(handle.cleared))
                self._render_cc_cell(row, handle)
                self._set_cell(row, 7, f"Cleared #{ev.get('stage_id')} (+{handle.cc_gained} CC)")
        elif etype == 'cc_delta':
            handle.cc_gained = int(ev.get('cc_gained', handle.cc_gained) or 0)
            if row is not None:
                self._render_cc_cell(row, handle)
        elif etype == 'log':
            lvl = str(ev.get('level') or 'info')
            msg = str(ev.get('message') or '')
            if row is not None and msg:
                self._set_cell(row, 7, msg[:120])
            if lvl in ('error', 'warning', 'success') or 'cleared in' in msg or 'command sent' in msg:
                self.log_message.emit(lvl, f'[{handle.save_name}] {msg}')
        elif etype == 'finished':
            handle.finished_seen = True
            handle.cleared = int(ev.get('cleared', handle.cleared) or 0)
            handle.cc_gained = int(ev.get('cc_gained', handle.cc_gained) or 0)
            if ev.get('cc') is not None:
                handle.cc = ev.get('cc')
            stopped = bool(ev.get('stopped'))
            success = bool(ev.get('success'))
            err = str(ev.get('error') or '')
            if row is not None:
                self._set_cell(row, 5, str(handle.cleared))
                self._render_cc_cell(row, handle)
                if stopped:
                    self._set_status_cell(row, 'stopped', 'Stopped')
                    self._set_cell(row, 7, f'Stopped cleanly ({handle.cleared} stage(s), +{handle.cc_gained} CC)')
                elif success:
                    self._set_status_cell(row, 'done', 'Done')
                    self._set_cell(row, 7, f'Completed ({handle.cleared} stage(s), +{handle.cc_gained} CC)')
                else:
                    self._set_status_cell(row, 'error', 'Error')
                    self._set_cell(row, 7, err or 'Failed — check activity log.')
            lvl = 'warning' if stopped else ('success' if success else 'error')
            summary_txt = f'[{handle.save_name}] Multi-Farm finished: {handle.cleared} stage(s), +{handle.cc_gained} CC'
            if err:
                summary_txt += f' ({err})'
            self.log_message.emit(lvl, summary_txt)

    def _on_worker_finished(self, save_name, exit_code, _exit_status):
        handle = self._workers.pop(save_name, None)
        if handle is not None:
            if handle.stdout_buf.strip():
                self._handle_line(handle, handle.stdout_buf)
                handle.stdout_buf = ''
            self._cleanup_stop_file(handle.stop_file)
            if not handle.finished_seen:
                row = self._row_by_save.get(save_name)
                if row is not None:
                    if exit_code == 0:
                        self._set_status_cell(row, 'done', 'Done')
                    else:
                        self._set_status_cell(row, 'error', f'Exited ({exit_code})')
        self._pump_queue()
        self._update_summary()

    def _on_worker_error(self, save_name, error):
        handle = self._workers.get(save_name)
        if handle is None:
            return None
        row = self._row_by_save.get(save_name)
        if row is not None:
            self._set_status_cell(row, 'error', 'Process error')
            self._set_cell(row, 7, f'Worker error: {error}')
        self.log_message.emit('error', f'[{save_name}] Worker process error: {error}')

    def _render_cc_cell(self, row, handle):
        if handle.cc is None:
            text = f'+{handle.cc_gained}' if handle.cc_gained else '—'
        else:
            base = format(int(handle.cc), ',').replace(',', ' ')
            text = f'{base} (+{handle.cc_gained})' if handle.cc_gained else base
        self._set_cell(row, 6, text)

    def _set_cell(self, row, col, text):
        item = self.table.item(row, col)
        if item is None:
            item = QTableWidgetItem(str(text))
            self.table.setItem(row, col, item)
        else:
            item.setText(str(text))

    def _set_status_cell(self, row, status_key, text):
        self._set_cell(row, 3, text)
        item = self.table.item(row, 3)
        if item is not None:
            item.setForeground(QColor(STATUS_COLORS.get(status_key, '#111318')))

    def _update_summary(self):
        running = len(self._workers)
        queued = len(self._queue)
        single_active = sorted(getattr(self, '_single_active_saves', set()) or set())
        self.stop_all_btn.setEnabled(running > 0 or queued > 0)
        if running or queued:
            self.summary_label.setText(
                f'Active workers: {running}  •  Queued: {queued}  •  Total accounts: {len(self._accounts)}'
            )
        elif single_active:
            mode_tag = ' (Co-Op/Raid)' if len(single_active) >= 2 else ''
            self.summary_label.setText(
                f'Active now{mode_tag}: {", ".join(single_active)}  •  Total accounts: {len(self._accounts)}'
            )
        else:
            self.summary_label.setText(
                f'{len(self._accounts)} saved account(s) ready. Select accounts and click Start Multi-Farm.'
            )

    @staticmethod
    def _cleanup_stop_file(path):
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
