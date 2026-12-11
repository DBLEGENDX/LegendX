from PyQt6.QtCore import QObject, QThread, pyqtSignal
from . session_worker import SessionWorker

class BotController(QObject):
    ready = pyqtSignal()
    busy_changed = pyqtSignal(bool)
    action_started = pyqtSignal(str)
    action_finished = pyqtSignal(str, object)
    action_failed = pyqtSignal(str, str)
    log_message = pyqtSignal(str, str)
    backend_event = pyqtSignal(object)
    def __init__(self, farm_factory=None, parent=None):
        super().__init__(parent)
        self.thread = QThread(self)
        self.thread.setObjectName('DBLSessionThread')
        self.worker = SessionWorker(farm_factory=farm_factory)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.initialize)
        self.worker.ready.connect(self.ready)
        self.worker.busy_changed.connect(self.busy_changed)
        self.worker.action_started.connect(self.action_started)
        self.worker.action_finished.connect(self.action_finished)
        self.worker.action_failed.connect(self.action_failed)
        self.worker.log_message.connect(self.log_message)
        self.worker.backend_event.connect(self.backend_event)
        self.thread.start()

    def submit(self, action, payload=None):
        self.worker.submit(action, payload)

    def stop_farm(self):
        self.worker.request_stop()

    def shutdown(self, wait_ms=15000):
        if not self.thread.isRunning():
            return None
        self.worker.request_stop()
        self.worker.force_close_connection()
        self.thread.quit()
        self.thread.wait(wait_ms)

