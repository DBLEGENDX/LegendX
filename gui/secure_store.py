"""Military-grade AES-256-GCM encrypted local vault for LegendX Hub client."""

import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets


_APP_SALT = b'LegendXHub::AES256GCM::v2::VaultSalt'


def _derive_machine_key() -> bytes:
    """Derive a 256-bit AES key bound to this Windows machine + user profile."""
    parts = [
        platform.node(),
        os.environ.get('USERNAME', ''),
        os.environ.get('COMPUTERNAME', ''),
        os.environ.get('PROCESSOR_IDENTIFIER', ''),
    ]
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Cryptography') as k:
            guid, _ = winreg.QueryValueEx(k, 'MachineGuid')
            parts.append(str(guid))
    except Exception:
        pass
    seed = '|'.join(parts).encode('utf-8', errors='ignore')
    return hashlib.pbkdf2_hmac('sha256', seed, _APP_SALT, 120_000, dklen=32)


def encrypt_bytes(plaintext: bytes) -> bytes:
    """Encrypt bytes using AES-256-GCM (nonce || ciphertext || tag)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    key = _derive_machine_key()
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, b'LGX2')
    return b'LGX2' + nonce + ct


def decrypt_bytes(blob: bytes) -> bytes:
    """Decrypt AES-256-GCM blob produced by encrypt_bytes()."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob or len(blob) < 32 or not blob.startswith(b'LGX2'):
        raise ValueError('Invalid encrypted vault header')
    key = _derive_machine_key()
    nonce = blob[4:16]
    ct = blob[16:]
    return AESGCM(key).decrypt(nonce, ct, b'LGX2')


def save_encrypted_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
    blob = encrypt_bytes(raw)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_bytes(base64.b64encode(blob))
    tmp.replace(path)


def load_encrypted_json(path: Path, default=None):
    if not path.is_file():
        return {} if default is None else default
    try:
        blob = base64.b64decode(path.read_bytes())
        raw = decrypt_bytes(blob)
        val = json.loads(raw.decode('utf-8'))
        return val if isinstance(val, dict) else ({} if default is None else default)
    except Exception:
        return {} if default is None else default
