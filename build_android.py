"""Standalone Android APK builder for LegendX Hub (Capacitor + Gradle).

Builds a ready-to-install signed Android APK from ``mobile_app/``, saves it to
``releases/android/LegendX.apk`` and publishes it to ``releases/server/updates/LegendX.apk``.
Automatically cleans all temporary build files and caches at the end of every build.

Usage:
    python build_android.py             # Build signed release APK (default)
    python build_android.py --debug     # Build debug APK
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CLIENT_DIR = ROOT / 'client'
SERVER_CERT = ROOT / 'server' / 'server_cert.pem'
MOBILE_DIR = ROOT / 'mobile_app'
RELEASE_ANDROID = ROOT / 'releases' / 'android'
RELEASE_UPDATES = ROOT / 'releases' / 'server' / 'updates'

for _p in (str(CLIENT_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    from gui.auto_updater import CLIENT_VERSION
except Exception:
    import re as _ver_re
    _au = ROOT / 'gui' / 'auto_updater.py'
    _m = _ver_re.search(r"CLIENT_VERSION\s*=\s*['\"]([^'\"]+)['\"]", _au.read_text(encoding='utf-8')) if _au.is_file() else None
    CLIENT_VERSION = _m.group(1) if _m else '2.0.3'
from utils import license_client


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _run(cmd: list[str], cwd: Path, env: dict | None = None):
    print(f'> {" ".join(cmd)}', flush=True)
    subprocess.run(cmd, cwd=str(cwd), env=env, check=True)


def _npm_bin(name: str) -> str:
    if os.name == 'nt':
        found = shutil.which(f'{name}.cmd') or shutil.which(name)
    else:
        found = shutil.which(name)
    if not found:
        raise FileNotFoundError(f"Required tool '{name}' not found in PATH. Install Node.js 18+.")
    return found


def _find_android_sdk() -> Path:
    for env_key in ('ANDROID_HOME', 'ANDROID_SDK_ROOT'):
        val = str(os.environ.get(env_key) or '').strip()
        if val and Path(val).is_dir():
            return Path(val)
    candidates = []
    if os.name == 'nt':
        local_app = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        candidates.append(Path(local_app) / 'Android' / 'Sdk')
    elif sys.platform == 'darwin':
        candidates.append(Path.home() / 'Library' / 'Android' / 'sdk')
    else:
        candidates.append(Path.home() / 'Android' / 'Sdk')
        candidates.append(Path('/usr/local/lib/android/sdk'))
    for cand in candidates:
        if cand.is_dir():
            return cand
    raise FileNotFoundError(
        'Android SDK not found. Set ANDROID_HOME or install Android Studio SDK.'
    )


def _find_compatible_jdk() -> Path | None:
    """Prefer JDK 21 or JDK 17 (Gradle 8 / Capacitor 6 compatibility over JDK 25+)."""
    candidates: list[Path] = []
    if os.name == 'nt':
        pf = Path(os.environ.get('PROGRAMFILES') or r'C:\Program Files')
        for vendor in ('Eclipse Adoptium', 'Zulu', 'Java', 'Microsoft', 'Amazon Corretto'):
            vdir = pf / vendor
            if vdir.is_dir():
                for child in sorted(vdir.iterdir(), reverse=True):
                    if (child / 'bin' / 'java.exe').is_file():
                        candidates.append(child)
    elif sys.platform == 'darwin':
        jvms = Path('/Library/Java/JavaVirtualMachines')
        if jvms.is_dir():
            for child in sorted(jvms.iterdir(), reverse=True):
                home = child / 'Contents' / 'Home'
                if (home / 'bin' / 'java').is_file():
                    candidates.append(home)

    # Prefer JDK 21, then JDK 17
    for pref in ('21', '17'):
        for cand in candidates:
            name = cand.name.lower()
            if pref in name and 'jre' not in name:
                return cand
    env_jh = str(os.environ.get('JAVA_HOME') or '').strip()
    if env_jh and Path(env_jh).is_dir():
        return Path(env_jh)
    return candidates[0] if candidates else None


def _find_build_tool(sdk_dir: Path, tool_name: str) -> Path | None:
    bt_root = sdk_dir / 'build-tools'
    if not bt_root.is_dir():
        return None
    suffixes = ('.bat', '.exe', '') if os.name == 'nt' else ('',)
    for ver_dir in sorted(bt_root.iterdir(), reverse=True):
        if not ver_dir.is_dir():
            continue
        for sfx in suffixes:
            cand = ver_dir / f'{tool_name}{sfx}'
            if cand.is_file():
                return cand
    return None


def _ensure_keystore(ks_path: Path, java_home: Path | None) -> tuple[str, str, str]:
    alias = 'legendx'
    store_pass = 'legendx2026'
    key_pass = 'legendx2026'
    if ks_path.is_file():
        return alias, store_pass, key_pass
    ks_path.parent.mkdir(parents=True, exist_ok=True)
    keytool = None
    if java_home:
        cand = java_home / 'bin' / ('keytool.exe' if os.name == 'nt' else 'keytool')
        if cand.is_file():
            keytool = str(cand)
    keytool = keytool or shutil.which('keytool')
    if not keytool:
        raise FileNotFoundError('keytool not found (required to sign release APK).')
    _run(
        [
            keytool, '-genkeypair', '-v',
            '-keystore', str(ks_path),
            '-alias', alias,
            '-keyalg', 'RSA',
            '-keysize', '2048',
            '-validity', '10000',
            '-storepass', store_pass,
            '-keypass', key_pass,
            '-dname', 'CN=LegendX, OU=Mobile, O=LegendX, L=Global, S=Global, C=US',
        ],
        cwd=ks_path.parent,
    )
    return alias, store_pass, key_pass


def _sign_and_align_apk(unsigned_apk: Path, final_apk: Path, sdk_dir: Path, java_home: Path | None, env: dict):
    ks_path = RELEASE_ANDROID / 'legendx-release.jks'
    alias, store_pass, key_pass = _ensure_keystore(ks_path, java_home)
    zipalign = _find_build_tool(sdk_dir, 'zipalign')
    apksigner = _find_build_tool(sdk_dir, 'apksigner')
    if not apksigner:
        shutil.copy2(unsigned_apk, final_apk)
        print('[WARN] apksigner not found in Android SDK build-tools; copied unsigned APK.', flush=True)
        return
    work_apk = unsigned_apk.with_name('app-aligned.apk')
    if zipalign:
        _run([str(zipalign), '-f', '-p', '4', str(unsigned_apk), str(work_apk)], cwd=unsigned_apk.parent, env=env)
    else:
        shutil.copy2(unsigned_apk, work_apk)
    _run(
        [
            str(apksigner), 'sign',
            '--ks', str(ks_path),
            '--ks-key-alias', alias,
            '--ks-pass', f'pass:{store_pass}',
            '--key-pass', f'pass:{key_pass}',
            '--out', str(final_apk),
            str(work_apk),
        ],
        cwd=unsigned_apk.parent,
        env=env,
    )
    # Remove any .idsig sidecar file generated next to the signed APK
    idsig = final_apk.with_name(final_apk.name + '.idsig')
    if idsig.is_file():
        idsig.unlink(missing_ok=True)


def cleanup_android_temp():
    """Remove all temporary Capacitor/Gradle/Node build artifacts & Python caches."""
    print('Cleaning Android temporary build files & caches...', flush=True)
    for rel in (
        MOBILE_DIR / 'android',
        MOBILE_DIR / 'node_modules',
        MOBILE_DIR / '.gradle',
        MOBILE_DIR / 'package-lock.json',
    ):
        if rel.is_dir():
            shutil.rmtree(rel, ignore_errors=True)
        elif rel.is_file():
            try:
                rel.unlink(missing_ok=True)
            except OSError:
                pass
    for pycache in ROOT.rglob('__pycache__'):
        if '.git' in pycache.parts or '.venv' in pycache.parts:
            continue
        shutil.rmtree(pycache, ignore_errors=True)


def _sync_mobile_config(version: str) -> tuple[str, str]:
    """Sync mobile_app version & exact sealed server URL from desktop license_client."""
    server_url = license_client._default_server_url().rstrip('/')
    cert_pin = str(license_client.SERVER_CERT_PIN_SHA256 or '').strip().upper()
    pkg_path = MOBILE_DIR / 'package.json'
    if pkg_path.is_file():
        try:
            pkg = json.loads(pkg_path.read_text(encoding='utf-8'))
            if pkg.get('version') != version:
                pkg['version'] = version
                pkg_path.write_text(json.dumps(pkg, indent=2) + '\n', encoding='utf-8')
        except Exception:
            pass
    idx_path = MOBILE_DIR / 'www' / 'index.html'
    if idx_path.is_file():
        import re
        html = idx_path.read_text(encoding='utf-8')
        html = re.sub(r"const APP_VERSION = '[^']*';", f"const APP_VERSION = '{version}';", html)
        html = re.sub(r"const SERVER_URL = '[^']*';", f"const SERVER_URL = '{server_url}';", html)
        idx_path.write_text(html, encoding='utf-8')
    return server_url, cert_pin


def _prepare_android_icons(android_dir: Path):
    """Replace stock Capacitor launcher icons & splash with official LegendX icon."""
    icon_src = ROOT / 'assets' / 'resources' / 'icons' / 'LegendX.png'
    if not icon_src.is_file():
        return
    res_dir = android_dir / 'app' / 'src' / 'main' / 'res'
    try:
        from PIL import Image
        with Image.open(icon_src) as im:
            im = im.convert('RGBA')
            # Adaptive + legacy mipmap densities
            densities = {
                'mipmap-mdpi': (48, 108),
                'mipmap-hdpi': (72, 162),
                'mipmap-xhdpi': (96, 216),
                'mipmap-xxhdpi': (144, 324),
                'mipmap-xxxhdpi': (192, 432),
            }
            for folder, (legacy_px, fg_px) in densities.items():
                mdir = res_dir / folder
                if not mdir.is_dir():
                    continue
                # Legacy square + round icons on pure white
                leg = Image.new('RGBA', (legacy_px, legacy_px), (255, 255, 255, 255))
                pad = max(2, int(legacy_px * 0.10))
                fg_leg = im.resize((legacy_px - 2 * pad, legacy_px - 2 * pad), Image.Resampling.LANCZOS)
                leg.paste(fg_leg, (pad, pad), fg_leg)
                leg.save(mdir / 'ic_launcher.png', format='PNG')
                leg.save(mdir / 'ic_launcher_round.png', format='PNG')

                # Adaptive foreground (transparent padding around 64% safe zone)
                fg_canvas = Image.new('RGBA', (fg_px, fg_px), (0, 0, 0, 0))
                inner = int(fg_px * 0.62)
                fg_inner = im.resize((inner, inner), Image.Resampling.LANCZOS)
                off = (fg_px - inner) // 2
                fg_canvas.paste(fg_inner, (off, off), fg_inner)
                fg_canvas.save(mdir / 'ic_launcher_foreground.png', format='PNG')

            # Clean vector override if any so @mipmap/ic_launcher_foreground is always used
            v24 = res_dir / 'drawable-v24' / 'ic_launcher_foreground.xml'
            if v24.is_file():
                v24.unlink(missing_ok=True)

            # Ceramic White splash screens matching LegendX brand
            for sp_path in res_dir.rglob('splash.png'):
                try:
                    with Image.open(sp_path) as existing:
                        w, h = existing.size
                    sp = Image.new('RGB', (w, h), (247, 249, 252))
                    sz = max(64, int(min(w, h) * 0.28))
                    logo = im.resize((sz, sz), Image.Resampling.LANCZOS)
                    sp.paste(logo, ((w - sz) // 2, (h - sz) // 2), logo)
                    sp.save(sp_path, format='PNG')
                except Exception:
                    pass
        print('[OK] Installed LegendX Android launcher icons & Ceramic White splash screens.', flush=True)
    except Exception as exc:
        print(f'[WARN] Could not generate Android icons: {exc}', flush=True)


def _configure_android_tls_pinning(android_dir: Path, cert_pin: str):
    """Embed server_cert.pem + network_security_config + exact SHA-256 WebView cert pinning."""
    res_dir = android_dir / 'app' / 'src' / 'main' / 'res'
    xml_dir = res_dir / 'xml'
    raw_dir = res_dir / 'raw'
    xml_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    has_cert = SERVER_CERT.is_file()
    if has_cert:
        shutil.copy2(SERVER_CERT, raw_dir / 'legendx_server.pem')
        nsc_xml = """<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="false">
        <trust-anchors>
            <certificates src="system" />
            <certificates src="@raw/legendx_server" />
        </trust-anchors>
    </base-config>
</network-security-config>
"""
        (xml_dir / 'network_security_config.xml').write_text(nsc_xml, encoding='utf-8')

        manifest_path = android_dir / 'app' / 'src' / 'main' / 'AndroidManifest.xml'
        if manifest_path.is_file():
            manifest = manifest_path.read_text(encoding='utf-8')
            changed = False
            if 'android:networkSecurityConfig' not in manifest:
                manifest = manifest.replace(
                    '<application',
                    '<application\n        android:networkSecurityConfig="@xml/network_security_config"',
                    1,
                )
                changed = True
            if 'REQUEST_INSTALL_PACKAGES' not in manifest:
                manifest = manifest.replace(
                    '<application',
                    '<uses-permission android:name="android.permission.REQUEST_INSTALL_PACKAGES" />\n    <application',
                    1,
                )
                changed = True
            if changed:
                manifest_path.write_text(manifest, encoding='utf-8')

    # Generate native BuyerIpRelay.java + MainActivity.java (TLS SHA-256 pinning + IP Relay + In-App CAPTCHA WebView)
    pkg_dir = android_dir / 'app' / 'src' / 'main' / 'java' / 'com' / 'legendx' / 'hub'
    main_act = pkg_dir / 'MainActivity.java'
    if main_act.is_file() and cert_pin:
        from urllib.parse import urlparse
        parsed_srv = urlparse(license_client._default_server_url().rstrip('/'))
        srv_host = parsed_srv.hostname or '94.130.238.182'
        srv_port = int(parsed_srv.port or 8787)

        relay_java = f"""package com.legendx.hub;

import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;
import org.json.JSONObject;

public class BuyerIpRelay {{
    private static final int MSG_OPEN = 1;
    private static final int MSG_OPEN_OK = 2;
    private static final int MSG_OPEN_ERR = 3;
    private static final int MSG_DATA = 4;
    private static final int MSG_CLOSE = 5;
    private static final int MSG_PING = 6;
    private static final int MSG_PONG = 7;
    private static final int MAX_FRAME = 256 * 1024;

    private static final String[] ALLOWED_SUFFIXES = new String[] {{
        ".dblgnds.channel.or.jp", ".channel.or.jp", ".bn-ent.net",
        ".bandainamcoent.co.jp", ".bandainamcoent.com", ".bandainamco-ol.co.jp",
        ".dblegends.net", ".aktsk.com", ".aktsk.jp"
    }};

    private final String serverHost;
    private final int serverPort;
    private final String pinSha256;
    private volatile String token = "";
    private volatile String hwid = "";
    private volatile boolean stopped = false;
    private volatile Socket activeSock = null;
    private Thread loopThread = null;

    public BuyerIpRelay(String serverHost, int serverPort, String pinSha256) {{
        this.serverHost = serverHost;
        this.serverPort = serverPort;
        this.pinSha256 = pinSha256;
    }}

    public synchronized void start(String token, String hwid) {{
        this.token = token == null ? "" : token.trim();
        this.hwid = hwid == null ? "" : hwid.trim();
        this.stopped = false;
        closeActive();
        if (loopThread == null || !loopThread.isAlive()) {{
            loopThread = new Thread(this::runLoop, "LegendXAndroidRelay");
            loopThread.setDaemon(true);
            loopThread.start();
        }}
    }}

    public synchronized void stop() {{
        this.stopped = true;
        this.token = "";
        closeActive();
    }}

    private void closeActive() {{
        Socket s = activeSock;
        activeSock = null;
        if (s != null) {{
            try {{ s.close(); }} catch (Exception ignored) {{}}
        }}
    }}

    private static boolean isAllowedTarget(String host, int port) {{
        if (host == null || host.isEmpty() || port <= 0 || port > 65535) return false;
        String h = host.trim().toLowerCase();
        while (h.endsWith(".")) h = h.substring(0, h.length() - 1);
        for (String sfx : ALLOWED_SUFFIXES) {{
            if (h.endsWith(sfx) || h.equals(sfx.substring(1))) return true;
        }}
        try {{
            InetAddress addr = InetAddress.getByName(h);
            if (!addr.isAnyLocalAddress() && !addr.isLoopbackAddress() && !addr.isSiteLocalAddress() && !addr.isLinkLocalAddress()) {{
                if ((port >= 30000 && port <= 45000) || port == 443) return true;
            }}
        }} catch (Exception ignored) {{}}
        return false;
    }}

    private void runLoop() {{
        long backoffMs = 500;
        while (!stopped) {{
            String tok = this.token;
            String hw = this.hwid;
            if (tok.isEmpty()) {{
                try {{ Thread.sleep(500); }} catch (InterruptedException ignored) {{}}
                continue;
            }}
            try {{
                runOneTunnel(tok, hw);
                backoffMs = 500;
            }} catch (Exception ignored) {{
                if (stopped) break;
                try {{ Thread.sleep(backoffMs); }} catch (InterruptedException ie) {{ break; }}
                backoffMs = Math.min(4000, (long) (backoffMs * 1.5));
            }}
        }}
    }}

    private static void sendFrame(DataOutputStream dos, Object lock, int type, int sid, byte[] payload) throws Exception {{
        byte[] data = payload == null ? new byte[0] : payload;
        synchronized (lock) {{
            dos.writeByte(type);
            dos.writeInt(sid);
            dos.writeInt(data.length);
            if (data.length > 0) dos.write(data);
            dos.flush();
        }}
    }}

    private void runOneTunnel(String tok, String hw) throws Exception {{
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, new TrustManager[] {{
            new X509TrustManager() {{
                public void checkClientTrusted(X509Certificate[] c, String a) {{}}
                public void checkServerTrusted(X509Certificate[] c, String a) {{}}
                public X509Certificate[] getAcceptedIssuers() {{ return new X509Certificate[0]; }}
            }}
        }}, new SecureRandom());

        Socket raw = new Socket();
        raw.connect(new InetSocketAddress(serverHost, serverPort), 8000);
        raw.setTcpNoDelay(true);
        raw.setKeepAlive(true);

        SSLSocket ssl = (SSLSocket) ctx.getSocketFactory().createSocket(raw, serverHost, serverPort, true);
        ssl.startHandshake();
        X509Certificate peer = (X509Certificate) ssl.getSession().getPeerCertificates()[0];
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        byte[] dig = md.digest(peer.getEncoded());
        StringBuilder sb = new StringBuilder();
        for (byte b : dig) sb.append(String.format("%02X", b));
        if (!pinSha256.equalsIgnoreCase(sb.toString())) {{
            ssl.close();
            throw new SecurityException("Relay cert pin mismatch");
        }}
        this.activeSock = ssl;

        OutputStream out = ssl.getOutputStream();
        InputStream in = ssl.getInputStream();
        String req = "GET /api/relay/tunnel HTTP/1.1\\r\\n"
            + "Host: " + serverHost + ":" + serverPort + "\\r\\n"
            + "Authorization: Bearer " + tok + "\\r\\n"
            + "X-HWID: " + hw + "\\r\\n"
            + "Connection: Upgrade\\r\\n"
            + "Upgrade: legendx-relay\\r\\n\\r\\n";
        out.write(req.getBytes(StandardCharsets.US_ASCII));
        out.flush();

        // Read HTTP 101 header
        StringBuilder hdr = new StringBuilder();
        int b;
        while ((b = in.read()) != -1) {{
            hdr.append((char) b);
            if (hdr.length() > 4096) throw new RuntimeException("Relay header too long");
            if (hdr.length() >= 4 && hdr.substring(hdr.length() - 4).equals("\\r\\n\\r\\n")) break;
        }}
        String firstLine = hdr.toString().split("\\r\\n")[0];
        if (!firstLine.contains(" 101 ")) {{
            ssl.close();
            throw new RuntimeException("Relay upgrade rejected: " + firstLine);
        }}

        ssl.setSoTimeout(30000);
        DataInputStream dis = new DataInputStream(in);
        DataOutputStream dos = new DataOutputStream(out);
        final Object sendLock = new Object();
        final Map<Integer, Socket> streams = new ConcurrentHashMap<>();

        try {{
            while (!stopped && activeSock == ssl) {{
                int msgType;
                int sid;
                int len;
                try {{
                    msgType = dis.readUnsignedByte();
                    sid = dis.readInt();
                    len = dis.readInt();
                }} catch (java.net.SocketTimeoutException ste) {{
                    sendFrame(dos, sendLock, MSG_PING, 0, null);
                    continue;
                }}
                if (len < 0 || len > MAX_FRAME) throw new RuntimeException("Frame too large");
                byte[] payload = new byte[len];
                if (len > 0) dis.readFully(payload);

                if (msgType == MSG_PING) {{
                    sendFrame(dos, sendLock, MSG_PONG, 0, null);
                }} else if (msgType == MSG_PONG) {{
                    continue;
                }} else if (msgType == MSG_OPEN) {{
                    final int fSid = sid;
                    final byte[] fPayload = payload;
                    Thread t = new Thread(() -> {{
                        try {{
                            JSONObject j = new JSONObject(new String(fPayload, StandardCharsets.UTF_8));
                            String th = j.optString("host", "").trim();
                            int tp = j.optInt("port", 0);
                            if (!isAllowedTarget(th, tp)) {{
                                sendFrame(dos, sendLock, MSG_OPEN_ERR, fSid, "Target host not permitted.".getBytes(StandardCharsets.UTF_8));
                                return;
                            }}
                            Socket target = new Socket();
                            target.connect(new InetSocketAddress(th, tp), 15000);
                            target.setTcpNoDelay(true);
                            target.setKeepAlive(true);
                            streams.put(fSid, target);
                            sendFrame(dos, sendLock, MSG_OPEN_OK, fSid, null);
                            byte[] buf = new byte[16384];
                            InputStream tin = target.getInputStream();
                            int n;
                            while (!stopped && (n = tin.read(buf)) > 0) {{
                                byte[] chunk = new byte[n];
                                System.arraycopy(buf, 0, chunk, 0, n);
                                sendFrame(dos, sendLock, MSG_DATA, fSid, chunk);
                            }}
                        }} catch (Exception ex) {{
                            try {{
                                if (!streams.containsKey(fSid)) {{
                                    String m = ex.getMessage() == null ? "connect error" : ex.getMessage();
                                    sendFrame(dos, sendLock, MSG_OPEN_ERR, fSid, m.getBytes(StandardCharsets.UTF_8));
                                }}
                            }} catch (Exception ignored) {{}}
                        }} finally {{
                            Socket rem = streams.remove(fSid);
                            if (rem != null) try {{ rem.close(); }} catch (Exception ignored) {{}}
                            try {{ sendFrame(dos, sendLock, MSG_CLOSE, fSid, null); }} catch (Exception ignored) {{}}
                        }}
                    }});
                    t.setDaemon(true);
                    t.start();
                }} else if (msgType == MSG_DATA) {{
                    Socket target = streams.get(sid);
                    if (target != null) {{
                        try {{
                            target.getOutputStream().write(payload);
                            target.getOutputStream().flush();
                        }} catch (Exception ex) {{
                            streams.remove(sid);
                            try {{ target.close(); }} catch (Exception ignored) {{}}
                            sendFrame(dos, sendLock, MSG_CLOSE, sid, null);
                        }}
                    }}
                }} else if (msgType == MSG_CLOSE) {{
                    Socket target = streams.remove(sid);
                    if (target != null) try {{ target.close(); }} catch (Exception ignored) {{}}
                }}
            }}
        }} finally {{
            for (Socket s : streams.values()) {{
                try {{ s.close(); }} catch (Exception ignored) {{}}
            }}
            streams.clear();
            try {{ ssl.close(); }} catch (Exception ignored) {{}}
        }}
    }}
}}
"""
        (pkg_dir / 'BuyerIpRelay.java').write_text(relay_java, encoding='utf-8')

        java_src = f"""package com.legendx.hub;

import android.app.Dialog;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Intent;
import android.content.res.AssetFileDescriptor;
import android.database.Cursor;
import android.media.MediaPlayer;
import android.net.Uri;
import android.net.http.SslCertificate;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Base64;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.LinearLayout;
import android.widget.TextView;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.BridgeWebViewClient;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.cert.X509Certificate;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONObject;

public class MainActivity extends BridgeActivity {{
    private static final String PIN_SHA256 = "{cert_pin}";
    private static final String SERVER_HOST = "{srv_host}";
    private static final int SERVER_PORT = {srv_port};
    private static final String BANDAI_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_7_12 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148";
    private static final Pattern OAUTH_CODE_RE = Pattern.compile("[?&](?:code|authorization_code|oauth_code)=([^&#\\s]+)");
    private BuyerIpRelay ipRelay;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    private static boolean matchesPinnedCert(SslError error) {{
        if (error == null || error.getCertificate() == null) return false;
        try {{
            byte[] der = null;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {{
                X509Certificate x509 = error.getCertificate().getX509Certificate();
                if (x509 != null) der = x509.getEncoded();
            }}
            if (der == null) {{
                Bundle b = SslCertificate.saveState(error.getCertificate());
                if (b != null) der = b.getByteArray("x509-certificate");
            }}
            if (der != null) {{
                MessageDigest md = MessageDigest.getInstance("SHA-256");
                byte[] digest = md.digest(der);
                StringBuilder sb = new StringBuilder();
                for (byte x : digest) sb.append(String.format("%02X", x));
                return PIN_SHA256.equalsIgnoreCase(sb.toString());
            }}
        }} catch (Exception ignored) {{}}
        return false;
    }}

    private static String gameSubfolder(String game) {{
        return (game != null && game.trim().equalsIgnoreCase("dokkan")) ? "DBD" : "DBL";
    }}

    private File privateSavesDir(String game) {{
        File base = getExternalFilesDir(Environment.DIRECTORY_DOCUMENTS);
        if (base == null) base = getFilesDir();
        File dir = new File(new File(base, "LegendX"), gameSubfolder(game));
        if (!dir.exists()) dir.mkdirs();
        return dir;
    }}

    private String writePublicDownload(String subDir, String safeName, String mime, byte[] data) {{
        try {{
            String relPath = Environment.DIRECTORY_DOWNLOADS + "/LegendX" + (subDir.isEmpty() ? "" : "/" + subDir);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {{
                ContentResolver cr = getContentResolver();
                Uri col = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
                String sel = MediaStore.MediaColumns.DISPLAY_NAME + "=? AND " + MediaStore.MediaColumns.RELATIVE_PATH + " IN (?,?)";
                try (Cursor c = cr.query(col, new String[]{{ MediaStore.MediaColumns._ID }}, sel, new String[]{{ safeName, relPath, relPath + "/" }}, null)) {{
                    if (c != null) {{
                        while (c.moveToNext()) {{
                            long id = c.getLong(0);
                            cr.delete(ContentUris.withAppendedId(col, id), null, null);
                        }}
                    }}
                }} catch (Exception ignored) {{}}
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, safeName);
                cv.put(MediaStore.Downloads.MIME_TYPE, mime);
                cv.put(MediaStore.Downloads.RELATIVE_PATH, relPath);
                Uri uri = cr.insert(col, cv);
                if (uri != null) {{
                    try (OutputStream os = cr.openOutputStream(uri)) {{
                        if (os != null) os.write(data);
                    }}
                    return relPath + "/" + safeName;
                }}
            }}
            File dl = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
            File dir = subDir.isEmpty() ? new File(dl, "LegendX") : new File(new File(dl, "LegendX"), subDir);
            if (!dir.exists()) dir.mkdirs();
            File outFile = new File(dir, safeName);
            try (FileOutputStream fos = new FileOutputStream(outFile)) {{
                fos.write(data);
            }}
            return outFile.getAbsolutePath();
        }} catch (Exception ex) {{
            return "ERR:" + ex.getMessage();
        }}
    }}

    private String saveExportToDownloads(String filename, String content) {{
        String safeName = (filename == null ? "save.json" : filename).replaceAll("[^A-Za-z0-9._-]", "_");
        byte[] data = (content == null ? "" : content).getBytes(StandardCharsets.UTF_8);
        String res = writePublicDownload("", safeName, "application/json", data);
        if (res.startsWith("ERR:")) {{
            try {{
                File dir = new File(getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "LegendX");
                if (!dir.exists()) dir.mkdirs();
                File outFile = new File(dir, safeName);
                try (FileOutputStream fos = new FileOutputStream(outFile)) {{
                    fos.write(data);
                }}
                return outFile.getAbsolutePath();
            }} catch (Exception ex) {{
                return "ERR:" + ex.getMessage();
            }}
        }}
        return res;
    }}

    private String syncSaveToPhoneFolders(String game, String name, String content, String ecdB64) {{
        String sub = gameSubfolder(game);
        String safe = (name == null ? "save" : name).replaceAll("[^A-Za-z0-9._-]", "_");
        if (safe.isEmpty()) safe = "save";
        byte[] jsonBytes = (content == null ? "" : content).getBytes(StandardCharsets.UTF_8);
        if (jsonBytes.length > 0) {{
            try {{
                File privFile = new File(privateSavesDir(game), safe + ".json");
                try (FileOutputStream fos = new FileOutputStream(privFile)) {{
                    fos.write(jsonBytes);
                }}
            }} catch (Exception ignored) {{}}
            writePublicDownload(sub, safe + ".json", "application/json", jsonBytes);
        }}
        if (ecdB64 != null && !ecdB64.trim().isEmpty()) {{
            try {{
                byte[] rawEcd = Base64.decode(ecdB64.trim(), Base64.DEFAULT);
                if (rawEcd != null && rawEcd.length > 0) {{
                    try {{
                        File privEcd = new File(privateSavesDir(game), safe + ".ecd");
                        try (FileOutputStream fos = new FileOutputStream(privEcd)) {{
                            fos.write(rawEcd);
                        }}
                    }} catch (Exception ignored) {{}}
                    writePublicDownload(sub, safe + ".ecd", "application/octet-stream", rawEcd);
                }}
            }} catch (Exception ignored) {{}}
        }}
        return "Downloads/LegendX/" + sub + "/" + safe + ".json";
    }}

    private void deleteSaveFromPhoneFolders(String game, String name) {{
        String sub = gameSubfolder(game);
        String safe = (name == null ? "save" : name).replaceAll("[^A-Za-z0-9._-]", "_");
        try {{ new File(privateSavesDir(game), safe + ".json").delete(); }} catch (Exception ignored) {{}}
        try {{ new File(privateSavesDir(game), safe + ".ecd").delete(); }} catch (Exception ignored) {{}}
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {{
            String relPath = Environment.DIRECTORY_DOWNLOADS + "/LegendX/" + sub + "/";
            ContentResolver cr = getContentResolver();
            Uri col = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
            for (String fn : new String[]{{ safe + ".json", safe + ".ecd" }}) {{
                try {{
                    String sel = MediaStore.MediaColumns.DISPLAY_NAME + "=? AND " + MediaStore.MediaColumns.RELATIVE_PATH + " IN (?,?)";
                    cr.delete(col, sel, new String[]{{ fn, relPath, relPath + "/" }});
                }} catch (Exception ignored) {{}}
            }}
        }}
    }}

    private String listSavesFromPhoneFolder(String game) {{
        org.json.JSONArray arr = new org.json.JSONArray();
        try {{
            File dir = privateSavesDir(game);
            File[] files = dir.listFiles();
            if (files != null) {{
                for (File f : files) {{
                    if (f.isFile() && f.getName().endsWith(".json")) {{
                        byte[] bytes = java.nio.file.Files.readAllBytes(f.toPath());
                        arr.put(new String(bytes, StandardCharsets.UTF_8));
                    }}
                }}
            }}
        }} catch (Exception ignored) {{}}
        return arr.toString();
    }}

    private static String extractBandaiCode(String url) {{
        if (url == null || !url.toLowerCase().contains("dble.bn-ent.net")) return "";
        try {{
            android.net.Uri parsed = android.net.Uri.parse(url);
            for (String k : new String[] {{ "code", "authorization_code", "oauth_code" }}) {{
                String c = parsed.getQueryParameter(k);
                if (c != null && !c.trim().isEmpty()) return c.trim();
            }}
        }} catch (Exception ignored) {{}}
        Matcher m = OAUTH_CODE_RE.matcher(url);
        if (m.find()) {{
            try {{ return java.net.URLDecoder.decode(m.group(1), "UTF-8").trim(); }} catch (Exception ignored) {{ return m.group(1).trim(); }}
        }}
        return "";
    }}

    private void emitChallengeResult(String cid, String token, String err) {{
        mainHandler.post(() -> {{
            if (this.bridge != null && this.bridge.getWebView() != null) {{
                String js = "window.__onNativeChallengeResult && window.__onNativeChallengeResult("
                    + JSONObject.quote(cid) + ","
                    + JSONObject.quote(token == null ? "" : token) + ","
                    + JSONObject.quote(err == null ? "" : err) + ");";
                this.bridge.getWebView().evaluateJavascript(js, null);
            }}
        }});
    }}

    private static String extractGoogleOAuthCode(String u) {{
        if (u == null) return "";
        String low = u.toLowerCase();
        if (!low.contains("oauth2callback") && !low.contains("com.googleusercontent.apps.")) return "";
        try {{
            android.net.Uri parsed = android.net.Uri.parse(u);
            String c = parsed.getQueryParameter("code");
            if (c != null && !c.trim().isEmpty()) return c.trim();
        }} catch (Exception ignored) {{}}
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("[?&]code=([^&#]+)").matcher(u);
        if (m.find()) {{
            try {{ return java.net.URLDecoder.decode(m.group(1), "UTF-8").trim(); }} catch (Exception ignored) {{ return m.group(1).trim(); }}
        }}
        return "";
    }}

    private static String extractGoogleEmbeddedCookie() {{
        try {{
            CookieManager cm = CookieManager.getInstance();
            for (String domain : new String[] {{ "https://accounts.google.com", "https://accounts.google.com/EmbeddedSetup", "https://google.com" }}) {{
                String raw = cm.getCookie(domain);
                if (raw == null || raw.isEmpty()) continue;
                for (String part : raw.split(";")) {{
                    String s = part.trim();
                    if (s.startsWith("oauth_token=")) {{
                        String v = s.substring("oauth_token=".length()).trim();
                        if (!v.isEmpty()) return v;
                    }}
                }}
            }}
        }} catch (Exception ignored) {{}}
        return "";
    }}

    private void openNativeChallengeDialog(String cid, String url, String kind) {{
        mainHandler.post(() -> {{
            final boolean isBandai = "bandai_oauth".equalsIgnoreCase(kind);
            final boolean isGoogleOAuth = "google_oauth".equalsIgnoreCase(kind);
            final boolean isGoogleEmbedded = "google_embedded".equalsIgnoreCase(kind);
            final boolean isDokkan = !isGoogleOAuth && !isGoogleEmbedded && (url.toLowerCase().contains("aktsk.com") || url.toLowerCase().contains("captcha_session_key=") || url.toLowerCase().contains("k-id.com"));
            final AtomicBoolean resolved = new AtomicBoolean(false);
            final Dialog dlg = new Dialog(MainActivity.this, android.R.style.Theme_DeviceDefault_Light_NoActionBar_Fullscreen);

            LinearLayout root = new LinearLayout(MainActivity.this);
            root.setOrientation(LinearLayout.VERTICAL);

            TextView bar = new TextView(MainActivity.this);
            bar.setText(isBandai
                ? "  Bandai Namco ID — Sign in to link/import (auto-closes)"
                : ((isGoogleOAuth || isGoogleEmbedded)
                    ? "  Google Sign-In — Sign in to connect your account (auto-closes)"
                    : (isDokkan ? "  Dokkan CAPTCHA — Complete puzzle (auto-closes)" : "  Verification — Complete CAPTCHA (auto-closes)")));
            bar.setTextSize(14);
            bar.setPadding(24, 28, 24, 24);
            bar.setBackgroundColor(0xFF0C0E12);
            bar.setTextColor(0xFFFFFFFF);
            root.addView(bar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

            final WebView wv = new WebView(MainActivity.this);
            WebSettings ws = wv.getSettings();
            ws.setJavaScriptEnabled(true);
            ws.setDomStorageEnabled(true);
            ws.setUseWideViewPort(true);
            ws.setLoadWithOverviewMode(true);
            if (isBandai) {{
                ws.setUserAgentString(BANDAI_UA);
            }} else if (isGoogleOAuth || isGoogleEmbedded) {{
                ws.setUserAgentString("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36");
            }}
            CookieManager.getInstance().setAcceptCookie(true);
            CookieManager.getInstance().setAcceptThirdPartyCookies(wv, true);
            if (isGoogleEmbedded) {{
                try {{ CookieManager.getInstance().removeAllCookies(null); CookieManager.getInstance().flush(); }} catch (Exception ignored) {{}}
            }}

            final Runnable finishWith = new Runnable() {{
                @Override public void run() {{
                    try {{ wv.destroy(); }} catch (Exception ignored) {{}}
                    try {{ dlg.dismiss(); }} catch (Exception ignored) {{}}
                }}
            }};

            wv.addJavascriptInterface(new Object() {{
                @JavascriptInterface
                public void report(String raw) {{
                    if (raw == null) return;
                    String val = raw.trim();
                    if (val.startsWith("unity:")) val = val.substring(6);
                    if (!val.isEmpty() && resolved.compareAndSet(false, true)) {{
                        mainHandler.post(finishWith);
                        emitChallengeResult(cid, val, "");
                    }}
                }}
            }}, "NativeCap");

            wv.setWebViewClient(new WebViewClient() {{
                @Override
                public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {{
                    String u = request.getUrl() != null ? request.getUrl().toString() : "";
                    if (isBandai) {{
                        String code = extractBandaiCode(u);
                        if (!code.isEmpty()) {{
                            if (resolved.compareAndSet(false, true)) {{
                                mainHandler.post(finishWith);
                                emitChallengeResult(cid, code, "");
                            }}
                            return true;
                        }}
                    }}
                    if (isGoogleOAuth) {{
                        String gcode = extractGoogleOAuthCode(u);
                        if (!gcode.isEmpty()) {{
                            if (resolved.compareAndSet(false, true)) {{
                                mainHandler.post(finishWith);
                                emitChallengeResult(cid, gcode, "");
                            }}
                            return true;
                        }}
                    }}
                    if (u.toLowerCase().contains("kid-agegate://")) {{
                        String sid = "";
                        try {{
                            android.net.Uri parsed = android.net.Uri.parse(u);
                            String s = parsed.getQueryParameter("sessionId");
                            if (s == null || s.isEmpty()) s = parsed.getQueryParameter("session_id");
                            if (s != null) sid = s.trim();
                        }} catch (Exception ignored) {{}}
                        if (resolved.compareAndSet(false, true)) {{
                            mainHandler.post(finishWith);
                            emitChallengeResult(cid, sid.isEmpty() ? "solved" : ("kid_session:" + sid), "");
                        }}
                        return true;
                    }}
                    if (u.startsWith("unity:")) {{
                        if (resolved.compareAndSet(false, true)) {{
                            mainHandler.post(finishWith);
                            emitChallengeResult(cid, u.substring(6), "");
                        }}
                        return true;
                    }}
                    return false;
                }}

                @Override
                public void onPageFinished(WebView view, String loadedUrl) {{
                    super.onPageFinished(view, loadedUrl);
                    if (resolved.get()) return;
                    if (isBandai) {{
                        String code = extractBandaiCode(loadedUrl);
                        if (!code.isEmpty() && resolved.compareAndSet(false, true)) {{
                            mainHandler.post(finishWith);
                            emitChallengeResult(cid, code, "");
                            return;
                        }}
                    }} else if (isGoogleOAuth) {{
                        String gcode = extractGoogleOAuthCode(loadedUrl);
                        if (!gcode.isEmpty() && resolved.compareAndSet(false, true)) {{
                            mainHandler.post(finishWith);
                            emitChallengeResult(cid, gcode, "");
                            return;
                        }}
                    }} else if (isGoogleEmbedded) {{
                        String tok = extractGoogleEmbeddedCookie();
                        if (!tok.isEmpty() && resolved.compareAndSet(false, true)) {{
                            mainHandler.post(finishWith);
                            emitChallengeResult(cid, "{{\\"oauth_token\\":" + JSONObject.quote(tok) + ",\\"email\\":\\"\\"}}", "");
                            return;
                        }}
                    }} else if (!isDokkan) {{
                        String scanJs = "(function(){{var a=document.querySelector('a[href^=\\"unity:\\"]');if(a){{NativeCap.report(a.href);return;}}var t=document.body?(document.body.innerText||''):'';var m=t.match(/unity:[A-Za-z0-9+\\\\/=\\\\-_]+/);if(m)NativeCap.report(m[0]);}})();";
                        view.evaluateJavascript(scanJs, null);
                    }}
                }}
            }});

            if (isGoogleEmbedded) {{
                final Runnable pollGoogleCookie = new Runnable() {{
                    @Override public void run() {{
                        if (resolved.get() || !dlg.isShowing()) return;
                        String tok = extractGoogleEmbeddedCookie();
                        if (!tok.isEmpty()) {{
                            if (resolved.compareAndSet(false, true)) {{
                                mainHandler.post(finishWith);
                                emitChallengeResult(cid, "{{\\"oauth_token\\":" + JSONObject.quote(tok) + ",\\"email\\":\\"\\"}}", "");
                            }}
                        }} else {{
                            mainHandler.postDelayed(this, 500);
                        }}
                    }}
                }};
                mainHandler.postDelayed(pollGoogleCookie, 800);
            }}

            if (isDokkan) {{
                final Runnable pollDokkan = new Runnable() {{
                    @Override public void run() {{
                        if (resolved.get() || !dlg.isShowing()) return;
                        wv.evaluateJavascript("(document.body && (document.body.innerText || document.body.textContent)) || ''", value -> {{
                            if (resolved.get()) return;
                            String low = value == null ? "" : value.toLowerCase();
                            if ((low.contains("captcha_result") && low.contains("success")) || low.contains("verification completed") || low.contains("you have been granted access") || low.contains("success! you can now use")) {{
                                if (resolved.compareAndSet(false, true)) {{
                                    mainHandler.post(finishWith);
                                    emitChallengeResult(cid, "solved", "");
                                }}
                            }} else {{
                                mainHandler.postDelayed(this, 450);
                            }}
                        }});
                    }}
                }};
                mainHandler.postDelayed(pollDokkan, 800);
            }}

            root.addView(wv, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
            dlg.setContentView(root);
            dlg.setOnDismissListener(d -> {{
                if (resolved.compareAndSet(false, true)) {{
                    try {{ wv.destroy(); }} catch (Exception ignored) {{}}
                    emitChallengeResult(cid, "", "Cancelled by user.");
                }}
            }});
            dlg.show();
            wv.loadUrl(url);
        }});
    }}

    private void playIntroSound() {{
        try {{
            AssetFileDescriptor afd = getAssets().openFd("public/assets/intro.mp3");
            try {{
                MediaPlayer mp = new MediaPlayer();
                mp.setDataSource(afd.getFileDescriptor(), afd.getStartOffset(), afd.getLength());
                mp.setOnCompletionListener(p -> {{ try {{ p.release(); }} catch (Exception ignored) {{}} }});
                mp.setOnErrorListener((p, what, extra) -> {{ try {{ p.release(); }} catch (Exception ignored) {{}} return true; }});
                mp.prepare();
                mp.start();
            }} finally {{
                afd.close();
            }}
        }} catch (Exception ignored) {{}}
    }}

    @Override
    public void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        playIntroSound();
        this.ipRelay = new BuyerIpRelay(SERVER_HOST, SERVER_PORT, PIN_SHA256);
        if (this.bridge != null && this.bridge.getWebView() != null) {{
            this.bridge.getWebView().addJavascriptInterface(new Object() {{
                @JavascriptInterface
                public void startRelay(String token, String hwid) {{
                    if (ipRelay != null) ipRelay.start(token, hwid);
                }}
                @JavascriptInterface
                public void stopRelay() {{
                    if (ipRelay != null) ipRelay.stop();
                }}
                @JavascriptInterface
                public void openChallenge(String cid, String url, String kind) {{
                    openNativeChallengeDialog(cid, url, kind);
                }}
                @JavascriptInterface
                public String exportFile(String filename, String content) {{
                    return saveExportToDownloads(filename, content);
                }}
                @JavascriptInterface
                public String syncDocSave(String game, String name, String content, String ecdB64) {{
                    return syncSaveToPhoneFolders(game, name, content, ecdB64);
                }}
                @JavascriptInterface
                public void deleteDocSave(String game, String name) {{
                    deleteSaveFromPhoneFolders(game, name);
                }}
                @JavascriptInterface
                public String listDocSaves(String game) {{
                    return listSavesFromPhoneFolder(game);
                }}
                @JavascriptInterface
                public void openExternal(String url) {{
                    mainHandler.post(() -> {{
                        try {{
                            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                        }} catch (Exception ignored) {{}}
                    }});
                }}
                @JavascriptInterface
                public void installUpdate(String url, String version) {{
                    new Thread(() -> {{
                        try {{
                            java.net.URL u = new java.net.URL(url);
                            java.net.HttpURLConnection conn = (java.net.HttpURLConnection) u.openConnection();
                            conn.setInstanceFollowRedirects(true);
                            conn.setConnectTimeout(15000);
                            conn.setReadTimeout(120000);
                            conn.setRequestProperty("User-Agent", "LegendX-Android-Updater");
                            int code = conn.getResponseCode();
                            if (code < 200 || code >= 300) throw new Exception("HTTP " + code);
                            java.io.File dir = getExternalCacheDir();
                            if (dir == null) dir = getCacheDir();
                            java.io.File apkFile = new java.io.File(dir, "LegendX_" + version.replaceAll("[^0-9A-Za-z._-]", "") + ".apk");
                            try (java.io.InputStream in = conn.getInputStream();
                                 java.io.FileOutputStream out = new java.io.FileOutputStream(apkFile)) {{
                                byte[] buf = new byte[32768];
                                int n;
                                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                            }}
                            Uri apkUri = androidx.core.content.FileProvider.getUriForFile(
                                MainActivity.this,
                                getPackageName() + ".fileprovider",
                                apkFile
                            );
                            Intent intent = new Intent(Intent.ACTION_VIEW);
                            intent.setDataAndType(apkUri, "application/vnd.android.package-archive");
                            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                            mainHandler.post(() -> {{
                                try {{
                                    startActivity(intent);
                                }} catch (Exception ex) {{
                                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                                }}
                            }});
                        }} catch (Exception ex) {{
                            mainHandler.post(() -> {{
                                try {{
                                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                                }} catch (Exception ignored) {{}}
                            }});
                        }}
                    }}, "LegendXApkUpdater").start();
                }}
            }}, "AndroidBridge");

            this.bridge.setWebViewClient(new BridgeWebViewClient(this.bridge) {{
                @Override
                public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {{
                    if (matchesPinnedCert(error)) {{
                        handler.proceed();
                    }} else {{
                        handler.cancel();
                    }}
                }}
            }});
        }}
    }}

    @Override
    public void onDestroy() {{
        if (ipRelay != null) ipRelay.stop();
        super.onDestroy();
    }}
}}
"""
        main_act.write_text(java_src, encoding='utf-8')
        print(f'[OK] Configured Android TLS pinning + BuyerIpRelay + Native CAPTCHA WebView ({cert_pin[:16]}...)', flush=True)


def build_android(debug: bool = False, version: str = CLIENT_VERSION, clean: bool = True) -> Path:
    build_kind = 'debug' if debug else 'release'
    print(f'\n=== Building LegendX.apk v{version} (Android {build_kind.upper()}) ===', flush=True)
    if not (MOBILE_DIR / 'package.json').is_file():
        raise FileNotFoundError(f'Missing {MOBILE_DIR / "package.json"}')

    npm = _npm_bin('npm')
    npx = _npm_bin('npx')
    sdk_dir = _find_android_sdk()
    java_home = _find_compatible_jdk()

    env = os.environ.copy()
    env['ANDROID_HOME'] = str(sdk_dir)
    env['ANDROID_SDK_ROOT'] = str(sdk_dir)
    if java_home:
        env['JAVA_HOME'] = str(java_home)
        env['PATH'] = str(java_home / 'bin') + os.pathsep + env.get('PATH', '')
        print(f'Using JAVA_HOME: {java_home}', flush=True)
    print(f'Using ANDROID_HOME: {sdk_dir}', flush=True)

    server_url, cert_pin = _sync_mobile_config(version)
    print(f'Using sealed server URL: {server_url}', flush=True)
    RELEASE_ANDROID.mkdir(parents=True, exist_ok=True)
    RELEASE_UPDATES.mkdir(parents=True, exist_ok=True)

    try:
        # Clean stale android folder before regenerating
        if (MOBILE_DIR / 'android').exists():
            shutil.rmtree(MOBILE_DIR / 'android', ignore_errors=True)

        _run([npm, 'install', '--no-audit', '--no-fund'], cwd=MOBILE_DIR, env=env)
        _run([npx, 'cap', 'add', 'android'], cwd=MOBILE_DIR, env=env)
        _run([npx, 'cap', 'sync', 'android'], cwd=MOBILE_DIR, env=env)

        android_dir = MOBILE_DIR / 'android'
        vars_gradle = android_dir / 'variables.gradle'
        if vars_gradle.is_file():
            import re
            vg = vars_gradle.read_text(encoding='utf-8')
            vg = re.sub(r'minSdkVersion\s*=\s*\d+', 'minSdkVersion = 28', vg)
            vars_gradle.write_text(vg, encoding='utf-8')
        _prepare_android_icons(android_dir)
        _configure_android_tls_pinning(android_dir, cert_pin)
        sdk_escaped = str(sdk_dir).replace('\\', '\\\\').replace(':', '\\:')
        (android_dir / 'local.properties').write_text(f'sdk.dir={sdk_escaped}\n', encoding='utf-8')

        gradlew = android_dir / ('gradlew.bat' if os.name == 'nt' else 'gradlew')
        if os.name != 'nt':
            os.chmod(gradlew, 0o755)
        gradle_task = 'assembleDebug' if debug else 'assembleRelease'
        _run([str(gradlew), gradle_task, '--no-daemon'], cwd=android_dir, env=env)

        out_dir = android_dir / 'app' / 'build' / 'outputs' / 'apk' / build_kind
        apks = sorted(out_dir.glob('*.apk'))
        if not apks:
            raise FileNotFoundError(f'No APK generated in {out_dir}')
        built_apk = apks[0]

        final_apk = RELEASE_ANDROID / 'LegendX.apk'
        if debug:
            shutil.copy2(built_apk, final_apk)
        else:
            _sign_and_align_apk(built_apk, final_apk, sdk_dir, java_home, env)

        shutil.copy2(final_apk, RELEASE_UPDATES / 'LegendX.apk')
        digest = _sha256(final_apk)
        meta = {
            'version': version,
            'filename': 'LegendX.apk',
            'build_type': build_kind,
            'sha256': digest,
            'size': final_apk.stat().st_size,
            'published_at': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
        }
        (RELEASE_ANDROID / 'android-latest.json').write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
        print(f'[OK] Android APK ready: {final_apk} ({final_apk.stat().st_size / (1024 * 1024):.2f} MB)', flush=True)
        print(f'[OK] Published -> {RELEASE_UPDATES / "LegendX.apk"} (SHA256: {digest[:16]}...)', flush=True)
        return final_apk
    finally:
        if clean:
            cleanup_android_temp()


def main():
    p = argparse.ArgumentParser(description='LegendX Hub Android APK Builder')
    p.add_argument('--debug', action='store_true', help='Build debug APK instead of signed release APK')
    p.add_argument('--version', default=CLIENT_VERSION)
    p.add_argument('--keep-temp', action='store_true', help='Skip post-build temp cleanup (debugging only)')
    args = p.parse_args()
    build_android(debug=args.debug, version=args.version, clean=not args.keep_temp)


if __name__ == '__main__':
    main()
