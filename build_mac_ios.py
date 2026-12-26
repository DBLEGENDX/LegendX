"""Standalone macOS & iOS builder for LegendX Hub.

- macOS (--mac):
    * Builds ONLY ``releases/macos/LegendX-macOS.dmg`` (and publishes to
      ``releases/server/updates/LegendX-macOS.dmg``); no loose ``.app`` or ``.zip`` is kept:
      - On macOS: standalone PyInstaller ``LegendX.app`` (with embedded Python + PyQt6 + deps)
        packaged directly into ``LegendX-macOS.dmg`` with ``hdiutil`` (UDZO DMG).
      - On Windows / Linux: stages ``LegendX.app`` in ``build_tmp`` and packages a macOS-mountable
        Rock Ridge/Joliet ``LegendX-macOS.dmg`` image (with ``+x`` launcher bit and ``/Applications``
        symlink) via ``pycdlib``.
- iOS (--ios):
    * On macOS with Xcode: compiles unsigned ``releases/ios/LegendX.ipa`` (ready for AltStore / SideStore / Sideloadly)
      and publishes to ``releases/server/updates/LegendX.ipa``.
    * On Windows / Linux: syncs the Capacitor iOS project and packages ``releases/ios/LegendX-iOS-Project.zip``
      with a 1-click ``build_ipa_on_mac.sh`` helper so you can compile the ``.ipa`` on any Mac.

Automatically cleans all temporary build files and caches at the end of every build.

Usage:
    python build_mac_ios.py --all
    python build_mac_ios.py --mac [--no-dmg]
    python build_mac_ios.py --ios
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
import zipfile

ROOT = Path(__file__).resolve().parent
CLIENT_SRC = ROOT / 'client'
SERVER_CERT = ROOT / 'server' / 'server_cert.pem'
ASSETS_SRC = ROOT / 'assets' / 'resources'
MOBILE_DIR = ROOT / 'mobile_app'
RELEASE_MAC = ROOT / 'releases' / 'macos'
RELEASE_IOS = ROOT / 'releases' / 'ios'
RELEASE_UPDATES = ROOT / 'releases' / 'server' / 'updates'
BUILD_TMP = ROOT / 'build_tmp'

for _p in (str(CLIENT_SRC), str(ROOT)):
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


def _copy_tree_clean(src: Path, dst: Path):
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo', '.venv', 'saves', 'logs', 'cache'),
    )


def _run(cmd: list[str], cwd: Path):
    print(f'> {" ".join(cmd)}', flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True)


def _npm_bin(name: str) -> str:
    found = shutil.which(f'{name}.cmd') if os.name == 'nt' else shutil.which(name)
    found = found or shutil.which(name)
    if not found:
        raise FileNotFoundError(f"Required tool '{name}' not found in PATH. Install Node.js 18+.")
    return found


def cleanup_temp_and_cache():
    """Remove all temporary build files and caches after macOS/iOS builds."""
    print('Cleaning macOS/iOS temporary build files & caches...', flush=True)
    for target in (
        BUILD_TMP,
        MOBILE_DIR / 'ios',
        MOBILE_DIR / 'node_modules',
        MOBILE_DIR / 'package-lock.json',
    ):
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
    for pycache in ROOT.rglob('__pycache__'):
        if '.git' in pycache.parts or '.venv' in pycache.parts:
            continue
        shutil.rmtree(pycache, ignore_errors=True)


def _create_cross_platform_dmg(app_dir: Path, dmg_path: Path):
    """Build a macOS-mountable Rock Ridge + Joliet .dmg image on Windows/Linux using pycdlib."""
    import io
    import pycdlib

    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, rock_ridge='1.09', joliet=3, vol_ident='LegendX')

    created_dirs: set[str] = {'/'}
    iso_name_counter = 0

    def _next_iso_seg(is_dir: bool) -> str:
        nonlocal iso_name_counter
        iso_name_counter += 1
        return f'D{iso_name_counter:05d}' if is_dir else f'F{iso_name_counter:05d}.BIN;1'

    dir_iso_map: dict[str, str] = {'/': '/'}

    def _ensure_dir(rel_posix: str) -> str:
        parts = [p for p in rel_posix.split('/') if p]
        cur_logical = ''
        for part in parts:
            parent_logical = cur_logical or '/'
            cur_logical = f'{cur_logical}/{part}'
            if cur_logical in created_dirs:
                continue
            parent_iso = dir_iso_map[parent_logical]
            seg = _next_iso_seg(is_dir=True)
            iso_path = f'/{seg}' if parent_iso == '/' else f'{parent_iso}/{seg}'
            iso.add_directory(
                iso_path=iso_path,
                rr_name=part,
                joliet_path=cur_logical,
            )
            created_dirs.add(cur_logical)
            dir_iso_map[cur_logical] = iso_path
        return dir_iso_map[cur_logical or '/']

    # Add /Applications symlink for drag-and-drop install in Finder
    iso.add_symlink(
        symlink_path='/APPLICA.LNK;1',
        rr_symlink_name='Applications',
        rr_path='/Applications',
    )

    root_name = app_dir.name  # LegendX.app
    _ensure_dir(root_name)
    for fp in sorted(app_dir.rglob('*')):
        rel = f'{root_name}/{fp.relative_to(app_dir).as_posix()}'
        if fp.is_dir():
            _ensure_dir(rel)
        elif fp.is_file():
            parent_rel = rel.rsplit('/', 1)[0]
            parent_iso = _ensure_dir(parent_rel)
            seg = _next_iso_seg(is_dir=False)
            iso_path = f'{parent_iso}/{seg}'
            data = fp.read_bytes()
            is_launcher = rel.endswith('Contents/MacOS/LegendX')
            iso.add_fp(
                io.BytesIO(data),
                len(data),
                iso_path=iso_path,
                rr_name=fp.name,
                joliet_path=f'/{rel}',
                file_mode=(0o100755 if is_launcher else 0o100644),
            )

    dmg_path.parent.mkdir(parents=True, exist_ok=True)
    iso.write(str(dmg_path))
    iso.close()


def build_macos(version: str = CLIENT_VERSION, build_dmg: bool = True) -> Path:
    print(f'\n=== Building macOS LegendX v{version} (DMG-only) ===', flush=True)
    RELEASE_MAC.mkdir(parents=True, exist_ok=True)
    RELEASE_UPDATES.mkdir(parents=True, exist_ok=True)

    # Ensure only LegendX-macOS.dmg remains in releases/macos (remove any old .app / .zip)
    for stale in (
        RELEASE_MAC / 'LegendX.app',
        RELEASE_MAC / 'LegendX-macOS.zip',
        RELEASE_UPDATES / 'LegendX-macOS.zip',
    ):
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
        elif stale.exists():
            stale.unlink(missing_ok=True)

    stage_root = BUILD_TMP / 'mac_stage'
    if stage_root.exists():
        shutil.rmtree(stage_root, ignore_errors=True)
    app_dir = stage_root / 'LegendX.app'
    contents = app_dir / 'Contents'
    macos_bin = contents / 'MacOS'
    res_dir = contents / 'Resources'
    macos_bin.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>LegendX</string>
    <key>CFBundleDisplayName</key><string>LegendX</string>
    <key>CFBundleIdentifier</key><string>com.legendx.hub</string>
    <key>CFBundleVersion</key><string>{version}</string>
    <key>CFBundleShortVersionString</key><string>{version}</string>
    <key>CFBundleExecutable</key><string>LegendX</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
"""
    (contents / 'Info.plist').write_text(plist, encoding='utf-8')

    launcher = """#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")/../Resources" && pwd)"
VENV="$HOME/Library/Application Support/LegendX/venv"
PY="$(command -v python3 || echo /usr/bin/python3)"
if [ ! -x "$VENV/bin/python" ]; then
  mkdir -p "$(dirname "$VENV")"
  "$PY" -m venv "$VENV"
  "$VENV/bin/pip" install --quiet --upgrade pip PyQt6 requests cryptography
fi
exec "$VENV/bin/python" "$DIR/client/legendx_hub_client.py"
"""
    (macos_bin / 'LegendX').write_text(launcher, encoding='utf-8', newline='\n')

    # Thin client ONLY (zero server/game engines)
    _copy_tree_clean(CLIENT_SRC, res_dir / 'client')
    _copy_tree_clean(ROOT / 'gui', res_dir / 'gui')
    _copy_tree_clean(ASSETS_SRC, res_dir / 'assets' / 'resources')

    if not build_dmg:
        zip_path = RELEASE_MAC / 'LegendX-macOS.zip'
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for fp in app_dir.rglob('*'):
                if fp.is_file():
                    rel = fp.relative_to(stage_root).as_posix()
                    zi = zipfile.ZipInfo(rel)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    if rel.endswith('Contents/MacOS/LegendX'):
                        zi.external_attr = 0o100755 << 16
                    else:
                        zi.external_attr = 0o100644 << 16
                    zf.writestr(zi, fp.read_bytes())
        shutil.copy2(zip_path, RELEASE_UPDATES / 'LegendX-macOS.zip')
        print(f'[OK] macOS .zip ready: {zip_path} ({zip_path.stat().st_size / 1024:.0f} KB)', flush=True)
        return zip_path

    dmg_path = RELEASE_MAC / 'LegendX-macOS.dmg'
    if sys.platform == 'darwin':
        dist_dir = BUILD_TMP / 'mac_dist'
        work_dir = BUILD_TMP / 'mac_work'
        spec_dir = BUILD_TMP / 'mac_spec'
        dmg_stage = BUILD_TMP / 'dmg_stage'
        for d in (dist_dir, work_dir, spec_dir, dmg_stage):
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)
        pyi_cmd = [
            sys.executable, '-m', 'PyInstaller',
            '--noconfirm', '--windowed', '--name', 'LegendX',
            '--osx-bundle-identifier', 'com.legendx.hub',
            '--distpath', str(dist_dir),
            '--workpath', str(work_dir),
            '--specpath', str(spec_dir),
            '--paths', str(CLIENT_SRC),
            '--paths', str(ROOT),
            '--add-data', f'{ASSETS_SRC}:assets/resources',
            '--collect-data', 'certifi',
            '--hidden-import', 'certifi',
            '--hidden-import', 'cryptography.hazmat.primitives.ciphers.aead',
            '--hidden-import', 'cryptography.hazmat.primitives.padding',
            '--hidden-import', 'gui.dokkan_linker',
            '--exclude-module', 'engine_dbl',
            '--exclude-module', 'engine_dokkan',
            '--exclude-module', 'PyQt5',
        ]
        icns_path = ASSETS_SRC / 'icons' / 'LegendX.icns'
        if icns_path.is_file():
            pyi_cmd.extend(['--icon', str(icns_path)])
        pyi_cmd.append(str(CLIENT_SRC / 'legendx_hub_client.py'))
        _run(pyi_cmd, cwd=ROOT)
        built_app = dist_dir / 'LegendX.app'
        shutil.copytree(built_app, dmg_stage / 'LegendX.app', symlinks=True)
        os.symlink('/Applications', dmg_stage / 'Applications')
        import time as _time
        hdiutil_cmd = [
            'hdiutil', 'create', '-volname', 'LegendX',
            '-fs', 'HFS+',
            '-srcfolder', str(dmg_stage), '-ov', '-format', 'UDZO', str(dmg_path),
        ]
        last_exc = None
        for attempt in range(1, 6):
            subprocess.run(['hdiutil', 'detach', '/Volumes/LegendX', '-force'], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                _run(hdiutil_cmd, cwd=ROOT)
                last_exc = None
                break
            except subprocess.CalledProcessError as exc:
                last_exc = exc
                print(f'[WARN] hdiutil attempt {attempt}/5 failed (Resource busy); retrying in {attempt * 3}s...', flush=True)
                _time.sleep(attempt * 3)
        if last_exc is not None:
            raise last_exc
    else:
        _create_cross_platform_dmg(app_dir, dmg_path)

    shutil.copy2(dmg_path, RELEASE_UPDATES / 'LegendX-macOS.dmg')
    print(f'[OK] macOS DMG ready: {dmg_path} ({dmg_path.stat().st_size / (1024 * 1024):.2f} MB)', flush=True)
    return dmg_path


def _prepare_ios_assets(ios_app_dir: Path):
    """Install opaque 1024x1024 LegendX AppIcon + Ceramic White Splash images into iOS xcassets."""
    icon_src = ASSETS_SRC / 'icons' / 'LegendX.png'
    appicon_dir = ios_app_dir / 'App' / 'Assets.xcassets' / 'AppIcon.appiconset'
    splash_dir = ios_app_dir / 'App' / 'Assets.xcassets' / 'Splash.imageset'
    if not icon_src.is_file():
        return
    try:
        from PIL import Image
        with Image.open(icon_src) as im:
            im = im.convert('RGBA')
            # Opaque 1024x1024 RGB white backdrop (Apple requires zero alpha in AppIcon)
            bg = Image.new('RGB', (1024, 1024), (255, 255, 255))
            fg = im.resize((1024, 1024), Image.Resampling.LANCZOS)
            bg.paste(fg, (0, 0), fg)
            if appicon_dir.is_dir():
                bg.save(appicon_dir / 'AppIcon-512@2x.png', format='PNG')
            # Crisp 2732x2732 Ceramic White launch splash with centered LegendX emblem
            if splash_dir.is_dir():
                sp = Image.new('RGB', (2732, 2732), (247, 249, 252))
                logo = im.resize((420, 420), Image.Resampling.LANCZOS)
                sp.paste(logo, ((2732 - 420) // 2, (2732 - 420) // 2), logo)
                for fn in ('splash-2732x2732.png', 'splash-2732x2732-1.png', 'splash-2732x2732-2.png'):
                    p = splash_dir / fn
                    if p.exists():
                        sp.save(p, format='PNG')
    except Exception as exc:
        print(f'[WARN] Could not generate PIL iOS icons/splash: {exc}', flush=True)


def _generate_ios_appdelegate_swift(srv_host: str, srv_port: int, cert_pin: str) -> str:
    """Return full native iOS AppDelegate + LegendXViewController + Pinned HTTP + BuyerIpRelay + ChallengeVC."""
    return f"""import UIKit
import WebKit
import AVFoundation
import Network
import Security
import CommonCrypto
import Capacitor

private let LEGENDX_SERVER_HOST = "{srv_host}"
private let LEGENDX_SERVER_PORT = {srv_port}
private let LEGENDX_CERT_PIN = "{cert_pin}"

private func lxSha256Hex(_ data: Data) -> String {{
    var digest = [UInt8](repeating: 0, count: Int(CC_SHA256_DIGEST_LENGTH))
    data.withUnsafeBytes {{ ptr in
        _ = CC_SHA256(ptr.baseAddress, CC_LONG(data.count), &digest)
    }}
    return digest.map {{ String(format: "%02X", $0) }}.joined()
}}

private func lxVerifyPinnedTrust(_ trust: SecTrust) -> Bool {{
    guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
          let leaf = chain.first else {{
        return false
    }}
    let der = SecCertificateCopyData(leaf) as Data
    return lxSha256Hex(der).caseInsensitiveCompare(LEGENDX_CERT_PIN) == .orderedSame
}}

private func lxJsonString(_ obj: Any) -> String {{
    guard let d = try? JSONSerialization.data(withJSONObject: obj, options: []),
          let s = String(data: d, encoding: .utf8) else {{
        return "{{}}"
    }}
    return s
}}

private func lxQuoteString(_ s: String) -> String {{
    guard let d = try? JSONSerialization.data(withJSONObject: [s], options: []),
          let arr = String(data: d, encoding: .utf8),
          arr.count >= 2 else {{
        return "\\"\\""
    }}
    return String(arr.dropFirst().dropLast())
}}

// MARK: - TLS Cert-Pinned HTTPS Client (replaces WKWebView fetch for self-signed VPS certs)
final class LegendXPinnedHttp: NSObject, URLSessionDelegate, @unchecked Sendable {{
    private lazy var session: URLSession = {{
        let cfg = URLSessionConfiguration.ephemeral
        cfg.requestCachePolicy = .reloadIgnoringLocalAndRemoteCacheData
        cfg.urlCache = nil
        cfg.connectionProxyDictionary = [:]
        cfg.httpMaximumConnectionsPerHost = 12
        cfg.timeoutIntervalForRequest = 30
        cfg.timeoutIntervalForResource = 60
        return URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
    }}()

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {{
        let space = challenge.protectionSpace
        if space.authenticationMethod == NSURLAuthenticationMethodServerTrust,
           let trust = space.serverTrust,
           space.host.caseInsensitiveCompare(LEGENDX_SERVER_HOST) == .orderedSame,
           lxVerifyPinnedTrust(trust) {{
            completionHandler(.useCredential, URLCredential(trust: trust))
            return
        }}
        completionHandler(.cancelAuthenticationChallenge, nil)
    }}

    func request(urlStr: String, method: String, headers: [String: String], bodyStr: String?,
                 timeoutSec: Double, asBase64: Bool, completion: @escaping ([String: Any]) -> Void) {{
        guard let url = URL(string: urlStr) else {{
            completion(["ok": false, "status": 0, "error": "Invalid URL"])
            return
        }}
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: max(5.0, timeoutSec))
        req.httpMethod = method.uppercased()
        req.setValue("close", forHTTPHeaderField: "Connection")
        for (k, v) in headers {{
            req.setValue(v, forHTTPHeaderField: k)
        }}
        if let b = bodyStr, !b.isEmpty, req.httpMethod != "GET", req.httpMethod != "HEAD" {{
            req.httpBody = b.data(using: .utf8)
        }}
        let task = session.dataTask(with: req) {{ data, resp, err in
            if let err = err {{
                completion(["ok": false, "status": 0, "error": err.localizedDescription])
                return
            }}
            let status = (resp as? HTTPURLResponse)?.statusCode ?? 200
            let raw = data ?? Data()
            if asBase64 {{
                let ctype = (resp as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Type") ?? "image/png"
                completion(["ok": status >= 200 && status < 300, "status": status, "b64": raw.base64EncodedString(), "contentType": ctype])
            }} else {{
                let text = String(data: raw, encoding: .utf8) ?? ""
                completion(["ok": status >= 200 && status < 300, "status": status, "text": text])
            }}
        }}
        task.resume()
    }}
}}

// MARK: - Buyer-IP Reverse TCP Relay (Network.framework NWConnection + TLS Pinning)
final class LegendXBuyerRelay: @unchecked Sendable {{
    private static let msgOpen: UInt8 = 1
    private static let msgOpenOk: UInt8 = 2
    private static let msgOpenErr: UInt8 = 3
    private static let msgData: UInt8 = 4
    private static let msgClose: UInt8 = 5
    private static let msgPing: UInt8 = 6
    private static let msgPong: UInt8 = 7
    private static let maxFrame = 256 * 1024

    private static let allowedSuffixes = [
        ".dblgnds.channel.or.jp", ".channel.or.jp", ".bn-ent.net",
        ".bandainamcoent.co.jp", ".bandainamcoent.com", ".bandainamco-ol.co.jp",
        ".dblegends.net", ".aktsk.com", ".aktsk.jp"
    ]

    private let queue = DispatchQueue(label: "com.legendx.ios.relay")
    private var token: String = ""
    private var hwid: String = ""
    private var running: Bool = false
    private var activeTunnel: NWConnection?
    private var pingTimer: DispatchSourceTimer?
    private var streams: [UInt32: NWConnection] = [:]
    private var recvBuf = Data()
    private var generation: UInt64 = 0

    func start(token: String, hwid: String) {{
        let tok = token.trimmingCharacters(in: .whitespacesAndNewlines)
        let hw = hwid.trimmingCharacters(in: .whitespacesAndNewlines)
        queue.async {{
            self.stopInternal()
            guard !tok.isEmpty else {{ return }}
            self.token = tok
            self.hwid = hw
            self.running = true
            self.connectTunnel(backoff: 0.5)
        }}
    }}

    func stop() {{
        queue.async {{
            self.running = false
            self.token = ""
            self.stopInternal()
        }}
    }}

    private func stopInternal() {{
        generation &+= 1
        pingTimer?.cancel()
        pingTimer = nil
        activeTunnel?.cancel()
        activeTunnel = nil
        for (_, conn) in streams {{
            conn.cancel()
        }}
        streams.removeAll()
        recvBuf.removeAll(keepingCapacity: false)
    }}

    private static func isAllowedTarget(host: String, port: Int) -> Bool {{
        var h = host.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        while h.hasSuffix(".") {{ h.removeLast() }}
        guard !h.isEmpty, port > 0, port <= 65535 else {{ return false }}
        for sfx in allowedSuffixes {{
            let root = String(sfx.dropFirst())
            if h.hasSuffix(sfx) || h == root {{ return true }}
        }}
        if port == 443 || (port >= 30000 && port <= 45000) {{
            return h != "localhost" && !h.hasPrefix("127.") && !h.hasPrefix("10.") && !h.hasPrefix("192.168.")
        }}
        return false
    }}

    private func connectTunnel(backoff: Double) {{
        guard running, !token.isEmpty else {{ return }}
        stopInternal()
        let myGen = generation

        let tlsOpts = NWProtocolTLS.Options()
        sec_protocol_options_set_verify_block(tlsOpts.securityProtocolOptions, {{ _, trust, complete in
            let secTrust = sec_trust_copy_ref(trust).takeRetainedValue()
            complete(lxVerifyPinnedTrust(secTrust))
        }}, queue)
        let tcpOpts = NWProtocolTCP.Options()
        tcpOpts.noDelay = true
        tcpOpts.enableKeepalive = true
        let params = NWParameters(tls: tlsOpts, tcp: tcpOpts)

        guard let nwPort = NWEndpoint.Port(rawValue: UInt16(LEGENDX_SERVER_PORT)) else {{ return }}
        let conn = NWConnection(host: NWEndpoint.Host(LEGENDX_SERVER_HOST), port: nwPort, using: params)
        activeTunnel = conn

        conn.stateUpdateHandler = {{ [weak self] state in
            guard let self = self, self.generation == myGen else {{ return }}
            switch state {{
            case .ready:
                let req = "GET /api/relay/tunnel HTTP/1.1\\r\\nHost: \\(LEGENDX_SERVER_HOST):\\(LEGENDX_SERVER_PORT)\\r\\nAuthorization: Bearer \\(self.token)\\r\\nX-HWID: \\(self.hwid)\\r\\nConnection: Upgrade\\r\\nUpgrade: legendx-relay\\r\\n\\r\\n"
                if let d = req.data(using: .ascii) {{
                    conn.send(content: d, completion: .contentProcessed({{ err in
                        if err != nil {{
                            self.scheduleReconnect(backoff: backoff)
                        }} else {{
                            self.readUpgradeHeader(conn: conn, gen: myGen, backoff: backoff)
                        }}
                    }}))
                }}
            case .failed(_), .cancelled:
                self.scheduleReconnect(backoff: backoff)
            default:
                break
            }}
        }}
        conn.start(queue: queue)
    }}

    private func scheduleReconnect(backoff: Double) {{
        guard running else {{ return }}
        stopInternal()
        let next = min(5.0, backoff * 1.5)
        let delay = backoff
        queue.asyncAfter(deadline: .now() + delay) {{ [weak self] in
            self?.connectTunnel(backoff: next)
        }}
    }}

    private func readUpgradeHeader(conn: NWConnection, gen: UInt64, backoff: Double) {{
        conn.receive(minimumIncompleteLength: 1, maximumLength: 4096) {{ [weak self] data, _, isComplete, err in
            guard let self = self, self.generation == gen else {{ return }}
            if err != nil || isComplete && (data == nil || data!.isEmpty) {{
                self.scheduleReconnect(backoff: backoff)
                return
            }}
            if let chunk = data {{
                self.recvBuf.append(chunk)
            }}
            let marker = Data("\\r\\n\\r\\n".utf8)
            if let range = self.recvBuf.range(of: marker) {{
                let headerData = self.recvBuf.subdata(in: 0..<range.lowerBound)
                self.recvBuf.removeSubrange(0..<range.upperBound)
                let hdr = String(data: headerData, encoding: .ascii) ?? ""
                let firstLine = hdr.components(separatedBy: "\\r\\n").first ?? ""
                guard firstLine.contains(" 101 ") else {{
                    self.scheduleReconnect(backoff: min(4.0, backoff * 1.5))
                    return
                }}
                self.startPingTimer(conn: conn, gen: gen)
                self.processFrames(conn: conn, gen: gen)
                self.readFramesLoop(conn: conn, gen: gen)
            }} else if self.recvBuf.count > 8192 {{
                self.scheduleReconnect(backoff: backoff)
            }} else {{
                self.readUpgradeHeader(conn: conn, gen: gen, backoff: backoff)
            }}
        }}
    }}

    private func startPingTimer(conn: NWConnection, gen: UInt64) {{
        pingTimer?.cancel()
        let t = DispatchSource.makeTimerSource(queue: queue)
        t.schedule(deadline: .now() + 18, repeating: 18)
        t.setEventHandler {{ [weak self] in
            guard let self = self, self.generation == gen else {{ return }}
            self.sendFrame(conn: conn, type: Self.msgPing, sid: 0, payload: Data())
        }}
        t.resume()
        pingTimer = t
    }}

    private func sendFrame(conn: NWConnection, type: UInt8, sid: UInt32, payload: Data) {{
        var frame = Data(capacity: 9 + payload.count)
        frame.append(type)
        var sBE = sid.bigEndian
        var lBE = UInt32(payload.count).bigEndian
        frame.append(Data(bytes: &sBE, count: 4))
        frame.append(Data(bytes: &lBE, count: 4))
        if !payload.isEmpty {{ frame.append(payload) }}
        conn.send(content: frame, completion: .contentProcessed({{ _ in }}))
    }}

    private func readFramesLoop(conn: NWConnection, gen: UInt64) {{
        conn.receive(minimumIncompleteLength: 1, maximumLength: 65536) {{ [weak self] data, _, isComplete, err in
            guard let self = self, self.generation == gen else {{ return }}
            if let chunk = data, !chunk.isEmpty {{
                self.recvBuf.append(chunk)
                self.processFrames(conn: conn, gen: gen)
            }}
            if err != nil || isComplete {{
                self.scheduleReconnect(backoff: 0.7)
                return
            }}
            self.readFramesLoop(conn: conn, gen: gen)
        }}
    }}

    private func processFrames(conn: NWConnection, gen: UInt64) {{
        while recvBuf.count >= 9 {{
            let s = recvBuf.startIndex
            let b0 = recvBuf[s]
            let sid = (UInt32(recvBuf[s + 1]) << 24)
                    | (UInt32(recvBuf[s + 2]) << 16)
                    | (UInt32(recvBuf[s + 3]) << 8)
                    | UInt32(recvBuf[s + 4])
            let lenU = (UInt32(recvBuf[s + 5]) << 24)
                     | (UInt32(recvBuf[s + 6]) << 16)
                     | (UInt32(recvBuf[s + 7]) << 8)
                     | UInt32(recvBuf[s + 8])
            let len = Int(lenU)
            if len < 0 || len > Self.maxFrame {{
                scheduleReconnect(backoff: 1.0)
                return
            }}
            if recvBuf.count < 9 + len {{ return }}
            let payload = len > 0 ? Data(recvBuf[(s + 9)..<(s + 9 + len)]) : Data()
            recvBuf.removeSubrange(s..<(s + 9 + len))
            recvBuf = Data(recvBuf)

            switch b0 {{
            case Self.msgPing:
                sendFrame(conn: conn, type: Self.msgPong, sid: 0, payload: Data())
            case Self.msgPong:
                break
            case Self.msgOpen:
                handleOpen(conn: conn, gen: gen, sid: sid, payload: payload)
            case Self.msgData:
                if let target = streams[sid], !payload.isEmpty {{
                    target.send(content: payload, completion: .contentProcessed({{ [weak self] err in
                        if err != nil {{
                            self?.queue.async {{
                                self?.closeStream(conn: conn, gen: gen, sid: sid)
                            }}
                        }}
                    }}))
                }}
            case Self.msgClose:
                if let target = streams.removeValue(forKey: sid) {{
                    target.cancel()
                }}
            default:
                break
            }}
        }}
    }}

    private func closeStream(conn: NWConnection, gen: UInt64, sid: UInt32) {{
        guard generation == gen else {{ return }}
        if let target = streams.removeValue(forKey: sid) {{
            target.cancel()
        }}
        sendFrame(conn: conn, type: Self.msgClose, sid: sid, payload: Data())
    }}

    private func handleOpen(conn: NWConnection, gen: UInt64, sid: UInt32, payload: Data) {{
        guard let json = try? JSONSerialization.jsonObject(with: payload) as? [String: Any],
              let host = json["host"] as? String,
              let portInt = (json["port"] as? NSNumber)?.intValue,
              Self.isAllowedTarget(host: host, port: portInt),
              let nwPort = NWEndpoint.Port(rawValue: UInt16(portInt)) else {{
            sendFrame(conn: conn, type: Self.msgOpenErr, sid: sid, payload: Data("Target host not permitted.".utf8))
            return
        }}
        let tcpOpts = NWProtocolTCP.Options()
        tcpOpts.noDelay = true
        tcpOpts.connectionTimeout = 15
        let params = NWParameters(tls: nil, tcp: tcpOpts)
        let target = NWConnection(host: NWEndpoint.Host(host), port: nwPort, using: params)
        streams[sid] = target
        var sentOpenOk = false

        target.stateUpdateHandler = {{ [weak self] st in
            guard let self = self, self.generation == gen else {{ return }}
            switch st {{
            case .ready:
                if !sentOpenOk {{
                    sentOpenOk = true
                    self.sendFrame(conn: conn, type: Self.msgOpenOk, sid: sid, payload: Data())
                    self.pumpTarget(conn: conn, gen: gen, sid: sid, target: target)
                }}
            case .failed(let e):
                if !sentOpenOk {{
                    sentOpenOk = true
                    self.streams.removeValue(forKey: sid)
                    self.sendFrame(conn: conn, type: Self.msgOpenErr, sid: sid, payload: Data(e.localizedDescription.utf8))
                }} else {{
                    self.closeStream(conn: conn, gen: gen, sid: sid)
                }}
            case .cancelled:
                self.streams.removeValue(forKey: sid)
            default:
                break
            }}
        }}
        target.start(queue: queue)
    }}

    private func pumpTarget(conn: NWConnection, gen: UInt64, sid: UInt32, target: NWConnection) {{
        target.receive(minimumIncompleteLength: 1, maximumLength: 16384) {{ [weak self] data, _, isComplete, err in
            guard let self = self, self.generation == gen else {{ return }}
            if let chunk = data, !chunk.isEmpty {{
                self.sendFrame(conn: conn, type: Self.msgData, sid: sid, payload: chunk)
            }}
            if err != nil || isComplete {{
                self.closeStream(conn: conn, gen: gen, sid: sid)
                return
            }}
            self.pumpTarget(conn: conn, gen: gen, sid: sid, target: target)
        }}
    }}
}}

// MARK: - Native In-App CAPTCHA & Bandai OAuth Challenge Sheet
@MainActor
final class LegendXChallengeVC: UIViewController, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {{
    private let challengeUrl: String
    private let kind: String
    private let onComplete: (String, String) -> Void
    private var webView: WKWebView!
    private var dokkanTimer: Timer?
    private var resolved = false

    init(url: String, kind: String, onComplete: @escaping (String, String) -> Void) {{
        self.challengeUrl = url
        self.kind = kind
        self.onComplete = onComplete
        super.init(nibName: nil, bundle: nil)
        self.modalPresentationStyle = .fullScreen
    }}

    required init?(coder: NSCoder) {{ fatalError("init(coder:) not supported") }}

    private var isBandai: Bool {{ kind.lowercased() == "bandai_oauth" }}
    private var isGoogleOAuth: Bool {{ kind.lowercased() == "google_oauth" }}
    private var isGoogleEmbedded: Bool {{ kind.lowercased() == "google_embedded" }}
    private var isDokkan: Bool {{
        if isGoogleOAuth || isGoogleEmbedded {{ return false }}
        let l = challengeUrl.lowercased()
        return l.contains("aktsk.com") || l.contains("captcha_session_key=") || l.contains("k-id.com")
    }}

    override func viewDidLoad() {{
        super.viewDidLoad()
        view.backgroundColor = .white

        let header = UIView()
        header.backgroundColor = .white
        header.translatesAutoresizingMaskIntoConstraints = false

        let titleLbl = UILabel()
        titleLbl.text = isBandai ? "Bandai Namco Sign In" : ((isGoogleOAuth || isGoogleEmbedded) ? "Google Sign In" : (isDokkan ? "Dokkan Verification" : "Verification"))
        titleLbl.font = .systemFont(ofSize: 16, weight: .bold)
        titleLbl.textColor = UIColor(red: 0.06, green: 0.09, blue: 0.16, alpha: 1.0)
        titleLbl.translatesAutoresizingMaskIntoConstraints = false

        let cancelBtn = UIButton(type: .system)
        cancelBtn.setTitle("Cancel", for: .normal)
        cancelBtn.titleLabel?.font = .systemFont(ofSize: 15, weight: .semibold)
        cancelBtn.setTitleColor(UIColor(red: 0.39, green: 0.45, blue: 0.55, alpha: 1.0), for: .normal)
        cancelBtn.addTarget(self, action: #selector(onCancelTap), for: .touchUpInside)
        cancelBtn.translatesAutoresizingMaskIntoConstraints = false

        let reloadBtn = UIButton(type: .system)
        reloadBtn.setTitle("Reload", for: .normal)
        reloadBtn.titleLabel?.font = .systemFont(ofSize: 14, weight: .semibold)
        reloadBtn.setTitleColor(UIColor(red: 0.01, green: 0.52, blue: 0.78, alpha: 1.0), for: .normal)
        reloadBtn.addTarget(self, action: #selector(onReloadTap), for: .touchUpInside)
        reloadBtn.translatesAutoresizingMaskIntoConstraints = false

        let sep = UIView()
        sep.backgroundColor = UIColor(red: 0.90, green: 0.91, blue: 0.94, alpha: 1.0)
        sep.translatesAutoresizingMaskIntoConstraints = false

        header.addSubview(titleLbl)
        header.addSubview(reloadBtn)
        header.addSubview(cancelBtn)
        header.addSubview(sep)

        let wcfg = WKWebViewConfiguration()
        wcfg.websiteDataStore = (isGoogleOAuth || isGoogleEmbedded) ? .nonPersistent() : .default()
        wcfg.userContentController.add(self, name: "NativeCap")
        webView = WKWebView(frame: .zero, configuration: wcfg)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.translatesAutoresizingMaskIntoConstraints = false
        if isBandai {{
            webView.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 16_7_12 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        }} else if isGoogleOAuth || isGoogleEmbedded {{
            webView.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
        }}

        view.addSubview(header)
        view.addSubview(webView)

        NSLayoutConstraint.activate([
            header.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            header.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            header.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            header.heightAnchor.constraint(equalToConstant: 50),

            titleLbl.centerYAnchor.constraint(equalTo: header.centerYAnchor),
            titleLbl.leadingAnchor.constraint(equalTo: header.leadingAnchor, constant: 18),

            cancelBtn.centerYAnchor.constraint(equalTo: header.centerYAnchor),
            cancelBtn.trailingAnchor.constraint(equalTo: header.trailingAnchor, constant: -18),

            reloadBtn.centerYAnchor.constraint(equalTo: header.centerYAnchor),
            reloadBtn.trailingAnchor.constraint(equalTo: cancelBtn.leadingAnchor, constant: -16),

            sep.leadingAnchor.constraint(equalTo: header.leadingAnchor),
            sep.trailingAnchor.constraint(equalTo: header.trailingAnchor),
            sep.bottomAnchor.constraint(equalTo: header.bottomAnchor),
            sep.heightAnchor.constraint(equalToConstant: 1),

            webView.topAnchor.constraint(equalTo: header.bottomAnchor),
            webView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            webView.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            webView.bottomAnchor.constraint(equalTo: view.bottomAnchor)
        ])

        if let u = URL(string: challengeUrl) {{
            webView.load(URLRequest(url: u))
        }}
        if isDokkan {{
            dokkanTimer = Timer.scheduledTimer(withTimeInterval: 0.45, repeats: true) {{ [weak self] _ in
                Task {{ @MainActor in
                    self?.pollDokkanPage()
                }}
            }}
        }} else if isGoogleEmbedded {{
            dokkanTimer = Timer.scheduledTimer(withTimeInterval: 0.50, repeats: true) {{ [weak self] _ in
                Task {{ @MainActor in
                    self?.pollGoogleEmbeddedCookie()
                }}
            }}
        }}
    }}

    private func finish(token: String, error: String) {{
        guard !resolved else {{ return }}
        resolved = true
        dokkanTimer?.invalidate()
        dokkanTimer = nil
        dismiss(animated: true) {{
            self.onComplete(token, error)
        }}
    }}

    @objc private func onCancelTap() {{
        finish(token: "", error: "Cancelled by user.")
    }}

    @objc private func onReloadTap() {{
        webView?.reload()
    }}

    private func extractBandaiCode(from url: String) -> String {{
        guard url.lowercased().contains("dble.bn-ent.net") else {{ return "" }}
        if let comps = URLComponents(string: url),
           let items = comps.queryItems {{
            for key in ["code", "authorization_code", "oauth_code"] {{
                if let val = items.first(where: {{ $0.name == key }})?.value, !val.isEmpty {{
                    return val
                }}
            }}
        }}
        let pattern = "[?&](?:code|authorization_code|oauth_code)=([^&#\\\\s]+)"
        if let rx = try? NSRegularExpression(pattern: pattern),
           let m = rx.firstMatch(in: url, range: NSRange(url.startIndex..., in: url)),
           m.numberOfRanges > 1,
           let r = Range(m.range(at: 1), in: url) {{
            return String(url[r]).removingPercentEncoding ?? String(url[r])
        }}
        return ""
    }}

    private func extractGoogleOAuthCode(from url: String) -> String {{
        let low = url.lowercased()
        guard low.contains("oauth2callback") || low.contains("com.googleusercontent.apps.") else {{ return "" }}
        if let comps = URLComponents(string: url),
           let code = comps.queryItems?.first(where: {{ $0.name == "code" }})?.value,
           !code.isEmpty {{
            return code
        }}
        return ""
    }}

    private func pollGoogleEmbeddedCookie() {{
        guard !resolved else {{ return }}
        webView.configuration.websiteDataStore.httpCookieStore.getAllCookies {{ [weak self] cookies in
            guard let self = self, !self.resolved else {{ return }}
            for c in cookies {{
                if c.name == "oauth_token", !c.value.isEmpty {{
                    if let data = try? JSONSerialization.data(withJSONObject: ["oauth_token": c.value, "email": ""]),
                       let jsonStr = String(data: data, encoding: .utf8) {{
                        Task {{ @MainActor in
                            self.finish(token: jsonStr, error: "")
                        }}
                    }}
                    return
                }}
            }}
        }}
    }}

    private func pollDokkanPage() {{
        guard !resolved else {{ return }}
        webView.evaluateJavaScript("(document.body && (document.body.innerText || document.body.textContent)) || ''") {{ [weak self] val, _ in
            guard let self = self, !self.resolved, let text = val as? String else {{ return }}
            let low = text.lowercased()
            if (low.contains("captcha_result") && low.contains("success")) || low.contains("verification completed") {{
                self.finish(token: "solved", error: "")
            }}
        }}
    }}

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {{
        guard let raw = message.body as? String else {{ return }}
        var val = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if val.hasPrefix("unity:") {{ val = String(val.dropFirst(6)) }}
        if !val.isEmpty {{
            finish(token: val, error: "")
        }}
    }}

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {{
        let u = navigationAction.request.url?.absoluteString ?? ""
        if isBandai {{
            let code = extractBandaiCode(from: u)
            if !code.isEmpty {{
                finish(token: code, error: "")
                decisionHandler(.cancel)
                return
            }}
        }}
        if isGoogleOAuth {{
            let gcode = extractGoogleOAuthCode(from: u)
            if !gcode.isEmpty {{
                finish(token: gcode, error: "")
                decisionHandler(.cancel)
                return
            }}
        }}
        if u.lowercased().contains("kid-agegate://") {{
            var sid = ""
            if let comps = URLComponents(string: u) {{
                sid = comps.queryItems?.first(where: {{ $0.name == "sessionId" || $0.name == "session_id" }})?.value ?? ""
            }}
            finish(token: sid.isEmpty ? "solved" : "kid_session:\\(sid)", error: "")
            decisionHandler(.cancel)
            return
        }}
        if u.hasPrefix("unity:") {{
            finish(token: String(u.dropFirst(6)), error: "")
            decisionHandler(.cancel)
            return
        }}
        decisionHandler(.allow)
    }}

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {{
        if navigationAction.targetFrame == nil {{
            webView.load(navigationAction.request)
        }}
        return nil
    }}

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {{
        guard !resolved else {{ return }}
        let cur = webView.url?.absoluteString ?? ""
        if isBandai {{
            let code = extractBandaiCode(from: cur)
            if !code.isEmpty {{
                finish(token: code, error: "")
            }}
        }} else if isGoogleOAuth {{
            let gcode = extractGoogleOAuthCode(from: cur)
            if !gcode.isEmpty {{
                finish(token: gcode, error: "")
            }}
        }} else if isGoogleEmbedded {{
            pollGoogleEmbeddedCookie()
        }} else if !isDokkan {{
            let js = "(function(){{var a=document.querySelector('a[href^=\\"unity:\\"]');if(a){{window.webkit.messageHandlers.NativeCap.postMessage(a.href);return;}}var t=document.body?(document.body.innerText||''):'';var m=t.match(/unity:[A-Za-z0-9+\\\\/=\\\\-_]+/);if(m)window.webkit.messageHandlers.NativeCap.postMessage(m[0]);}})();"
            webView.evaluateJavaScript(js, completionHandler: nil)
        }}
    }}
}}

// MARK: - Main Capacitor ViewController with LegendXNative JS Bridge
@objc(LegendXViewController)
class LegendXViewController: CAPBridgeViewController, WKScriptMessageHandler {{
    private let httpClient = LegendXPinnedHttp()
    private let ipRelay = LegendXBuyerRelay()
    private var introPlayer: AVAudioPlayer?
    private var bridgeRegistered = false

    private func playIntroSound() {{
        guard let url = Bundle.main.url(forResource: "intro", withExtension: "mp3", subdirectory: "public/assets") else {{ return }}
        try? AVAudioSession.sharedInstance().setCategory(.ambient, mode: .default)
        try? AVAudioSession.sharedInstance().setActive(true)
        if let player = try? AVAudioPlayer(contentsOf: url) {{
            player.prepareToPlay()
            player.play()
            self.introPlayer = player
        }}
    }}

    override func viewDidLoad() {{
        super.viewDidLoad()
        statusBarStyle = .darkContent
        setNeedsStatusBarAppearanceUpdate()
        view.backgroundColor = .white
        webView?.backgroundColor = .white
        webView?.scrollView.backgroundColor = .white
        webView?.scrollView.bounces = false
        webView?.scrollView.contentInsetAdjustmentBehavior = .never
        playIntroSound()
    }}

    override open func capacitorDidLoad() {{
        super.capacitorDidLoad()
        if !bridgeRegistered, let wv = bridge?.webView {{
            wv.configuration.userContentController.add(self, name: "LegendXNative")
            bridgeRegistered = true
        }}
    }}

    deinit {{
        ipRelay.stop()
    }}

    private func evalJS(_ script: String) {{
        DispatchQueue.main.async {{ [weak self] in
            self?.bridge?.webView?.evaluateJavaScript(script, completionHandler: nil)
        }}
    }}

    private func docsFolder(game: String) -> URL {{
        let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first!
        let sub = (game.lowercased() == "dokkan") ? "DBD" : "DBL"
        let dir = docs.appendingPathComponent("LegendX", isDirectory: true).appendingPathComponent(sub, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }}

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {{
        guard let body = message.body as? [String: Any],
              let op = body["op"] as? String else {{ return }}
        let reqId = body["id"] as? String ?? ""

        switch op {{
        case "http":
            let urlStr = body["url"] as? String ?? ""
            let method = body["method"] as? String ?? "GET"
            let headers = body["headers"] as? [String: String] ?? [:]
            let reqBody = body["body"] as? String
            let timeoutSec = ((body["timeoutMs"] as? NSNumber)?.doubleValue ?? 25000.0) / 1000.0
            let asB64 = (body["asBase64"] as? Bool) ?? false
            httpClient.request(urlStr: urlStr, method: method, headers: headers, bodyStr: reqBody,
                               timeoutSec: timeoutSec, asBase64: asB64) {{ [weak self] res in
                self?.evalJS("window.__onNativeHttp && window.__onNativeHttp(\\(lxQuoteString(reqId)), \\(lxJsonString(res)));")
            }}

        case "startRelay":
            let tok = body["token"] as? String ?? ""
            let hw = body["hwid"] as? String ?? ""
            ipRelay.start(token: tok, hwid: hw)

        case "stopRelay":
            ipRelay.stop()

        case "openChallenge":
            let cid = body["cid"] as? String ?? ""
            let url = body["url"] as? String ?? ""
            let kind = body["kind"] as? String ?? "captcha"
            DispatchQueue.main.async {{ [weak self] in
                guard let self = self else {{ return }}
                let vc = LegendXChallengeVC(url: url, kind: kind) {{ [weak self] token, err in
                    self?.evalJS("window.__onNativeChallengeResult && window.__onNativeChallengeResult(\\(lxQuoteString(cid)), \\(lxQuoteString(token)), \\(lxQuoteString(err)));")
                }}
                var presenter: UIViewController = self
                while let top = presenter.presentedViewController, !top.isBeingDismissed {{
                    presenter = top
                }}
                presenter.present(vc, animated: true)
            }}

        case "exportFile":
            let rawName = body["filename"] as? String ?? "save.json"
            let content = body["content"] as? String ?? ""
            let safeName = rawName.replacingOccurrences(of: "[^A-Za-z0-9._-]", with: "_", options: .regularExpression)
            let tmpUrl = FileManager.default.temporaryDirectory.appendingPathComponent(safeName)
            do {{
                try content.write(to: tmpUrl, atomically: true, encoding: .utf8)
                let av = UIActivityViewController(activityItems: [tmpUrl], applicationActivities: nil)
                if let pop = av.popoverPresentationController {{
                    pop.sourceView = self.view
                    pop.sourceRect = CGRect(x: self.view.bounds.midX, y: self.view.bounds.maxY - 60, width: 1, height: 1)
                }}
                present(av, animated: true)
                evalJS("window.__onNativeMsg && window.__onNativeMsg(\\(lxQuoteString(reqId)), \\(lxJsonString(["ok": true, "path": safeName])));")
            }} catch {{
                evalJS("window.__onNativeMsg && window.__onNativeMsg(\\(lxQuoteString(reqId)), \\(lxJsonString(["ok": false, "error": error.localizedDescription])));")
            }}

        case "syncDocSave":
            let game = body["game"] as? String ?? "dbl"
            let name = (body["name"] as? String ?? "save").replacingOccurrences(of: "[^A-Za-z0-9._-]", with: "_", options: .regularExpression)
            let content = body["content"] as? String ?? ""
            let dir = docsFolder(game: game)
            if !content.isEmpty {{
                let f = dir.appendingPathComponent(name + ".json")
                try? content.write(to: f, atomically: true, encoding: .utf8)
            }}
            if let ecdB64 = body["ecdB64"] as? String, !ecdB64.isEmpty,
               let rawEcd = Data(base64Encoded: ecdB64) {{
                let ef = dir.appendingPathComponent(name + ".ecd")
                try? rawEcd.write(to: ef, options: .atomic)
            }}
            evalJS("window.__onNativeMsg && window.__onNativeMsg(\\(lxQuoteString(reqId)), \\(lxJsonString(["ok": true])));")

        case "listDocSaves":
            let game = body["game"] as? String ?? "dbl"
            let dir = docsFolder(game: game)
            var items: [String] = []
            if let urls = try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil) {{
                for u in urls where u.pathExtension.lowercased() == "json" {{
                    if let txt = try? String(contentsOf: u, encoding: .utf8) {{
                        items.append(txt)
                    }}
                }}
            }}
            evalJS("window.__onNativeMsg && window.__onNativeMsg(\\(lxQuoteString(reqId)), \\(lxJsonString(["ok": true, "items": items])));")

        case "deleteDocSave":
            let game = body["game"] as? String ?? "dbl"
            let name = (body["name"] as? String ?? "save").replacingOccurrences(of: "[^A-Za-z0-9._-]", with: "_", options: .regularExpression)
            let dir = docsFolder(game: game)
            try? FileManager.default.removeItem(at: dir.appendingPathComponent(name + ".json"))
            try? FileManager.default.removeItem(at: dir.appendingPathComponent(name + ".ecd"))

        case "openExternal":
            if let urlStr = body["url"] as? String, let u = URL(string: urlStr) {{
                UIApplication.shared.open(u, options: [:], completionHandler: nil)
            }}

        default:
            break
        }}
    }}
}}

@UIApplicationMain
class AppDelegate: UIResponder, UIApplicationDelegate {{
    var window: UIWindow?

    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {{
        return true
    }}

    func application(_ app: UIApplication, open url: URL, options: [UIApplication.OpenURLOptionsKey: Any] = [:]) -> Bool {{
        return ApplicationDelegateProxy.shared.application(app, open: url, options: options)
    }}

    func application(_ application: UIApplication, continue userActivity: NSUserActivity, restorationHandler: @escaping ([UIUserActivityRestoring]?) -> Void) -> Bool {{
        return ApplicationDelegateProxy.shared.application(application, continue: userActivity, restorationHandler: restorationHandler)
    }}
}}

class SceneDelegate: UIResponder, UIWindowSceneDelegate {{
    var window: UIWindow?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {{
        guard let _ = (scene as? UIWindowScene) else {{ return }}
    }}

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {{
        guard let url = URLContexts.first?.url else {{ return }}
        _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, open: url, options: [:])
    }}

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {{
        _ = ApplicationDelegateProxy.shared.application(UIApplication.shared, continue: userActivity, restorationHandler: {{ _ in }})
    }}
}}
"""


def build_ios(version: str = CLIENT_VERSION) -> Path:
    print(f'\n=== Building LegendX iOS v{version} ===', flush=True)
    if not (MOBILE_DIR / 'package.json').is_file():
        raise FileNotFoundError(f'Missing {MOBILE_DIR / "package.json"}')

    npm = _npm_bin('npm')
    npx = _npm_bin('npx')
    RELEASE_IOS.mkdir(parents=True, exist_ok=True)
    RELEASE_UPDATES.mkdir(parents=True, exist_ok=True)

    # Sync package.json version & exact sealed desktop server URL into mobile_app/www/index.html
    server_url = license_client._default_server_url().rstrip('/')
    cert_pin = str(license_client.SERVER_CERT_PIN_SHA256 or '').strip().upper()
    from urllib.parse import urlparse
    parsed_srv = urlparse(server_url)
    srv_host = parsed_srv.hostname or '94.130.238.182'
    srv_port = int(parsed_srv.port or 8787)

    try:
        pkg_path = MOBILE_DIR / 'package.json'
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
        html = re.sub(r"LegendX v[0-9.]+", f"LegendX v{version}", html)
        html = re.sub(r"const SERVER_URL = '[^']*';", f"const SERVER_URL = '{server_url}';", html)
        idx_path.write_text(html, encoding='utf-8')

    if (MOBILE_DIR / 'ios').exists():
        shutil.rmtree(MOBILE_DIR / 'ios', ignore_errors=True)

    _run([npm, 'install', '--no-audit', '--no-fund'], cwd=MOBILE_DIR)
    _run([npx, 'cap', 'add', 'ios'], cwd=MOBILE_DIR)
    _run([npx, 'cap', 'sync', 'ios'], cwd=MOBILE_DIR)

    ios_app_dir = MOBILE_DIR / 'ios' / 'App'
    _prepare_ios_assets(ios_app_dir)

    # Set Podfile deployment target to 15.0 for broad iOS 15-26 compatibility
    podfile = ios_app_dir / 'Podfile'
    if podfile.is_file():
        import re as _re
        ptxt = podfile.read_text(encoding='utf-8')
        ptxt = _re.sub(r"platform :ios,\s*'[^']+'", "platform :ios, '15.0'", ptxt)
        podfile.write_text(ptxt, encoding='utf-8')

    # Wire Main.storyboard to LegendXViewController (CAPBridgeViewController subclass)
    storyboard = ios_app_dir / 'App' / 'Base.lproj' / 'Main.storyboard'
    if storyboard.is_file():
        sb_txt = storyboard.read_text(encoding='utf-8')
        sb_txt = sb_txt.replace(
            'customClass="CAPBridgeViewController" customModule="Capacitor"',
            'customClass="LegendXViewController" customModule="App"',
        )
        storyboard.write_text(sb_txt, encoding='utf-8')

    # Configure Info.plist: ATS, Files app visibility, UIScene lifecycle, arm64, version
    info_plist = ios_app_dir / 'App' / 'Info.plist'
    if info_plist.is_file():
        import re as _re
        plist_txt = info_plist.read_text(encoding='utf-8')
        plist_txt = _re.sub(
            r'(<key>CFBundleShortVersionString</key>\s*<string>)[^<]*(</string>)',
            rf'\g<1>{version}\g<2>',
            plist_txt,
        )
        plist_txt = plist_txt.replace('<string>armv7</string>', '<string>arm64</string>')
        inject_blocks = ''
        if 'NSAppTransportSecurity' not in plist_txt:
            inject_blocks += (
                "\t<key>NSAppTransportSecurity</key>\n"
                "\t<dict>\n"
                "\t\t<key>NSAllowsArbitraryLoads</key>\n"
                "\t\t<true/>\n"
                "\t</dict>\n"
            )
        if 'UIFileSharingEnabled' not in plist_txt:
            inject_blocks += (
                "\t<key>UIFileSharingEnabled</key>\n"
                "\t<true/>\n"
                "\t<key>LSSupportsOpeningDocumentsInPlace</key>\n"
                "\t<true/>\n"
                "\t<key>UIStatusBarStyle</key>\n"
                "\t<string>UIStatusBarStyleDarkContent</string>\n"
            )
        if 'UIApplicationSceneManifest' not in plist_txt:
            inject_blocks += (
                "\t<key>UIApplicationSceneManifest</key>\n"
                "\t<dict>\n"
                "\t\t<key>UIApplicationSupportsMultipleScenes</key>\n"
                "\t\t<false/>\n"
                "\t\t<key>UISceneConfigurations</key>\n"
                "\t\t<dict>\n"
                "\t\t\t<key>UIWindowSceneSessionRoleApplication</key>\n"
                "\t\t\t<array>\n"
                "\t\t\t\t<dict>\n"
                "\t\t\t\t\t<key>UISceneConfigurationName</key>\n"
                "\t\t\t\t\t<string>Default Configuration</string>\n"
                "\t\t\t\t\t<key>UISceneDelegateClassName</key>\n"
                "\t\t\t\t\t<string>$(PRODUCT_MODULE_NAME).SceneDelegate</string>\n"
                "\t\t\t\t\t<key>UISceneStoryboardFile</key>\n"
                "\t\t\t\t\t<string>Main</string>\n"
                "\t\t\t\t</dict>\n"
                "\t\t\t</array>\n"
                "\t\t</dict>\n"
                "\t</dict>\n"
            )
        if inject_blocks:
            idx_last = plist_txt.rfind('</dict>')
            if idx_last >= 0:
                plist_txt = plist_txt[:idx_last] + inject_blocks + plist_txt[idx_last:]
        info_plist.write_text(plist_txt, encoding='utf-8')

    app_delegate = ios_app_dir / 'App' / 'AppDelegate.swift'
    if app_delegate.is_file():
        app_delegate.write_text(_generate_ios_appdelegate_swift(srv_host, srv_port, cert_pin), encoding='utf-8')
        print(f'[OK] Configured iOS native TLS pinning + BuyerIpRelay + ChallengeVC ({cert_pin[:16]}...)', flush=True)
    if SERVER_CERT.is_file() and (ios_app_dir / 'App').is_dir():
        shutil.copy2(SERVER_CERT, ios_app_dir / 'App' / 'legendx_server.pem')

    if sys.platform == 'darwin' and shutil.which('xcodebuild'):
        if (ios_app_dir / 'Podfile').is_file() and not (ios_app_dir / 'App.xcworkspace').is_dir():
            if shutil.which('pod'):
                _run(['pod', 'install'], cwd=ios_app_dir)
        build_out = BUILD_TMP / 'ios_build'
        if build_out.exists():
            shutil.rmtree(build_out, ignore_errors=True)
        if (ios_app_dir / 'App.xcworkspace').is_dir():
            target_flag = ['-workspace', 'App.xcworkspace']
        else:
            target_flag = ['-project', 'App.xcodeproj']
        _run(
            [
                'xcodebuild', *target_flag,
                '-scheme', 'App',
                '-configuration', 'Release',
                '-sdk', 'iphoneos',
                '-derivedDataPath', str(build_out),
                'IPHONEOS_DEPLOYMENT_TARGET=15.0',
                'CODE_SIGNING_ALLOWED=NO',
                'CODE_SIGNING_REQUIRED=NO',
                'CODE_SIGN_IDENTITY=',
                'build',
            ],
            cwd=ios_app_dir,
        )
        apps = list(build_out.rglob('*.app'))
        if not apps:
            raise FileNotFoundError(f'No .app bundle produced under {build_out}')
        built_app = apps[0]
        ipa_path = RELEASE_IOS / 'LegendX.ipa'
        if ipa_path.exists():
            ipa_path.unlink()
        payload_stage = BUILD_TMP / 'ipa_stage'
        if payload_stage.exists():
            shutil.rmtree(payload_stage, ignore_errors=True)
        (payload_stage / 'Payload').mkdir(parents=True, exist_ok=True)
        shutil.copytree(built_app, payload_stage / 'Payload' / 'LegendX.app', symlinks=True)
        _run(['zip', '-qry', str(ipa_path), 'Payload'], cwd=payload_stage)
        shutil.copy2(ipa_path, RELEASE_UPDATES / 'LegendX.ipa')
        digest = _sha256(ipa_path)
        meta = {
            'version': version,
            'filename': 'LegendX.ipa',
            'sha256': digest,
            'size': ipa_path.stat().st_size,
            'published_at': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
        }
        (RELEASE_IOS / 'ios-latest.json').write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
        print(f'[OK] Unsigned iOS IPA ready: {ipa_path} ({ipa_path.stat().st_size / (1024 * 1024):.2f} MB)', flush=True)
        return ipa_path

    # On Windows / Linux (no Xcode): package the ready-to-build Capacitor Xcode project + 1-click Mac build script
    mac_script = """#!/bin/bash
set -e
cd "$(dirname "$0")/ios/App"
if [ -f Podfile ] && [ ! -d App.xcworkspace ]; then
  pod install
fi
if [ -d App.xcworkspace ]; then
  xcodebuild -workspace App.xcworkspace -scheme App -configuration Release -sdk iphoneos \
    -derivedDataPath build_out IPHONEOS_DEPLOYMENT_TARGET=15.0 CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" build
else
  xcodebuild -project App.xcodeproj -scheme App -configuration Release -sdk iphoneos \
    -derivedDataPath build_out IPHONEOS_DEPLOYMENT_TARGET=15.0 CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" build
fi
APP_PATH="$(find build_out -name '*.app' -type d | head -n 1)"
rm -rf Payload LegendX.ipa
mkdir -p Payload
cp -R "$APP_PATH" Payload/LegendX.app
zip -r LegendX.ipa Payload
rm -rf Payload build_out
echo "[OK] Built $(pwd)/LegendX.ipa"
"""
    proj_zip = RELEASE_IOS / 'LegendX-iOS-Project.zip'
    with zipfile.ZipFile(proj_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
        for base_item in ('capacitor.config.json', 'package.json'):
            fp = MOBILE_DIR / base_item
            if fp.is_file():
                zf.write(fp, base_item)
        for folder in ('www', 'ios'):
            fdir = MOBILE_DIR / folder
            if fdir.is_dir():
                for fp in fdir.rglob('*'):
                    if fp.is_file():
                        zf.write(fp, fp.relative_to(MOBILE_DIR).as_posix())
        zi = zipfile.ZipInfo('build_ipa_on_mac.sh')
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o100755 << 16
        zf.writestr(zi, mac_script.encode('utf-8'))

    print(
        f'[OK] iOS Xcode project packaged: {proj_zip} ({proj_zip.stat().st_size / 1024:.0f} KB)\n'
        '     Note: Compiling a signed/unsigned .ipa requires macOS + Xcode. '
        'Run build_ipa_on_mac.sh (or `python build_mac_ios.py --ios`) on a Mac.',
        flush=True,
    )
    return proj_zip


def main():
    p = argparse.ArgumentParser(description='LegendX Hub macOS & iOS Builder')
    p.add_argument('--mac', action='store_true', help='Build macOS LegendX-macOS.dmg only (removes stale .app / .zip)')
    p.add_argument('--no-dmg', action='store_true', help='Skip .dmg creation and build only .zip')
    p.add_argument('--ios', action='store_true', help='Build iOS LegendX.ipa (on macOS) or ready Xcode project zip (on Windows/Linux)')
    p.add_argument('--all', action='store_true', help='Build both macOS and iOS targets')
    p.add_argument('--version', default=CLIENT_VERSION)
    p.add_argument('--keep-temp', action='store_true', help='Skip post-build temp cleanup (debugging only)')
    args = p.parse_args()

    none_set = not (args.mac or args.ios or args.all)
    try:
        if args.mac or args.all or none_set:
            build_macos(version=args.version, build_dmg=not args.no_dmg)
        if args.ios or args.all or none_set:
            build_ios(version=args.version)
    finally:
        if not args.keep_temp:
            cleanup_temp_and_cache()


if __name__ == '__main__':
    main()
