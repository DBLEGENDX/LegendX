"""Local-only buyer saves manager for LegendX.

Buyers store ALL their account saves locally on their own PC (default:
``Documents\\LegendXSAVES``), never permanently on the LegendX Cloud Server.
Buyers can also choose a custom folder, open it in Explorer, and import
existing save folders or ECD files into it.
"""

import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from PyQt6.QtCore import QSettings

SAFE_NAME_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
ECD_FILENAME = 'ecd1bb8b626d380e93748523485ef051'
MAX_SAVE_FILE_BYTES = 512 * 1024
_ACTIVE_GAME = 'dbl'


def set_active_game(game: str) -> str:
    global _ACTIVE_GAME
    g = str(game or 'dbl').strip().lower()
    _ACTIVE_GAME = 'dokkan' if g in ('dokkan', 'dbz', 'dokkanx') else 'dbl'
    return _ACTIVE_GAME


def get_active_game() -> str:
    return _ACTIVE_GAME


def default_saves_dir(game: str = None) -> Path:
    g = _ACTIVE_GAME if game is None else str(game).strip().lower()
    docs = Path.home() / 'Documents'
    if not docs.is_dir():
        docs = Path.home()
    root = docs / 'LegendX'
    sub = 'DBD' if g == 'dokkan' else 'DBL'
    try:
        (root / 'DBL').mkdir(parents=True, exist_ok=True)
        (root / 'DBD').mkdir(parents=True, exist_ok=True)
        return root / sub
    except OSError:
        fallback = Path.home() / 'LegendX_Saves' / sub
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def get_saves_dir(game: str = None) -> Path:
    g = _ACTIVE_GAME if game is None else str(game).strip().lower()
    settings = QSettings('LegendX', 'LegendX')
    key = 'saves/folder_dbd' if g == 'dokkan' else 'saves/folder_dbl'
    raw = str(settings.value(key, '') or '').strip()
    if raw and os.name != 'nt' and (re.match(r'^[A-Za-z]:[\\/]', raw) or not Path(raw).is_absolute()):
        raw = ''
        settings.remove(key)
        settings.sync()
    target = Path(raw) if raw else default_saves_dir(g)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        target = default_saves_dir(g)
        target.mkdir(parents=True, exist_ok=True)
    return target


def set_saves_dir(path, game: str = None) -> Path:
    g = _ACTIVE_GAME if game is None else str(game).strip().lower()
    target = Path(str(path or '')).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    settings = QSettings('LegendX', 'LegendX')
    key = 'saves/folder_dbd' if g == 'dokkan' else 'saves/folder_dbl'
    settings.setValue(key, str(target))
    settings.sync()
    return target


def _safe_save_dir(save_name: str, game: str = None):
    name = str(save_name or '').strip()
    if not SAFE_NAME_RE.match(name):
        return None
    root = get_saves_dir(game).resolve()
    cand = (root / name).resolve()
    if cand.parent != root:
        return None
    return cand


def _read_metadata(save_dir: Path) -> dict:
    meta = {}
    data_json = save_dir / 'data.json'
    if data_json.is_file():
        try:
            loaded = json.loads(data_json.read_text(encoding='utf-8-sig'))
            if isinstance(loaded, dict):
                meta.update(loaded)
        except (OSError, ValueError):
            pass
    info_txt = save_dir / 'info.txt'
    if info_txt.is_file():
        try:
            parts = info_txt.read_text(encoding='utf-8-sig').strip().split()
            if len(parts) >= 2:
                meta.setdefault('region', parts[0])
                meta.setdefault('platform', parts[1])
            if len(parts) >= 3:
                meta.setdefault('playerId', parts[2])
            if len(parts) >= 4:
                meta.setdefault('playerName', ' '.join(parts[3:]))
        except OSError:
            pass
    if not meta and (save_dir / ECD_FILENAME).is_file():
        meta = {'region': 'gb', 'platform': 'android', 'playerId': '', 'playerName': save_dir.name}
    return meta


def list_local_saves() -> list:
    root = get_saves_dir()
    entries = []
    if not root.is_dir():
        return entries
    for child in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if not child.is_dir():
            continue
        meta = _read_metadata(child)
        if not meta:
            continue
        try:
            mtime = float((child / 'data.json').stat().st_mtime) if (child / 'data.json').is_file() else float(child.stat().st_mtime)
        except OSError:
            mtime = 0.0
        entries.append({
            'name': child.name,
            'region': str(meta.get('region', '') or '').strip(),
            'platform': str(meta.get('platform', '') or '').strip(),
            'id': str(meta.get('playerId', '') or '').strip(),
            'player': str(meta.get('playerName', '') or '').strip(),
            'cc': int(meta.get('cc') or 0),
            'rank': int(meta.get('rank') or 0),
            'mtime': mtime,
        })
    return entries


def update_local_save_stats(save_name: str, cc=None, rank=None) -> bool:
    """Persist latest CC & Z-Level into the local save's data.json for smart partner selection."""
    save_dir = _safe_save_dir(save_name)
    if save_dir is None or not save_dir.is_dir():
        return False
    data_json = save_dir / 'data.json'
    meta = {}
    if data_json.is_file():
        try:
            loaded = json.loads(data_json.read_text(encoding='utf-8-sig'))
            if isinstance(loaded, dict):
                meta.update(loaded)
        except (OSError, ValueError):
            pass
    changed = False
    if cc is not None:
        try:
            cc_val = int(cc)
            if meta.get('cc') != cc_val:
                meta['cc'] = cc_val
                changed = True
        except (TypeError, ValueError):
            pass
    if rank is not None:
        try:
            rank_val = int(rank)
            if meta.get('rank') != rank_val:
                meta['rank'] = rank_val
                changed = True
        except (TypeError, ValueError):
            pass
    if not changed:
        return True
    try:
        data_json.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
        return True
    except OSError:
        return False


def pack_save_bundle(save_name: str) -> dict:
    save_dir = _safe_save_dir(save_name)
    if save_dir is None or not save_dir.is_dir():
        raise FileNotFoundError(f"Local save '{save_name}' was not found in {get_saves_dir()}.")
    files = {}
    for item in save_dir.iterdir():
        if not item.is_file():
            continue
        size = item.stat().st_size
        if size > MAX_SAVE_FILE_BYTES:
            continue
        files[item.name] = base64.b64encode(item.read_bytes()).decode('ascii')
    if not files:
        raise RuntimeError(f"Local save folder '{save_name}' is empty.")
    return {'name': save_dir.name, 'files': files}


def unpack_save_bundle(bundle: dict, game: str = None) -> str:
    if not isinstance(bundle, dict):
        return ''
    save_name = str(bundle.get('name') or '').strip()
    files = bundle.get('files') or {}
    if not save_name or not isinstance(files, dict):
        return ''
    save_dir = _safe_save_dir(save_name, game=game)
    if save_dir is None:
        return ''
    save_dir.mkdir(parents=True, exist_ok=True)
    for fname, b64_data in files.items():
        clean_name = Path(str(fname)).name
        if not clean_name or clean_name in ('.', '..'):
            continue
        try:
            raw = base64.b64decode(str(b64_data))
        except Exception:
            continue
        if len(raw) > MAX_SAVE_FILE_BYTES:
            continue
        (save_dir / clean_name).write_bytes(raw)
    return save_name


def delete_local_save(save_name: str) -> bool:
    save_dir = _safe_save_dir(save_name)
    if save_dir is None or not save_dir.is_dir():
        return False
    shutil.rmtree(save_dir, ignore_errors=True)
    return not save_dir.exists()


def import_save_folder(src_folder: str) -> str:
    """Copy an external save directory into the buyer's local LegendXSAVES folder."""
    src = Path(str(src_folder or '')).resolve()
    if not src.is_dir():
        raise ValueError('Select a valid save folder.')
    has_save_files = any((src / f).is_file() for f in (ECD_FILENAME, 'data.json', 'info.txt'))
    if not has_save_files:
        raise ValueError('Selected folder does not contain DBL save files (ecd / data.json / info.txt).')
    clean_name = re.sub(r'[^A-Za-z0-9_-]', '', src.name) or 'imported'
    root = get_saves_dir().resolve()
    dest = root / clean_name
    suffix = 2
    while dest.exists() and dest.resolve() != src:
        dest = root / f'{clean_name}_{suffix}'
        suffix += 1
    if dest.resolve() == src:
        return dest.name
    shutil.copytree(src, dest)
    return dest.name


def open_saves_folder():
    folder = get_saves_dir()
    if os.name == 'nt':
        os.startfile(str(folder))
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', str(folder)])
    else:
        subprocess.Popen(['xdg-open', str(folder)])
