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

CLIENT_VERSION = '2.0.10'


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
        self._cleanup_old_backup()

    @staticmethod
    def _cleanup_old_backup():
        """Clean up leftover .old backup from a previous Booster-style self-update."""
        try:
            exe = _current_exe_path()
            if exe is not None and sys.platform == 'win32':
                old_bak = Path(str(exe) + '.old')
                if old_bak.is_file():
                    old_bak.unlink(missing_ok=True)
        except Exception:
            pass

    def start_polling(self):
        # Give UI 2.5s to finish splash/intro (just like Booster), then check immediately + poll
        QTimer.singleShot(2500, self.check_async)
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

            # If the running LegendX.exe already has the exact same SHA-256 as the published build,
            # we are 100% up-to-date — never re-download or loop!
            if (
                plat == 'windows'
                and len(remote_sha) == 64
                and bool(self._local_sha)
                and (remote_sha == self._local_sha.lower())
            ):
                return

            # Booster-style cryptographic SHA-256 check on Windows:
            # If the VPS publishes a 64-char SHA-256 that differs from the running LegendX.exe,
            # ALWAYS update (never stuck on version-string mismatches!).
            r_ver = _parse_ver(remote_ver)
            l_ver = _parse_ver(CLIENT_VERSION)
            ver_newer = r_ver > l_ver
            hash_differs = (
                plat == 'windows'
                and len(remote_sha) == 64
                and bool(self._local_sha)
                and (remote_sha != self._local_sha.lower())
            )
            if not (hash_differs or ver_newer):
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

        # Bulletproof atomic Windows swap:
        # - Uses `ping -n 2 127.0.0.1 >NUL` instead of `timeout /t 1` (timeout exits in 0.001s
        #   under DETACHED_PROCESS / redirected stdin!).
        # - Step 1: Wait until our PID exits.
        # - Step 2: Rename running target -> target.old (retry until target is gone).
        # - Step 3: Move (or cross-drive copy) staged -> target, rollback .old on failure.
        # - Step 4: Launch the new LegendX.exe cleanly.
        old_path = str(target) + '.old'
        bat_path = Path(tempfile.gettempdir()) / f'legendx_apply_update_{pid}.cmd'
        bat_script = f"""@echo off
setlocal EnableDelayedExpansion
set _MEIPASS2=
set _PYI_ARCHIVE_FILE=
set _PYI_APPLICATION_HOME_DIR=
set _PYI_PARENT_PROCESS_LEVEL=
set _PYI_SPLASH_IPC=
set _PYI_MOUNT_POINT=
set NUITKA_ONEFILE_PARENT=
set NUITKA_ONEFILE_BINARY=
set /a w=0
:waitloop
tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL
if !ERRORLEVEL!==0 (
  set /a w+=1
  if !w! LSS 30 (
    ping -n 2 127.0.0.1 >NUL
    goto waitloop
  )
)
ping -n 2 127.0.0.1 >NUL
if exist "{old_path}" del /f /q "{old_path}" >NUL 2>&1
set /a tries=0
:moveloop
move /y "{target}" "{old_path}" >NUL 2>&1
if not exist "{target}" goto copynew
set /a tries+=1
if !tries! LSS 20 (
  ping -n 2 127.0.0.1 >NUL
  goto moveloop
)
:copynew
move /y "{staged}" "{target}" >NUL 2>&1
if not exist "{target}" (
  copy /y "{staged}" "{target}" >NUL 2>&1
  if exist "{target}" del /f /q "{staged}" >NUL 2>&1
)
if not exist "{target}" (
  if exist "{old_path}" move /y "{old_path}" "{target}" >NUL 2>&1
)
ping -n 2 127.0.0.1 >NUL
start "" "{target}"
del /f /q "%~f0" >NUL 2>&1
"""
        bat_path.write_text(bat_script, encoding='utf-8')
        # Strip ALL PyInstaller 6.x (_PYI_*, _MEI*) & Nuitka env vars + _MEIPASS from PATH
        # so the restarted one-file LegendX.exe extracts cleanly instead of looking in the deleted _MEI folder!
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.upper().startswith(('_PYI_', '_MEI', 'NUITKA_'))
        }
        meipass = getattr(sys, '_MEIPASS', '')
        if meipass:
            meipass_norm = os.path.normcase(os.path.normpath(meipass))
            for pk in ('PATH', 'Path'):
                if pk in clean_env:
                    parts = [
                        p for p in clean_env[pk].split(os.pathsep)
                        if p and not os.path.normcase(os.path.normpath(p)).startswith(meipass_norm)
                    ]
                    clean_env[pk] = os.pathsep.join(parts)
        creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.Popen(
            ['cmd.exe', '/c', str(bat_path)],
            env=clean_env,
            creationflags=creationflags,
            close_fds=True,
        )
        return True
