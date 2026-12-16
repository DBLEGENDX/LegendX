"""Unified builder for LegendX Hub (Server + Windows Client + Android + macOS + iOS).

Usage:
    python build.py --all        # Build server + Windows client + Android + macOS + iOS
    python build.py --server     # Build VPS server (releases/server/LegendXServer.exe)
    python build.py --client     # Build Windows client (releases/client/LegendX.exe)
    python build.py --android    # Build Android APK (releases/android/LegendX.apk)
    python build.py --macos      # Build macOS bundle (releases/macos/LegendX-macOS.zip)
    python build.py --ios        # Build iOS IPA (on macOS) or Xcode project zip (on Windows)

Automatically cleans all temporary build files and caches after every build.
"""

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
SERVER_SRC = ROOT / 'server'
CLIENT_SRC = ROOT / 'client'
ASSETS_SRC = ROOT / 'assets' / 'resources'
RELEASE_SERVER = ROOT / 'releases' / 'server'
RELEASE_CLIENT = ROOT / 'releases' / 'client'
BUILD_TMP = ROOT / 'build_tmp'

sys.path.insert(0, str(ROOT))
from gui.auto_updater import CLIENT_VERSION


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
        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.venv', 'saves', 'logs', 'cache'),
    )


def build_server():
    print('\n=== Building LegendXServer.exe (Unified DBL + Dokkan VPS Cloud Server) ===', flush=True)
    dist_dir = BUILD_TMP / 'server_dist'
    work_dir = BUILD_TMP / 'server_work'
    spec_dir = BUILD_TMP / 'server_spec'
    for d in (dist_dir, work_dir, spec_dir):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable, '-m', 'PyInstaller',
        '--noconfirm',
        '--onedir',
        '--console',
        '--name', 'LegendXServer',
        '--distpath', str(dist_dir),
        '--workpath', str(work_dir),
        '--specpath', str(spec_dir),
        '--paths', str(SERVER_SRC),
        '--hidden-import', 'engine_worker_dbl',
        '--hidden-import', 'engine_worker_dokkan',
        '--hidden-import', 'cloud_engine',
        '--hidden-import', 'relay_hub',
        '--hidden-import', 'discord_download_bot',
        '--collect-all', 'discord',
        '--collect-all', 'aiohttp',
        '--collect-all', 'multidict',
        '--collect-all', 'yarl',
        '--collect-all', 'frozenlist',
        '--collect-all', 'propcache',
        '--hidden-import', 'colorama',
        '--hidden-import', 'requests',
        '--hidden-import', 'urllib3',
        '--hidden-import', 'certifi',
        '--hidden-import', 'cryptography',
        '--collect-all', 'google.protobuf',
        '--collect-all', 'Crypto',
        '--hidden-import', 'google.protobuf',
        '--hidden-import', 'google.protobuf.internal',
        '--hidden-import', 'google.protobuf.internal.builder',
        '--hidden-import', 'google.protobuf.json_format',
        '--hidden-import', 'google.protobuf.descriptor',
        '--hidden-import', 'google.protobuf.descriptor_pool',
        '--hidden-import', 'google.protobuf.symbol_database',
        '--hidden-import', 'Crypto.Cipher.AES',
        '--hidden-import', 'Crypto.Protocol.KDF',
        '--hidden-import', 'Crypto.Random',
        '--hidden-import', 'Crypto.Util.Padding',
        '--hidden-import', 'brotli',
        '--hidden-import', 'socks',
        '--hidden-import', 'sqlite3',
        str(SERVER_SRC / 'server.py'),
    ]
    subprocess.run(cmd, check=True)

    built_dir = dist_dir / 'LegendXServer'
    RELEASE_SERVER.mkdir(parents=True, exist_ok=True)

    # Preserve stateful VPS files: licenses.db, server_config.json, data/, updates/
    PRESERVE = {'licenses.db', 'licenses.db-wal', 'licenses.db-shm', 'server_config.json', 'data', 'updates'}
    for item in built_dir.iterdir():
        dst = RELEASE_SERVER / item.name
        if item.name in PRESERVE:
            continue
        if item.is_dir():
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(item, dst)
        else:
            shutil.copy2(item, dst)

    # Copy dashboard.html + TLS certs + both game engines onto VPS folder
    for fname in ('dashboard.html', 'server_cert.pem', 'server_key.pem'):
        src = SERVER_SRC / fname
        if src.is_file():
            shutil.copy2(src, RELEASE_SERVER / fname)

    _copy_tree_clean(ROOT / 'engine_dbl', RELEASE_SERVER / 'engine_dbl')
    _copy_tree_clean(ROOT / 'engine_dokkan', RELEASE_SERVER / 'engine_dokkan')
    if (ROOT / 'mobile_app' / 'www' / 'index.html').is_file():
        dst_mob = RELEASE_SERVER / 'mobile_app' / 'www'
        dst_mob.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / 'mobile_app' / 'www' / 'index.html', dst_mob / 'index.html')
    (RELEASE_SERVER / 'updates').mkdir(parents=True, exist_ok=True)
    (RELEASE_SERVER / 'data' / 'card_thumbs').mkdir(parents=True, exist_ok=True)

    print(f'[OK] Server ready at: {RELEASE_SERVER / "LegendXServer.exe"}', flush=True)


def build_macos_bundle(version: str = CLIENT_VERSION):
    """Build a 1-click macOS LegendX.app bundle & stage LegendX-macOS.zip in server/updates/."""
    import zipfile
    print(f'\n=== Building 1-Click macOS LegendX.app v{version} ===', flush=True)
    mac_root = ROOT / 'releases' / 'macos'
    app_dir = mac_root / 'LegendX.app'
    if app_dir.exists():
        shutil.rmtree(app_dir, ignore_errors=True)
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
    launcher_path = macos_bin / 'LegendX'
    launcher_path.write_text(launcher, encoding='utf-8', newline='\n')

    # Copy ONLY thin client + GUI + resources (ZERO game engine code!)
    _copy_tree_clean(CLIENT_SRC, res_dir / 'client')
    _copy_tree_clean(ROOT / 'gui', res_dir / 'gui')
    _copy_tree_clean(ASSETS_SRC, res_dir / 'assets' / 'resources')

    zip_path = mac_root / 'LegendX-macOS.zip'
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for fp in app_dir.rglob('*'):
            if fp.is_file():
                rel = fp.relative_to(mac_root).as_posix()
                zi = zipfile.ZipInfo(rel)
                zi.compress_type = zipfile.ZIP_DEFLATED
                # Preserve executable permission (+x) on Contents/MacOS/LegendX for macOS!
                if rel.endswith('Contents/MacOS/LegendX'):
                    zi.external_attr = 0o100755 << 16
                else:
                    zi.external_attr = 0o100644 << 16
                zf.writestr(zi, fp.read_bytes())

    updates_dir = RELEASE_SERVER / 'updates'
    updates_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(zip_path, updates_dir / 'LegendX-macOS.zip')
    print(f'[OK] macOS 1-click bundle ready: {zip_path} ({zip_path.stat().st_size / 1024:.0f} KB)', flush=True)


def build_client(use_nuitka: bool = True, version: str = CLIENT_VERSION, notes: str = ''):
    print(f'\n=== Building LegendX.exe v{version} (Thin Encrypted Windows Client) ===', flush=True)
    RELEASE_CLIENT.mkdir(parents=True, exist_ok=True)
    ico_path = ASSETS_SRC / 'icons' / 'LegendX.ico'

    out_exe = RELEASE_CLIENT / 'LegendX.exe'
    if use_nuitka:
        work_dir = BUILD_TMP / 'client_nuitka'
        work_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env['PYTHONPATH'] = f'{CLIENT_SRC};{ROOT}'
        cmd = [
            sys.executable, '-m', 'nuitka',
            '--standalone',
            '--onefile',
            '--onefile-tempdir-spec={CACHE_DIR}/LegendX/{VERSION}',
            f'--file-version={version}',
            f'--product-version={version}',
            '--assume-yes-for-downloads',
            '--windows-console-mode=disable',
            '--enable-plugin=pyqt6',
            f'--output-dir={work_dir}',
            '--output-filename=LegendX.exe',
            '--include-package=gui',
            '--include-package=utils',
            '--include-package=cryptography',
            f'--include-data-dir={ASSETS_SRC}=assets/resources',
            '--nofollow-import-to=engine_dbl',
            '--nofollow-import-to=engine_dokkan',
            '--nofollow-import-to=PyQt5',
            '--nofollow-import-to=tkinter',
            '--nofollow-import-to=matplotlib',
            '--nofollow-import-to=numpy',
            '--nofollow-import-to=scipy',
        ]
        if ico_path.is_file():
            cmd.append(f'--windows-icon-from-ico={ico_path}')
        cmd.append(str(CLIENT_SRC / 'legendx_hub_client.py'))
        subprocess.run(cmd, check=True, env=env)
        built_exe = work_dir / 'LegendX.exe'
        shutil.copy2(built_exe, out_exe)
    else:
        dist_dir = BUILD_TMP / 'client_dist'
        work_dir = BUILD_TMP / 'client_work'
        spec_dir = BUILD_TMP / 'client_spec'
        for d in (dist_dir, work_dir, spec_dir):
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable, '-m', 'PyInstaller',
            '--noconfirm',
            '--onefile',
            '--windowed',
            '--name', 'LegendX',
            '--distpath', str(dist_dir),
            '--workpath', str(work_dir),
            '--specpath', str(spec_dir),
            '--paths', str(CLIENT_SRC),
            '--paths', str(ROOT),
            '--add-data', f'{ASSETS_SRC};assets/resources',
            '--hidden-import', 'cryptography.hazmat.primitives.ciphers.aead',
            '--hidden-import', 'cryptography.hazmat.primitives.padding',
            '--hidden-import', 'gui.dokkan_linker',
            '--exclude-module', 'engine_dbl',
            '--exclude-module', 'engine_dokkan',
            '--exclude-module', 'PyQt5',
        ]
        if ico_path.is_file():
            cmd.extend(['--icon', str(ico_path)])
        cmd.append(str(CLIENT_SRC / 'legendx_hub_client.py'))
        subprocess.run(cmd, check=True)
        shutil.copy2(dist_dir / 'LegendX.exe', out_exe)

    # Auto-publish freshly built LegendX.exe into releases/server/updates/
    updates_dir = RELEASE_SERVER / 'updates'
    updates_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(out_exe, updates_dir / 'LegendX.exe')
    digest = _sha256(out_exe)
    meta = {
        'version': version,
        'notes': notes or f'LegendX Hub v{version} (Dragon Ball Legends + DBZ Dokkan Battle)',
        'filename': 'LegendX.exe',
        'sha256': digest,
        'size': out_exe.stat().st_size,
        'published_at': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
    }
    (updates_dir / 'latest.json').write_text(json.dumps(meta, indent=2) + '\n', encoding='utf-8')
    print(f'[OK] Client ready at: {out_exe} ({out_exe.stat().st_size / (1024*1024):.1f} MB)', flush=True)
    print(f'[OK] Published auto-update -> {updates_dir / "LegendX.exe"} (SHA256: {digest[:16]}...)', flush=True)


def cleanup_temp_and_cache():
    """Remove all temporary build directories and Python/mobile caches."""
    print('\n=== Cleaning temporary build files & caches ===', flush=True)
    targets = [
        BUILD_TMP,
        ROOT / 'mobile_app' / 'android',
        ROOT / 'mobile_app' / 'ios',
        ROOT / 'mobile_app' / 'node_modules',
        ROOT / 'mobile_app' / '.gradle',
        ROOT / 'mobile_app' / 'package-lock.json',
    ]
    for target in targets:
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
    for pyc in ROOT.rglob('*.pyc'):
        if '.git' in pyc.parts or '.venv' in pyc.parts:
            continue
        try:
            pyc.unlink(missing_ok=True)
        except OSError:
            pass
    print('[OK] Temporary build files & caches cleaned.', flush=True)


def main():
    p = argparse.ArgumentParser(description='LegendX Hub Unified Builder')
    p.add_argument('--server', action='store_true')
    p.add_argument('--client', action='store_true')
    p.add_argument('--android', action='store_true')
    p.add_argument('--android-debug', action='store_true', help='Build debug APK when --android is set')
    p.add_argument('--macos', action='store_true')
    p.add_argument('--ios', action='store_true')
    p.add_argument('--all', action='store_true')
    p.add_argument('--pyinstaller-client', action='store_true', help='Use PyInstaller instead of Nuitka for client')
    p.add_argument('--keep-temp', action='store_true', help='Keep build_tmp/ and caches after build')
    p.add_argument('--version', default=CLIENT_VERSION)
    p.add_argument('--notes', default='')
    args = p.parse_args()

    none_set = not (args.server or args.client or args.android or args.macos or args.ios or args.all)
    try:
        if args.server or args.all or none_set:
            build_server()
        if args.macos or args.all:
            import build_mac_ios
            build_mac_ios.build_macos(version=args.version, build_dmg=True)
        if args.android or args.all:
            import build_android
            build_android.build_android(debug=args.android_debug, version=args.version, clean=False)
        if args.ios or args.all:
            import build_mac_ios
            build_mac_ios.build_ios(version=args.version)
        if args.client or args.all or none_set:
            build_client(use_nuitka=not args.pyinstaller_client, version=args.version, notes=args.notes)
    finally:
        if not args.keep_temp:
            cleanup_temp_and_cache()


if __name__ == '__main__':
    main()
