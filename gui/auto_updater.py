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

CLIENT_VERSION = '2.0.4'


def _parse_ver(v: str) -> tuple:
    parts = []
    for chunk in str(v or '0').strip().lstrip('vV').split('.'):
        num = ''.join(ch for ch in chunk if ch.isdigit())
        parts.append(int(num) if num else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _current_exe_path() -> Path | None:
    """Return the path of the running frozen executable (resolving Nuitka onefile binary)."""
    if not getattr(sys, 'frozen', False):
        return None
    if sys.platform == 'win32':
        onefile_bin = str(os.environ.get('NUITKA_ONEFILE_BINARY') or '').strip()
        if onefile_bin:
            cand = Path(onefile_bin)
            if cand.is_file():
                return cand.resolve()
        if sys.argv and sys.argv[0]:
            cand = Path(sys.argv[0]).resolve()
            if cand.is_file() and cand.suffix.lower() == '.exe':
                return cand
    return Path(sys.executable).resolve()


def _current_exe_sha256() -> str:
    exe = _current_exe_path()
    if exe is None:
        return ''
    try:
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
            if sys.platform == 'win32':
                plat = 'windows'
                ext = '.exe'
            elif sys.platform == 'darwin':
                plat = 'macos'
                ext = '.dmg'
            else:
                return
            cfg = self._lc.load_license_config()
            url = str(cfg.get('server_url') or self._lc._default_server_url()).rstrip('/')
            info = None
            dl_url = ''
            use_pinned = True

            if url:
                try:
                    sess = self._lc.create_pinned_session()
                    resp = sess.get(f'{url}/api/client/version?platform={plat}', timeout=12)
                    if resp.status_code == 200:
                        cand = resp.json()
                        if isinstance(cand, dict) and cand.get('available'):
                            info = cand
                            dl_url = f'{url}/api/client/download?platform={plat}'
                except Exception:
                    pass

            # Fallback to official GitHub Releases latest if server has no newer build uploaded
            gh_asset = 'LegendX.exe' if plat == 'windows' else 'LegendX-macOS.dmg'
            try:
                import requests as _req
                gh_resp = _req.get(
                    'https://api.github.com/repos/DBLEGENDX/LegendX/releases/latest',
                    headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'LegendX-Updater'},
                    timeout=10,
                )
                if gh_resp.status_code == 200:
                    gh = gh_resp.json() or {}
                    gh_tag = str(gh.get('tag_name') or '').strip().lstrip('vV')
                    cur_best_ver = _parse_ver((info or {}).get('version') or '0.0.0')
                    if gh_tag and _parse_ver(gh_tag) > cur_best_ver:
                        for asset in gh.get('assets') or []:
                            if str(asset.get('name') or '').lower() == gh_asset.lower():
                                info = {
                                    'available': True,
                                    'version': gh_tag,
                                    'sha256': '',
                                    'notes': str(gh.get('name') or f'LegendX v{gh_tag}').strip(),
                                }
                                dl_url = str(asset.get('browser_download_url') or '')
                                use_pinned = False
                                break
            except Exception:
                pass

            if not isinstance(info, dict) or not info.get('available') or not dl_url:
                return

            remote_ver = str(info.get('version') or '1.0.0').strip()
            remote_sha = str(info.get('sha256') or '').strip().lower()
            notes = str(info.get('notes') or 'New LegendX Hub update').strip()
            dedup_key = remote_sha or f'ver:{remote_ver}'
            if dedup_key == self._applied_sha:
                return

            # NEVER downgrade a newer client to an older build
            r_ver = _parse_ver(remote_ver)
            l_ver = _parse_ver(CLIENT_VERSION)
            if r_ver < l_ver:
                return
            ver_newer = r_ver > l_ver
            # Only compare binary SHA-256 on Windows (on macOS remote_sha is the .dmg archive hash)
            hash_differs = (
                plat == 'windows'
                and (r_ver == l_ver)
                and bool(remote_sha)
                and bool(self._local_sha)
                and (remote_sha != self._local_sha.lower())
            )
            if not (ver_newer or hash_differs):
                return

            self.status_message.emit(f'Downloading LegendX v{remote_ver} update in background…')
            if use_pinned:
                dl_sess = self._lc.create_pinned_session()
                dl = dl_sess.get(dl_url, stream=True, timeout=180)
            else:
                import requests as _req
                dl = _req.get(dl_url, stream=True, timeout=180, allow_redirects=True)
            if dl.status_code != 200:
                return

            stage_dir = Path(tempfile.gettempdir()) / 'LegendXHubUpdate'
            stage_dir.mkdir(parents=True, exist_ok=True)
            tag_short = (remote_sha[:8] if remote_sha else 'gh')
            staged_file = stage_dir / f'LegendX_{remote_ver}_{tag_short}{ext}'
            h = hashlib.sha256()
            with staged_file.open('wb') as out:
                for chunk in dl.iter_content(chunk_size=256 * 1024):
                    if chunk:
                        out.write(chunk)
                        h.update(chunk)

            if remote_sha and h.hexdigest().lower() != remote_sha:
                try:
                    staged_file.unlink(missing_ok=True)
                except OSError:
                    pass
                self.status_message.emit('Update download checksum mismatch; will retry later.')
                return

            self._applied_sha = dedup_key
            self.update_available.emit(remote_ver, notes, str(staged_file))
        except Exception:
            pass
        finally:
            self._busy = False

    @staticmethod
    def apply_staged_update_and_restart(staged_exe_path: str) -> bool:
        """Swap current client with staged update (.exe on Windows, .dmg -> .app on macOS) and relaunch."""
        staged = Path(staged_exe_path)
        if not staged.is_file():
            return False
        if not getattr(sys, 'frozen', False):
            # Running from source Python during dev — don't overwrite python!
            return False

        target = _current_exe_path()
        if target is None:
            return False
        pid = os.getpid()

        if sys.platform == 'darwin':
            app_bundle = next((p for p in target.parents if p.suffix == '.app'), None)
            if not app_bundle or not app_bundle.is_dir():
                return False
            sh_path = Path(tempfile.gettempdir()) / f'legendx_swap_{pid}.sh'
            sh_script = f"""#!/bin/sh
PID={pid}
DMG="{staged}"
APP="{app_bundle}"
i=0
while kill -0 "$PID" 2>/dev/null && [ "$i" -lt 60 ]; do
  sleep 0.5
  i=$((i + 1))
done
sleep 0.5
MNT="$(mktemp -d /tmp/legendx_upd_XXXXXX)"
if hdiutil attach "$DMG" -nobrowse -readonly -mountpoint "$MNT" >/dev/null 2>&1; then
  SRC_APP="$(find "$MNT" -maxdepth 2 -name '*.app' -type d | head -n 1)"
  if [ -n "$SRC_APP" ] && [ -d "$SRC_APP" ]; then
    rm -rf "$APP"
    ditto "$SRC_APP" "$APP"
    xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
  fi
  hdiutil detach "$MNT" -force >/dev/null 2>&1 || true
fi
rmdir "$MNT" 2>/dev/null || true
rm -f "$DMG"
open -n "$APP"
rm -f "$0"
"""
            sh_path.write_text(sh_script, encoding='utf-8', newline='\n')
            os.chmod(sh_path, 0o755)
            subprocess.Popen(
                ['/bin/sh', str(sh_path)],
                start_new_session=True,
                close_fds=True,
            )
            return True

        if sys.platform != 'win32':
            return False

        parent_pid = str(os.environ.get('NUITKA_ONEFILE_PARENT') or '').strip()
        if not parent_pid and getattr(sys, '_MEIPASS', None):
            try:
                ppid = os.getppid()
                if ppid and ppid != pid:
                    parent_pid = str(ppid)
            except Exception:
                pass
        wait_parent_block = ''
        if parent_pid.isdigit() and int(parent_pid) != pid:
            wait_parent_block = f""":waitparent
tasklist /FI "PID eq {parent_pid}" 2>NUL | find /I "{parent_pid}" >NUL
if not errorlevel 1 (
    timeout /t 1 /nobreak >NUL
    goto waitparent
)
"""

        bat_path = Path(tempfile.gettempdir()) / f'legendx_swap_{pid}.bat'
        bat_script = f"""@echo off
setlocal
set _MEIPASS2=
set NUITKA_ONEFILE_PARENT=
set NUITKA_ONEFILE_BINARY=
:waitloop
tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL
if not errorlevel 1 (
    timeout /t 1 /nobreak >NUL
    goto waitloop
)
{wait_parent_block}timeout /t 1 /nobreak >NUL
set /a tries=0
:copyloop
copy /Y "{staged}" "{target}" >NUL 2>&1
if not errorlevel 1 (
    del /F /Q "{staged}" >NUL 2>&1
    goto launch
)
set /a tries+=1
if %tries% LSS 20 (
    timeout /t 1 /nobreak >NUL
    goto copyloop
)
:launch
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
