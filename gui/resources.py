import re
import sys
import unicodedata
from collections import OrderedDict
from pathlib import Path
from PyQt6.QtGui import QIcon

def _resolve_resource_root() -> Path:
    here_root = Path(__file__).resolve().parents[1] / 'assets' / 'resources'
    if here_root.is_dir():
        return here_root
    is_compiled = bool(getattr(sys, 'frozen', False) or '__compiled__' in globals())
    if is_compiled:
        meipass = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
        exe_dir = Path(sys.argv[0]).resolve().parent
        for cand in (
            meipass / 'assets' / 'resources',
            meipass / 'data' / 'assets' / 'resources',
            Path(__file__).resolve().parent / 'assets' / 'resources',
            exe_dir / 'assets' / 'resources',
        ):
            if cand.is_dir():
                return cand
    return here_root

RESOURCE_ROOT = _resolve_resource_root()
ICON_ROOT = RESOURCE_ROOT / 'icons'
OFFICIAL_ROOT = RESOURCE_ROOT / 'official'

def resource_path(*parts):
    return str(RESOURCE_ROOT.joinpath(*parts))

_ICON_CACHE = OrderedDict()
_ICON_CACHE_LIMIT = 4096


def icon(name):
    """Return a bundled icon, preferring downloaded PNG artwork when present.

    Results are cached: roster and reward lists ask for the same images many
    times, and every uncached call hits the disk and decodes the file again.
    """
    key = str((name or ''))
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        _ICON_CACHE.move_to_end(key)
        return cached
    result = _load_icon(key)
    if not result.isNull():
        _ICON_CACHE[key] = result
        _ICON_CACHE.move_to_end(key)
        while len(_ICON_CACHE) > _ICON_CACHE_LIMIT:
            _ICON_CACHE.popitem(last=False)
    return result


def _load_icon(name):
    if name and ('/' in name or '\\' in name or '.' in name):
        direct_path = Path(name)
        if direct_path.is_file():
            return QIcon(str(direct_path))
    aliases = {'bandai': 'account', 'event': 'mission', 'fp': 'friendship', 'link': 'account', 'magic': 'team', 'play': 'farm', 'plus': 'account', 'save': 'settings', 'shard': 'item', 'story': 'farm', 'target': 'mission'}
    name = aliases.get(name, name)
    official = {
        'cc': OFFICIAL_ROOT / 'chrono_crystal.webp',
        'app': ICON_ROOT / 'LegendX.ico' if (ICON_ROOT / 'LegendX.ico').is_file() else ICON_ROOT / 'dbl.ico',
    }.get(name)
    if official and official.is_file():
        return QIcon(str(official))
    for extension in ('png', 'svg', 'ico'):
        path = ICON_ROOT / f"{name}.{extension}"
        if path.is_file():
            return QIcon(str(path))
    return QIcon()

def _normalise_reward_name(value):
    text = unicodedata.normalize('NFKD', str((value or '')))
    text = ''.join((char for char in text if not unicodedata.combining(char)))
    return re.sub('[^a-z0-9]+', ' ', text.casefold()).strip()

def reward_icon_name(category_id=None, item_id=None, name=None):
    """Stable filenames used by the reward cards and future DBL icon pack."""
    normalised = _normalise_reward_name(name)
    name_rules = ((('chrono crystal', 'crystal', ' cc '), 'cc'), (('zeni',), 'zeni'), (('friendship', 'friend point', ' fp '), 'friendship'), (('equipment', 'equipement', 'icnequipment'), 'equipment'), (('ticket', 'icnticket'), 'ticket'), (('medal', 'medaille', 'icnmedal', 'icnemedal'), 'medal'), (('soul', 'icnsoul'), 'soul'), (('training', 'experience', ' exp ', ' xp '), 'exp'), (('energy', 'energie', 'icntankenergy'), 'energy'))
    padded = f" {normalised} "
    for needles, icon_name in name_rules:
        if any((needle in padded for needle in needles)):
            return icon_name
    try:
        category_id = int(category_id)
        item_id = int(item_id or 0)
    except (TypeError, ValueError):
        return 'item'
    exact = ICON_ROOT / f"item_{category_id}_{item_id}.png"
    if exact.is_file():
        return exact.stem
    return {1: 'cc', 2: 'zeni', 3: 'shard', 4: 'soul', 7: 'equipment', 9: 'ticket', 17: 'ticket', 20: 'energy', 31: 'energy'}.get(category_id, 'item')

