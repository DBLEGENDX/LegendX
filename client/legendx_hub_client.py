"""LegendX Hub — Single Frameless Unified Thin Windows Client (Legends + Dokkan).

Architecture:
- ZERO game engine code (no engine_dbl / no engine_dokkan) on the buyer's PC.
- TLS 1.2/1.3 certificate-pinned connection to the LegendX VPS Cloud Server.
- AES-256-GCM encrypted local settings vault.
- Netflix-style cinematic LegendX startup intro + theatrical sound.
- ONE single frameless window: ultra-minimal CC/DS Game Picker -> Full Cockpit.
- Automatic live client self-updater (checks on startup + every 5 min while running).
"""

from pathlib import Path
import sys
import traceback

# Ensure client\ (for thin utils.license_client) and hub root (for gui.*) are on sys.path
_THIS_DIR = Path(__file__).resolve().parent
_HUB_ROOT = _THIS_DIR.parent
for _p in (str(_THIS_DIR), str(_HUB_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PyQt6.QtCore import QEventLoop
from PyQt6.QtWidgets import QApplication, QMessageBox

from utils import license_client
from gui.auto_updater import CLIENT_VERSION, ClientAutoUpdater
from gui.cloud_controller import CloudController
from gui.license_dialog import ensure_licensed
from gui.main_window import MainWindow
from gui.resources import icon
from gui.splash_intro import LegendXSplashIntro
from gui.subscription_dialog import SubscriptionInfoDialog
from gui.theme import apply_theme


def _anti_tamper_guard():
    """Refuse to run compiled LegendX.exe under an attached debugger or env hijack."""
    if not (getattr(sys, 'frozen', False) or '__compiled__' in globals()):
        return
    import os
    for bad_env in ('PYTHONINSPECT', 'PYTHONSTARTUP', 'SSLKEYLOGFILE'):
        if os.environ.get(bad_env):
            os.environ.pop(bad_env, None)
    if sys.platform == 'win32':
        try:
            import ctypes
            if ctypes.windll.kernel32.IsDebuggerPresent():
                raise SystemExit(1)
        except SystemExit:
            raise
        except Exception:
            pass


def main():
    _anti_tamper_guard()
    app = QApplication(sys.argv)
    app.setApplicationName('LegendX')
    app.setOrganizationName('LegendX')
    app.setWindowIcon(icon('app'))
    apply_theme(app)

    # Keep QApplication alive between Splash -> Login -> Single Frameless MainWindow
    app.setQuitOnLastWindowClosed(False)

    try:
        # Start license validation in background while splash intro plays (~1.5s saved on startup!)
        import threading
        _pre_lic = {}
        _pre_lic_done = threading.Event()

        def _bg_validate():
            try:
                cfg = license_client.load_license_config()
                if not cfg.get('enabled', True):
                    _pre_lic['res'] = {'ok': True, 'license': {'status': 'bypassed', 'remaining_text': 'Unlimited'}}
                elif license_client.load_saved_session().get('token'):
                    _pre_lic['res'] = license_client.validate_saved_session()
            except Exception:
                pass
            finally:
                _pre_lic_done.set()

        threading.Thread(target=_bg_validate, name='LegendXPreAuth', daemon=True).start()

        # 1. Pure-White Minimal LegendX Splash synced to intro.mp3 exact duration
        splash = LegendXSplashIntro(play_audio=True)
        loop = QEventLoop()
        splash.finished.connect(loop.quit)
        splash.start()
        loop.exec()

        # 2. Live Auto-Updater (checks immediately + every 5 minutes even while running)
        updater = ClientAutoUpdater(license_client, poll_interval_ms=300_000)
        _active_refs = {'window': None, 'controller': None}

        def _on_update_ready(new_ver: str, notes: str, staged_path: str):
            if getattr(sys, 'frozen', False):
                parent_win = _active_refs.get('window')
                QMessageBox.information(
                    parent_win,
                    f'LegendX — Updating to v{new_ver}',
                    f'A new LegendX update (v{new_ver}) has been verified and downloaded!\n\n'
                    f'{notes}\n\n'
                    f'LegendX will now restart automatically.',
                )
                ctrl = _active_refs.get('controller')
                if ctrl is not None:
                    try:
                        ctrl.shutdown()
                    except Exception:
                        pass
                updater.stop_polling()
                if ClientAutoUpdater.apply_staged_update_and_restart(staged_path):
                    app.setQuitOnLastWindowClosed(False)
                    if parent_win is not None:
                        parent_win.close()
                    app.quit()
                    if sys.platform == 'win32':
                        import os as _os
                        _os._exit(0)

        updater.update_available.connect(_on_update_ready)
        updater.start_polling()

        # 3. TLS-Pinned License Login Gate (reuse parallel pre-validation if ready & valid)
        _pre_lic_done.wait(timeout=4.0)
        pre = _pre_lic.get('res') or {}
        license_info = (pre.get('license') or {}) if pre.get('ok') else ensure_licensed(app)
        if not license_info:
            updater.stop_polling()
            return 0

        # 4. ONE Single Frameless Window starting on the Ultra-Minimal CC / DS Picker
        controller = CloudController(game='dbl')
        window = MainWindow(controller)
        _active_refs['controller'] = controller
        _active_refs['window'] = window
        window.show_game_hub()

        if hasattr(window, 'version_label'):
            window.version_label.setText(f'LegendX v{CLIENT_VERSION}\nTLS Encrypted Cloud')

        def _on_logout():
            try:
                controller.unload_account(game='all', blocking=True)
            except Exception:
                pass
            license_client.clear_session()
            app.setQuitOnLastWindowClosed(False)
            window.hide()
            new_lic = ensure_licensed(app, force_prompt=True, default_tab=1)
            if not new_lic:
                controller.shutdown()
                updater.stop_polling()
                app.quit()
                return
            license_info.clear()
            license_info.update(new_lic or {})
            controller.reset_session()
            window.show_game_hub()
            window.show()
            window.raise_()
            window.activateWindow()
            app.setQuitOnLastWindowClosed(True)

        def _on_subscription_info():
            # Refresh live license + shared quota from VPS before displaying
            fresh = license_client.validate_saved_session()
            if fresh.get('ok') and isinstance(fresh.get('license'), dict):
                license_info.clear()
                license_info.update(fresh['license'])
            quota = controller.fetch_shared_quota()
            dlg = SubscriptionInfoDialog(license_info=license_info, quota_info=quota, parent=window)
            want_upgrade = {'flag': False}
            dlg.upgrade_requested.connect(lambda: want_upgrade.__setitem__('flag', True))
            dlg.exec()
            if want_upgrade['flag']:
                # Open Activation tab so user can activate an upgraded/renewed key immediately
                new_lic = ensure_licensed(app, force_prompt=True, default_tab=0)
                if new_lic:
                    license_info.clear()
                    license_info.update(new_lic)
                    controller.reset_session()

        window.switch_game_requested.connect(window.show_game_hub)
        window.subscription_info_requested.connect(_on_subscription_info)
        window.license_logout_requested.connect(_on_logout)
        app.setQuitOnLastWindowClosed(True)
        window.show()
        window.raise_()
        window.activateWindow()

        exit_code = app.exec()
        updater.stop_polling()
        controller.shutdown()
        return exit_code
    except Exception as exc:
        QMessageBox.critical(
            None,
            'LegendX — Startup Error',
            f'LegendX encountered an unexpected error:\n\n{exc}\n\n{traceback.format_exc()[-600:]}',
        )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
