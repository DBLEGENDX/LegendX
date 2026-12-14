"""Headless Dokkan Battle Emulator Linker for LegendX Hub.

Replaces the non-functional Dokkan Bandai OAuth link flow with an automated,
zero-console-window ADB injector that works on LDPlayer 14 (recommended) and
all other rooted Android emulators (LDPlayer 4/9/14, BlueStacks, MuMu, Nox, MEmu).

Supports:
  - Android Global (gb -> com.bandainamcogames.dbzdokkanww)
  - iOS Global (inject into LDPlayer -> link Google -> transfer to iPhone keeping stones)
  - Japan (jp -> com.bandainamcogames.dbzdokkan, auto-extracts live AES key from APK)
"""

import base64
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import uuid

from PyQt6.QtCore import QObject, QSettings, Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

IS_MACOS = sys.platform == 'darwin'

LDPLAYER_DOWNLOAD_URL = (
    'https://setup.ldrescdn.com/download/LDPlayer14.exe?n=LDPlayer14_ens_1397_ld.exe'
)
MUMU_MAC_DOWNLOAD_URL = 'https://www.mumuplayer.com/mac/'

KNOWN_KEYS = {
    'gb': 'fe397b1f53008cccf8e8636aad967fbf',
}

PACKAGES = {
    'gb': 'com.bandainamcogames.dbzdokkanww',
    'jp': 'com.bandainamcogames.dbzdokkan',
}

COMMON_EMULATOR_PORTS = [
    5555, 5557, 5559, 5565, 5575,   # LDPlayer / BlueStacks
    16384, 16416, 7555,             # MuMu Player 12 / 6
    62001, 62025,                   # NoxPlayer
    21503, 21513,                   # MEmu Play
]

UUID_RE = re.compile(
    r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
)

EMULATOR_GUIDES = {
    'LDPlayer': {
        'adb': (
            'How to enable ADB on LDPlayer 14:\n'
            '1. Click Settings (gear icon) on the right sidebar of LDPlayer.\n'
            '2. Open "Other settings".\n'
            '3. Set "ADB debugging" -> "Open local connection".\n'
            '4. Click "Save settings" and restart LDPlayer.'
        ),
        'root': (
            'How to enable Root on LDPlayer 14:\n'
            '1. Click Settings (gear icon) on the right sidebar of LDPlayer.\n'
            '2. Open "Other settings".\n'
            '3. Set "Root permission" -> "Enable".\n'
            '4. Click "Save settings" and restart LDPlayer.'
        ),
    },
    'BlueStacks': {
        'adb': (
            'How to enable ADB on BlueStacks 5:\n'
            '1. Open Settings (gear icon) -> "Advanced".\n'
            '2. Turn ON "Android debug bridge (ADB)".\n'
            '3. Click "Save changes".'
        ),
        'root': (
            'How to enable Root on BlueStacks 5:\n'
            'BlueStacks does not include a built-in Root toggle. Enable Root via BSTweaker,\n'
            'or use LDPlayer 14 (recommended) which has a 1-click Root toggle.'
        ),
    },
    'MuMu Player': {
        'adb': (
            'How to enable ADB on MuMu Player (macOS / Windows):\n'
            '1. Open your MuMu Android device.\n'
            '2. Go to Settings (gear icon) -> "Other" (or Android Settings -> Developer options -> USB debugging).\n'
            '3. Make sure ADB / local connection is enabled (default port 16384), then restart MuMu.'
        ),
        'root': (
            'How to enable Root on MuMu Player (macOS / Windows):\n'
            '1. Click Device Settings (gear icon) -> "Other" (or "Device Settings" -> "Root").\n'
            '2. Turn ON "Root access" / "Enable Root".\n'
            '3. Click Save and restart your MuMu Android device.'
        ),
    },
    'NoxPlayer': {
        'adb': (
            'How to enable ADB on NoxPlayer:\n'
            '1. Inside Android: Settings -> About tablet -> tap Build number 7 times.\n'
            '2. Open Developer options -> turn ON "USB debugging" and restart Nox.'
        ),
        'root': (
            'How to enable Root on NoxPlayer:\n'
            '1. Click Settings (gear icon) -> "General".\n'
            '2. Check "Root" -> Save settings -> Restart Nox.'
        ),
    },
    'MEmu Play': {
        'adb': (
            'How to enable ADB on MEmu Play:\n'
            'Open Android Settings -> Developer options -> enable "USB debugging" and restart MEmu.'
        ),
        'root': (
            'How to enable Root on MEmu Play:\n'
            '1. Click Settings (gear icon) -> "Engine".\n'
            '2. Turn ON "Root Mode" -> OK -> Restart MEmu.'
        ),
    },
    'Android Emulator / Device': {
        'adb': (
            'Enable "ADB debugging" (local connection) in your emulator Settings and restart it.'
        ),
        'root': (
            'Enable "Root permission" / "Root Mode" in your emulator Settings and restart it.'
        ),
    },
}


# ---------------------------------------------------------------------------
# AES-256-ECB + PKCS5/PKCS7 Padding (works with cryptography or pycryptodome)
# ---------------------------------------------------------------------------
def _aes_encrypt_b64(plaintext: str, key: str) -> str:
    raw = plaintext.encode('utf-8')
    key_bytes = key.encode('utf-8')
    try:
        from cryptography.hazmat.primitives import padding as sym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        padder = sym_padding.PKCS7(128).padder()
        padded = padder.update(raw) + padder.finalize()
        enc = Cipher(algorithms.AES(key_bytes), modes.ECB()).encryptor()
        ct = enc.update(padded) + enc.finalize()
        return base64.b64encode(ct).decode('ascii')
    except ImportError:
        pass
    try:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import pad
        ct = AES.new(key_bytes, AES.MODE_ECB).encrypt(pad(raw, 16))
        return base64.b64encode(ct).decode('ascii')
    except ImportError:
        raise RuntimeError('Missing AES library (cryptography / pycryptodome).')


def _aes_decrypt_b64(b64_text: str, key: str) -> str:
    ct = base64.b64decode(b64_text.strip())
    key_bytes = key.encode('utf-8')
    try:
        from cryptography.hazmat.primitives import padding as sym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        dec = Cipher(algorithms.AES(key_bytes), modes.ECB()).decryptor()
        padded = dec.update(ct) + dec.finalize()
        unp = sym_padding.PKCS7(128).unpadder()
        pt = unp.update(padded) + unp.finalize()
        return pt.decode('utf-8')
    except ImportError:
        pass
    try:
        from Crypto.Cipher import AES
        from Crypto.Util.Padding import unpad
        pt = unpad(AES.new(key_bytes, AES.MODE_ECB).decrypt(ct), 16)
        return pt.decode('utf-8')
    except ImportError:
        raise RuntimeError('Missing AES library (cryptography / pycryptodome).')


# ---------------------------------------------------------------------------
# Headless Subprocess & ADB Helpers (ZERO console windows!)
# ---------------------------------------------------------------------------
def _run_headless(cmd, timeout=15):
    kwargs = {
        'capture_output': True,
        'text': True,
        'encoding': 'utf-8',
        'errors': 'replace',
        'timeout': timeout,
    }
    if os.name == 'nt':
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kwargs['startupinfo'] = si
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    try:
        return subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, '', 'Command timed out')
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, '', 'Executable not found')


def detect_emulator_name(adb_path: str = '') -> str:
    hint = (adb_path or '').lower()
    if os.name == 'nt':
        ps = _run_headless(
            [
                'powershell',
                '-NoProfile',
                '-WindowStyle',
                'Hidden',
                '-Command',
                "Get-Process | Where-Object { $_.ProcessName -match "
                "'dnplayer|ldplayer|HD-Player|Nox|MEmu|MuMu' } | "
                'Select-Object -ExpandProperty ProcessName -ErrorAction SilentlyContinue',
            ],
            timeout=6,
        )
        hint += ' ' + ps.stdout.lower()
    elif IS_MACOS:
        ps = _run_headless(['ps', '-ax', '-o', 'comm='], timeout=5)
        hint += ' ' + ps.stdout.lower()

    if 'ldplayer' in hint or 'dnplayer' in hint:
        return 'LDPlayer'
    if 'bluestacks' in hint or 'hd-player' in hint or 'hd-adb' in hint:
        return 'BlueStacks'
    if 'mumu' in hint or 'netease' in hint or 'nemux' in hint:
        return 'MuMu Player'
    if 'nox' in hint:
        return 'NoxPlayer'
    if 'memu' in hint or 'microvirt' in hint:
        return 'MEmu Play'
    return 'MuMu Player' if IS_MACOS else 'Android Emulator / Device'


def resolve_adb_from_path(raw_path: str):
    if not raw_path:
        return None
    p = Path(str(raw_path).strip().strip('"').strip("'"))
    if not p.exists():
        return None
    if p.is_file():
        return str(p.resolve())
    for rel in (
        'adb.exe',
        'HD-Adb.exe',
        'nox_adb.exe',
        'adb',
        'Contents/MacOS/tools/adb',
        'Contents/MacOS/adb',
        'Contents/Resources/tools/adb',
        'tools/adb',
        'bin/adb',
        'bin/adb.exe',
        'bin/nox_adb.exe',
        'shell/adb.exe',
        'platform-tools/adb',
        'platform-tools/adb.exe',
    ):
        cand = p / rel
        if cand.is_file():
            return str(cand.resolve())
    names = ('adb',) if IS_MACOS else ('adb.exe', 'HD-Adb.exe', 'nox_adb.exe')
    for name in names:
        try:
            for hit in p.rglob(name):
                if hit.is_file():
                    return str(hit.resolve())
        except OSError:
            pass
    return None


def find_adb_candidates(saved_path: str = ''):
    found = []
    seen = set()

    def _add(p):
        if not p:
            return
        pp = Path(p)
        if pp.is_file():
            key = str(pp.resolve()).lower()
            if key not in seen:
                seen.add(key)
                found.append(str(pp.resolve()))

    # 0. Previously saved emulator/ADB path
    if saved_path:
        _add(resolve_adb_from_path(saved_path))

    # 1. Running emulator processes (Windows)
    if os.name == 'nt':
        ps = _run_headless(
            [
                'powershell',
                '-NoProfile',
                '-WindowStyle',
                'Hidden',
                '-Command',
                "Get-Process | Where-Object { $_.ProcessName -match "
                "'dnplayer|ldplayer|HD-Player|Nox|MEmu|MuMu|qemu' } | "
                'Select-Object -ExpandProperty Path -ErrorAction SilentlyContinue',
            ],
            timeout=6,
        )
        for line in ps.stdout.splitlines():
            exe = line.strip()
            if not exe:
                continue
            base = Path(exe).parent
            for rel in (
                'adb.exe',
                'HD-Adb.exe',
                'nox_adb.exe',
                'shell/adb.exe',
                '../adb.exe',
                '../shell/adb.exe',
            ):
                _add(base / rel)

    # 2. System PATH & Android SDK
    for name in ('adb', 'adb.exe'):
        _add(shutil.which(name))
    if IS_MACOS:
        for mac_cand in (
            '/Applications/MuMuPlayer.app/Contents/MacOS/tools/adb',
            '/Applications/MuMuPlayerPro.app/Contents/MacOS/tools/adb',
            '/Applications/MuMu Player.app/Contents/MacOS/tools/adb',
            '/Applications/MuMuPlayerGlobal.app/Contents/MacOS/tools/adb',
            '/Applications/MuMuPlayer.app/Contents/MacOS/adb',
            '/Applications/MuMuPlayerPro.app/Contents/MacOS/adb',
            str(Path.home() / 'Applications/MuMuPlayer.app/Contents/MacOS/tools/adb'),
            str(Path.home() / 'Applications/MuMuPlayerPro.app/Contents/MacOS/tools/adb'),
            str(Path.home() / 'Library/Android/sdk/platform-tools/adb'),
            '/opt/homebrew/bin/adb',
            '/usr/local/bin/adb',
        ):
            _add(mac_cand)
    local_app = os.environ.get('LOCALAPPDATA', '')
    if local_app:
        _add(Path(local_app) / 'Android' / 'Sdk' / 'platform-tools' / 'adb.exe')

    # 3. Common install folders across drives C..H
    if os.name == 'nt':
        rel_paths = (
            'LDPlayer/LDPlayer14/adb.exe',
            'LDPlayer/LDPlayer9/adb.exe',
            'LDPlayer/LDPlayer4.0/adb.exe',
            'Program Files/BlueStacks_nxt/HD-Adb.exe',
            'Program Files/BlueStacks/HD-Adb.exe',
            'Program Files/Netease/MuMuPlayerGlobal-12.0/shell/adb.exe',
            'Program Files/Netease/MuMuPlayer-12.0/shell/adb.exe',
            'Program Files (x86)/Nox/bin/nox_adb.exe',
            'Program Files/Nox/bin/nox_adb.exe',
            'Program Files/Microvirt/MEmu/adb.exe',
            'Microvirt/MEmu/adb.exe',
        )
        for drive in ('C:', 'D:', 'E:', 'F:', 'G:', 'H:'):
            if not os.path.exists(drive + '\\'):
                continue
            for rel in rel_paths:
                _add(Path(drive + '\\') / rel)

    return found


def list_devices(adb_path: str):
    r = _run_headless([adb_path, 'devices'], timeout=10)
    devices = []
    for line in r.stdout.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == 'device':
            devices.append(parts[0])
    return devices


def connect_common_ports(adb_path: str):
    for port in COMMON_EMULATOR_PORTS:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.15):
                pass
        except OSError:
            continue
        _run_headless([adb_path, 'connect', f'127.0.0.1:{port}'], timeout=3)
    return list_devices(adb_path)


class HeadlessAdbDevice:
    def __init__(self, adb_path: str, serial: str):
        self.adb = adb_path
        self.serial = serial
        self.root_mode = None

    def _base(self):
        return [self.adb, '-s', self.serial]

    def shell(self, cmd: str, timeout=15):
        return _run_headless(self._base() + ['shell', cmd], timeout=timeout)

    def push(self, local_path: str, remote_path: str, timeout=30):
        return _run_headless(self._base() + ['push', local_path, remote_path], timeout=timeout)

    def pull(self, remote_path: str, local_path: str, timeout=60):
        return _run_headless(self._base() + ['pull', remote_path, local_path], timeout=timeout)

    def check_root(self):
        r = self.shell('id', timeout=6)
        if 'uid=0(' in r.stdout:
            self.root_mode = 'direct'
            return self.root_mode
        r = self.shell('su 0 id', timeout=6)
        if 'uid=0(' in r.stdout:
            self.root_mode = 'su0'
            return self.root_mode
        r = self.shell('su -c id', timeout=6)
        if 'uid=0(' in r.stdout:
            self.root_mode = 'su_c'
            return self.root_mode
        self.root_mode = None
        return None

    def root_shell(self, cmd: str, timeout=15):
        if not self.root_mode and not self.check_root():
            raise RuntimeError(f'Root access is not enabled on {self.serial}.')
        if self.root_mode == 'direct':
            return self.shell(cmd, timeout=timeout)
        if self.root_mode == 'su0':
            return self.shell(f'su 0 {cmd}', timeout=timeout)
        escaped = cmd.replace("'", "'\"'\"'")
        return self.shell(f"su -c '{escaped}'", timeout=timeout)

    def is_package_installed(self, pkg: str) -> bool:
        r = self.shell(f'pm path {pkg}', timeout=10)
        return 'package:' in r.stdout

    def get_package_owner(self, pkg: str) -> str:
        data_dir = f'/data/data/{pkg}'
        r = self.root_shell(f'stat -c %u:%g {data_dir}', timeout=8)
        out = r.stdout.strip()
        if re.match(r'^\d+:\d+$', out):
            return out
        r2 = self.root_shell(f'ls -ld {data_dir}', timeout=8)
        parts = r2.stdout.strip().split()
        if len(parts) >= 4:
            return f'{parts[2]}:{parts[3]}'
        raise RuntimeError(f'Could not determine owner of {data_dir}.')

    def extract_aes_key_from_apk(self, pkg: str, verify_device_b64: str = '') -> str:
        r = self.shell(f'pm path {pkg}', timeout=10)
        apk_dir = None
        for line in r.stdout.splitlines():
            line = line.strip()
            if line.startswith('package:'):
                apk_dir = line.split(':', 1)[1].rsplit('/', 1)[0]
                break
        if not apk_dir:
            raise RuntimeError(f'Package {pkg} not found on emulator.')

        so_path = None
        for arch in ('arm64', 'arm', 'x86_64', 'x86'):
            cand = f'{apk_dir}/lib/{arch}/libcocos2dcpp.so'
            chk = self.root_shell(f'ls {cand}', timeout=8)
            if chk.returncode == 0 and cand in chk.stdout:
                so_path = cand
                break
        if not so_path:
            raise RuntimeError(f'Could not locate libcocos2dcpp.so for {pkg}.')

        with tempfile.TemporaryDirectory() as td:
            local_so = os.path.join(td, 'libcocos2dcpp.so')
            tmp_remote = '/data/local/tmp/_lx_dk_lib.so'
            self.root_shell(f'cp {so_path} {tmp_remote}', timeout=20)
            self.root_shell(f'chmod 644 {tmp_remote}', timeout=8)
            pr = self.pull(tmp_remote, local_so, timeout=60)
            self.root_shell(f'rm -f {tmp_remote}', timeout=8)
            if pr.returncode != 0 or not os.path.exists(local_so):
                raise RuntimeError('Failed to extract Dokkan library from emulator.')

            data = Path(local_so).read_bytes()
            idx = data.find(b'\x0cdevice\x00\x00\x00')
            if idx == -1:
                raise RuntimeError('Could not locate encryption key table in Dokkan library.')

            # Detect libc++ SSO stride: 24 bytes (64-bit) vs 12 bytes (32-bit)
            stride = 24 if data[idx + 24 : idx + 35] == b'\x14identifier' else 12
            start = idx + stride * 2
            parts = []
            for i in range(11):
                blk = data[start + i * stride : start + (i + 1) * stride]
                ln = blk[0] >> 1
                if (blk[0] & 1) != 0 or not (1 <= ln <= stride - 2):
                    raise RuntimeError('Unexpected key format in Dokkan library.')
                parts.append(blk[1 : 1 + ln].decode('latin1'))

            orders = [
                [3, 2, 1, 0, 7, 6, 5, 4, 10, 9, 8],
                list(range(11)),
                list(reversed(range(11))),
            ]
            candidates = [''.join(parts[i] for i in o) for o in orders]
            candidates = [k for k in candidates if len(k) == 32]
            if not candidates:
                raise RuntimeError('Extracted key length mismatch.')

            if verify_device_b64:
                for cand_key in candidates:
                    try:
                        if UUID_RE.match(_aes_decrypt_b64(verify_device_b64, cand_key)):
                            return cand_key
                    except Exception:
                        continue
            return candidates[0]


# ---------------------------------------------------------------------------
# Background QThread Worker (runs 100% headlessly off the GUI thread)
# ---------------------------------------------------------------------------
class DokkanLinkWorker(QObject):
    """Runs headless emulator detection, verification, cleanup, and save injection."""

    progress = pyqtSignal(str, str)       # (level, message)
    finished = pyqtSignal(dict)           # {'ok': bool, 'code': str, ...}

    def __init__(self, save_name: str, save_data: dict, custom_adb: str = ''):
        super().__init__()
        self.save_name = save_name
        self.save_data = dict(save_data or {})
        self.custom_adb = str(custom_adb or '').strip()

    def run(self):
        try:
            self._execute()
        except Exception as exc:
            self.finished.emit({
                'ok': False,
                'code': 'error',
                'message': str(exc),
            })

    def _execute(self):
        region = str(self.save_data.get('region') or 'gb').strip().lower()
        if region not in PACKAGES:
            region = 'gb'
        pkg = PACKAGES[region]
        platform = str(self.save_data.get('platform') or 'android').strip().lower()
        identifier = str(self.save_data.get('identifier') or '').strip()
        if not identifier:
            self.finished.emit({
                'ok': False,
                'code': 'error',
                'message': f"Save '{self.save_name}' is missing its Dokkan identifier.",
            })
            return

        # 1. Discover ADB
        emu_hint = 'MuMu Player' if IS_MACOS else 'LDPlayer 14 / Android emulator'
        self.progress.emit('info', f'Searching for {emu_hint}...')
        settings = QSettings('LegendX', 'LegendX')
        saved_adb = self.custom_adb or str(settings.value('dokkan/emulator_adb_path', '') or '')

        adb_path = None
        devices = []
        if self.custom_adb:
            adb_path = resolve_adb_from_path(self.custom_adb)
            if adb_path:
                devices = list_devices(adb_path) or connect_common_ports(adb_path)
        else:
            candidates = find_adb_candidates(saved_adb)
            for cand in candidates:
                devs = list_devices(cand)
                if devs:
                    adb_path = cand
                    devices = devs
                    break
            if not adb_path and candidates:
                adb_path = candidates[0]
                devices = connect_common_ports(adb_path)

        if not adb_path:
            self.finished.emit({
                'ok': False,
                'code': 'no_emulator',
                'message': 'No emulator / adb.exe found automatically.',
            })
            return

        settings.setValue('dokkan/emulator_adb_path', adb_path)
        settings.sync()
        emu_name = detect_emulator_name(adb_path)

        # 2. Check ADB device online
        if not devices:
            self.finished.emit({
                'ok': False,
                'code': 'no_adb',
                'emulator': emu_name,
                'adb_path': adb_path,
                'guide': EMULATOR_GUIDES.get(emu_name, EMULATOR_GUIDES['Android Emulator / Device'])['adb'],
            })
            return

        serial = devices[0]
        dev = HeadlessAdbDevice(adb_path, serial)
        self.progress.emit('info', f'Connected to {emu_name} ({serial}). Checking root...')

        # 3. Check Root
        root_mode = dev.check_root()
        if not root_mode:
            self.finished.emit({
                'ok': False,
                'code': 'no_root',
                'emulator': emu_name,
                'adb_path': adb_path,
                'serial': serial,
                'guide': EMULATOR_GUIDES.get(emu_name, EMULATOR_GUIDES['Android Emulator / Device'])['root'],
            })
            return

        # 4. Check Dokkan installed
        if not dev.is_package_installed(pkg):
            self.finished.emit({
                'ok': False,
                'code': 'no_dokkan',
                'emulator': emu_name,
                'package': pkg,
                'region': region,
            })
            return

        # 5. Force-stop & resolve AES key before clearing old files
        self.progress.emit('info', f'Stopping Dokkan ({region.upper()}) and preparing encrypted save...')
        dev.root_shell(f'am force-stop {pkg}', timeout=10)

        data_dir = f'/data/data/{pkg}'
        dot_dir = f'{data_dir}/files/.{pkg}'
        key = KNOWN_KEYS.get(region)

        r_dev = dev.root_shell(f'cat {dot_dir}/device', timeout=8)
        existing_dev = r_dev.stdout.strip() if r_dev.returncode == 0 else ''
        if key and existing_dev:
            try:
                if not UUID_RE.match(_aes_decrypt_b64(existing_dev, key)):
                    key = None
            except Exception:
                key = None

        if not key:
            self.progress.emit('info', f'Extracting live AES key from {pkg}...')
            key = dev.extract_aes_key_from_apk(pkg, verify_device_b64=existing_dev)

        unique_id = str(self.save_data.get('unique_id') or '').strip()
        dev_uuid = unique_id.split(':')[0].strip() if unique_id else str(uuid.uuid4())
        if not UUID_RE.match(dev_uuid):
            dev_uuid = str(uuid.uuid4())

        ident_enc = _aes_encrypt_b64(identifier, key)
        dev_enc = _aes_encrypt_b64(dev_uuid, key)
        if _aes_decrypt_b64(ident_enc, key) != identifier or _aes_decrypt_b64(dev_enc, key) != dev_uuid:
            raise RuntimeError('Encryption verification failed.')

        # 6. Clear old account data automatically (keep downloaded game assets)
        owner = dev.get_package_owner(pkg)
        self.progress.emit('info', 'Clearing previous Dokkan account data (keeping game assets)...')
        for target in (
            f'{dot_dir}/identifier',
            f'{dot_dir}/device',
            f'{data_dir}/shared_prefs/Cocos2dxPrefsFile.xml',
            f'{data_dir}/files/backup',
            f'{data_dir}/databases',
        ):
            dev.root_shell(f'rm -rf {target}', timeout=10)

        # 7. Inject encrypted identifier + device & fix ownership/permissions
        self.progress.emit('info', f"Injecting '{self.save_name}' into {emu_name}...")
        with tempfile.TemporaryDirectory() as td:
            local_ident = os.path.join(td, 'identifier')
            local_dev = os.path.join(td, 'device')
            Path(local_ident).write_text(ident_enc, encoding='ascii')
            Path(local_dev).write_text(dev_enc, encoding='ascii')
            r1 = dev.push(local_ident, '/data/local/tmp/_lx_dk_ident')
            r2 = dev.push(local_dev, '/data/local/tmp/_lx_dk_dev')
            if r1.returncode != 0 or r2.returncode != 0:
                raise RuntimeError('Failed to push encrypted save files to emulator.')

        for cmd in (
            f'mkdir -p {data_dir}/files',
            f'chown {owner} {data_dir}/files',
            f'chmod 771 {data_dir}/files',
            f'mkdir -p {dot_dir}',
            f'cp /data/local/tmp/_lx_dk_ident {dot_dir}/identifier',
            f'cp /data/local/tmp/_lx_dk_dev {dot_dir}/device',
            f'chown {owner} {dot_dir}',
            f'chown {owner} {dot_dir}/identifier',
            f'chown {owner} {dot_dir}/device',
            f'chmod 700 {dot_dir}',
            f'chmod 600 {dot_dir}/identifier',
            f'chmod 600 {dot_dir}/device',
            'rm -f /data/local/tmp/_lx_dk_ident /data/local/tmp/_lx_dk_dev',
        ):
            dev.root_shell(cmd, timeout=8)

        chk = dev.root_shell(f'ls -la {dot_dir}', timeout=8)
        if 'identifier' not in chk.stdout or 'device' not in chk.stdout:
            raise RuntimeError('Verification failed: save files not found after injection.')

        # 8. Auto-launch Dokkan for Global (for JP, user must disable Root first!)
        launched = False
        if region != 'jp':
            self.progress.emit('info', f'Launching Dokkan Battle in {emu_name}...')
            dev.shell(f'monkey -p {pkg} -c android.intent.category.LAUNCHER 1', timeout=10)
            launched = True

        self.finished.emit({
            'ok': True,
            'code': 'success',
            'save_name': self.save_name,
            'player_name': str(self.save_data.get('player_name') or '?'),
            'player_id': str(self.save_data.get('player_id') or '?'),
            'region': region,
            'platform': platform,
            'emulator': emu_name,
            'launched': launched,
        })


# ---------------------------------------------------------------------------
# First-Click Setup & Instructions Dialog (LDPlayer 14 + Android / iOS / JP)
# ---------------------------------------------------------------------------
class DokkanLinkSetupDialog(QDialog):
    """Ceramic White LegendX modal with clickable emulator download link and full Android/iOS/JP steps."""

    def __init__(self, parent=None, save_name: str = '', region: str = 'gb', platform: str = 'android'):
        super().__init__(parent)
        emu_label = 'MuMu Player' if IS_MACOS else 'LDPlayer 14'
        link_text = 'MuMu Player' if IS_MACOS else 'LDPlayer'
        link_url = MUMU_MAC_DOWNLOAD_URL if IS_MACOS else LDPLAYER_DOWNLOAD_URL

        self.setWindowTitle(f'LegendX — Link Dokkan Account ({emu_label})')
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setStyleSheet(
            'QDialog { background: #F7F7F8; color: #111113; }'
            'QLabel { color: #111113; background: transparent; }'
            'QCheckBox { color: #52525B; font-size: 12px; }'
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        title = QLabel(f'Link Dokkan Account via {emu_label}', self)
        title.setStyleSheet('font-size: 18px; font-weight: 800; color: #111113;')
        root.addWidget(title)

        dl_label = QLabel(
            f'First, download and install '
            f'<a href="{link_url}" '
            f'style="color: #2563EB; font-weight: 700; text-decoration: underline;">{link_text}</a>. '
            f'LegendX does everything else automatically in the background.',
            self,
        )
        dl_label.setTextFormat(Qt.TextFormat.RichText)
        dl_label.setOpenExternalLinks(True)
        dl_label.setWordWrap(True)
        dl_label.setStyleSheet('font-size: 13px; color: #27272A; line-height: 1.45;')
        root.addWidget(dl_label)

        if IS_MACOS:
            setup_step = (
                '<b>1. One-Time MuMu Player Setup (macOS):</b><br>'
                '&bull; Open MuMu Player &rarr; open your Android device &rarr; <b>Device Settings (gear icon)</b> &rarr; <b>Other</b>.<br>'
                '&bull; Turn ON <b>Root access</b> and make sure <b>ADB</b> is enabled, then restart the Android device.<br>'
                '&bull; Install <b>Dokkan Battle</b> (Global from Play Store, or JP via QooApp/APKPure) and open it once to the title screen.<br><br>'
            )
            jp_disable_root = (
                '&bull; After injection finishes, go to MuMu <b>Device Settings &rarr; Other &rarr; Turn OFF Root access</b> and restart.<br>'
            )
        else:
            setup_step = (
                '<b>1. One-Time LDPlayer 14 Setup (Windows):</b><br>'
                '&bull; Open LDPlayer &rarr; <b>Settings (gear icon)</b> &rarr; <b>Other settings</b>.<br>'
                '&bull; Enable <b>Root permission</b> and set <b>ADB debugging</b> to <b>Open local connection</b>, then restart LDPlayer.<br>'
                '&bull; Install <b>Dokkan Battle</b> (Global from Play Store, or JP via QooApp/APKPure) and open it once to the title screen.<br><br>'
            )
            jp_disable_root = (
                '&bull; After injection finishes, go to LDPlayer <b>Settings &rarr; Other settings &rarr; Disable Root permission</b> and restart LDPlayer.<br>'
            )

        steps_html = (
            '<div style="background:#FFFFFF; border:1px solid #E4E4E7; border-radius:10px; '
            'padding:14px 16px; font-size:12.5px; color:#27272A; line-height:1.5;">'
            + setup_step +
            '<b>2. Android (Global):</b><br>'
            '&bull; Click <b>Inject &amp; Link Now</b> below &mdash; LegendX clears the old save, injects your account, and opens Dokkan automatically.<br>'
            '&bull; Inside Dokkan, tap <b>Menu &rarr; Data Transfer / Backup &rarr; Link with Google</b> (or Bandai Namco ID).<br><br>'
            '<b>3. iOS (iPhone / iPad &mdash; No Jailbreak Needed!):</b><br>'
            f'&bull; Click <b>Inject &amp; Link Now</b> below to load your iOS save into {emu_label} (stones stay intact!).<br>'
            f'&bull; Inside Dokkan on {emu_label}, link the account to <b>Google</b>.<br>'
            '&bull; Open the official App Store Dokkan on your iPhone &rarr; <b>Data Transfer &rarr; Google</b> &mdash; your Dragon Stones stay 100% intact!<br><br>'
            '<b>4. Japan (Dokkan JP):</b><br>'
            '&bull; Keep <b>Root ON</b> while LegendX injects your JP save.<br>'
            + jp_disable_root +
            '&bull; Open <b>Dokkan JP</b> &rarr; link with <b>Google / Bandai Namco ID</b>.'
            '</div>'
        )
        steps_lbl = QLabel(steps_html, self)
        steps_lbl.setTextFormat(Qt.TextFormat.RichText)
        steps_lbl.setWordWrap(True)
        root.addWidget(steps_lbl)

        if save_name:
            info_lbl = QLabel(
                f'Selected save: <b>{save_name}</b> ({region.upper()} / {platform.upper()})',
                self,
            )
            info_lbl.setTextFormat(Qt.TextFormat.RichText)
            info_lbl.setStyleSheet('font-size: 12.5px; color: #3F3F46;')
            root.addWidget(info_lbl)

        self.dont_show_chk = QCheckBox("Don't show this setup guide again on next click", self)
        self.dont_show_chk.setChecked(True)
        root.addWidget(self.dont_show_chk)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)

        cancel_btn = QPushButton('Cancel', self)
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(
            'QPushButton { background:#FFFFFF; color:#27272A; border:1px solid #D4D4D8; '
            'border-radius:10px; padding:10px 18px; font-weight:600; }'
            'QPushButton:hover { background:#F4F4F5; }'
        )
        cancel_btn.clicked.connect(self.reject)

        go_btn = QPushButton('Inject && Link Now', self)
        go_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        go_btn.setStyleSheet(
            'QPushButton { background:#111113; color:#FFFFFF; border:none; '
            'border-radius:10px; padding:10px 20px; font-weight:700; }'
            'QPushButton:hover { background:#27272A; }'
        )
        go_btn.clicked.connect(self.accept)

        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(go_btn)
        root.addLayout(btn_row)


# ---------------------------------------------------------------------------
# Headless Import Worker (Emulator -> LegendX account.json, Global & JP)
# ---------------------------------------------------------------------------
class DokkanImportWorker(QObject):
    """Pulls & decrypts Dokkan identifier + device from emulator into Documents\\LegendX\\DBD\\<save>."""

    progress = pyqtSignal(str, str)
    finished = pyqtSignal(dict)

    def __init__(self, save_name: str, region: str, saves_dir: Path, custom_adb: str = ''):
        super().__init__()
        self.save_name = save_name
        self.region = 'jp' if str(region or 'gb').strip().lower() == 'jp' else 'gb'
        self.saves_dir = Path(saves_dir)
        self.custom_adb = str(custom_adb or '').strip()

    def run(self):
        try:
            self._execute()
        except Exception as exc:
            self.finished.emit({'ok': False, 'code': 'error', 'message': str(exc)})

    def _execute(self):
        pkg = PACKAGES[self.region]
        emu_hint = 'MuMu Player' if IS_MACOS else 'LDPlayer 14 / Android emulator'
        self.progress.emit('info', f'Searching for {emu_hint}...')

        settings = QSettings('LegendX', 'LegendX')
        saved_adb = self.custom_adb or str(settings.value('dokkan/emulator_adb_path', '') or '')

        adb_path = None
        devices = []
        if self.custom_adb:
            adb_path = resolve_adb_from_path(self.custom_adb)
            if adb_path:
                devices = list_devices(adb_path) or connect_common_ports(adb_path)
        else:
            candidates = find_adb_candidates(saved_adb)
            for cand in candidates:
                devs = list_devices(cand)
                if devs:
                    adb_path = cand
                    devices = devs
                    break
            if not adb_path and candidates:
                adb_path = candidates[0]
                devices = connect_common_ports(adb_path)

        if not adb_path:
            self.finished.emit({'ok': False, 'code': 'no_emulator', 'message': 'No emulator found.'})
            return

        settings.setValue('dokkan/emulator_adb_path', adb_path)
        settings.sync()
        emu_name = detect_emulator_name(adb_path)

        if not devices:
            self.finished.emit({
                'ok': False,
                'code': 'no_adb',
                'emulator': emu_name,
                'guide': EMULATOR_GUIDES.get(emu_name, EMULATOR_GUIDES['Android Emulator / Device'])['adb'],
            })
            return

        serial = devices[0]
        dev = HeadlessAdbDevice(adb_path, serial)
        self.progress.emit('info', f'Connected to {emu_name} ({serial}). Checking root...')

        if not dev.check_root():
            self.finished.emit({
                'ok': False,
                'code': 'no_root',
                'emulator': emu_name,
                'guide': EMULATOR_GUIDES.get(emu_name, EMULATOR_GUIDES['Android Emulator / Device'])['root'],
            })
            return

        if not dev.is_package_installed(pkg):
            self.finished.emit({
                'ok': False,
                'code': 'no_dokkan',
                'emulator': emu_name,
                'package': pkg,
                'region': self.region,
            })
            return

        dot_dir = f'/data/data/{pkg}/files/.{pkg}'
        self.progress.emit('info', f'Reading Dokkan ({self.region.upper()}) account from {emu_name}...')
        r_id = dev.root_shell(f'cat {dot_dir}/identifier', timeout=8)
        raw_ident_enc = r_id.stdout.strip() if r_id.returncode == 0 else ''
        if not raw_ident_enc:
            self.finished.emit({
                'ok': False,
                'code': 'no_account_in_emulator',
                'emulator': emu_name,
                'region': self.region,
            })
            return

        r_dev = dev.root_shell(f'cat {dot_dir}/device', timeout=8)
        raw_dev_enc = r_dev.stdout.strip() if r_dev.returncode == 0 else ''

        key = KNOWN_KEYS.get(self.region)
        if key and raw_dev_enc:
            try:
                if not UUID_RE.match(_aes_decrypt_b64(raw_dev_enc, key)):
                    key = None
            except Exception:
                key = None
        if not key:
            self.progress.emit('info', f'Extracting live AES key from {pkg}...')
            key = dev.extract_aes_key_from_apk(pkg, verify_device_b64=raw_dev_enc)

        identifier = _aes_decrypt_b64(raw_ident_enc, key).strip()
        if not identifier:
            raise RuntimeError('Decrypted identifier was empty.')

        dev_uuid = str(uuid.uuid4())
        if raw_dev_enc:
            try:
                dec_u = _aes_decrypt_b64(raw_dev_enc, key).strip()
                if UUID_RE.match(dec_u):
                    dev_uuid = dec_u
            except Exception:
                pass

        # Save into Documents\LegendX\DBD\<save_name>\account.json
        save_dir = self.saves_dir / self.save_name
        save_dir.mkdir(parents=True, exist_ok=True)
        unique_id = f'{dev_uuid}:{uuid.uuid4().hex[:16]}'
        account_payload = {
            'identifier': identifier,
            'ad_id': str(uuid.uuid4()),
            'unique_id': unique_id,
            'device_token': 'failed',
            'region': self.region,
            'platform': 'android',
        }
        (save_dir / 'account.json').write_text(
            json.dumps(account_payload, indent=2, ensure_ascii=False) + '\n',
            encoding='utf-8',
        )
        data_meta = {
            'region': self.region,
            'platform': 'android',
        }
        (save_dir / 'data.json').write_text(
            json.dumps(data_meta, indent=2, ensure_ascii=False) + '\n',
            encoding='utf-8',
        )

        self.finished.emit({
            'ok': True,
            'code': 'imported',
            'save_name': self.save_name,
            'region': self.region,
            'emulator': emu_name,
            'path': str(save_dir),
        })


class DokkanImportDialog(QDialog):
    """Guides the user step-by-step to transfer their phone account into LDPlayer/MuMu, then pulls it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        emu_label = 'MuMu Player' if IS_MACOS else 'LDPlayer 14'
        link_text = 'MuMu Player' if IS_MACOS else 'LDPlayer'
        link_url = MUMU_MAC_DOWNLOAD_URL if IS_MACOS else LDPLAYER_DOWNLOAD_URL

        self.setWindowTitle(f'LegendX — Import Dokkan Account from {emu_label}')
        self.setModal(True)
        self.setMinimumWidth(540)
        self.setStyleSheet(
            'QDialog { background: #F7F7F8; color: #111113; }'
            'QLabel { color: #111113; background: transparent; }'
            'QLineEdit, QComboBox { background: #FFFFFF; border: 1px solid #D4D4D8; '
            'border-radius: 8px; padding: 8px 10px; color: #111113; }'
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        title = QLabel(f'Import Your Phone Account via {emu_label}', self)
        title.setStyleSheet('font-size: 18px; font-weight: 800; color: #111113;')
        root.addWidget(title)

        intro = QLabel(
            f'Need the emulator? Download '
            f'<a href="{link_url}" style="color:#2563EB; font-weight:700; text-decoration:underline;">{link_text}</a>. '
            f'Follow these steps before clicking <b>Import Now</b>:',
            self,
        )
        intro.setTextFormat(Qt.TextFormat.RichText)
        intro.setOpenExternalLinks(True)
        intro.setWordWrap(True)
        intro.setStyleSheet('font-size: 13px; color: #27272A;')
        root.addWidget(intro)

        steps_html = (
            '<div style="background:#FFFFFF; border:1px solid #E4E4E7; border-radius:10px; '
            'padding:14px 16px; font-size:12.5px; color:#27272A; line-height:1.5;">'
            '<b>Global (Android / iOS):</b><br>'
            f'1. Open <b>Dokkan Battle Global</b> inside {emu_label} (with Root &amp; ADB enabled).<br>'
            '2. Tap <b>Data Transfer &rarr; Google / Bandai Namco ID</b> and sign into your phone account.<br>'
            '3. Once the game loads your account, click <b>Import Now</b> below.<br><br>'
            '<b>Japan (Dokkan JP):</b><br>'
            f'1. First turn <b>OFF Root</b> in {emu_label}, restart it, open <b>Dokkan JP</b>, and sign in via <b>Data Transfer</b>.<br>'
            f'2. Close Dokkan JP, turn <b>ON Root</b> in {emu_label}, restart it, then click <b>Import Now</b> below.<br><br>'
            '<span style="color:#B45309;"><b>Important:</b> Only one device can hold a Dokkan account at a time. '
            f'Make sure the account is currently active inside {emu_label} (not already transferred to a phone). '
            'Android &rarr; emulator keeps 100% of Dragon Stones; iPhone &rarr; Android emulator resets Dragon Stones on transfer.</span>'
            '</div>'
        )
        steps_lbl = QLabel(steps_html, self)
        steps_lbl.setTextFormat(Qt.TextFormat.RichText)
        steps_lbl.setWordWrap(True)
        root.addWidget(steps_lbl)

        form = QFormLayout()
        form.setSpacing(8)
        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText('New save name (e.g. mymain)')
        self.region_combo = QComboBox(self)
        self.region_combo.addItem('Global (GB)', 'gb')
        self.region_combo.addItem('Japan (JP)', 'jp')
        form.addRow('Save name:', self.name_edit)
        form.addRow('Dokkan version:', self.region_combo)
        root.addLayout(form)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton('Cancel', self)
        cancel_btn.setStyleSheet(
            'QPushButton { background:#FFFFFF; color:#27272A; border:1px solid #D4D4D8; '
            'border-radius:10px; padding:10px 18px; font-weight:600; }'
        )
        cancel_btn.clicked.connect(self.reject)
        go_btn = QPushButton('Import Now', self)
        go_btn.setStyleSheet(
            'QPushButton { background:#111113; color:#FFFFFF; border:none; '
            'border-radius:10px; padding:10px 20px; font-weight:700; }'
        )
        go_btn.clicked.connect(self._validate_and_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(go_btn)
        root.addLayout(btn_row)

    def _validate_and_accept(self):
        name = self.name_edit.text().strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name):
            QMessageBox.warning(self, 'Invalid Name', 'Use letters, numbers, - or _ for the save name.')
            return
        self.accept()


# ---------------------------------------------------------------------------
# High-level Qt Orchestrator (called directly from MainWindow)
# ---------------------------------------------------------------------------
class DokkanLinkManager(QObject):
    """Manages first-click prompt, headless link/import workers, and interactive Qt error recovery."""

    log_message = pyqtSignal(str, str)    # (level, text)
    status_changed = pyqtSignal(str)      # status text for AccountsPage.bandai_status
    accounts_updated = pyqtSignal()       # emitted when a new save is imported

    def __init__(self, parent_window):
        super().__init__(parent_window)
        self._win = parent_window
        self._thread = None
        self._worker = None
        self._busy = False
        self._mode = 'link'               # 'link' or 'import'
        self._current_save_name = ''
        self._current_save_data = {}
        self._import_region = 'gb'
        self._import_saves_dir = None

    def start_import(self, saves_dir: Path):
        if self._busy:
            self.log_message.emit('warning', 'A Dokkan emulator operation is already in progress.')
            return
        dlg = DokkanImportDialog(self._win)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._mode = 'import'
        self._current_save_name = dlg.name_edit.text().strip()
        self._import_region = str(dlg.region_combo.currentData() or 'gb')
        self._import_saves_dir = Path(saves_dir)
        self._launch_worker()

    def start_link(self, save_name: str, save_data: dict, force_guide: bool = False):
        if self._busy:
            self.log_message.emit('warning', 'Dokkan linking is already in progress.')
            return

        self._mode = 'link'
        self._current_save_name = save_name
        self._current_save_data = dict(save_data or {})
        region = str(self._current_save_data.get('region') or 'gb').strip().lower()
        platform = str(self._current_save_data.get('platform') or 'android').strip().lower()

        settings = QSettings('LegendX', 'LegendX')
        prompt_seen = bool(settings.value('dokkan/ldplayer_prompt_seen', False, type=bool))

        if force_guide or not prompt_seen:
            dlg = DokkanLinkSetupDialog(self._win, save_name=save_name, region=region, platform=platform)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            if dlg.dont_show_chk.isChecked():
                settings.setValue('dokkan/ldplayer_prompt_seen', True)
                settings.sync()

        self._launch_worker()

    def _launch_worker(self, custom_adb: str = ''):
        self._busy = True
        emu_label = 'MuMu Player' if IS_MACOS else 'LDPlayer'
        if self._mode == 'import':
            self.status_changed.emit(f'Importing Dokkan save from {emu_label} in background…')
            self.log_message.emit('info', f"Importing Dokkan ({self._import_region.upper()}) save '{self._current_save_name}'...")
            worker = DokkanImportWorker(
                self._current_save_name,
                self._import_region,
                self._import_saves_dir,
                custom_adb=custom_adb,
            )
        else:
            self.status_changed.emit(f'Linking Dokkan save via {emu_label} in background…')
            self.log_message.emit('info', f"Starting headless Dokkan link for '{self._current_save_name}'...")
            worker = DokkanLinkWorker(self._current_save_name, self._current_save_data, custom_adb=custom_adb)

        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self._worker = worker
        thread.start()

    def _on_progress(self, level: str, text: str):
        self.status_changed.emit(text)
        self.log_message.emit(level, text)

    def _on_finished(self, result: dict):
        self._busy = False
        self._thread = None
        self._worker = None

        if result.get('ok'):
            if result.get('code') == 'imported':
                save_name = result.get('save_name', self._current_save_name)
                reg = str(result.get('region', 'gb')).upper()
                emu = result.get('emulator', 'LDPlayer')
                self.status_changed.emit(f"Imported '{save_name}' ({reg}) from {emu}!")
                self.log_message.emit('success', f"Imported Dokkan ({reg}) save '{save_name}' from {emu}!")
                self.accounts_updated.emit()
                QMessageBox.information(
                    self._win,
                    'Dokkan Account Imported',
                    f"Account '{save_name}' ({reg}) was imported from {emu}!\n\n"
                    'It is now in your Accounts list — click Load to start farming.',
                )
                return

            region = result.get('region', 'gb')
            platform = result.get('platform', 'android')
            emu = result.get('emulator', 'LDPlayer')
            save_name = result.get('save_name', self._current_save_name)

            if region == 'jp':
                msg = (
                    f"JP save '{save_name}' injected into {emu}!\n\n"
                    'Next steps for Dokkan JP:\n'
                    f'1. Turn OFF Root permission in {emu} Settings.\n'
                    f'2. Restart {emu}.\n'
                    '3. Open Dokkan JP -> Menu -> Data Transfer -> Link with Google or Bandai Namco ID.'
                )
            elif platform == 'ios':
                msg = (
                    f"iOS save '{save_name}' injected into {emu} and Dokkan launched!\n\n"
                    'Next steps for iOS (keeps 100% of Dragon Stones):\n'
                    f'1. Inside Dokkan on {emu}, tap Menu -> Data Transfer -> Link with Google.\n'
                    '2. On your iPhone/iPad, open App Store Dokkan -> Data Transfer -> Google.'
                )
            else:
                msg = (
                    f"Save '{save_name}' injected into {emu} and Dokkan launched!\n\n"
                    'Next step:\n'
                    f'Inside Dokkan on {emu}, tap Menu -> Data Transfer -> Link with Google or Bandai Namco ID.'
                )

            self.status_changed.emit(f"Injected '{save_name}' into {emu} — ready to link!")
            self.log_message.emit('success', f"Dokkan save '{save_name}' injected into {emu}!")
            QMessageBox.information(self._win, 'Dokkan Save Ready to Link', msg)
            return

        code = result.get('code', 'error')

        if code == 'no_emulator':
            link_text = 'MuMu Player' if IS_MACOS else 'LDPlayer'
            link_url = MUMU_MAC_DOWNLOAD_URL if IS_MACOS else LDPLAYER_DOWNLOAD_URL
            box = QMessageBox(self._win)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle('Emulator Not Found')
            box.setTextFormat(Qt.TextFormat.RichText)
            box.setText(
                f'LegendX could not find an emulator automatically.<br><br>'
                f'Download <a href="{link_url}">{link_text}</a>, or select your emulator folder.'
            )
            browse_btn = box.addButton('Select Emulator Folder', QMessageBox.ButtonRole.AcceptRole)
            box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is browse_btn:
                folder = QFileDialog.getExistingDirectory(self._win, 'Select LDPlayer / Emulator Folder')
                if folder:
                    self._launch_worker(custom_adb=folder)
                    return
            self.status_changed.emit('Linking cancelled: emulator not found.')
            return

        if code == 'no_adb':
            emu = result.get('emulator', 'LDPlayer')
            guide = result.get('guide', '')
            box = QMessageBox(self._win)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(f'Enable ADB on {emu}')
            box.setText(f'ADB debugging is not connected to {emu}.')
            box.setInformativeText(guide + '\n\nEnable ADB, restart the emulator, then click Retry.')
            retry_btn = box.addButton('Retry', QMessageBox.ButtonRole.AcceptRole)
            browse_btn = box.addButton('Choose Other Emulator Folder', QMessageBox.ButtonRole.ActionRole)
            box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is retry_btn:
                self._launch_worker()
                return
            if box.clickedButton() is browse_btn:
                folder = QFileDialog.getExistingDirectory(self._win, 'Select Emulator Folder')
                if folder:
                    self._launch_worker(custom_adb=folder)
                    return
            self.status_changed.emit(f'Linking paused: enable ADB on {emu}.')
            return

        if code == 'no_root':
            emu = result.get('emulator', 'LDPlayer')
            guide = result.get('guide', '')
            box = QMessageBox(self._win)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(f'Enable Root on {emu}')
            box.setText(f'Root permission is not enabled on {emu}.')
            box.setInformativeText(guide + '\n\nEnable Root, restart the emulator, then click Retry.')
            retry_btn = box.addButton('Retry', QMessageBox.ButtonRole.AcceptRole)
            box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is retry_btn:
                self._launch_worker()
                return
            self.status_changed.emit(f'Linking paused: enable Root on {emu}.')
            return

        if code == 'no_dokkan':
            emu = result.get('emulator', 'LDPlayer')
            pkg = result.get('package', 'com.bandainamcogames.dbzdokkanww')
            reg = str(result.get('region', 'gb')).upper()
            box = QMessageBox(self._win)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle('Dokkan Battle Not Installed')
            box.setText(f'Dokkan Battle ({reg}) is not installed on {emu}.')
            box.setInformativeText(
                f'Install Dokkan Battle ({pkg}) inside {emu}, open it once to the title screen, then click Retry.'
            )
            retry_btn = box.addButton('Retry', QMessageBox.ButtonRole.AcceptRole)
            box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is retry_btn:
                self._launch_worker()
                return
            self.status_changed.emit(f'Install Dokkan Battle ({reg}) in {emu} first.')
            return

        if code == 'no_account_in_emulator':
            emu = result.get('emulator', 'LDPlayer')
            reg = str(result.get('region', 'gb')).upper()
            box = QMessageBox(self._win)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle('No Dokkan Account Found in Emulator')
            box.setText(f'No logged-in Dokkan ({reg}) account was found in {emu}.')
            box.setInformativeText(
                f'Open Dokkan Battle ({reg}) in {emu}, sign into your account via Data Transfer -> Google / Bandai Namco ID, '
                'wait until it loads, then click Retry.'
            )
            retry_btn = box.addButton('Retry', QMessageBox.ButtonRole.AcceptRole)
            box.addButton('Cancel', QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is retry_btn:
                self._launch_worker()
                return
            self.status_changed.emit(f'Sign into Dokkan ({reg}) in {emu} first.')
            return

        err = str(result.get('message') or 'Unknown linking error.')
        self.status_changed.emit(f'Dokkan link failed: {err}')
        self.log_message.emit('error', f'Dokkan link failed: {err}')
        QMessageBox.critical(self._win, 'Dokkan Link Failed', err)
