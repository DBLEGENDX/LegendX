"""Client-side interactive browser challenge handler for LegendX.

When the LegendX Cloud Server needs the buyer to complete an interactive
verification in their own browser, this module opens the verification page
in the buyer's normal web browser via a temporary localhost callback server,
waits for the buyer to complete it and click OK, and returns the resulting
token so CloudController can forward it to LegendXServer.
"""

import base64
import http.client
import json
import os
import re
import select
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from urllib.request import Request, urlopen

BANDAI_WEBVIEW_USER_AGENT = (
    'Mozilla/5.0 (iPhone; CPU iPhone OS 16_7_12 like Mac OS X) '
    'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148'
)
BANDAI_CALLBACK_SCHEME = 'https'
BANDAI_CALLBACK_HOST = 'dble.bn-ent.net'

MAX_REQUEST_BODY = 4 * 1024 * 1024

INTERCEPTOR_JS = r"""
<script>
(function(){
  function report(u){
    try { location.replace('/_solve?u=' + encodeURIComponent(u)); }
    catch(e) { location.href = '/_solve?u=' + encodeURIComponent(u); }
  }
  function isUnity(v){ return typeof v === 'string' && v.indexOf('unity:') === 0; }
  try {
    var proto = Location.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'href')
            || Object.getOwnPropertyDescriptor(window.location, 'href');
    if (desc && desc.set) {
      Object.defineProperty(window.location, 'href', {
        configurable: true,
        get: desc.get.bind(window.location),
        set: function(v){ if (isUnity(v)) return report(v); return desc.set.call(this, v); }
      });
    }
  } catch (e) {}
  try {
    var oa = window.location.assign.bind(window.location);
    window.location.assign = function(v){ if (isUnity(v)) return report(v); return oa(v); };
    var orp = window.location.replace.bind(window.location);
    window.location.replace = function(v){ if (isUnity(v)) return report(v); return orp(v); };
  } catch (e) {}
  var oo = window.open;
  window.open = function(u, t, f){ if (isUnity(u)) { report(u); return null; } return oo.call(window, u, t, f); };
  var fired = false;
  function scan(){
    if (fired) return;
    var a = document.querySelector('a[href^="unity:"]');
    if (a) { fired = true; report(a.href); return; }
    try {
      var txt = document.body ? (document.body.innerText || '') : '';
      var m = txt.match(/unity:[A-Za-z0-9+\/=\-_]+/);
      if (m) { fired = true; report(m[0]); }
    } catch (e) {}
  }
  try {
    var mo = new MutationObserver(function(){ scan(); });
    mo.observe(document.documentElement, {childList:true, subtree:true,
                                          attributes:true, attributeFilter:['href']});
  } catch (e) {}
  setInterval(scan, 500);
})();
</script>
"""

DONE_PAGE = (
    b"<!doctype html><html><head><meta charset='utf-8'><title>LegendX - Verified</title></head>\n"
    b"<body style='font-family:Segoe UI,Inter,sans-serif;background:#eef1f6;color:#0c0e12;text-align:center;padding:4em'>\n"
    b"<div style='max-width:420px;margin:0 auto;background:#fff;border-radius:18px;padding:32px;box-shadow:0 12px 32px rgba(15,23,42,0.1)'>\n"
    b"<h1 style='color:#0b7a4b;margin-top:0'>Verification Complete</h1>\n"
    b"<p style='color:#646b78'>Sent to LegendX Cloud. You can close this tab and return to LegendX.</p></div></body></html>"
)
INVALID_PAGE = (
    b"<!doctype html><html><head><meta charset='utf-8'><title>LegendX - Error</title></head>\n"
    b"<body style='font-family:Segoe UI,Inter,sans-serif;background:#eef1f6;color:#0c0e12;text-align:center;padding:4em'>\n"
    b"<div style='max-width:420px;margin:0 auto;background:#fff;border-radius:18px;padding:32px'>\n"
    b"<h1 style='color:#cc1f2c;margin-top:0'>Verification Incomplete</h1>\n"
    b"<p style='color:#646b78'>Please return to LegendX and try again.</p></div></body></html>"
)


class _ReusableThreadingServer(socketserver.ThreadingMixIn, HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _unity_value(value):
    value = unquote((value or '').strip())
    if value.startswith('unity:'):
        value = value[6:]
    allowed = set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_-')
    if value and all((char in allowed for char in value)):
        return value
    return ''


def _strip_cookie_security(value):
    parts = []
    for part in value.split(';'):
        stripped = part.strip()
        lower = stripped.lower()
        if lower.startswith('domain=') or lower == 'secure':
            continue
        if lower.startswith('samesite='):
            stripped = 'SameSite=Lax'
        parts.append(stripped)
    return '; '.join(parts)


def _make_public_ssl_context() -> ssl.SSLContext:
    """Create an HTTPS SSLContext that works even inside macOS PyInstaller .app bundles."""
    for candidate in (
        lambda: __import__('certifi').where(),
        lambda: '/etc/ssl/cert.pem',
    ):
        try:
            ca = candidate()
            if ca and os.path.isfile(ca):
                return ssl.create_default_context(cafile=ca)
        except Exception:
            pass
    return ssl.create_default_context()


class LocalBrowserChallenge:
    """Hosts the verification callback locally on the buyer's PC."""

    def __init__(self, target_url: str):
        parsed = urlparse(target_url)
        if parsed.scheme != 'https' or not parsed.hostname:
            raise ValueError('Verification URL must be HTTPS.')
        self.target_host = parsed.hostname
        self.target_port = parsed.port or 443
        self.target_path = parsed.path or '/'
        if parsed.query:
            self.target_path += '?' + parsed.query
        self.actual_port = 0
        self.ssl_context = _make_public_ssl_context()
        self.value = ''
        self.done = threading.Event()
        self.server = None
        self.thread = None

    @property
    def local_url(self) -> str:
        if not self.actual_port:
            raise RuntimeError('Local challenge server is not running.')
        return f'http://127.0.0.1:{self.actual_port}{self.target_path}'

    def start(self) -> str:
        self.server = _ReusableThreadingServer(('127.0.0.1', 0), self._build_handler())
        self.actual_port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, name='LegendXBrowserChallenge', daemon=True)
        self.thread.start()
        return self.local_url

    def wait(self, timeout: float = 300.0) -> str:
        self.done.wait(timeout)
        return self.value

    def stop(self):
        if self.server is not None:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None

    def _capture(self, value: str) -> bool:
        found = _unity_value(value)
        if found:
            self.value = found
            self.done.set()
        return bool(found)

    def _build_handler(self):
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            timeout = 20

            def log_message(self, fmt, *args):
                pass

            def _send_page(self, page, status=200):
                self.send_response(status)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page)))
                self.send_header('Connection', 'close')
                self.end_headers()
                if self.command != 'HEAD':
                    try:
                        self.wfile.write(page)
                    except OSError:
                        pass

            def _handle_solve(self):
                query = parse_qs(urlparse(self.path).query)
                value = (query.get('u') or [''])[0]
                if proxy._capture(value):
                    self._send_page(DONE_PAGE)
                    return
                self._send_page(INVALID_PAGE)

            def _forward(self):
                body = None
                length = int(self.headers.get('Content-Length') or 0)
                if length > MAX_REQUEST_BODY:
                    return self._send_page(INVALID_PAGE, 413)
                if length:
                    body = self.rfile.read(length)
                skip = {
                    'accept-encoding', 'connection', 'content-length', 'host',
                    'keep-alive', 'proxy-connection', 'transfer-encoding', 'upgrade',
                }
                headers = {k: v for k, v in self.headers.items() if k.lower() not in skip}
                headers['Host'] = proxy.target_host
                headers['Accept-Encoding'] = 'identity'
                local_origin = f'http://127.0.0.1:{proxy.actual_port}'
                upstream_origin = f'https://{proxy.target_host}'
                if headers.get('Origin'):
                    headers['Origin'] = headers['Origin'].replace(local_origin, upstream_origin)
                if headers.get('Referer'):
                    headers['Referer'] = headers['Referer'].replace(local_origin, upstream_origin)
                conn = http.client.HTTPSConnection(
                    proxy.target_host, proxy.target_port, timeout=20, context=proxy.ssl_context
                )
                try:
                    conn.request(self.command, self.path, body=body, headers=headers)
                    resp = conn.getresponse()
                    content = resp.read()
                finally:
                    conn.close()
                location = resp.getheader('Location')
                if location and location.startswith('unity:') and proxy._capture(location):
                    self.send_response(302)
                    self.send_header('Location', '/_done')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                ctype = resp.getheader('Content-Type') or ''
                if 'text/html' in ctype.lower():
                    captured = False
                    start = content.find(b'unity:')
                    if start >= 0:
                        start += len(b'unity:')
                        end = start
                        alphabet = b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_-'
                        while end < len(content) and content[end] in alphabet:
                            end += 1
                        if end > start:
                            captured = proxy._capture(content[start:end].decode('ascii'))
                    if captured:
                        content = DONE_PAGE
                    else:
                        marker = b'</body>'
                        injection = INTERCEPTOR_JS.encode('utf-8')
                        idx = content.lower().rfind(marker)
                        content = content[:idx] + injection + content[idx:] if idx >= 0 else content + injection
                self.send_response(resp.status)
                blocked = {
                    'connection', 'content-encoding', 'content-length',
                    'content-security-policy', 'content-security-policy-report-only',
                    'public-key-pins', 'strict-transport-security', 'transfer-encoding', 'x-frame-options',
                }
                for k, v in resp.getheaders():
                    low = k.lower()
                    if low in blocked:
                        continue
                    if low == 'set-cookie':
                        v = _strip_cookie_security(v)
                    elif low == 'location':
                        v = v.replace(f'https://{proxy.target_host}', f'http://127.0.0.1:{proxy.actual_port}')
                    self.send_header(k, v)
                self.send_header('Content-Length', str(len(content)))
                self.send_header('Connection', 'close')
                self.end_headers()
                if self.command != 'HEAD':
                    try:
                        self.wfile.write(content)
                    except OSError:
                        pass

            def do_GET(self):
                if self.path == '/favicon.ico':
                    self.send_response(204)
                    self.send_header('Content-Length', '0')
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    return
                if self.path.startswith('/_solve'):
                    return self._handle_solve()
                if self.path.startswith('/_done'):
                    return self._send_page(DONE_PAGE)
                try:
                    return self._forward()
                except Exception:
                    return self._send_page(INVALID_PAGE, 502)

            def do_POST(self):
                return self.do_GET()

            def do_HEAD(self):
                return self.do_GET()

            def do_OPTIONS(self):
                return self.do_GET()

        return Handler


def _is_dokkan_captcha_url(url: str) -> bool:
    low = str(url or '').lower()
    return (
        ('aktsk.com' in low)
        or ('captcha_session_key=' in low)
        or ('k-id.com' in low)
    )


def _confirm_dokkan_captcha_popup() -> bool:
    """Show an always-on-top confirmation window after opening Dokkan CAPTCHA in the browser."""
    title = 'LegendX — Complete Dokkan CAPTCHA'
    msg = (
        '1. Complete the CAPTCHA in your browser until you see:\n'
        '    "Verification completed."\n\n'
        '2. Then click OK below to finish creating your Dokkan account.\n\n'
        '(Click Cancel to abort.)'
    )
    if os.name == 'nt':
        try:
            import ctypes
            MB_OKCANCEL = 0x00000001
            MB_ICONINFORMATION = 0x00000040
            MB_TOPMOST = 0x00040000
            MB_SETFOREGROUND = 0x00010000
            IDOK = 1
            res = ctypes.windll.user32.MessageBoxW(
                0,
                msg,
                title,
                MB_OKCANCEL | MB_ICONINFORMATION | MB_TOPMOST | MB_SETFOREGROUND,
            )
            return res == IDOK
        except Exception:
            pass
    # Fallback for macOS / non-Windows
    try:
        import subprocess
        script = (
            f'display dialog "{msg.replace(chr(10), " ")}" '
            f'with title "{title}" buttons {{"Cancel", "OK"}} default button "OK"'
        )
        r = subprocess.run(['osascript', '-e', script], capture_output=True)
        return r.returncode == 0
    except Exception:
        return True


def _free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _close_cdp_browser(debugger_addr: str):
    """Ask the Chromium browser instance to close cleanly via DevTools."""
    try:
        with urlopen(f'http://{debugger_addr}/json/version', timeout=1.5) as resp:
            info = json.loads(resp.read().decode('utf-8', errors='replace'))
        ws_url = str((info or {}).get('webSocketDebuggerUrl') or '').strip()
        if not ws_url:
            return
        ws = _RawWebSocket(ws_url, timeout=2.0)
        try:
            ws.send_json({'id': 1, 'method': 'Browser.close', 'params': {}})
            try:
                ws.receive_json(poll_timeout=0.5)
            except Exception:
                pass
        finally:
            ws.close()
    except Exception:
        pass


def complete_dokkan_captcha_auto(url: str, timeout: float = 300.0) -> str | None:
    """Open Dokkan CAPTCHA in a dedicated Chrome/Edge app window, auto-detect
    'Verification completed.', replace the page with LegendX's Verification Complete
    card, and return 'solved' automatically (returns None if Chromium is unavailable).
    """
    browser_exe = _find_chromium_browser()
    if not browser_exe:
        return None

    port = _free_local_port()
    debugger_addr = f'127.0.0.1:{port}'
    profile_dir = tempfile.mkdtemp(prefix='legendx_dokkan_cap_')
    proc = None
    solved = False
    try:
        cmd = [
            browser_exe,
            f'--remote-debugging-port={port}',
            '--remote-allow-origins=*',
            f'--user-data-dir={profile_dir}',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-extensions',
            '--disable-sync',
            '--disable-background-networking',
            '--disable-background-mode',
            '--disable-features=msEdgeSidebarV2,EdgePreloadNewTabPage',
            '--window-size=520,700',
            f'--app={url}',
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        deadline = time.monotonic() + max(30.0, float(timeout))
        startup_deadline = time.monotonic() + 15.0
        devtools_connected = False
        saw_page = False
        miss_count = 0
        done_html_js = json.dumps(DONE_PAGE.decode('utf-8'))
        is_kid_flow = 'k-id.com' in str(url or '').lower()

        def _extract_kid_sid_from_url(u: str) -> str:
            if not u:
                return ''
            try:
                q = parse_qs(urlparse(u).query)
                for key in ('sessionId', 'session_id', 'k_id_session_id', 'sid'):
                    vals = q.get(key)
                    if vals and str(vals[0]).strip():
                        return str(vals[0]).strip()
            except Exception:
                pass
            m = re.search(r'(?:sessionId|session_id|k_id_session_id)=([A-Za-z0-9._-]{8,})', u)
            return m.group(1) if m else ''

        def _extract_kid_sid_from_body(body: str) -> str:
            if not body:
                return ''
            m = re.search(r'"(?:sessionId|session_id|k_id_session_id)"\s*:\s*"([A-Za-z0-9._-]{8,})"', body)
            return m.group(1) if m else ''

        persistent_ws = None
        persistent_target_id = ''
        cdp_id = 10
        kid_session_id = ''
        kid_redirect_seen = False
        kid_success_since = 0.0
        pending_body_cmds: dict[int, str] = {}
        last_eval_at = 0.0
        last_list_at = 0.0

        try:
            while time.monotonic() < deadline:
                now = time.monotonic()
                if persistent_ws is None or (now - last_list_at) >= 1.2:
                    last_list_at = now
                    try:
                        with urlopen(f'http://{debugger_addr}/json/list', timeout=1.5) as resp:
                            targets = json.loads(resp.read().decode('utf-8', errors='replace'))
                        devtools_connected = True
                        miss_count = 0
                    except Exception:
                        if devtools_connected:
                            miss_count += 1
                            if miss_count >= 3 or (proc.poll() is not None and not _devtools_alive(debugger_addr)):
                                return ''
                        elif now >= startup_deadline:
                            return None
                        time.sleep(0.35)
                        continue

                    page_targets = [
                        t for t in (targets or [])
                        if _is_usable_login_target(t)
                    ]
                    if page_targets:
                        saw_page = True
                    elif saw_page and not _devtools_alive(debugger_addr):
                        return ''
                    if not page_targets:
                        time.sleep(0.35)
                        continue

                    # Pick matching Dokkan / k-ID target
                    chosen = None
                    for t in page_targets:
                        t_url = str(t.get('url') or '').lower()
                        if ('aktsk.com' in t_url) or ('captcha' in t_url) or ('k-id.com' in t_url) or ('kid-agegate' in t_url):
                            chosen = t
                            break
                    if chosen is None and is_kid_flow:
                        chosen = page_targets[0]
                    if chosen is None:
                        time.sleep(0.35)
                        continue

                    # Check target URL directly for kid callback
                    sid_u = _extract_kid_sid_from_url(str(chosen.get('url') or ''))
                    if sid_u:
                        kid_session_id = sid_u
                        if 'kid-agegate' in str(chosen.get('url') or '').lower():
                            kid_redirect_seen = True

                    tid = str(chosen.get('id') or '')
                    if persistent_ws is None or tid != persistent_target_id:
                        if persistent_ws is not None:
                            try:
                                persistent_ws.close()
                            except Exception:
                                pass
                            persistent_ws = None
                        try:
                            persistent_ws = _RawWebSocket(chosen['webSocketDebuggerUrl'], timeout=1.5)
                            persistent_target_id = tid
                            if is_kid_flow:
                                cdp_id += 1
                                persistent_ws.send_json({'id': cdp_id, 'method': 'Page.enable', 'params': {}})
                                cdp_id += 1
                                persistent_ws.send_json({'id': cdp_id, 'method': 'Network.enable', 'params': {}})
                        except Exception:
                            persistent_ws = None
                            time.sleep(0.35)
                            continue

                # Periodically evaluate page text (every 0.45s)
                eval_cmd_id = 0
                if persistent_ws is not None and (now - last_eval_at) >= 0.45:
                    last_eval_at = now
                    cdp_id += 1
                    eval_cmd_id = cdp_id
                    try:
                        persistent_ws.send_json({
                            'id': eval_cmd_id,
                            'method': 'Runtime.evaluate',
                            'params': {
                                'expression': 'document.body ? document.body.innerText : ""',
                                'returnByValue': True,
                            },
                        })
                    except Exception:
                        try:
                            persistent_ws.close()
                        except Exception:
                            pass
                        persistent_ws = None
                        continue

                # Drain CDP events & command replies for up to ~0.35s
                drain_until = time.monotonic() + 0.35
                page_txt = ''
                while persistent_ws is not None and time.monotonic() < drain_until:
                    try:
                        msg = persistent_ws.receive_json(poll_timeout=0.12)
                    except socket.timeout:
                        break
                    except Exception:
                        try:
                            persistent_ws.close()
                        except Exception:
                            pass
                        persistent_ws = None
                        break
                    if not isinstance(msg, dict):
                        continue
                    mid = msg.get('id')
                    if mid and mid == eval_cmd_id:
                        page_txt = str(((msg.get('result') or {}).get('result') or {}).get('value') or '')
                        continue
                    if mid and mid in pending_body_cmds:
                        pending_body_cmds.pop(mid, None)
                        body = str((msg.get('result') or {}).get('body') or '')
                        sid_b = _extract_kid_sid_from_body(body)
                        if sid_b:
                            kid_session_id = sid_b
                        continue

                    method = str(msg.get('method') or '')
                    params = msg.get('params') or {}
                    if method in ('Page.frameRequestedNavigation', 'Page.navigatedWithinDocument'):
                        nav_url = str(params.get('url') or '')
                        sid_u = _extract_kid_sid_from_url(nav_url)
                        if sid_u:
                            kid_session_id = sid_u
                        if 'kid-agegate' in nav_url.lower():
                            kid_redirect_seen = True
                    elif method == 'Network.requestWillBeSent':
                        req_url = str((params.get('request') or {}).get('url') or '')
                        redir_loc = str(((params.get('redirectResponse') or {}).get('headers') or {}).get('location') or '')
                        for cand in (req_url, redir_loc):
                            if not cand:
                                continue
                            sid_u = _extract_kid_sid_from_url(cand)
                            if sid_u:
                                kid_session_id = sid_u
                            if 'kid-agegate' in cand.lower():
                                kid_redirect_seen = True
                    elif method == 'Network.responseReceived' and is_kid_flow:
                        resp_obj = params.get('response') or {}
                        r_url = str(resp_obj.get('url') or '').lower()
                        mime = str(resp_obj.get('mimeType') or '').lower()
                        req_id = str(params.get('requestId') or '')
                        if req_id and ('k-id.com' in r_url) and ('json' in mime or 'api' in r_url):
                            cdp_id += 1
                            pending_body_cmds[cdp_id] = req_id
                            try:
                                persistent_ws.send_json({
                                    'id': cdp_id,
                                    'method': 'Network.getResponseBody',
                                    'params': {'requestId': req_id},
                                })
                            except Exception:
                                pending_body_cmds.pop(cdp_id, None)

                low_txt = page_txt.lower()
                text_done = (
                    ('"captcha_result"' in low_txt and '"success"' in low_txt)
                    or ('verification completed' in low_txt)
                    or ('you have been granted access' in low_txt)
                    or ('success! you can now use' in low_txt)
                )
                if is_kid_flow:
                    if text_done and not kid_success_since:
                        kid_success_since = time.monotonic()
                    ready_to_finish = (
                        (kid_session_id and (kid_redirect_seen or text_done))
                        or (kid_success_since and (time.monotonic() - kid_success_since) >= 2.5)
                    )
                else:
                    ready_to_finish = text_done

                if ready_to_finish:
                    if persistent_ws is not None:
                        try:
                            cdp_id += 1
                            persistent_ws.send_json({
                                'id': cdp_id,
                                'method': 'Runtime.evaluate',
                                'params': {
                                    'expression': f'document.open();document.write({done_html_js});document.close();',
                                },
                            })
                            persistent_ws.receive_json(poll_timeout=0.8)
                        except Exception:
                            pass
                    solved = True
                    if is_kid_flow and kid_session_id:
                        return f'kid_session:{kid_session_id}'
                    return 'solved'
            return ''
        finally:
            if persistent_ws is not None:
                try:
                    persistent_ws.close()
                except Exception:
                    pass
    finally:
        if solved:
            # Leave the Verification Complete card visible for 1.8s, then close cleanly in background
            def _delayed_cleanup(p, d, addr):
                time.sleep(1.8)
                _close_cdp_browser(addr)
                if p is not None and p.poll() is None:
                    try:
                        p.terminate()
                        p.wait(timeout=2.0)
                    except Exception:
                        try:
                            p.kill()
                        except Exception:
                            pass
                time.sleep(0.5)
                shutil.rmtree(d, ignore_errors=True)

            threading.Thread(
                target=_delayed_cleanup,
                args=(proc, profile_dir, debugger_addr),
                daemon=True,
            ).start()
        else:
            _close_cdp_browser(debugger_addr)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            shutil.rmtree(profile_dir, ignore_errors=True)


def complete_captcha_in_browser(url: str, timeout: float = 300.0) -> str:
    """Open the captcha in the buyer's browser and return the completed token."""
    if _is_dokkan_captcha_url(url):
        auto = complete_dokkan_captcha_auto(url, timeout=timeout)
        if auto is not None:
            return auto
        webbrowser.open(url)
        return 'solved' if _confirm_dokkan_captcha_popup() else ''

    challenge = LocalBrowserChallenge(url)
    try:
        local_url = challenge.start()
        webbrowser.open(local_url)
        return challenge.wait(timeout)
    finally:
        challenge.stop()


def _is_valid_bandai_oauth_code(code: str) -> bool:
    return bool(re.fullmatch(r'[A-Za-z0-9_-]{44}', str(code or '')))


def _extract_bandai_callback_code(value: str) -> str:
    """Return a 44-char OAuth code only from the DB Legends callback origin."""
    text = unquote(str(value or '').strip())
    if not text:
        return ''
    parsed = urlparse(text)
    if (
        parsed.scheme.lower() != BANDAI_CALLBACK_SCHEME
        or (parsed.hostname or '').lower() != BANDAI_CALLBACK_HOST
    ):
        return ''
    query = parse_qs(parsed.query)
    for key in ('code', 'authorization_code', 'oauth_code'):
        values = query.get(key) or ()
        if values and _is_valid_bandai_oauth_code(values[0].strip()):
            return values[0].strip()
    return ''


def _extract_oauth_code_from_cdp_message(message) -> str:
    """Extract the one-use Bandai callback code from a raw CDP event."""
    if not isinstance(message, dict):
        return ''
    params = message.get('params') or {}
    candidates = []
    if isinstance(params, dict):
        candidates.extend((params.get('documentURL'), params.get('url')))
        for container_name in ('request', 'response', 'redirectResponse', 'frame'):
            container = params.get(container_name)
            if isinstance(container, dict):
                candidates.append(container.get('url'))
    for candidate in candidates:
        if not isinstance(candidate, str) or 'code=' not in candidate:
            continue
        code = _extract_bandai_callback_code(candidate)
        if _is_valid_bandai_oauth_code(code):
            return code
    return ''


class _RawWebSocket:
    """Zero-dependency localhost WebSocket client for Chrome/Edge CDP and Firefox BiDi."""

    def __init__(self, websocket_url: str, timeout: float = 5.0, send_origin: bool = True):
        parsed = urlparse(websocket_url)
        if parsed.scheme != 'ws' or not parsed.hostname:
            raise RuntimeError('Invalid DevTools WebSocket address.')
        port = parsed.port or 80
        self.sock = socket.create_connection((parsed.hostname, port), timeout=timeout)
        self.sock.settimeout(10.0)
        self._buffer = bytearray()
        self._send_lock = threading.Lock()
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        path = parsed.path or '/'
        if parsed.query:
            path += '?' + parsed.query
        origin_hdr = 'Origin: http://localhost\r\n' if send_origin else ''
        request = (
            f'GET {path} HTTP/1.1\r\n'
            f'Host: {parsed.hostname}:{port}\r\n'
            'Upgrade: websocket\r\n'
            'Connection: Upgrade\r\n'
            f'Sec-WebSocket-Key: {key}\r\n'
            'Sec-WebSocket-Version: 13\r\n'
            f'{origin_hdr}\r\n'
        ).encode('ascii')
        self.sock.sendall(request)
        response = bytearray()
        while b'\r\n\r\n' not in response:
            block = self.sock.recv(4096)
            if not block:
                raise RuntimeError('DevTools closed the WebSocket connection.')
            response.extend(block)
            if len(response) > 65536:
                raise RuntimeError('Invalid DevTools WebSocket response.')
        header, leftover = bytes(response).split(b'\r\n\r\n', 1)
        if b' 101 ' not in header.split(b'\r\n', 1)[0]:
            detail = header.decode('latin1', errors='replace').splitlines()[0]
            raise RuntimeError(f'DevTools connection refused: {detail}')
        self._buffer.extend(leftover)

    def _send_frame(self, opcode: int, payload: bytes = b''):
        payload = bytes(payload)
        first = 0x80 | (opcode & 0x0F)
        size = len(payload)
        if size < 126:
            header = bytes((first, 0x80 | size))
        elif size <= 65535:
            header = bytes((first, 0xFE)) + struct.pack('!H', size)
        else:
            header = bytes((first, 0xFF)) + struct.pack('!Q', size)
        mask = os.urandom(4)
        masked = bytes(value ^ mask[idx % 4] for idx, value in enumerate(payload))
        with self._send_lock:
            self.sock.sendall(header + mask + masked)

    def send_json(self, value: dict):
        self._send_frame(1, json.dumps(value, separators=(',', ':')).encode('utf-8'))

    def _read_exact(self, size: int) -> bytes:
        while len(self._buffer) < size:
            block = self.sock.recv(max(4096, size - len(self._buffer)))
            if not block:
                raise ConnectionError('DevTools closed the WebSocket.')
            self._buffer.extend(block)
        value = bytes(self._buffer[:size])
        del self._buffer[:size]
        return value

    def receive_json(self, poll_timeout: float = 0.5) -> dict:
        if not self._buffer:
            readable, _, _ = select.select([self.sock], [], [], poll_timeout)
            if not readable:
                raise socket.timeout()
        fragments = bytearray()
        text_opcode = None
        while True:
            first, second = self._read_exact(2)
            final = bool(first & 0x80)
            opcode = first & 0x0F
            size = second & 0x7F
            if size == 126:
                size = struct.unpack('!H', self._read_exact(2))[0]
            elif size == 127:
                size = struct.unpack('!Q', self._read_exact(8))[0]
            mask = self._read_exact(4) if (second & 0x80) else None
            payload = self._read_exact(size)
            if mask:
                payload = bytes(value ^ mask[idx % 4] for idx, value in enumerate(payload))
            if opcode == 8:
                raise ConnectionError('Browser closed the Bandai login page.')
            if opcode == 9:
                self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode in (1, 2):
                text_opcode = opcode
                fragments = bytearray(payload)
            elif opcode == 0 and text_opcode is not None:
                fragments.extend(payload)
            else:
                continue
            if final:
                if text_opcode == 1:
                    break
                fragments.clear()
                text_opcode = None
        return json.loads(bytes(fragments).decode('utf-8'))

    def close(self):
        try:
            self._send_frame(8)
        except Exception:
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class _CdpBandaiCodeWatcher:
    """Intercepts the DB Legends Bandai callback BEFORE the page consumes the one-use code."""

    def __init__(self, websocket_url: str):
        self.websocket = _RawWebSocket(websocket_url)
        self.code = ''
        self.error = None
        self.finished = threading.Event()
        self._closed = threading.Event()
        self._next_id = 1
        self._command_lock = threading.Lock()
        self._pending_commands = {}
        self._thread = threading.Thread(target=self._listen, name='LegendXBandaiCDP', daemon=True)
        self._thread.start()
        try:
            self.send_and_wait('Page.enable', {}, timeout=5)
            self.send_and_wait('Network.enable', {}, timeout=5)
            self.send_and_wait(
                'Fetch.enable',
                {'patterns': [{'urlPattern': '*://dble.bn-ent.net/*', 'requestStage': 'Request'}]},
                timeout=5,
            )
        except Exception:
            self.close()
            raise

    def send(self, method: str, params=None) -> int:
        with self._command_lock:
            command_id = self._next_id
            self._next_id += 1
        self.websocket.send_json({'id': command_id, 'method': method, 'params': params or {}})
        return command_id

    def send_and_wait(self, method: str, params=None, timeout: float = 5.0) -> dict:
        event = threading.Event()
        holder = {}
        with self._command_lock:
            command_id = self._next_id
            self._next_id += 1
            self._pending_commands[command_id] = (event, holder)
        try:
            self.websocket.send_json({'id': command_id, 'method': method, 'params': params or {}})
            if not event.wait(timeout):
                raise TimeoutError(f'Browser did not confirm DevTools command {method}.')
            response = holder.get('response') or {}
            if response.get('error'):
                detail = response['error'].get('message', response['error'])
                raise RuntimeError(f'DevTools {method} refused: {detail}')
            return response.get('result', {})
        finally:
            with self._command_lock:
                self._pending_commands.pop(command_id, None)

    def _listen(self):
        abort_cmd_id = None
        fallback_deadline = None
        try:
            while not self._closed.is_set():
                if abort_cmd_id is None and fallback_deadline is not None and time.monotonic() >= fallback_deadline:
                    self.finished.set()
                    return
                poll_timeout = 0.1 if (fallback_deadline is not None or abort_cmd_id is not None) else 0.5
                try:
                    message = self.websocket.receive_json(poll_timeout=poll_timeout)
                except socket.timeout:
                    if abort_cmd_id is not None or (
                        fallback_deadline is not None and time.monotonic() >= fallback_deadline
                    ):
                        self.finished.set()
                        return
                    continue
                command_id = message.get('id') if isinstance(message, dict) else None
                if command_id is not None:
                    if abort_cmd_id is not None and command_id == abort_cmd_id:
                        self.finished.set()
                        return
                    with self._command_lock:
                        pending = self._pending_commands.get(command_id)
                    if pending is not None:
                        event, holder = pending
                        holder['response'] = message
                        event.set()
                    continue
                method = message.get('method')
                if method == 'Fetch.requestPaused':
                    code = _extract_oauth_code_from_cdp_message(message)
                    req_id = (message.get('params') or {}).get('requestId')
                    if code:
                        self.code = code
                        fallback_deadline = None
                        if req_id:
                            try:
                                abort_cmd_id = self.send(
                                    'Fetch.failRequest',
                                    {'requestId': req_id, 'errorReason': 'Aborted'},
                                )
                                continue
                            except Exception:
                                pass
                        self.finished.set()
                        return
                    elif req_id:
                        try:
                            self.send('Fetch.continueRequest', {'requestId': req_id})
                        except Exception:
                            pass
                elif method in ('Network.requestWillBeSent', 'Page.frameNavigated', 'Page.navigatedWithinDocument'):
                    code = _extract_oauth_code_from_cdp_message(message)
                    if code:
                        self.code = code
                        if abort_cmd_id is None and fallback_deadline is None:
                            fallback_deadline = time.monotonic() + 0.35
        except Exception as exc:
            if not self._closed.is_set():
                self.error = exc
                self.finished.set()

    def close_browser(self):
        try:
            self.send('Browser.close', {})
        except Exception:
            pass

    def close(self):
        self._closed.set()
        self.websocket.close()
        if self._thread.is_alive():
            self._thread.join(timeout=1.0)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return int(sock.getsockname()[1])


_FIREFOX_EXE_NAMES = frozenset({
    'firefox.exe', 'firefox', 'zen.exe', 'zen', 'librewolf.exe', 'librewolf',
    'waterfox.exe', 'waterfox', 'floorp.exe', 'floorp',
})
_CHROMIUM_EXE_NAMES = frozenset({
    'chrome.exe', 'chrome', 'msedge.exe', 'msedge', 'brave.exe', 'brave',
    'opera.exe', 'opera', 'launcher.exe', 'vivaldi.exe', 'vivaldi',
    'chromium.exe', 'chromium', 'arc.exe', 'thorium.exe', 'comet.exe',
    'yandex.exe', 'browser.exe', 'iron.exe',
})


def _extract_exe_from_command(cmd_str: str) -> str:
    text = str(cmd_str or '').strip()
    if not text:
        return ''
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            cand = text[1:end]
            if Path(cand).is_file():
                return cand
    parts = text.split()
    for i in range(len(parts), 0, -1):
        cand = ' '.join(parts[:i]).strip('"')
        if cand.lower().endswith('.exe') and Path(cand).is_file():
            return cand
    return ''


def _get_default_browser_exe() -> str:
    """Resolve the user's Windows default HTTPS browser executable from the Registry."""
    if os.name != 'nt':
        return ''
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r'Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice',
        ) as key:
            prog_id, _ = winreg.QueryValueEx(key, 'ProgId')
        prog_id = str(prog_id or '').strip()
        if not prog_id:
            return ''
        for root, sub in (
            (winreg.HKEY_CURRENT_USER, f'Software\\Classes\\{prog_id}\\shell\\open\\command'),
            (winreg.HKEY_CLASSES_ROOT, f'{prog_id}\\shell\\open\\command'),
        ):
            try:
                with winreg.OpenKey(root, sub) as cmd_key:
                    raw_cmd, _ = winreg.QueryValueEx(cmd_key, '')
                exe = _extract_exe_from_command(raw_cmd)
                if exe:
                    return exe
            except OSError:
                continue
    except OSError:
        pass
    return ''


def _classify_browser(exe_path: str) -> str:
    name = Path(str(exe_path or '')).name.lower()
    if not name:
        return ''
    if name in _FIREFOX_EXE_NAMES or 'firefox' in name or 'librewolf' in name or 'waterfox' in name or 'floorp' in name or name == 'zen.exe':
        return 'firefox'
    if name in _CHROMIUM_EXE_NAMES or any(k in name for k in ('chrome', 'chromium', 'edge', 'brave', 'opera', 'vivaldi', 'thorium')):
        return 'chromium'
    return ''


def _find_firefox_browser() -> str:
    if sys.platform == 'darwin':
        for base in (Path('/Applications'), Path.home() / 'Applications'):
            for app_name, bin_name in (
                ('Firefox.app', 'firefox'),
                ('Zen Browser.app', 'zen'),
                ('LibreWolf.app', 'librewolf'),
                ('Waterfox.app', 'waterfox'),
            ):
                cand = base / app_name / 'Contents' / 'MacOS' / bin_name
                if cand.is_file():
                    return str(cand)
    rel_paths = (
        Path('Mozilla Firefox') / 'firefox.exe',
        Path('Zen Browser') / 'zen.exe',
        Path('LibreWolf') / 'librewolf.exe',
        Path('Waterfox') / 'waterfox.exe',
        Path('Ablaze Floorp') / 'floorp.exe',
    )
    for env_name in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = os.environ.get(env_name)
        if not base:
            continue
        for rel in rel_paths:
            candidate = Path(base) / rel
            if candidate.is_file():
                return str(candidate)
    for exe in ('firefox', 'firefox.exe'):
        found = shutil.which(exe)
        if found:
            return found
    return ''


def _find_chromium_browser() -> str:
    """Locate Chrome, Edge, Brave, or Chromium across Windows, macOS, and Linux."""
    if sys.platform == 'darwin':
        for base in (Path('/Applications'), Path.home() / 'Applications'):
            for app_name, bin_name in (
                ('Google Chrome.app', 'Google Chrome'),
                ('Brave Browser.app', 'Brave Browser'),
                ('Microsoft Edge.app', 'Microsoft Edge'),
                ('Chromium.app', 'Chromium'),
                ('Vivaldi.app', 'Vivaldi'),
                ('Arc.app', 'Arc'),
            ):
                cand = base / app_name / 'Contents' / 'MacOS' / bin_name
                if cand.is_file():
                    return str(cand)
    rel_paths = (
        Path('Google') / 'Chrome' / 'Application' / 'chrome.exe',
        Path('BraveSoftware') / 'Brave-Browser' / 'Application' / 'brave.exe',
        Path('Chromium') / 'Application' / 'chrome.exe',
        Path('Microsoft') / 'Edge' / 'Application' / 'msedge.exe',
        Path('Vivaldi') / 'Application' / 'vivaldi.exe',
    )
    for env_name in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
        base = os.environ.get(env_name)
        if not base:
            continue
        for rel in rel_paths:
            candidate = Path(base) / rel
            if candidate.is_file():
                return str(candidate)
    for exe in ('chrome', 'chrome.exe', 'brave', 'brave.exe', 'msedge', 'msedge.exe', 'chromium'):
        found = shutil.which(exe)
        if found:
            return found
    return ''


def _extract_oauth_code_from_bidi_message(message) -> str:
    """Extract the one-use Bandai callback code from a Firefox WebDriver BiDi event."""
    if not isinstance(message, dict):
        return ''
    params = message.get('params') or {}
    candidates = []
    if isinstance(params, dict):
        candidates.append(params.get('url'))
        req = params.get('request')
        if isinstance(req, dict):
            candidates.append(req.get('url'))
    for candidate in candidates:
        if not isinstance(candidate, str) or 'code=' not in candidate:
            continue
        code = _extract_bandai_callback_code(candidate)
        if _is_valid_bandai_oauth_code(code):
            return code
    return ''


class _BiDiBandaiCodeWatcher:
    """Intercepts the DB Legends Bandai callback in Firefox/Gecko via native WebDriver BiDi."""

    def __init__(self, websocket_url: str):
        self.websocket = _RawWebSocket(websocket_url, send_origin=False)
        self.code = ''
        self.error = None
        self.finished = threading.Event()
        self._closed = threading.Event()
        self._next_id = 1
        self._command_lock = threading.Lock()
        self._pending_commands = {}
        self.context_id = ''
        self._thread = threading.Thread(target=self._listen, name='LegendXBandaiBiDi', daemon=True)
        self._thread.start()
        try:
            self.send_and_wait('session.new', {'capabilities': {}}, timeout=6.0)
            tree = self.send_and_wait('browsingContext.getTree', {}, timeout=6.0)
            contexts = tree.get('contexts') or []
            if contexts and isinstance(contexts[0], dict):
                self.context_id = str(contexts[0].get('context') or '')
            if not self.context_id:
                created = self.send_and_wait('browsingContext.create', {'type': 'tab'}, timeout=6.0)
                self.context_id = str(created.get('context') or '')
            self.send_and_wait(
                'session.subscribe',
                {'events': ['network.beforeRequestSent', 'browsingContext.navigationStarted', 'browsingContext.contextDestroyed']},
                timeout=6.0,
            )
            self.send_and_wait(
                'network.addIntercept',
                {
                    'phases': ['beforeRequestSent'],
                    'urlPatterns': [{'type': 'pattern', 'hostname': BANDAI_CALLBACK_HOST}],
                },
                timeout=6.0,
            )
        except Exception:
            self.close()
            raise

    def send(self, method: str, params=None) -> int:
        with self._command_lock:
            command_id = self._next_id
            self._next_id += 1
        self.websocket.send_json({'id': command_id, 'method': method, 'params': params or {}})
        return command_id

    def send_and_wait(self, method: str, params=None, timeout: float = 6.0) -> dict:
        event = threading.Event()
        holder = {}
        with self._command_lock:
            command_id = self._next_id
            self._next_id += 1
            self._pending_commands[command_id] = (event, holder)
        try:
            self.websocket.send_json({'id': command_id, 'method': method, 'params': params or {}})
            if not event.wait(timeout):
                raise TimeoutError(f'Firefox BiDi did not confirm command {method}.')
            response = holder.get('response') or {}
            if response.get('type') == 'error':
                detail = response.get('message') or response.get('error') or response
                raise RuntimeError(f'Firefox BiDi {method} failed: {detail}')
            return response.get('result', {})
        finally:
            with self._command_lock:
                self._pending_commands.pop(command_id, None)

    def _listen(self):
        abort_cmd_id = None
        fallback_deadline = None
        try:
            while not self._closed.is_set():
                if abort_cmd_id is None and fallback_deadline is not None and time.monotonic() >= fallback_deadline:
                    self.finished.set()
                    return
                poll_timeout = 0.1 if (fallback_deadline is not None or abort_cmd_id is not None) else 0.5
                try:
                    message = self.websocket.receive_json(poll_timeout=poll_timeout)
                except socket.timeout:
                    if abort_cmd_id is not None or (
                        fallback_deadline is not None and time.monotonic() >= fallback_deadline
                    ):
                        self.finished.set()
                        return
                    continue
                command_id = message.get('id') if isinstance(message, dict) else None
                if command_id is not None:
                    if abort_cmd_id is not None and command_id == abort_cmd_id:
                        self.finished.set()
                        return
                    with self._command_lock:
                        pending = self._pending_commands.get(command_id)
                    if pending is not None:
                        event, holder = pending
                        holder['response'] = message
                        event.set()
                    continue
                if message.get('type') != 'event':
                    continue
                method = message.get('method')
                params = message.get('params') or {}
                if method == 'browsingContext.contextDestroyed':
                    if self.context_id and params.get('context') == self.context_id and not self.code:
                        self.error = ConnectionError('Browser closed the Bandai login page.')
                        self.finished.set()
                        return
                    continue
                if method in ('network.beforeRequestSent', 'browsingContext.navigationStarted'):
                    code = _extract_oauth_code_from_bidi_message(message)
                    is_blocked = bool(params.get('isBlocked'))
                    req_obj = params.get('request') if isinstance(params.get('request'), dict) else {}
                    req_id = req_obj.get('request')
                    if code:
                        self.code = code
                        if is_blocked and req_id:
                            fallback_deadline = None
                            try:
                                abort_cmd_id = self.send('network.failRequest', {'request': req_id})
                                continue
                            except Exception:
                                pass
                            self.finished.set()
                            return
                        elif abort_cmd_id is None and fallback_deadline is None:
                            fallback_deadline = time.monotonic() + 0.35
                    elif is_blocked and req_id:
                        try:
                            self.send('network.continueRequest', {'request': req_id})
                        except Exception:
                            pass
        except Exception as exc:
            if not self._closed.is_set():
                self.error = exc
                self.finished.set()

    def close_browser(self):
        try:
            self.send('browser.close', {})
        except Exception:
            pass

    def close(self):
        self._closed.set()
        self.websocket.close()
        if self._thread.is_alive():
            self._thread.join(timeout=1.0)


def _open_bidi_bandai_watcher(port: int, timeout: float = 15.0) -> _BiDiBandaiCodeWatcher:
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            return _BiDiBandaiCodeWatcher(f'ws://127.0.0.1:{port}/session')
        except Exception as exc:
            last_error = exc
        time.sleep(0.15)
    raise RuntimeError(f'Could not connect to local Firefox BiDi: {last_error}')


def _complete_bandai_oauth_firefox(browser_exe: str, url: str, timeout: float = 300.0) -> str:
    debug_port = _find_free_port()
    profile_dir = tempfile.mkdtemp(prefix='legendx_bnid_ff_')
    try:
        user_js = Path(profile_dir) / 'user.js'
        ua_escaped = BANDAI_WEBVIEW_USER_AGENT.replace('\\', '\\\\').replace('"', '\\"')
        user_js.write_text(
            f'user_pref("general.useragent.override", "{ua_escaped}");\n'
            'user_pref("browser.shell.checkDefaultBrowser", false);\n'
            'user_pref("browser.startup.homepage_override.mstone", "ignore");\n'
            'user_pref("datareporting.policy.firstRunURL", "");\n'
            'user_pref("browser.tabs.warnOnClose", false);\n'
            'user_pref("remote.active-protocols", 1);\n',
            encoding='utf-8',
        )
    except OSError:
        pass

    cmd = [
        browser_exe,
        '--no-remote',
        '-profile', profile_dir,
        f'--remote-debugging-port={debug_port}',
        '-width', '480',
        '-height', '820',
        'about:blank',
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    watcher = None
    try:
        watcher = _open_bidi_bandai_watcher(debug_port, timeout=15.0)
        watcher.send(
            'browsingContext.navigate',
            {'context': watcher.context_id, 'url': str(url), 'wait': 'none'},
        )
        try:
            watcher.send('browsingContext.activate', {'context': watcher.context_id})
        except Exception:
            pass
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            if watcher.finished.wait(timeout=0.5):
                break
        if watcher.code:
            return watcher.code
        if watcher.error is not None:
            if isinstance(watcher.error, ConnectionError):
                raise RuntimeError('Bandai Namco login window was closed before completing sign-in.')
            raise RuntimeError(f'Bandai Namco browser session error: {watcher.error}')
        raise RuntimeError('Bandai Namco login timed out.')
    finally:
        if watcher is not None:
            try:
                watcher.close_browser()
            except Exception:
                pass
            try:
                watcher.close()
            except Exception:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


_INTERNAL_PAGE_PREFIXES = (
    'edge://',
    'chrome://',
    'chrome-search://',
    'chrome-extension://',
    'devtools://',
    'extension://',
)


def _is_usable_login_target(target: dict) -> bool:
    if not isinstance(target, dict):
        return False
    if target.get('type') != 'page' or not target.get('webSocketDebuggerUrl'):
        return False
    turl = str(target.get('url') or '').strip().lower()
    if any(turl.startswith(prefix) for prefix in _INTERNAL_PAGE_PREFIXES):
        return False
    return True


def _devtools_alive(debugger_address: str) -> bool:
    try:
        req = Request(f'http://{debugger_address}/json/version', method='GET')
        with urlopen(req, timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def _open_cdp_bandai_watcher(debugger_address: str, timeout: float = 15.0) -> _CdpBandaiCodeWatcher:
    deadline = time.monotonic() + timeout
    last_error = None
    fallback_ws = None
    created_tab = False
    while time.monotonic() < deadline:
        try:
            req = Request(f'http://{debugger_address}/json/list', method='GET')
            with urlopen(req, timeout=1.5) as resp:
                targets = json.loads(resp.read().decode('utf-8'))
            # Prefer a real app/page target (about:blank or http/https), skipping
            # hidden Edge/Chrome internal targets like edge://newtab/ that auto-close.
            usable = [t for t in targets if _is_usable_login_target(t)]
            if usable:
                return _CdpBandaiCodeWatcher(usable[0]['webSocketDebuggerUrl'])
            # If DevTools is up with only internal NTP/welcome tabs, open a clean about:blank tab.
            if targets and not created_tab and time.monotonic() > (deadline - timeout + 1.5):
                created_tab = True
                try:
                    new_req = Request(f'http://{debugger_address}/json/new?about:blank', method='PUT')
                    with urlopen(new_req, timeout=2.0) as nresp:
                        ntarget = json.loads(nresp.read().decode('utf-8'))
                    if isinstance(ntarget, dict) and ntarget.get('webSocketDebuggerUrl'):
                        return _CdpBandaiCodeWatcher(ntarget['webSocketDebuggerUrl'])
                except Exception:
                    try:
                        new_req = Request(f'http://{debugger_address}/json/new?about:blank', method='GET')
                        with urlopen(new_req, timeout=2.0) as nresp:
                            ntarget = json.loads(nresp.read().decode('utf-8'))
                        if isinstance(ntarget, dict) and ntarget.get('webSocketDebuggerUrl'):
                            return _CdpBandaiCodeWatcher(ntarget['webSocketDebuggerUrl'])
                    except Exception as nexc:
                        last_error = nexc
            # Remember any page target as last-resort fallback near deadline
            pages = [t for t in targets if t.get('type') == 'page' and t.get('webSocketDebuggerUrl')]
            if pages:
                fallback_ws = pages[0]['webSocketDebuggerUrl']
        except Exception as exc:
            last_error = exc
        time.sleep(0.15)
    if fallback_ws:
        return _CdpBandaiCodeWatcher(fallback_ws)
    raise RuntimeError(f'Could not connect to local browser DevTools: {last_error}')


def _complete_bandai_oauth_chromium(browser_exe: str, url: str, timeout: float = 300.0) -> str:
    debug_port = _find_free_port()
    profile_dir = tempfile.mkdtemp(prefix='legendx_bnid_')
    cmd = [
        browser_exe,
        f'--remote-debugging-port={debug_port}',
        '--remote-allow-origins=*',
        f'--user-data-dir={profile_dir}',
        f'--user-agent={BANDAI_WEBVIEW_USER_AGENT}',
        '--lang=en-GB',
        '--window-size=480,820',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-extensions',
        '--disable-sync',
        '--disable-background-networking',
        '--disable-background-mode',
        '--disable-features=msEdgeSidebarV2,EdgePreloadNewTabPage',
        'about:blank',
    ]

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    watcher = None
    debugger_addr = f'127.0.0.1:{debug_port}'
    try:
        watcher = _open_cdp_bandai_watcher(debugger_addr, timeout=15.0)
        watcher.send('Page.navigate', {'url': str(url)})
        try:
            watcher.send('Page.bringToFront', {})
        except Exception:
            pass
        deadline = time.monotonic() + float(timeout)
        while time.monotonic() < deadline:
            if watcher.finished.wait(timeout=0.25):
                break
            if proc.poll() is not None and not _devtools_alive(debugger_addr):
                break
        if watcher.code:
            return watcher.code
        if watcher.error is not None:
            if isinstance(watcher.error, ConnectionError):
                raise RuntimeError('Bandai Namco login window was closed before completing sign-in.')
            raise RuntimeError(f'Bandai Namco browser session error: {watcher.error}')
        if proc.poll() is not None:
            raise RuntimeError('Bandai Namco login window was closed before completing sign-in.')
        raise RuntimeError('Bandai Namco login timed out.')
    finally:
        if watcher is not None:
            try:
                watcher.close_browser()
            except Exception:
                pass
            try:
                watcher.close()
            except Exception:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


def complete_bandai_oauth_in_browser(
    url: str,
    title: str = 'LegendX - Bandai ID',
    timeout: float = 300.0,
) -> str:
    """Open Bandai Namco ID login 100% locally in the user's default browser and capture the one-use OAuth code.

    Automatically uses the Windows default HTTPS browser first (Firefox/Zen/LibreWolf
    via native WebDriver BiDi, or Chrome/Brave/Opera/Vivaldi/Edge/Chromium via CDP),
    falling back to any installed Chromium or Firefox browser if needed.
    """
    candidates = []
    default_exe = _get_default_browser_exe()
    if default_exe:
        default_kind = _classify_browser(default_exe)
        if default_kind:
            candidates.append((default_kind, default_exe))

    chromium_exe = _find_chromium_browser()
    if chromium_exe and all(os.path.normcase(p) != os.path.normcase(chromium_exe) for _, p in candidates):
        candidates.append(('chromium', chromium_exe))

    firefox_exe = _find_firefox_browser()
    if firefox_exe and all(os.path.normcase(p) != os.path.normcase(firefox_exe) for _, p in candidates):
        candidates.append(('firefox', firefox_exe))

    if not candidates:
        raise RuntimeError(
            'A supported browser (Firefox, Chrome, Brave, Edge, Opera, or Vivaldi) is required for local Bandai Namco login.'
        )

    last_startup_err = None
    for kind, exe in candidates:
        try:
            if kind == 'firefox':
                return _complete_bandai_oauth_firefox(exe, url, timeout=timeout)
            return _complete_bandai_oauth_chromium(exe, url, timeout=timeout)
        except RuntimeError as exc:
            msg = str(exc).lower()
            # If the user closed the window or timed out, never reopen a second browser!
            if 'closed before completing' in msg or 'timed out' in msg:
                raise
            last_startup_err = exc
    raise last_startup_err or RuntimeError('Could not open a local browser for Bandai Namco login.')


def _extract_google_callback_code(value: str, redirect_prefix: str = '') -> str:
    """Extract OAuth2 authorization code from a com.googleusercontent.apps.<id>:/oauth2callback?code=... URL."""
    raw = str(value or '').strip()
    if not raw:
        return ''
    low = raw.lower()
    pref = str(redirect_prefix or 'com.googleusercontent.apps.').strip().lower()
    if pref and pref not in low:
        return ''
    if 'code=' not in low:
        return ''
    parsed = urlparse(raw)
    query = parse_qs(parsed.query)
    vals = query.get('code') or ()
    if vals and vals[0].strip():
        return unquote(vals[0].strip())
    m = re.search(r'[?&]code=([^&\s"\'<>]+)', raw)
    if m:
        return unquote(m.group(1).strip())
    return ''


def _extract_google_code_from_cdp_message(message, redirect_prefix: str = '') -> str:
    if not isinstance(message, dict):
        return ''
    params = message.get('params') or {}
    if not isinstance(params, dict):
        return ''
    candidates = [params.get('documentURL'), params.get('url')]
    for container_name in ('request', 'response', 'redirectResponse', 'frame'):
        container = params.get(container_name)
        if isinstance(container, dict):
            candidates.append(container.get('url'))
            hdrs = container.get('headers')
            if isinstance(hdrs, dict):
                for hk, hv in hdrs.items():
                    if str(hk).lower() == 'location' and isinstance(hv, str):
                        candidates.append(hv)
    hdrs_top = params.get('headers')
    if isinstance(hdrs_top, dict):
        for hk, hv in hdrs_top.items():
            if str(hk).lower() == 'location' and isinstance(hv, str):
                candidates.append(hv)
    for cand in candidates:
        if isinstance(cand, str):
            code = _extract_google_callback_code(cand, redirect_prefix=redirect_prefix)
            if code:
                return code
    return ''


def _complete_google_oauth_chromium(
    browser_exe: str,
    url: str,
    redirect_prefix: str = '',
    timeout: float = 300.0,
) -> str:
    debug_port = _find_free_port()
    profile_dir = tempfile.mkdtemp(prefix='legendx_google_')
    cmd = [
        browser_exe,
        f'--remote-debugging-port={debug_port}',
        '--remote-allow-origins=*',
        f'--user-data-dir={profile_dir}',
        '--lang=en-US',
        '--window-size=520,760',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-extensions',
        '--disable-sync',
        '--disable-background-networking',
        '--disable-background-mode',
        '--disable-blink-features=AutomationControlled',
        '--disable-features=msEdgeSidebarV2,EdgePreloadNewTabPage',
        'about:blank',
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    debugger_addr = f'127.0.0.1:{debug_port}'
    ws = None
    try:
        # Wait for usable DevTools page target (skip Edge NTP / sidebar / extension targets)
        ws_url = ''
        t_start = time.monotonic()
        while (time.monotonic() - t_start) < 15.0:
            try:
                with urlopen(f'http://{debugger_addr}/json', timeout=2.0) as resp:
                    targets = json.loads(resp.read().decode('utf-8', 'replace'))
                usable = [t for t in targets if isinstance(t, dict) and _is_usable_login_target(t)]
                if not usable:
                    usable = [t for t in targets if isinstance(t, dict) and t.get('type') == 'page' and t.get('webSocketDebuggerUrl')]
                if usable:
                    ws_url = str(usable[0]['webSocketDebuggerUrl'])
                    break
            except Exception:
                time.sleep(0.2)
        if not ws_url:
            raise RuntimeError('Could not connect to browser DevTools for Google sign-in.')

        ws = _RawWebSocket(ws_url, timeout=1.0)
        seq = [1]

        def _send(method, params=None):
            mid = seq[0]
            seq[0] += 1
            ws.send_json({'id': mid, 'method': method, 'params': params or {}})

        _send('Page.enable')
        _send('Network.enable')
        try:
            _send('Fetch.enable', {'patterns': [{'urlPattern': '*oauth2callback*'}]})
        except Exception:
            pass
        _send('Page.navigate', {'url': str(url)})
        try:
            _send('Page.bringToFront', {})
        except Exception:
            pass

        deadline = time.monotonic() + float(timeout)
        last_target_poll = 0.0
        while time.monotonic() < deadline:
            if proc.poll() is not None and not _devtools_alive(debugger_addr):
                raise RuntimeError('Google sign-in window was closed before completing sign-in.')
            now = time.monotonic()
            if (now - last_target_poll) >= 0.8:
                last_target_poll = now
                try:
                    with urlopen(f'http://{debugger_addr}/json', timeout=1.0) as resp:
                        for t in json.loads(resp.read().decode('utf-8', 'replace')):
                            if isinstance(t, dict):
                                t_code = _extract_google_callback_code(t.get('url', ''), redirect_prefix=redirect_prefix)
                                if t_code:
                                    return t_code
                except Exception:
                    pass
            try:
                msg = ws.receive_json(poll_timeout=0.4)
            except (TimeoutError, socket.timeout):
                continue
            except Exception:
                if proc.poll() is not None:
                    raise RuntimeError('Google sign-in window was closed before completing sign-in.')
                continue
            if not isinstance(msg, dict):
                continue
            code = _extract_google_code_from_cdp_message(msg, redirect_prefix=redirect_prefix)
            if code:
                return code
            if msg.get('method') == 'Fetch.requestPaused':
                req_id = (msg.get('params') or {}).get('requestId')
                if req_id:
                    try:
                        _send('Fetch.continueRequest', {'requestId': req_id})
                    except Exception:
                        pass
        raise RuntimeError('Google sign-in timed out.')
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        try:
            _close_cdp_browser(debugger_addr)
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


def complete_google_oauth_in_browser(
    url: str,
    redirect_prefix: str = '',
    title: str = 'LegendX — Sign in with Google',
    timeout: float = 300.0,
) -> str:
    """Open Google OAuth2 locally in Chrome/Edge/Brave/Chromium and capture the custom-scheme callback code."""
    candidates = []
    default_exe = _get_default_browser_exe()
    if default_exe and _classify_browser(default_exe) == 'chromium':
        candidates.append(default_exe)
    chromium_exe = _find_chromium_browser()
    if chromium_exe and all(os.path.normcase(p) != os.path.normcase(chromium_exe) for p in candidates):
        candidates.append(chromium_exe)
    if not candidates:
        raise RuntimeError(
            'A Chromium browser (Chrome, Edge, Brave, Opera, or Vivaldi) is required for native Google sign-in.'
        )
    last_err = None
    for exe in candidates:
        try:
            return _complete_google_oauth_chromium(exe, url, redirect_prefix=redirect_prefix, timeout=timeout)
        except RuntimeError as exc:
            msg = str(exc).lower()
            if 'closed before completing' in msg or 'timed out' in msg:
                raise
            last_err = exc
    raise last_err or RuntimeError('Could not open a local browser for Google sign-in.')


def _complete_google_embedded_chromium(
    browser_exe: str,
    url: str = 'https://accounts.google.com/EmbeddedSetup',
    timeout: float = 300.0,
) -> str:
    """Open Google EmbeddedSetup in a clean Chromium window and capture the `oauth_token` cookie via CDP."""
    profile_dir = tempfile.mkdtemp(prefix='legendx_gemb_')
    debug_port = _free_local_port()
    cmd = [
        browser_exe,
        f'--remote-debugging-port={debug_port}',
        '--remote-allow-origins=*',
        f'--user-data-dir={profile_dir}',
        '--lang=en-US',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-default-apps',
        '--disable-extensions',
        '--disable-sync',
        '--disable-background-networking',
        '--disable-background-mode',
        '--disable-blink-features=AutomationControlled',
        '--disable-features=msEdgeSidebarV2,EdgePreloadNewTabPage',
        '--new-window',
        '--window-size=520,760',
        'about:blank',
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    debugger_addr = f'127.0.0.1:{debug_port}'
    ws = None
    try:
        ws_url = ''
        t_start = time.monotonic()
        while (time.monotonic() - t_start) < 15.0:
            try:
                with urlopen(f'http://{debugger_addr}/json', timeout=2.0) as resp:
                    targets = json.loads(resp.read().decode('utf-8', 'replace'))
                usable = [t for t in targets if isinstance(t, dict) and _is_usable_login_target(t)]
                if not usable:
                    usable = [t for t in targets if isinstance(t, dict) and t.get('type') == 'page' and t.get('webSocketDebuggerUrl')]
                if usable:
                    ws_url = str(usable[0]['webSocketDebuggerUrl'])
                    break
            except Exception:
                time.sleep(0.2)
        if not ws_url:
            raise RuntimeError('Could not connect to browser DevTools for Google sign-in.')

        ws = _RawWebSocket(ws_url, timeout=1.0)
        seq = [1]

        def _send(method, params=None):
            mid = seq[0]
            seq[0] += 1
            ws.send_json({'id': mid, 'method': method, 'params': params or {}})
            return mid

        _send('Page.enable')
        _send('Network.enable')
        _send('Page.navigate', {'url': str(url or 'https://accounts.google.com/EmbeddedSetup')})
        try:
            _send('Page.bringToFront', {})
        except Exception:
            pass

        deadline = time.monotonic() + float(timeout)
        last_poll = 0.0
        cookie_req_ids = set()
        while time.monotonic() < deadline:
            if proc.poll() is not None and not _devtools_alive(debugger_addr):
                raise RuntimeError('Google sign-in window was closed before completing sign-in.')
            now = time.monotonic()
            if (now - last_poll) >= 0.6:
                last_poll = now
                try:
                    cid = _send('Network.getAllCookies', {})
                    cookie_req_ids.add(cid)
                except Exception:
                    pass
            try:
                msg = ws.receive_json(poll_timeout=0.35)
            except (TimeoutError, socket.timeout):
                continue
            except Exception:
                if proc.poll() is not None:
                    raise RuntimeError('Google sign-in window was closed before completing sign-in.')
                continue
            if not isinstance(msg, dict):
                continue
            mid = msg.get('id')
            if mid in cookie_req_ids:
                cookie_req_ids.discard(mid)
                cookies = (msg.get('result') or {}).get('cookies') or []
                for c in cookies:
                    if not isinstance(c, dict):
                        continue
                    if str(c.get('name') or '') == 'oauth_token':
                        val = str(c.get('value') or '').strip()
                        if val:
                            return json.dumps({'oauth_token': val, 'email': ''})
        raise RuntimeError('Google sign-in timed out.')
    finally:
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        try:
            _close_cdp_browser(debugger_addr)
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)


def complete_google_embedded_in_browser(
    url: str = 'https://accounts.google.com/EmbeddedSetup',
    title: str = 'LegendX — Sign in with Google',
    timeout: float = 300.0,
) -> str:
    """Open Google EmbeddedSetup locally in Chrome/Edge/Brave/Chromium and capture the `oauth_token` cookie."""
    candidates = []
    default_exe = _get_default_browser_exe()
    if default_exe and _classify_browser(default_exe) == 'chromium':
        candidates.append(default_exe)
    chromium_exe = _find_chromium_browser()
    if chromium_exe and all(os.path.normcase(p) != os.path.normcase(chromium_exe) for p in candidates):
        candidates.append(chromium_exe)
    if not candidates:
        raise RuntimeError(
            'A Chromium browser (Chrome, Edge, Brave, Opera, or Vivaldi) is required for native Google sign-in.'
        )
    last_err = None
    for exe in candidates:
        try:
            return _complete_google_embedded_chromium(exe, url=url, timeout=timeout)
        except RuntimeError as exc:
            msg = str(exc).lower()
            if 'closed before completing' in msg or 'timed out' in msg:
                raise
            last_err = exc
    raise last_err or RuntimeError('Could not open a local browser for Google sign-in.')
