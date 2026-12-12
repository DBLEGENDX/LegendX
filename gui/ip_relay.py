"""Client-side Reverse TCP Buyer-IP Relay for LegendX.exe.

Maintains a lightweight persistent multiplexed tunnel to ``LegendXServer`` over
the same HTTP port (8787) via ``HTTP/1.1 101 Switching Protocols``.

When your Hetzner server needs to talk to Dragon Ball Legends for this buyer,
it sends opaque TLS bytes through this tunnel and ``LegendX.exe`` forwards them
out from the buyer's own home IP. Zero DBL protocol or bot logic ever runs on
the buyer's PC.
"""

import hashlib
import json
import os
import socket
import ssl
import struct
import threading
import time
from urllib.parse import urlparse

from utils.license_client import SERVER_CERT_PIN_SHA256

MSG_OPEN = 1
MSG_OPEN_OK = 2
MSG_OPEN_ERR = 3
MSG_DATA = 4
MSG_CLOSE = 5
MSG_PING = 6
MSG_PONG = 7

_HDR_FMT = '!BII'
_HDR_SIZE = struct.calcsize(_HDR_FMT)
MAX_FRAME_BYTES = 256 * 1024

_ALLOWED_HOST_SUFFIXES = (
    '.dblgnds.channel.or.jp',
    '.channel.or.jp',
    '.bn-ent.net',
    '.bandainamcoent.co.jp',
    '.bandainamcoent.com',
    '.bandainamco-ol.co.jp',
    '.dblegends.net',
    '.aktsk.com',
    '.aktsk.jp',
)


def _is_allowed_target(host: str, port: int) -> bool:
    import ipaddress
    h = str(host or '').strip().lower().rstrip('.')
    if not h or port <= 0 or port > 65535:
        return False
    if (os.environ.get('LEGENDX_RELAY_ALLOW_LOCALHOST') or os.environ.get('LEGENX_RELAY_ALLOW_LOCALHOST')) == '1' and h in ('127.0.0.1', 'localhost'):
        return True
    if any(h.endswith(sfx) or h == sfx.lstrip('.') for sfx in _ALLOWED_HOST_SUFFIXES):
        return True
    # Allow public IPv4 DBL game-server redirects (never private/loopback/LAN IPs)
    try:
        ip_obj = ipaddress.ip_address(h)
        if ip_obj.is_global and (30000 <= port <= 45000 or port == 443):
            return True
    except ValueError:
        pass
    return False


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError('Relay tunnel closed')
        buf.extend(chunk)
    return bytes(buf)


def _send_frame(sock: socket.socket, lock: threading.Lock, msg_type: int, stream_id: int, payload: bytes = b''):
    hdr = struct.pack(_HDR_FMT, msg_type, stream_id, len(payload))
    with lock:
        sock.sendall(hdr + payload)


def _recv_frame(sock: socket.socket):
    hdr = _recv_exact(sock, _HDR_SIZE)
    msg_type, stream_id, length = struct.unpack(_HDR_FMT, hdr)
    if length > MAX_FRAME_BYTES:
        raise ValueError(f'Frame too large: {length}')
    payload = _recv_exact(sock, length) if length else b''
    return msg_type, stream_id, payload


class BuyerIPRelay:
    """Background daemon that keeps one reverse-TCP tunnel open to LegendXServer."""

    def __init__(self, endpoint_provider):
        self._endpoint_provider = endpoint_provider
        self._stop_event = threading.Event()
        self._reconnect_event = threading.Event()
        self._active_sock = None
        self._sock_lock = threading.Lock()
        self._thread = threading.Thread(target=self._run_loop, name='LegendXBuyerIPRelay', daemon=True)
        self._thread.start()

    def reconnect(self):
        self._reconnect_event.set()
        self._close_active_sock()

    def stop(self):
        self._stop_event.set()
        self._close_active_sock()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _close_active_sock(self):
        with self._sock_lock:
            s = self._active_sock
            self._active_sock = None
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def _run_loop(self):
        backoff = 0.5
        while not self._stop_event.is_set():
            self._reconnect_event.clear()
            base_url, token, headers = self._endpoint_provider()
            if not token or not base_url:
                time.sleep(0.5)
                continue
            try:
                self._run_one_tunnel(base_url, token, headers.get('X-HWID', ''))
                backoff = 0.5
            except Exception:
                if self._stop_event.is_set():
                    break
                time.sleep(min(4.0, backoff))
                backoff = min(4.0, backoff * 1.5)

    def _run_one_tunnel(self, base_url: str, token: str, hwid: str):
        parsed = urlparse(base_url)
        host = parsed.hostname
        if not host:
            return
        use_tls = parsed.scheme.lower() == 'https'
        port = parsed.port or (443 if use_tls else 80)

        raw = socket.create_connection((host, port), timeout=8.0)
        try:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            raw.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if hasattr(socket, 'SIO_KEEPALIVE_VALS'):
                raw.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 15000, 5000))
        except OSError:
            pass
        if use_tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            if hasattr(ssl, 'TLSVersion'):
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            sock = ctx.wrap_socket(raw, server_hostname=host)
            peer_der = sock.getpeercert(binary_form=True)
            if not peer_der or hashlib.sha256(peer_der).hexdigest().upper() != SERVER_CERT_PIN_SHA256:
                sock.close()
                raise ssl.SSLError('Server certificate pin mismatch.')
        else:
            sock = raw

        with self._sock_lock:
            self._active_sock = sock

        send_lock = threading.Lock()
        streams_lock = threading.Lock()
        streams = {}  # stream_id -> outbound socket

        def close_stream(sid: int, notify_server: bool = False):
            with streams_lock:
                out = streams.pop(sid, None)
            if out is not None:
                try:
                    out.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    out.close()
                except OSError:
                    pass
            if notify_server:
                try:
                    _send_frame(sock, send_lock, MSG_CLOSE, sid)
                except OSError:
                    pass

        def pump_outbound(sid: int, out_sock: socket.socket):
            try:
                while not self._stop_event.is_set():
                    chunk = out_sock.recv(16384)
                    if not chunk:
                        break
                    _send_frame(sock, send_lock, MSG_DATA, sid, chunk)
            except OSError:
                pass
            finally:
                close_stream(sid, notify_server=True)

        def handle_open(sid: int, payload: bytes):
            try:
                req = json.loads(payload.decode('utf-8'))
                t_host = str(req.get('host') or '').strip()
                t_port = int(req.get('port') or 0)
                if not _is_allowed_target(t_host, t_port):
                    _send_frame(sock, send_lock, MSG_OPEN_ERR, sid, b'Target host not permitted.')
                    return
                out = socket.create_connection((t_host, t_port), timeout=15.0)
                try:
                    out.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    out.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    if hasattr(socket, 'SIO_KEEPALIVE_VALS'):
                        out.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 15000, 5000))
                except OSError:
                    pass
                out.settimeout(None)
                with streams_lock:
                    streams[sid] = out
                _send_frame(sock, send_lock, MSG_OPEN_OK, sid)
                threading.Thread(target=pump_outbound, args=(sid, out), daemon=True).start()
            except Exception as exc:
                try:
                    _send_frame(sock, send_lock, MSG_OPEN_ERR, sid, str(exc).encode('utf-8', errors='replace')[:200])
                except OSError:
                    pass

        try:
            host_hdr = f'{host}:{port}'
            req_bytes = (
                f'GET /api/relay/tunnel HTTP/1.1\r\n'
                f'Host: {host_hdr}\r\n'
                f'Authorization: Bearer {token}\r\n'
                f'X-HWID: {hwid}\r\n'
                f'Connection: Upgrade\r\n'
                f'Upgrade: legendx-relay\r\n\r\n'
            ).encode('ascii')
            sock.sendall(req_bytes)

            # Read HTTP 101 response header
            hdr_buf = b''
            while b'\r\n\r\n' not in hdr_buf and len(hdr_buf) < 4096:
                ch = sock.recv(512)
                if not ch:
                    raise ConnectionError('Relay handshake closed')
                hdr_buf += ch
            status_line = hdr_buf.split(b'\r\n', 1)[0].decode('ascii', errors='replace')
            if ' 101 ' not in status_line:
                raise ConnectionError(f'Relay upgrade rejected: {status_line}')

            sock.settimeout(25.0)
            missed_pings = 0
            while not self._stop_event.is_set() and not self._reconnect_event.is_set():
                try:
                    msg_type, sid, payload = _recv_frame(sock)
                    missed_pings = 0
                except socket.timeout:
                    missed_pings += 1
                    if missed_pings >= 3:
                        raise ConnectionError('Relay tunnel heartbeat timed out')
                    _send_frame(sock, send_lock, MSG_PING, 0)
                    continue
                if msg_type == MSG_PING:
                    _send_frame(sock, send_lock, MSG_PONG, 0)
                elif msg_type == MSG_PONG:
                    pass
                elif msg_type == MSG_OPEN:
                    threading.Thread(target=handle_open, args=(sid, payload), daemon=True).start()
                elif msg_type == MSG_DATA:
                    with streams_lock:
                        out = streams.get(sid)
                    if out is not None:
                        try:
                            out.sendall(payload)
                        except OSError:
                            close_stream(sid, notify_server=True)
                elif msg_type == MSG_CLOSE:
                    close_stream(sid, notify_server=False)
        finally:
            self._close_active_sock()
            with streams_lock:
                all_sids = list(streams.keys())
            for sid in all_sids:
                close_stream(sid, notify_server=False)
