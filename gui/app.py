from datetime import datetime
import os
import sys
import traceback
from PyQt6.QtCore import QCoreApplication, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication
QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

try:
    from PyQt6 import QtWebEngineWidgets as _qt_webengine_bootstrap
except ImportError:
    _qt_webengine_bootstrap = None
from . controller import BotController
from . main_window import MainWindow
from . theme import apply_theme
from . resources import icon


def _install_exception_hook():
    """Log unexpected GUI exceptions instead of letting PyQt abort the process.

    Since PyQt 5.5 an exception escaping a slot calls qFatal() when the default
    hook is active, which closes the bot without any message.
    """
    def hook(exc_type, exc_value, exc_traceback):
        text = ''.join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        try:
            sys.__stderr__.write(text)
        except Exception:
            pass
        try:
            os.makedirs('logs', exist_ok=True)
            path = os.path.join('logs', 'dbl-{}.log'.format(datetime.now().strftime('%Y-%m-%d')))
            with open(path, 'a', encoding='utf-8') as stream:
                stream.write('[{}] [CRASH] {}\n'.format(datetime.now().strftime('%H:%M:%S'), text))
        except OSError:
            pass

    sys.excepthook = hook


def create_qt_application(argv=None):
    if QApplication.instance() is None:
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = (QApplication.instance() or QApplication(list((argv or sys.argv))))
    app.setApplicationName('LegendX')
    app.setOrganizationName('LegendX')
    app.setWindowIcon(icon('app'))
    app.setFont(QFont('Segoe UI', 10))
    apply_theme(app)
    return app


def create_application(argv=None, controller=None):
    app = create_qt_application(argv)
    controller = (controller or BotController())
    window = MainWindow(controller)
    app._dbl_controller = controller
    app._dbl_main_window = window
    return (app, window)


def _apply_license_footer(window, license_info):
    rem = (license_info or {}).get('remaining_text')
    email = (license_info or {}).get('email')
    if rem and hasattr(window, 'version_label'):
        label = f'{email} • {rem} left' if email else f'License: {rem} left'
        window.version_label.setText(label)


def run(argv=None):
    os.environ.setdefault('QT_AUTO_SCREEN_SCALE_FACTOR', '1')
    _install_exception_hook()
    app = create_qt_application(argv)
    from utils import license_client
    from . license_dialog import ensure_licensed
    license_info = ensure_licensed(app)
    if license_info is None:
        return 0
    controller = BotController()
    window = MainWindow(controller)
    app._dbl_controller = controller
    app._dbl_main_window = window
    _apply_license_footer(window, license_info)

    def handle_logout():
        license_client.clear_session()
        window.hide()
        new_info = ensure_licensed(app, force_prompt=True, default_tab=1)
        if new_info is None:
            window.close()
            app.quit()
            return
        _apply_license_footer(window, new_info)
        window.show()
        window.raise_()
        window.activateWindow()

    window.license_logout_requested.connect(handle_logout)
    window.show()
    return app.exec()
