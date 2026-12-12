"""Client-side license activation, login, HWID binding, and session storage.

Everything is stored inside the engine folder (or ``%LOCALAPPDATA%\\LegendX`` when compiled):
- ``license_config.json``: server URL (point to your VPS) & enabled flag
- ``license_session.json``: remembered session token + cached license info
"""

import hashlib
import hmac
import json
import os
from pathlib import Path
import platform
import ssl
import sys
import uuid

import requests
from requests.adapters import HTTPAdapter
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# 512-bit PBKDF2-HMAC-SHA512 + SHA-256 CTR + HMAC-SHA256 tamper-verified endpoint & cert pin
_K_SHARDS = (
    'e7540490222dd510ed33b7f5b7e8fbee',
    '57fba8fc34c9ce1bcb1a4a948efaaa0d',
    'eb7438cdc05f3eb4002c155fed6eb5cb',
    '296ee75c16b1fc86a8e34012ab15fcde',
)
_K_SALT = 'ae5f455b47380af1f3cc5d204d09291a448a30d25fa7fcd80edcce9ded243f6f'
_BLOB_URL = (
    '0ff6a0546825266889edbd54aa3379da',
    'e0f7a9d75693d96686013568059ae3036cfbeea491c1f7ea30530c',
    '4b887fa0a7ff0c63a919c65acf76681c1ae28e3ff79f3992311476548814624e',
)
_BLOB_PIN = (
    '23a2f137dce2d4ab464bacc76008670b',
    'cac526d136d563e4c604e8517a001b12cfe19c52caf3d295ee15f6be92df2e95a14a10ba14188d475f5ce10ea57dedcf0d3e53e3da087a4b463884b28742415c',
    '069502c2424097a02ff443cbeb018182d6796cf45a70be59b4f65160e78238e2',
)
_DERIVED_KEYS = None


def _unseal_blob(blob: tuple, label: bytes) -> str:
    global _DERIVED_KEYS
    if _DERIVED_KEYS is None:
        master = b''.join(bytes.fromhex(s) for s in _K_SHARDS)
        dk = hashlib.pbkdf2_hmac('sha512', master, bytes.fromhex(_K_SALT), 60000, dklen=64)
        _DERIVED_KEYS = (dk[:32], dk[32:])
    enc_key, mac_key = _DERIVED_KEYS
    nonce = bytes.fromhex(blob[0])
    ct = bytes.fromhex(blob[1])
    tag = bytes.fromhex(blob[2])
    expected = hmac.new(mac_key, label + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise RuntimeError('Client integrity check failed.')
    stream = bytearray()
    ctr = 0
    while len(stream) < len(ct):
        stream.extend(hashlib.sha256(enc_key + nonce + label + ctr.to_bytes(4, 'big')).digest())
        ctr += 1
    return bytes(a ^ b for a, b in zip(ct, stream[:len(ct)])).decode('ascii')


SERVER_CERT_PIN_SHA256 = _unseal_blob(_BLOB_PIN, b'pin')


class _PinnedHTTPSAdapter(HTTPAdapter):
    """Enforce TLS 1.2/1.3 + exact SHA-256 certificate pinning (blocks Fiddler/MITM)."""

    def init_poolmanager(self, *args, **kwargs):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if hasattr(ssl, 'TLSVersion'):
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs['ssl_context'] = ctx
        kwargs['assert_fingerprint'] = SERVER_CERT_PIN_SHA256
        kwargs['assert_hostname'] = False
        return super().init_poolmanager(*args, **kwargs)


class _BlockedHTTPAdapter(HTTPAdapter):
    """Block all plaintext http:// traffic so TLS certificate pinning can never be downgraded."""

    def send(self, request, *args, **kwargs):
        raise requests.exceptions.SSLError('Plaintext HTTP connections are disabled.')


def create_pinned_session() -> requests.Session:
    """Return a requests.Session with cert pinning, HTTP downgrade block, and system-proxy bypass."""
    sess = requests.Session()
    sess.trust_env = False  # Ignore Fiddler / Charles / system HTTP_PROXY env vars
    sess.verify = False     # Verification is enforced strictly by SHA-256 assert_fingerprint
    sess.mount('https://', _PinnedHTTPSAdapter())
    sess.mount('http://', _BlockedHTTPAdapter())
    return sess


_HTTP_SESSION = create_pinned_session()

_IS_COMPILED = bool(getattr(sys, 'frozen', False) or '__compiled__' in globals())
if _IS_COMPILED:
    _EXE_DIR = Path(sys.argv[0]).resolve().parent
    _BUNDLE_DIR = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    _APP_STATE_DIR = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'LegendX'
    DATA_ROOT = _EXE_DIR
    CONFIG_PATH = _APP_STATE_DIR / 'license_config.json'
    SESSION_PATH = _APP_STATE_DIR / 'session.dat'
else:
    DATA_ROOT = Path(__file__).resolve().parents[1]
    CONFIG_PATH = DATA_ROOT / 'license_config.json'
    SESSION_PATH = DATA_ROOT / 'license_session.json'


def _default_server_url() -> str:
    return _unseal_blob(_BLOB_URL, b'srv')


def load_license_config() -> dict:
    sealed_url = _default_server_url().rstrip('/')
    default = {'enabled': True, 'server_url': sealed_url, 'timeout_seconds': 15}
    # In compiled LegendX.exe builds, NEVER allow external file/env overrides or HTTP downgrade
    if _IS_COMPILED:
        return default
    if CONFIG_PATH.is_file():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding='utf-8-sig'))
            if isinstance(data, dict):
                default.update(data)
        except (OSError, ValueError):
            pass
    env_url = os.environ.get('LEGENDX_SERVER') or os.environ.get('LEGENX_SERVER') or os.environ.get('DBL_LICENSE_SERVER')
    if env_url:
        default['server_url'] = env_url.strip()
    url = str(default.get('server_url') or '').rstrip('/')
    if not url.lower().startswith('https://'):
        url = sealed_url
    default['server_url'] = url
    return default


def _win_reg_value(subkey: str, name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val or '').strip()
    except OSError:
        return ''


def _win_volume_serial(drive: str = 'C:\\') -> str:
    try:
        import ctypes
        serial = ctypes.c_uint32(0)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(drive),
            None, 0,
            ctypes.byref(serial),
            None, None, None, 0,
        )
        return f'{serial.value:08X}' if ok and serial.value else ''
    except Exception:
        return ''


def get_hwid() -> str:
    """Return a multi-factor SHA-256 hardware identifier bound to OS + BIOS + disk serial."""
    parts = [platform.system(), platform.machine()]
    if os.name == 'nt':
        factors = [
            _win_reg_value(r'SOFTWARE\Microsoft\Cryptography', 'MachineGuid'),
            _win_reg_value(r'SYSTEM\CurrentControlSet\Control\IDConfigDB\Hardware Profiles\0001', 'HwProfileGuid'),
            _win_reg_value(r'HARDWARE\DESCRIPTION\System\BIOS', 'BaseBoardProduct'),
            _win_reg_value(r'HARDWARE\DESCRIPTION\System\BIOS', 'SystemProductName'),
            _win_reg_value(r'HARDWARE\DESCRIPTION\System\BIOS', 'BIOSReleaseDate'),
            _win_volume_serial('C:\\'),
        ]
        parts.extend(f for f in factors if f)
    if len(parts) <= 2:
        parts.append(str(uuid.getnode()))
        parts.append(platform.node())
    digest = hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest().upper()
    return digest[:32]


def load_saved_session() -> dict:
    if not SESSION_PATH.is_file():
        return {}
    try:
        data = json.loads(SESSION_PATH.read_text(encoding='utf-8-sig'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_session(token: str, license_info: dict):
    SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {'token': str(token or ''), 'license': dict(license_info or {})}
    tmp = SESSION_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    tmp.replace(SESSION_PATH)


def clear_session():
    try:
        SESSION_PATH.unlink(missing_ok=True)
    except OSError:
        pass


clear_saved_session = clear_session


def _post(endpoint: str, payload: dict) -> dict:
    cfg = load_license_config()
    url = f"{cfg['server_url']}{endpoint}"
    timeout = float(cfg.get('timeout_seconds') or 10)
    try:
        resp = _HTTP_SESSION.post(url, json=payload, timeout=timeout)
    except requests.RequestException:
        return {'ok': False, 'error': 'Impossible to connect to the server.'}
    try:
        data = resp.json()
        if not isinstance(data, dict):
            data = {'ok': False, 'error': 'Impossible to connect to the server.'}
    except ValueError:
        data = {'ok': False, 'error': 'Impossible to connect to the server.'}
    return data


def activate_key(license_key: str, email: str, password: str, hwid: str = None) -> dict:
    hwid = hwid or get_hwid()
    res = _post('/api/activate', {
        'license_key': str(license_key or '').strip(),
        'email': str(email or '').strip(),
        'password': str(password or ''),
        'hwid': hwid,
    })
    if res.get('ok') and res.get('token'):
        save_session(res['token'], res.get('license') or {})
    return res


def login_account(email: str, password: str, hwid: str = None) -> dict:
    hwid = hwid or get_hwid()
    res = _post('/api/login', {
        'email': str(email or '').strip(),
        'password': str(password or ''),
        'hwid': hwid,
    })
    if res.get('ok') and res.get('token'):
        save_session(res['token'], res.get('license') or {})
    return res


def validate_saved_session(hwid: str = None) -> dict:
    sess = load_saved_session()
    token = str(sess.get('token') or '').strip()
    if not token:
        return {'ok': False, 'error': 'No saved session.'}
    hwid = hwid or get_hwid()
    res = _post('/api/validate', {'token': token, 'hwid': hwid})
    if res.get('ok'):
        save_session(token, res.get('license') or {})
    return res


def request_password_reset(email: str) -> dict:
    return _post('/api/forgot-password', {'email': str(email or '').strip()})


def confirm_password_reset(email: str, code: str, new_password: str) -> dict:
    return _post('/api/reset-password', {
        'email': str(email or '').strip(),
        'code': str(code or '').strip(),
        'new_password': str(new_password or ''),
    })
