"""Zero-dependency Discord Rich Presence IPC client for LegendX Hub.

Connects to the local Discord desktop client via standard Discord IPC v1:
- Windows: ``\\\\.\\pipe\\discord-ipc-0..9``
- macOS / Linux: ``$TMPDIR/discord-ipc-0..9`` (and XDG/Flatpak/Snap sockets)

Displays:
- App title: configured in Discord Developer Portal (``LegendX: Db Legends & Dokkan Farm Bot``)
- Large image: ``https://legendx.site/assets/logo.png`` (app icon hosted on legendx.site)
- Button: ``Visit LegendX.site`` -> ``https://legendx.site``
- Live activity details & elapsed timer (Hub / Dragon Ball Legends / DBZ Dokkan Battle / Active Farm)

The Discord Application ID (``discord_rpc_client_id``) is fetched automatically
from ``GET /api/client/version`` (configured on the VPS in ``server_config.json``)
so no client rebuild is needed to enable or change it.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
import time
import uuid

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2

DEFAULT_DISCORD_CLIENT_ID = '1580825431861629000'
SITE_URL = 'https://legendx.site'
DISCORD_INVITE_URL = 'https://discord.gg/JTdmWxTU9P'
LOGO_IMAGE_URL = 'https://legendx.site/assets/logo.png'
APP_DISPLAY_NAME = 'LegendX: Db Legends & Dokkan Farm Bot'


def encode_ipc_frame(opcode: int, payload: dict) -> bytes:
    """Encode a Discord IPC v1 binary packet (little-endian opcode + length + UTF-8 JSON)."""
    body = json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return struct.pack('<II', int(opcode), len(body)) + body


def build_set_activity_payload(
    details: str,
    state: str,
    start_ts: int,
    large_image: str = LOGO_IMAGE_URL,
    large_text: str = APP_DISPLAY_NAME,
    site_url: str = SITE_URL,
    discord_url: str = DISCORD_INVITE_URL,
    pid: int | None = None,
) -> dict:
    """Build a Discord IPC SET_ACTIVITY JSON frame with clickable URLs & buttons."""
    url_clean = str(site_url or SITE_URL)
    buttons = [{'label': 'Visit LegendX.site', 'url': url_clean}]
    if discord_url:
        buttons.append({'label': 'Join LegendX Discord', 'url': str(discord_url)})
    activity: dict = {
        'details': str(details or APP_DISPLAY_NAME)[:128],
        'details_url': url_clean,
        'state': str(state or 'Db Legends & Dokkan Farm Bot • legendx.site')[:128],
        'state_url': url_clean,
        'timestamps': {'start': int(start_ts)},
        'assets': {
            'large_image': str(large_image or LOGO_IMAGE_URL),
            'large_text': str(large_text or APP_DISPLAY_NAME)[:128],
            'large_url': url_clean,
        },
        'buttons': buttons,
        'instance': False,
    }
    return {
        'cmd': 'SET_ACTIVITY',
        'args': {
            'pid': int(pid if pid is not None else os.getpid()),
            'activity': activity,
        },
        'nonce': str(uuid.uuid4()),
    }


class _IPCTransport:
    """Minimal blocking IPC socket/pipe transport with non-hanging reads."""

    def __init__(self):
        self._sock = None
        self._pipe = None

    @property
    def connected(self) -> bool:
        return self._sock is not None or self._pipe is not None

    def connect(self) -> bool:
        self.close()
        if sys.platform == 'win32':
            for idx in range(10):
                pipe_path = rf'\\.\pipe\discord-ipc-{idx}'
                try:
                    fh = open(pipe_path, 'r+b', buffering=0)
                    self._pipe = fh
                    return True
                except OSError:
                    continue
            return False

        # macOS / Linux Unix domain sockets
        roots = []
        for env_key in ('XDG_RUNTIME_DIR', 'TMPDIR', 'TMP', 'TEMP'):
            val = os.environ.get(env_key)
            if val and val not in roots:
                roots.append(val)
        if '/tmp' not in roots:
            roots.append('/tmp')
        candidates = []
        for base in roots:
            base = base.rstrip('/')
            for sub in ('', '/app/com.discordapp.Discord', '/snap.discord'):
                for idx in range(10):
                    candidates.append(f'{base}{sub}/discord-ipc-{idx}')
        for path in candidates:
            if not os.path.exists(path):
                continue
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.settimeout(3.0)
                sock.connect(path)
                self._sock = sock
                return True
            except OSError:
                try:
                    sock.close()
                except OSError:
                    pass
        return False

    def send_frame(self, opcode: int, payload: dict) -> None:
        raw = encode_ipc_frame(opcode, payload)
        if self._pipe is not None:
            self._pipe.write(raw)
            self._pipe.flush()
            return
        if self._sock is not None:
            self._sock.sendall(raw)
            return
        raise OSError('Discord IPC not connected')

    def _win_bytes_available(self) -> int:
        if self._pipe is None or sys.platform != 'win32':
            return 0
        try:
            import ctypes
            import msvcrt
            handle = msvcrt.get_osfhandle(self._pipe.fileno())
            avail = ctypes.c_ulong(0)
            ok = ctypes.windll.kernel32.PeekNamedPipe(
                ctypes.c_void_p(handle), None, 0, None, ctypes.byref(avail), None
            )
            if not ok:
                return -1
            return int(avail.value)
        except Exception:
            return 0

    def recv_frame(self, timeout: float = 2.5) -> tuple[int, dict] | None:
        if self._pipe is not None:
            deadline = time.monotonic() + max(0.2, float(timeout))
            while time.monotonic() < deadline:
                avail = self._win_bytes_available()
                if avail < 0:
                    raise OSError('Discord IPC pipe closed')
                if avail >= 8:
                    break
                time.sleep(0.05)
            else:
                return None
            hdr = self._pipe.read(8)
            if not hdr or len(hdr) < 8:
                raise OSError('Discord IPC short header')
            op, length = struct.unpack('<II', hdr)
            if length <= 0 or length > 262144:
                return (op, {})
            body = b''
            while len(body) < length and time.monotonic() < deadline + 1.0:
                chunk = self._pipe.read(length - len(body))
                if not chunk:
                    break
                body += chunk
            try:
                return (op, json.loads(body.decode('utf-8', errors='replace')))
            except Exception:
                return (op, {})

        if self._sock is not None:
            self._sock.settimeout(max(0.2, float(timeout)))
            hdr = b''
            while len(hdr) < 8:
                chunk = self._sock.recv(8 - len(hdr))
                if not chunk:
                    raise OSError('Discord IPC socket closed')
                hdr += chunk
            op, length = struct.unpack('<II', hdr)
            if length <= 0 or length > 262144:
                return (op, {})
            body = b''
            while len(body) < length:
                chunk = self._sock.recv(length - len(body))
                if not chunk:
                    break
                body += chunk
            try:
                return (op, json.loads(body.decode('utf-8', errors='replace')))
            except Exception:
                return (op, {})
        return None

    def close(self) -> None:
        if self._pipe is not None:
            try:
                self._pipe.close()
            except OSError:
                pass
            self._pipe = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


class DiscordRPCClient:
    """Thread-safe Discord Rich Presence manager with graceful offline fallback."""

    def __init__(self, client_id: str = ''):
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._client_id = str(
            client_id
            or os.environ.get('LEGENDX_DISCORD_CLIENT_ID')
            or DEFAULT_DISCORD_CLIENT_ID
        ).strip()
        self._start_ts = int(time.time())
        self._details = 'LegendX Hub'
        self._state = 'Db Legends & Dokkan Farm Bot'
        self._dirty = True
        self._transport = _IPCTransport()
        self._thread: threading.Thread | None = None

    @property
    def client_id(self) -> str:
        with self._lock:
            return self._client_id

    def set_client_id(self, client_id: str) -> None:
        cid = str(client_id or '').strip()
        if not cid or not cid.isdigit():
            return
        with self._lock:
            if cid != self._client_id:
                self._client_id = cid
                self._dirty = True
        self._wake.set()

    def update(self, details: str = '', state: str = '') -> None:
        with self._lock:
            if details:
                self._details = str(details).strip()
            if state:
                self._state = str(state).strip()
            self._dirty = True
        self._wake.set()

    def start_async(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name='LegendXDiscordRPC', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        try:
            if self._transport.connected:
                try:
                    self._transport.send_frame(OP_CLOSE, {})
                except Exception:
                    pass
                self._transport.close()
        except Exception:
            pass

    def _fetch_server_client_id(self) -> str:
        """Pull ``discord_rpc_client_id`` dynamically from /api/client/version."""
        try:
            from utils import license_client
            cfg = license_client.load_license_config()
            base = str(cfg.get('server_url') or license_client._default_server_url()).rstrip('/')
            if not base:
                return ''
            sess = license_client.create_pinned_session()
            resp = sess.get(f'{base}/api/client/version?platform=windows', timeout=8)
            if resp.status_code == 200:
                data = resp.json() or {}
                cid = str(data.get('discord_rpc_client_id') or '').strip()
                if cid and cid.isdigit():
                    return cid
        except Exception:
            pass
        return ''

    def _ensure_connected(self, cid: str) -> bool:
        if self._transport.connected:
            return True
        if not self._transport.connect():
            return False
        try:
            self._transport.send_frame(OP_HANDSHAKE, {'v': 1, 'client_id': cid})
            reply = self._transport.recv_frame(timeout=3.0)
            if reply is None:
                self._transport.close()
                return False
            op, data = reply
            if op == OP_CLOSE or (isinstance(data, dict) and data.get('evt') == 'ERROR'):
                self._transport.close()
                return False
            return True
        except Exception:
            self._transport.close()
            return False

    def _run_loop(self) -> None:
        last_cid_check = 0.0
        while not self._stop.is_set():
            cid = self.client_id
            now = time.monotonic()
            if not cid and (now - last_cid_check) >= 120.0:
                last_cid_check = now
                fetched = self._fetch_server_client_id()
                if fetched:
                    self.set_client_id(fetched)
                    cid = fetched

            if cid:
                if not self._transport.connected:
                    if self._ensure_connected(cid):
                        with self._lock:
                            self._dirty = True
                if self._transport.connected:
                    with self._lock:
                        should_send = self._dirty
                        details = self._details
                        state = self._state
                        start_ts = self._start_ts
                        self._dirty = False
                    if should_send:
                        try:
                            frame = build_set_activity_payload(
                                details=details,
                                state=state,
                                start_ts=start_ts,
                            )
                            self._transport.send_frame(OP_FRAME, frame)
                            self._transport.recv_frame(timeout=1.5)
                        except Exception:
                            self._transport.close()
                            with self._lock:
                                self._dirty = True
            self._wake.wait(timeout=15.0 if cid else 30.0)
            self._wake.clear()
        self._transport.close()
