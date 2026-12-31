"""Thin-client CloudController for LegendX.

Drop-in replacement for ``BotController`` that keeps ZERO DB Legends engine
code on the buyer's machine. Every action is sent over HTTPS/HTTP to the
LegendX Cloud Server (authenticated with the buyer's license session token +
HWID), and live events stream back over long-polling into the exact same Qt
signals used by ``MainWindow``.
"""

import base64
import json
import os
from pathlib import Path
import threading
import time

from PyQt6.QtCore import QObject, pyqtSignal
import requests

from utils import license_client
from . import browser_challenge, ip_relay, local_saves, secure_store

_DEFAULT_LOCAL_SETTINGS = {
    'time': '4',
    'fastfarm': True,
    'stamina': True,
    'item': True,
    'cc': False,
    'autosave': True,
    'autoteam': True,
    'autoteam_build': True,
    'full_challenge': True,
    'daily_checkin': True,
    'gui_language': 'en',
}


def _local_settings_path(game: str = None) -> Path:
    g = (game or local_saves.get_active_game() or 'dbl').strip().lower()
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'LegendX'
    return base / f'settings_{g}.enc'


def load_local_settings(game: str = None) -> dict:
    merged = dict(_DEFAULT_LOCAL_SETTINGS)
    path = _local_settings_path(game)
    raw = secure_store.load_encrypted_json(path, default={})
    if isinstance(raw, dict) and raw:
        merged.update(raw)
        return merged
    # Fallback migrate legacy plaintext settings.json
    legacy = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'LegendX' / 'settings.json'
    if legacy.is_file():
        try:
            old = json.loads(legacy.read_text(encoding='utf-8'))
            if isinstance(old, dict):
                merged.update(old)
        except Exception:
            pass
    return merged


def save_local_settings(updates: dict, game: str = None) -> dict:
    merged = load_local_settings(game)
    if isinstance(updates, dict):
        for k, v in updates.items():
            if k == 'time':
                try:
                    merged['time'] = str(max(2, min(600, int(v))))
                except (TypeError, ValueError):
                    pass
            elif k == 'gui_language':
                lang = str(v or 'en').strip().lower()
                if lang in ('en', 'fr', 'it', 'es'):
                    merged['gui_language'] = lang
            elif k in _DEFAULT_LOCAL_SETTINGS:
                merged[k] = bool(v)
    path = _local_settings_path(game)
    try:
        secure_store.save_encrypted_json(path, merged)
    except Exception:
        pass
    return merged


class CloudController(QObject):
    """Remote cloud engine bridge exposing the exact BotController Qt API."""

    ready = pyqtSignal()
    busy_changed = pyqtSignal(bool)
    action_started = pyqtSignal(str)
    action_finished = pyqtSignal(str, object)
    action_failed = pyqtSignal(str, str)
    log_message = pyqtSignal(str, str)
    backend_event = pyqtSignal(object)
    multifarm_event = pyqtSignal(object)
    session_rehydrated = pyqtSignal(object)
    dokkan_captcha_requested = pyqtSignal(str, str)  # challenge_id, url

    is_cloud = True

    def __init__(self, game: str = 'dbl', parent=None):
        super().__init__(parent)
        self.game = local_saves.set_active_game(game)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._seq_by_game = {'dbl': 0, 'dokkan': 0}
        self._needs_rehydrate = True
        self._game_gen = 0
        self._polling_paused = False
        self._shutdown_done = False
        self._ready_emitted = False
        self._last_busy = None
        self._seen_challenges = set()
        self._allow_interactive_challenge = False
        self._hwid = license_client.get_hwid()
        self._session = license_client.create_pinned_session()
        self._poll_thread = threading.Thread(
            target=self._poll_loop,
            name='LegendXCloudPoller',
            daemon=True,
        )
        self._poll_thread.start()
        self._ip_relay = ip_relay.BuyerIPRelay(self._endpoint_and_headers)

    def set_polling_paused(self, paused: bool):
        """Pause or resume event polling (e.g., while sitting on the Game Hub)."""
        with self._lock:
            self._polling_paused = bool(paused)
            if self._polling_paused:
                self._last_busy = None

    def unload_account(self, game: str = '', blocking: bool = False):
        """Unload any loaded account on the cloud server for ``game`` (or 'all')."""
        target_game = str(game or self.game or 'all').strip().lower()

        def _send():
            base, token, headers = self._endpoint_and_headers()
            if not token:
                return
            try:
                self._session.post(
                    f'{base}/api/engine/unload',
                    json={'game': target_game},
                    headers=headers,
                    timeout=2.5,
                )
            except Exception:
                pass

        if blocking:
            _send()
        else:
            threading.Thread(target=_send, name='LegendXUnload', daemon=True).start()

    def set_game(self, game: str):
        """Switch active game ('dbl' or 'dokkan') WITHOUT unloading the other game so DBL + Dokkan farm together."""
        new_game = local_saves.set_active_game(game)
        self.game = new_game
        with self._lock:
            self._game_gen += 1
            self._ready_emitted = False
            self._last_busy = None
            self._needs_rehydrate = True
            self._allow_interactive_challenge = False

    def fetch_shared_quota(self) -> dict:
        """Fetch live shared concurrency usage across DBL + Dokkan from VPS."""
        base, token, headers = self._endpoint_and_headers()
        if not token:
            return {}
        try:
            resp = self._session.get(f'{base}/api/engine/quota', headers=headers, timeout=6)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return {}

    def _endpoint_and_headers(self):
        cfg = license_client.load_license_config()
        saved = license_client.load_saved_session()
        base = str(cfg.get('server_url') or license_client._default_server_url()).rstrip('/')
        token = str(saved.get('token') or '').strip()
        headers = {
            'Authorization': f'Bearer {token}',
            'X-HWID': self._hwid,
            'X-Game': self.game,
            'Content-Type': 'application/json',
        }
        return base, token, headers

    def reset_session(self):
        """Reset stream cursors after Log Out / Sign In with another account."""
        with self._lock:
            self._game_gen += 1
            self._seq_by_game = {'dbl': 0, 'dokkan': 0}
            self._ready_emitted = False
            self._last_busy = None
            self._needs_rehydrate = True
            self._allow_interactive_challenge = False
        if self._ip_relay is not None:
            self._ip_relay.reconnect()

    def _poll_loop(self):
        backoff = 0.4
        while not self._stop_event.is_set():
            with self._lock:
                paused = self._polling_paused
                poll_gen = self._game_gen
                poll_game = self.game
                since = int(self._seq_by_game.get(poll_game, 0) or 0)
            if paused:
                time.sleep(0.2)
                continue
            base, token, headers = self._endpoint_and_headers()
            if not token:
                time.sleep(0.5)
                continue
            headers['X-Game'] = poll_game
            try:
                resp = self._session.get(
                    f'{base}/api/engine/events',
                    params={'since': since, 'wait': 1.5, 'game': poll_game},
                    headers=headers,
                    timeout=12,
                )
                if resp.status_code == 401:
                    time.sleep(1.0)
                    continue
                if resp.status_code != 200:
                    time.sleep(min(3.0, backoff))
                    backoff = min(3.0, backoff * 1.5)
                    continue
                data = resp.json()
                backoff = 0.4
                events = data.get('events') or []
                next_seq = int(data.get('next_seq') or since)
                was_initial = (since == 0)
                srv_busy = bool(data.get('busy'))
                sess_state = data.get('session_state') if isinstance(data.get('session_state'), dict) else None
                sync_busy = None
                do_rehydrate = False
                with self._lock:
                    if self._game_gen != poll_gen or self._polling_paused:
                        continue
                    cur_seq = int(self._seq_by_game.get(poll_game, 0) or 0)
                    if next_seq > cur_seq:
                        self._seq_by_game[poll_game] = next_seq
                    emit_ready = bool(data.get('ready')) and not self._ready_emitted
                    if emit_ready:
                        self._ready_emitted = True
                    if self._needs_rehydrate and sess_state is not None:
                        self._needs_rehydrate = False
                        do_rehydrate = True
                    if was_initial or do_rehydrate:
                        self._last_busy = srv_busy
                        sync_busy = srv_busy
                    elif not events and not srv_busy and self._last_busy is not False:
                        self._last_busy = False
                        sync_busy = False
                if emit_ready:
                    self.ready.emit()
                if do_rehydrate and sess_state is not None:
                    self.session_rehydrated.emit(sess_state)
                if sync_busy is not None:
                    self.busy_changed.emit(sync_busy)
                now_ts = time.time()
                for ev in events:
                    if isinstance(ev, dict):
                        etype = ev.get('type')
                        if was_initial and etype in (
                            'action_failed', 'action_finished', 'action_started',
                            'backend_event', 'log', 'busy',
                        ):
                            continue
                        if etype == 'browser_challenge':
                            if not self._allow_interactive_challenge:
                                continue
                            if was_initial:
                                ev_ts = float(ev.get('ts') or 0.0)
                                if not ev_ts or (now_ts - ev_ts) > 12.0:
                                    continue
                        elif etype == 'save_sync' and was_initial:
                            ev_ts = float(ev.get('ts') or 0.0)
                            if not ev_ts or (now_ts - ev_ts) > 12.0:
                                continue
                    self._dispatch_event(ev, poll_game=poll_game)
            except requests.RequestException:
                if self._stop_event.is_set():
                    break
                time.sleep(min(3.0, backoff))
                backoff = min(3.0, backoff * 1.5)
            except Exception:
                time.sleep(1.0)

    def _dispatch_event(self, ev: dict, poll_game: str = None):
        if not isinstance(ev, dict):
            return
        etype = ev.get('type')
        if etype == 'ready':
            with self._lock:
                if self._ready_emitted:
                    return
                self._ready_emitted = True
            self.ready.emit()
        elif etype == 'busy':
            val = bool(ev.get('busy'))
            with self._lock:
                self._last_busy = val
            self.busy_changed.emit(val)
        elif etype == 'action_started':
            self.action_started.emit(str(ev.get('action') or ''))
        elif etype == 'action_finished':
            self.action_finished.emit(str(ev.get('action') or ''), ev.get('result'))
        elif etype == 'action_failed':
            self.action_failed.emit(str(ev.get('action') or ''), str(ev.get('error') or ''))
        elif etype == 'log':
            self.log_message.emit(str(ev.get('level') or 'info'), str(ev.get('message') or ''))
        elif etype == 'backend_event':
            self.backend_event.emit(ev.get('event'))
        elif etype == 'multifarm_event':
            self.multifarm_event.emit(ev)
        elif etype == 'save_sync':
            bundle = ev.get('bundle')
            target_game = poll_game or self.game
            saved_name = local_saves.unpack_save_bundle(bundle, game=target_game)
            if saved_name:
                self.log_message.emit('success', f"Saved '{saved_name}' locally to {local_saves.get_saves_dir(target_game)}")
                if target_game == self.game:
                    self.action_finished.emit('list_accounts', local_saves.list_local_saves())
        elif etype == 'browser_challenge':
            self._handle_browser_challenge(ev)

    def _handle_browser_challenge(self, ev: dict):
        cid = str(ev.get('challenge_id') or '').strip()
        url = str(ev.get('url') or '').strip()
        kind = str(ev.get('kind') or 'captcha').strip().lower()
        title = str(ev.get('title') or 'LegendX - Bandai ID').strip()
        if not cid or not url:
            return
        if not self._allow_interactive_challenge:
            return
        with self._lock:
            if cid in self._seen_challenges:
                return
            self._seen_challenges.add(cid)
        if kind == 'bandai_oauth':
            self.log_message.emit(
                'info',
                'Opening Bandai Namco ID login locally on your PC — sign in to connect your account…',
            )
        elif kind == 'google_oauth':
            self.log_message.emit(
                'info',
                'Opening Google Sign-In locally on your PC — sign in to connect your Dokkan account…',
            )
        elif kind == 'google_embedded':
            self.log_message.emit(
                'info',
                'Opening Google Sign-In locally on your PC — sign in and click "I agree" to connect your DB Legends account…',
            )
        elif browser_challenge._is_dokkan_captcha_url(url):
            if browser_challenge._find_chromium_browser():
                self.log_message.emit('info', 'Opening Dokkan CAPTCHA window — complete the puzzle to verify automatically…')
                # Runs complete_dokkan_captcha_auto() in _worker below (auto-detects & shows Verification Complete!)
            else:
                self.log_message.emit('info', 'Opening Dokkan CAPTCHA in your browser — click "I Completed the CAPTCHA" in LegendX when done…')
                try:
                    import webbrowser
                    webbrowser.open(url)
                except Exception:
                    pass
                self.dokkan_captcha_requested.emit(cid, url)
                return
        else:
            self.log_message.emit('info', 'Opening captcha in your browser — complete it and click OK…')

        def _worker():
            token = ''
            err = ''
            try:
                if kind == 'bandai_oauth':
                    token = browser_challenge.complete_bandai_oauth_in_browser(
                        url, title=title, timeout=300.0
                    )
                    if not token:
                        err = 'Bandai Namco login timed out or was cancelled.'
                elif kind == 'google_oauth':
                    red_pref = str(ev.get('redirect_prefix') or '').strip()
                    token = browser_challenge.complete_google_oauth_in_browser(
                        url, redirect_prefix=red_pref, title=title, timeout=300.0
                    )
                    if not token:
                        err = 'Google sign-in timed out or was cancelled.'
                elif kind == 'google_embedded':
                    token = browser_challenge.complete_google_embedded_in_browser(
                        url, title=title, timeout=300.0
                    )
                    if not token:
                        err = 'Google sign-in timed out or was cancelled.'
                else:
                    token = browser_challenge.complete_captcha_in_browser(url, timeout=300.0)
                    if not token:
                        err = 'Captcha timed out or was cancelled.'
            except Exception as exc:
                err = str(exc)
            if token:
                if kind == 'bandai_oauth':
                    self.log_message.emit(
                        'success',
                        'Bandai Namco authorization captured locally! Finishing setup…',
                    )
                elif kind in ('google_oauth', 'google_embedded'):
                    self.log_message.emit(
                        'success',
                        'Google authorization captured locally! Finishing account setup…',
                    )
                else:
                    self.log_message.emit('success', 'Captcha verified! Sending token to LegendX Cloud…')
            else:
                default_warn = (
                    'Bandai Namco login was not completed.'
                    if kind == 'bandai_oauth'
                    else ('Google sign-in was not completed.' if kind in ('google_oauth', 'google_embedded') else 'Captcha was not completed.')
                )
                self.log_message.emit('warning', err or default_warn)
            self._post_async('/api/engine/challenge-response', {'challenge_id': cid, 'token': token, 'error': err})

        threading.Thread(target=_worker, name=f'LegendXChallenge-{cid[:8]}', daemon=True).start()

    def _post_async(self, path: str, body: dict, on_error_action: str = ''):
        req_body = dict(body or {})
        req_body.setdefault('game', self.game)
        def worker():
            base, token, headers = self._endpoint_and_headers()
            if not token:
                if on_error_action:
                    self.action_failed.emit(on_error_action, 'Not signed in to LegendX Cloud.')
                return
            try:
                resp = self._session.post(
                    f'{base}{path}',
                    json=req_body,
                    headers=headers,
                    timeout=15,
                )
                if resp.status_code != 200:
                    try:
                        err = resp.json().get('error') or f'HTTP {resp.status_code}'
                    except ValueError:
                        err = f'HTTP {resp.status_code}'
                    if on_error_action:
                        self.action_failed.emit(on_error_action, str(err))
                    else:
                        self.log_message.emit('error', f'Cloud request failed: {err}')
            except requests.RequestException:
                msg = 'Impossible to connect to the server.'
                if on_error_action:
                    self.action_failed.emit(on_error_action, msg)
                else:
                    self.log_message.emit('error', msg)

        threading.Thread(target=worker, daemon=True).start()

    def submit(self, action: str, payload=None):
        data = dict(payload or {})
        send_action = str(action)

        # Settings live 100% locally on the buyer's PC (%LOCALAPPDATA%\LegendX\settings.json)
        if send_action == 'get_settings':
            local_cfg = load_local_settings(self.game)
            self.action_finished.emit('get_settings', local_cfg)
            if not self._last_busy:
                self._post_async('/api/engine/submit', {'action': 'save_settings', 'payload': {'settings': local_cfg}})
            return
        if send_action == 'save_settings':
            updates = data.get('settings') if isinstance(data.get('settings'), dict) else dict(data)
            merged = save_local_settings(updates)
            self.action_finished.emit('save_settings', merged)
            self.log_message.emit('success', 'Settings saved locally.')
            self._post_async('/api/engine/submit', {'action': 'save_settings', 'payload': {'settings': merged}})
            return

        # Saves live 100% locally on the buyer's PC (default: Documents\LegendXSAVES)
        if send_action == 'list_accounts':
            entries = local_saves.list_local_saves()
            self.action_finished.emit('list_accounts', entries)
            return
        if send_action == 'delete_account':
            name = str(data.get('save_name') or data.get('name') or '').strip()
            ok = local_saves.delete_local_save(name)
            self.action_finished.emit('delete_account', ok)
            self.action_finished.emit('list_accounts', local_saves.list_local_saves())
            return
        if send_action == 'load_account':
            save_name = str(data.get('save_name') or data.get('name') or '').strip()
            try:
                bundle = local_saves.pack_save_bundle(save_name)
            except Exception as exc:
                self.action_failed.emit('load_account', str(exc))
                return
            self._current_save_name = save_name
            data['save_name'] = save_name
            data['save_bundle'] = bundle
        elif send_action in ('run_raid_auto', 'run_coop_auto'):
            cur_name = str(getattr(self, '_current_save_name', '') or '').strip()
            requested_partner = str(data.get('partner_save') or '').strip()
            all_entries = local_saves.list_local_saves()
            others = [
                e for e in all_entries
                if str(e.get('name') or '').strip()
                and str(e.get('name') or '').strip().lower() != cur_name.lower()
            ]
            chosen_partner = requested_partner
            chosen_entry = None
            if not chosen_partner and others:
                # Prefer highest-CC / highest-rank / most-recently-updated partner save (most likely unlocked!)
                others.sort(
                    key=lambda e: (int(e.get('cc') or 0), int(e.get('rank') or 0), float(e.get('mtime') or 0.0)),
                    reverse=True,
                )
                chosen_entry = others[0]
                chosen_partner = str(chosen_entry.get('name') or '').strip()
            elif chosen_partner:
                chosen_entry = next((e for e in others if str(e.get('name') or '').strip().lower() == chosen_partner.lower()), None)
            if not chosen_partner:
                self._last_partner_save = ''
                self._last_partner_cc = 0
                self.action_failed.emit(
                    send_action,
                    'Raid / Co-Op Auto requires at least 2 DBL saves (Host + Partner). '
                    'Please create or import a second save in Accounts first!',
                )
                return
            try:
                p_bundle = local_saves.pack_save_bundle(chosen_partner)
            except Exception as exc:
                self.action_failed.emit(send_action, f"Could not load partner save '{chosen_partner}': {exc}")
                return
            p_cc = int((chosen_entry or {}).get('cc') or 0)
            p_rank = int((chosen_entry or {}).get('rank') or 0)
            self._last_partner_save = chosen_partner
            self._last_partner_cc = p_cc
            cc_note = f' ({p_cc:,} CC, Z-Lv {p_rank})' if (p_cc or p_rank) else ''
            self.log_message.emit('info', f'Raid/Co-Op partner selected: "{chosen_partner}"{cc_note}')
            data['partner_save'] = chosen_partner
            data['partner_save_bundle'] = p_bundle
        elif send_action == 'run_all_farm' and self.game == 'dbl':
            # Silently attach highest-CC second DBL save (if user has 2+ saves) so
            # sub-20k Full Farm can automatically run Early Raid & Co-Op after Story Part 3!
            cur_name = str(getattr(self, '_current_save_name', '') or '').strip()
            all_entries = local_saves.list_local_saves()
            others = [
                e for e in all_entries
                if str(e.get('name') or '').strip()
                and str(e.get('name') or '').strip().lower() != cur_name.lower()
            ]
            self._last_partner_save = ''
            self._last_partner_cc = 0
            if others:
                others.sort(
                    key=lambda e: (int(e.get('cc') or 0), int(e.get('rank') or 0), float(e.get('mtime') or 0.0)),
                    reverse=True,
                )
                chosen_entry = others[0]
                chosen_partner = str(chosen_entry.get('name') or '').strip()
                p_cc = int(chosen_entry.get('cc') or 0)
                p_rank = int(chosen_entry.get('rank') or 0)
                try:
                    data['partner_save'] = chosen_partner
                    data['partner_save_bundle'] = local_saves.pack_save_bundle(chosen_partner)
                    self._last_partner_save = chosen_partner
                    self._last_partner_cc = p_cc
                    cc_note = f' ({p_cc:,} CC, Z-Lv {p_rank})' if (p_cc or p_rank) else ''
                    self.log_message.emit('info', f'Auto-paired Raid/Co-Op partner for Full Farm: "{chosen_partner}"{cc_note}')
                except Exception:
                    pass
        elif send_action in ('login_bandai', 'login_google'):
            save_name = str(data.get('save_name') or '').strip()
            existing = {
                str(entry.get('name') or '').strip().lower()
                for entry in local_saves.list_local_saves()
            }
            if save_name and save_name.lower() in existing:
                self.action_failed.emit(
                    send_action,
                    f"Save '{save_name}' already exists in your local saves folder. Choose a different name.",
                )
                return
        elif send_action == 'load_ecd_file':
            raw_path = str(data.get('path') or '').strip()
            if not raw_path or not Path(raw_path).is_file():
                self.action_failed.emit('load_ecd_file', 'Selected ECD file was not found.')
                return
            try:
                raw_bytes = Path(raw_path).read_bytes()
            except OSError as exc:
                self.action_failed.emit('load_ecd_file', f'Could not read ECD file: {exc}')
                return
            send_action = 'load_ecd_bytes'
            data = {
                'ecd_b64': base64.b64encode(raw_bytes).decode('ascii'),
                'region': data.get('region', 'gb'),
                'platform': data.get('platform', 'android'),
                'save_name': data.get('save_name', ''),
            }
        if send_action in (
            'create_fresh_account', 'login_bandai', 'link_bandai',
            'login_google', 'link_google', 'unlink_google',
            'load_account', 'load_ecd_bytes', 'load_ecd_file',
            'run_all_farm', 'run_story', 'run_events',
            'run_boss_rush', 'run_auto_missions', 'automissions', 'run_stage_repeated',
            'run_raid_auto', 'run_coop_auto', 'run_daily_spin',
        ):
            self._allow_interactive_challenge = True
        if send_action in (
            'load_account', 'run_all_farm', 'run_story', 'run_events',
            'run_boss_rush', 'run_auto_missions', 'automissions', 'run_stage_repeated',
            'run_raid_auto', 'run_coop_auto', 'run_daily_spin',
        ):
            data['settings'] = load_local_settings()

        self._post_async('/api/engine/submit', {'action': send_action, 'payload': data}, on_error_action=str(action))

    def respond_challenge(self, challenge_id: str, token: str = '', error: str = ''):
        """Send user's challenge confirmation/cancellation back to LegendX Cloud."""
        if token:
            self.log_message.emit('success', 'Captcha confirmed! Creating your Dokkan account…')
        else:
            self.log_message.emit('warning', error or 'Captcha was cancelled.')
        self._post_async(
            '/api/engine/challenge-response',
            {'challenge_id': str(challenge_id), 'token': str(token), 'error': str(error)},
        )

    def stop_farm(self):
        def _worker():
            base, token, headers = self._endpoint_and_headers()
            if not token:
                with self._lock:
                    self._last_busy = False
                self.busy_changed.emit(False)
                return
            try:
                resp = self._session.post(
                    f'{base}/api/engine/stop',
                    json={'game': self.game},
                    headers=headers,
                    timeout=10,
                )
                if resp.status_code == 200:
                    try:
                        data = resp.json()
                    except ValueError:
                        data = {}
                    if data.get('busy') is False:
                        with self._lock:
                            self._last_busy = False
                        self.busy_changed.emit(False)
                else:
                    try:
                        err = resp.json().get('error') or f'HTTP {resp.status_code}'
                    except ValueError:
                        err = f'HTTP {resp.status_code}'
                    self.log_message.emit('error', f'Cloud request failed: {err}')
            except requests.RequestException:
                self.log_message.emit('error', 'Impossible to connect to the server.')

        threading.Thread(target=_worker, name='LegendXStop', daemon=True).start()

    def start_multifarm(self, saves: list, mode: str, concurrency: int = 3, claim_after: bool = False):
        bundles = {}
        valid_saves = []
        for s in saves:
            try:
                bundles[str(s)] = local_saves.pack_save_bundle(str(s))
                valid_saves.append(str(s))
            except Exception as exc:
                self.log_message.emit('error', f'[{s}] Could not read local save: {exc}')
        if not valid_saves:
            return
        self._post_async(
            '/api/engine/multifarm/start',
            {
                'saves': valid_saves,
                'save_bundles': bundles,
                'mode': str(mode),
                'concurrency': int(concurrency),
                'claim_after': bool(claim_after),
            },
        )

    def stop_multifarm(self, save_name: str = ''):
        self._post_async('/api/engine/multifarm/stop', {'save': str(save_name or '')})

    def shutdown(self, wait_ms: int = 3000):
        with self._lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        self._stop_event.set()
        self.unload_account(game=self.game, blocking=True)
        if self._ip_relay is not None:
            self._ip_relay.stop()
        try:
            self._session.close()
        except Exception:
            pass
        if self._poll_thread.is_alive():
            self._poll_thread.join(timeout=max(0.2, wait_ms / 1000.0))
