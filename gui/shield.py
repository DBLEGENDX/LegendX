"""Runtime anti-debug and anti-inspection shield for compiled LegendX.exe."""

import ctypes
import os
import sys
import threading
import time


def _is_debugger_attached() -> bool:
    if sys.gettrace() is not None:
        return True
    if os.name == 'nt':
        try:
            k32 = ctypes.windll.kernel32
            if k32.IsDebuggerPresent():
                return True
            remote = ctypes.c_bool(False)
            if k32.CheckRemoteDebuggerPresent(k32.GetCurrentProcess(), ctypes.byref(remote)) and remote.value:
                return True
        except Exception:
            pass
    return False


def enforce_shield():
    """Active only in compiled/frozen builds so local dev debugging stays smooth."""
    is_compiled = bool(getattr(sys, 'frozen', False) or '__compiled__' in globals())
    if not is_compiled:
        return
    if _is_debugger_attached():
        os._exit(1)

    def _watchdog():
        while True:
            time.sleep(4.0)
            if _is_debugger_attached():
                os._exit(1)

    threading.Thread(target=_watchdog, daemon=True).start()
