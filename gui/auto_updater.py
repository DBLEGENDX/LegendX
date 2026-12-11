"""Automatic client self-updater for LegendX Hub (startup + live background polling).

Checks ``GET /api/client/version`` on the TLS-pinned LegendX VPS server. When a
newer build (different version OR different SHA-256 while frozen as LegendX.exe)
is published, downloads it, verifies SHA-256 integrity, and swaps/relaunches
``LegendX.exe`` cleanly even if the bot is already running.
"""

import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

CLIENT_VERSION = '2.0.5'


def _parse_ver(v: str) -> tuple:
    parts = []
    for chunk in str(v or '0').strip().lstrip('vV').split('.'):
        num = ''.join(ch for ch in chunk if ch.isdigit())
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _current_exe_sha256() -> str:
    if not getattr(sys, 'frozen', False):
        return ''
    try:
        exe = Path(sys.executable).resolve()
        h = hashlib.sha256()
        with exe.open('rb') as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ''


class ClientAutoUpdater(QObject):
    """Polls VPS for newer LegendX.exe builds and applies them atomically."""

    update_available = pyqtSignal(str, str, str)  # version, notes, staged_exe_path
    status_message = pyqtSignal(str)

    def __init__(self, license_client_module, poll_interval_ms: int = 300_000, parent=None):
        super().__init__(parent)
        self._lc = license_client_module
        self._busy = False
        self._local_sha = _current_exe_sha256()
        self._applied_sha = ''

        self._timer = QTimer(self)
        self._timer.setInterval(max(30_000, int(poll_interval_ms)))
        self._timer.timeout.connect(self.check_async)

    def start_polling(self):
        self.check_async()
        self._timer.start()

    def stop_polling(self):
        self._timer.stop()

    def check_async(self):
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self._check_worker, name='LegendXAutoUpdater', daemon=True).start()

    def _check_worker(self):
        try:
            cfg = self._lc.load_license_config()
            url = str(cfg.get('server_url') or self._lc._default_server_url()).rstrip('/')
            if not url:
                return
            sess = self._lc.create_pinned_session()
            resp = sess.get(f'{url}/api/client/version', timeout=12)
            if resp.status_code != 200:
                return
            info = resp.json()
            if not isinstance(info, dict) or not info.get('available'):
                return

            remote_ver = str(info.get('version') or '1.0.0').strip()
            remote_sha = str(info.get('sha256') or '').strip().lower()
            notes = str(info.get('notes') or 'New LegendX Hub update').strip()
            if not remote_sha or remote_sha == self._applied_sha:
                return

            # NEVER downgrade a newer client to an older build still sitting on the VPS!
            r_ver = _parse_ver(remote_ver)
            l_ver = _parse_ver(CLIENT_VERSION)
            if r_ver < l_ver:
                return
            ver_newer = r_ver > l_ver
            hash_differs = (r_ver == l_ver) and bool(self._local_sha) and (remote_sha != self._local_sha.lower())
            if not (ver_newer or hash_differs):
                return

            self.status_message.emit(f'Downloading LegendX v{remote_ver} update in background…')
            dl = sess.get(f'{url}/api/client/download', stream=True, timeout=120)
            if dl.status_code != 200:
                return

            stage_dir = Path(tempfile.gettempdir()) / 'LegendXHubUpdate'
            stage_dir.mkdir(parents=True, exist_ok=True)
            staged_exe = stage_dir / f'LegendX_{remote_ver}_{remote_sha[:8]}.exe'
            h = hashlib.sha256()
            with staged_exe.open('wb') as out:
                for chunk in dl.iter_content(chunk_size=256 * 1024):
                    if chunk:
                        out.write(chunk)
                        h.update(chunk)

            if h.hexdigest().lower() != remote_sha:
                try:
                    staged_exe.unlink(missing_ok=True)
                except OSError:
                    pass
                self.status_message.emit('Update download checksum mismatch; will retry later.')
                return

            self._applied_sha = remote_sha
            self.update_available.emit(remote_ver, notes, str(staged_exe))
        except Exception:
            pass
        finally:
            self._busy = False

    @staticmethod
    def apply_staged_update_and_restart(staged_exe_path: str) -> bool:
        """Swap current LegendX.exe with staged_exe_path via a self-deleting .bat and relaunch."""
        staged = Path(staged_exe_path)
        if not staged.is_file():
            return False
        if not getattr(sys, 'frozen', False):
            # Running from source Python during dev — don't overwrite python.exe!
            return False

        target = Path(sys.executable).resolve()
        pid = os.getpid()
        bat_path = Path(tempfile.gettempdir()) / f'legendx_swap_{pid}.bat'
        bat_script = f"""@echo off
setlocal
:waitloop
tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL
if "%ERRORLEVEL%"=="0" (
    timeout /t 1 /nobreak >NUL
    goto waitloop
)
timeout /t 1 /nobreak >NUL
copy /Y "{staged}" "{target}" >NUL
if "%ERRORLEVEL%"=="0" (
    del /F /Q "{staged}" >NUL 2>&1
)
start "" "{target}"
del /F /Q "%~f0" >NUL 2>&1
"""
        bat_path.write_text(bat_script, encoding='utf-8')
        creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'DETACHED_PROCESS', 0)
        subprocess.Popen(
            ['cmd.exe', '/c', str(bat_path)],
            creationflags=creationflags,
            close_fds=True,
        )
        return True
