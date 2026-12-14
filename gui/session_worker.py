import inspect
from pathlib import Path
import queue
import re
import sys
import threading
import traceback
from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot
from . i18n import tr
ANSI_ESCAPE = re.compile('\\x1b\\[[0-?]*[ -/]*[@-~]')
# Prefixes written by utils.colors.render(); the GUI shows the level as a colour.
LEVEL_PREFIXES = (('[ERROR] ', 'error'), ('[WARN] ', 'warning'), ('[INFO] ', 'info'), ('[SOLUTION] ', 'info'))

def split_level(line, default='info'):
    stripped = line.lstrip()
    for prefix, level in LEVEL_PREFIXES:
        if stripped.startswith(prefix):
            return level, stripped[len(prefix):]
    return default, line

class FeatureUnavailable(RuntimeError):
    pass

class _ThreadLocalStream:
    """Proxy for sys.stdout/sys.stderr that routes writes per thread.

    Only the thread that set a target has its output redirected; every other
    thread keeps writing to the original stream.
    """
    def __init__(self, original):
        self._original = original
        self._local = threading.local()

    def set_target(self, target):
        self._local.target = target

    def clear_target(self):
        self._local.target = None

    def _current(self):
        target = getattr(self._local, 'target', None)
        if target is not None:
            return target
        return self.__dict__.get('_original')

    def write(self, value):
        target = self._current()
        if target is None:
            return len(str((value or '')))
        return target.write(value)

    def flush(self):
        target = self._current()
        if target is not None and callable(getattr(target, 'flush', None)):
            target.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        original = self.__dict__.get('_original')
        if original is None:
            raise AttributeError(name)
        return getattr(original, name)

_STREAM_INSTALL_LOCK = threading.Lock()

def _install_thread_local_streams():
    """Install the thread-local proxies once; safe to call repeatedly."""
    with _STREAM_INSTALL_LOCK:
        if not isinstance(sys.stdout, _ThreadLocalStream):
            sys.stdout = _ThreadLocalStream(sys.stdout)
        if not isinstance(sys.stderr, _ThreadLocalStream):
            sys.stderr = _ThreadLocalStream(sys.stderr)
        return sys.stdout, sys.stderr

class _LineLogWriter:
    """Small file-like adapter used only for the active backend call."""
    def __init__(self, signal, level):
        self._signal = signal
        self._level = level
        self._buffer = ''

    def _emit(self, line):
        level, text = split_level(line, self._level)
        if text.strip():
            self._signal.emit(level, text)

    def write(self, value):
        text = ANSI_ESCAPE.sub('', str((value or '')))
        self._buffer += text.replace('\r\n', '\n').replace('\r', '\n')
        while '\n' in self._buffer:
            line, self._buffer = self._buffer.split('\n', 1)
            if line.strip():
                self._emit(line)
        return len(str((value or '')))

    def flush(self):
        if self._buffer.strip():
            self._emit(self._buffer)
        self._buffer = ''

    def isatty(self):
        return False

class SessionWorker(QObject):
    """Own the only Farm instance and serialize every DBL operation.

    ``submit`` is intentionally thread-safe: callers only touch Queue and emit
    a Qt signal.  The Farm object, its socket and sequence number remain owned
    by this worker's QThread for their whole lifetime.
    """
    ready = pyqtSignal()
    busy_changed = pyqtSignal(bool)
    action_started = pyqtSignal(str)
    action_finished = pyqtSignal(str, object)
    action_failed = pyqtSignal(str, str)
    log_message = pyqtSignal(str, str)
    backend_event = pyqtSignal(object)
    _wake = pyqtSignal()
    FARM_ACTIONS = {'automissions', 'run_all_farm', 'run_auto_missions', 'run_boss_rush', 'run_coop_auto', 'run_daily_spin', 'run_events', 'run_raid_auto', 'run_stage_repeated', 'run_story'}
    def __init__(self, farm_factory=None, parent=None):
        super().__init__(parent)
        self._farm_factory = farm_factory
        self._farm = None
        self._gui_language = 'en'
        self._actions = queue.Queue()
        self._draining = False
        self._active_action = None
        self._summary_request_lock = threading.Lock()
        self._summary_at_boundary = False
        self._cancel_event = threading.Event()
        self._asset_queue = queue.Queue()
        self._asset_state_lock = threading.Lock()
        self._asset_thread = None
        self._asset_pending = set()
        self._asset_resolved = set()
        self._roster_asset_queue = queue.Queue()
        self._roster_asset_state_lock = threading.Lock()
        self._roster_asset_thread = None
        self._roster_asset_pending = set()
        self._roster_asset_resolved = set()
        self._asset_resolver = None
        self._image_cache = None
        self._asset_tools_lock = threading.Lock()
        self._wake.connect(self._drain)

    @property
    def farm(self):
        return self._farm

    def submit(self, action, payload=None):
        with self._summary_request_lock:
            if action == 'account_summary' and self._active_action in self.FARM_ACTIONS:
                self._summary_at_boundary = True
                return None
        self._actions.put((str(action), dict((payload or {}))))
        self._wake.emit()

    def request_stop(self):
        self._cancel_event.set()
        farm = self._farm
        if farm is not None:
            try:
                farm.cancel_event = self._cancel_event
            except Exception:
                pass
            callback = getattr(farm, 'request_stop', None)
            if callable(callback):
                try:
                    callback()
                except Exception:
                    pass
        self.log_message.emit('warning', 'Stop requested: finishing the current stage cleanly…')

    def force_close_connection(self):
        """Close the DBL socket from another thread to unblock a pending recv().

        Only acts when the farm exposes a socket and its battle lock is free,
        so an active battle is never interrupted. Returns True if closed.
        """
        farm = self._farm
        sock = getattr(farm, 's', None) if farm is not None else None
        if sock is None:
            return False
        lock = getattr(farm, '_battle_lock', None)
        if lock is None:
            return False
        try:
            if not lock.acquire(blocking=False):
                return False
        except (AttributeError, RuntimeError):
            return False
        try:
            sock.close()
        except OSError:
            return False
        finally:
            lock.release()
        return True

    @pyqtSlot()
    def initialize(self):
        try:
            self._ensure_farm()
            self.ready.emit()
        except Exception as exc:
            self.log_message.emit('error', f"Engine initialisation failed: {exc}")

    def _ensure_farm(self):
        if self._farm is not None:
            return self._farm
        if self._farm_factory is not None:
            try:
                farm = self._farm_factory()
            except TypeError:
                farm = self._farm_factory(277)
        else:
            import config
            from main import Farm
            from utils import funcs
            funcs.subfolders()
            settings = funcs.get_settings()
            api_version = int((settings.get('api_version') or config.apiVersion or 277))
            config.lang = settings.get('lang', 'en')
            self._gui_language = settings.get('gui_language', 'en')
            farm = Farm(api_version)
            farm.prepare()
        self._farm = farm
        farm.cancel_event = self._cancel_event
        original_log = getattr(farm, 'log', None)
        def gui_log(message):
            level, clean = split_level(ANSI_ESCAPE.sub('', str(message)))
            self.log_message.emit(level, clean)

        farm.log = gui_log
        farm.gui_original_log = original_log
        farm.event_listener = self._on_backend_event
        farm.reward_listener = self._on_backend_reward
        self.log_message.emit('success', 'DB Legends engine ready.')
        return farm

    def _on_backend_event(self, event):
        if isinstance(event, dict):
            self.backend_event.emit(dict(event))
            return None
        self.backend_event.emit({'type': 'message', 'message': str(event)})

    def _refresh_account_at_boundary(self, finish_action=False, refresh=True):
        with self._summary_request_lock:
            if finish_action:
                self._active_action = None
            requested = self._summary_at_boundary
            self._summary_at_boundary = False
        if not requested:
            return None
        try:
            result = self._dispatch('account_summary', {'refresh': refresh})
        except Exception as exc:
            self.action_failed.emit('account_summary', f"{type(exc).__name__}: {exc}")
            return None
        self.action_finished.emit('account_summary', result)

    def _on_backend_reward(self, reward):
        data = dict(reward) if isinstance(reward, dict) else {'value': reward}
        self.backend_event.emit({'type': 'battle_rewards', 'data': data})
        items = [dict(item) for item in data.get('items', []) if isinstance(item, dict)]
        if items:
            self._queue_reward_artwork(items)
            return None

    @staticmethod
    def _artwork_key(item):
        try:
            return (int(item.get('category_id')), int(item.get('item_id')))
        except (AttributeError, TypeError, ValueError):
            return None

    def _queue_reward_artwork(self, items):
        queued = []
        with self._asset_state_lock:
            for item in items:
                key = self._artwork_key(item)
                if key is None or key in self._asset_pending or key in self._asset_resolved:
                    continue
                self._asset_pending.add(key)
                queued.append(dict(item))
            if not queued:
                return None
            self._asset_queue.put(queued)
            if (self._asset_thread is None or not self._asset_thread.is_alive()):
                self._asset_thread = threading.Thread(target=self._asset_worker_loop, name='dbl-reward-artwork', daemon=True)
                self._asset_thread.start()

    def _asset_worker_loop(self):
        while True:
            try:
                items = self._asset_queue.get_nowait()
            except queue.Empty:
                with self._asset_state_lock:
                    if self._asset_queue.empty():
                        self._asset_thread = None
                        return None
                continue
            try:
                self._resolve_reward_artwork(items)
            finally:
                self._asset_queue.task_done()

    def _get_asset_tools(self):
        """Create the asset resolver and image cache once and reuse them."""
        with self._asset_tools_lock:
            if self._asset_resolver is None or self._image_cache is None:
                import os
                import config
                from utils.asset_resolver import DblegendsAssetResolver, RemoteImageCache
                self._asset_resolver = DblegendsAssetResolver(config.assets_path)
                self._image_cache = RemoteImageCache(os.path.join(os.getcwd(), 'cache', 'gui_assets'), timeout=4.0)
            return self._asset_resolver, self._image_cache

    def _resolve_reward_artwork(self, items):
        """Resolve real DBL artwork without ever delaying the game socket."""
        succeeded = set()
        try:
            try:
                resolver, cache = self._get_asset_tools()
                resolved_items = []
                for item in items:
                    category_id = item.get('category_id')
                    item_id = item.get('item_id')
                    try:
                        resolved = cache.resolve_first(resolver.reward_candidates(category_id, item_id), fallback=resolver.reward_fallback(category_id))
                    except Exception:
                        continue
                    row = dict(item)
                    row['icon_path'] = str(resolved.path)
                    resolved_items.append(row)
                    key = self._artwork_key(item)
                    if key is not None:
                        succeeded.add(key)
                if resolved_items:
                    self.backend_event.emit({'type': 'reward_artwork', 'items': resolved_items})
            except Exception as exc:
                self.log_message.emit('debug', 'DBL icons unavailable: {}'.format(exc))
        finally:
            attempted = {key for key in (self._artwork_key(item) for item in items) if key is not None}
            with self._asset_state_lock:
                self._asset_pending.difference_update(attempted)
                self._asset_resolved.update(succeeded)

    @staticmethod
    def _roster_artwork_key(character):
        try:
            return int(character.get('character_id', character.get('_characterId')))
        except (AttributeError, TypeError, ValueError):
            return None

    def _queue_roster_artwork(self, characters):
        queued = []
        with self._roster_asset_state_lock:
            for character in (characters or []):
                key = self._roster_artwork_key(character)
                if key is None or key in self._roster_asset_pending or key in self._roster_asset_resolved:
                    continue
                self._roster_asset_pending.add(key)
                queued.append(dict(character))
            if not queued:
                return None
            self._roster_asset_queue.put(queued)
            if (self._roster_asset_thread is None or not self._roster_asset_thread.is_alive()):
                self.log_message.emit('info', 'Loading card images in the background...')
                self._roster_asset_thread = threading.Thread(target=self._roster_asset_worker_loop, name='dbl-roster-artwork', daemon=True)
                self._roster_asset_thread.start()

    def _roster_asset_worker_loop(self):
        while True:
            try:
                characters = self._roster_asset_queue.get_nowait()
            except queue.Empty:
                with self._roster_asset_state_lock:
                    if self._roster_asset_queue.empty():
                        self._roster_asset_thread = None
                        return None
                continue
            try:
                self._resolve_roster_artwork(characters)
            finally:
                self._roster_asset_queue.task_done()

    def _resolve_roster_artwork(self, characters):
        """Resolve DBL card art off-thread and stream updates to the GUI."""
        attempted = {key for key in (self._roster_artwork_key(row) for row in characters) if key is not None}
        succeeded = set()
        try:
            try:
                from concurrent.futures import ThreadPoolExecutor, as_completed
                resolver, cache = self._get_asset_tools()
                def resolve_one(character):
                    row = dict(character)
                    resolved = cache.resolve_first(resolver.card_candidates(character_id=row.get('character_id', row.get('_characterId')), asset_name=row.get('asset_name')), fallback=resolver.card_fallback())
                    row['card_path'] = str(resolved.path)
                    row['card_is_fallback'] = bool(resolved.is_fallback)
                    return row

                with ThreadPoolExecutor(max_workers=min(12, max(1, len(characters)))) as pool:
                    futures = [pool.submit(resolve_one, row) for row in characters]
                    batch = []
                    for future in as_completed(futures):
                        try:
                            row = future.result()
                        except Exception:
                            continue
                        key = self._roster_artwork_key(row)
                        if key is not None:
                            succeeded.add(key)
                        batch.append(row)
                        if len(batch) >= 12:
                            self.backend_event.emit({'type': 'roster_artwork', 'characters': batch})
                            batch = []
                    if batch:
                        self.backend_event.emit({'type': 'roster_artwork', 'characters': batch})
                if succeeded:
                    self.log_message.emit('success', 'Card images updated: {}.'.format(len(succeeded)))
            except Exception as exc:
                self.log_message.emit('debug', 'Box images unavailable: {}'.format(exc))
        finally:
            with self._roster_asset_state_lock:
                self._roster_asset_pending.difference_update(attempted)
                self._roster_asset_resolved.update(succeeded)

    @pyqtSlot()
    def _drain(self):
        if self._draining:
            return None
        self._draining = True
        self.busy_changed.emit(True)
        try:
            self._ensure_farm()
            stdout_proxy, stderr_proxy = _install_thread_local_streams()
            while True:
                try:
                    action, payload = self._actions.get_nowait()
                except queue.Empty:
                    break
                if self._cancel_event.is_set() and action in self.FARM_ACTIONS:
                    self.log_message.emit('warning', f"Action cancelled: {action}")
                    self.action_finished.emit(action, {'cancelled': True})
                    self._actions.task_done()
                    continue
                if action in self.FARM_ACTIONS or action == 'load_ecd_file':
                    self._cancel_event.clear()
                with self._summary_request_lock:
                    self._active_action = action
                self.action_started.emit(action)
                self.log_message.emit('info', self._action_label(action))
                stdout_log = _LineLogWriter(self.log_message, 'info')
                stderr_log = _LineLogWriter(self.log_message, 'error')
                action_succeeded = False
                try:
                    try:
                        result = self._dispatch_with_streams(action, payload, ((stdout_proxy, stdout_log), (stderr_proxy, stderr_log)))
                        action_succeeded = (result is not False and (not (isinstance(result, dict) and (result.get('failed') or result.get('success') is False or result.get('cancelled') or result.get('stopped')))))
                    except Exception as exc:
                        detail = f"{type(exc).__name__}: {exc or repr(exc)}"
                        self.log_message.emit('error', detail)
                        self.log_message.emit('error', traceback.format_exc())
                        self.action_failed.emit(action, detail)
                    else:
                        self.action_finished.emit(action, result)
                finally:
                    self._refresh_account_at_boundary(finish_action=True, refresh=action_succeeded)
                    stdout_log.flush()
                    stderr_log.flush()
                    self._actions.task_done()
        finally:
            self._draining = False
            if self._actions.empty():
                self._cancel_event.clear()
            self.busy_changed.emit(False)

    def _dispatch_with_streams(self, action, payload, streams):
        """Run _dispatch with this thread's stdout/stderr routed to the log writers."""
        for proxy, target in streams:
            proxy.set_target(target)
        try:
            return self._dispatch(action, payload)
        finally:
            for proxy, _target in streams:
                proxy.clear_target()

    def _action_label(self, action):
        language = self._gui_language
        key = {'list_accounts': 'action.list_accounts', 'save_current_account': 'accounts.save_current', 'load_account': 'action.load_account', 'load_ecd_file': 'accounts.ecd_loading', 'create_fresh_account': 'action.create_account', 'login_bandai': 'action.import_bandai', 'link_bandai': 'action.link_bandai', 'account_summary': 'action.account_summary', 'run_story': 'action.run_story', 'run_events': 'action.run_events', 'run_all_farm': 'action.run_all', 'run_stage_repeated': 'action.run_stage', 'accept_all_missions': 'action.claim_missions', 'accept_all_gifts': 'action.claim_gifts', 'list_event_catalog': 'action.read_events', 'automissions': 'action.auto_missions', 'run_auto_missions': 'action.auto_missions', 'run_boss_rush': 'action.boss_rush', 'list_teams': 'action.read_teams', 'list_roster': 'action.read_roster', 'build_team': 'action.build_team', 'auto_build_team': 'action.auto_team', 'autotraining': 'action.auto_training', 'list_summon_portals': 'action.read_portals', 'execute_summons': 'action.summon', 'get_settings': 'action.read_settings', 'save_settings': 'action.save_settings'}.get(action)
        if key:
            return tr(key, language)
        return action

    @staticmethod
    def _filtered_call(method, *args, **kwargs):
        signature = inspect.signature(method)
        accepts_kwargs = any((p.kind == inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values()))
        if not accepts_kwargs:
            kwargs = {key: value for key, value in kwargs.items() if key in signature.parameters}
        return method(*args, **kwargs)

    def _require_method(self, name):
        method = getattr(self._farm, name, None)
        if not callable(method):
            raise FeatureUnavailable(f"The function {name} is not available in the engine yet.")
        return method

    def _farm_result_with_diagnostics(self, result):
        """Return a GUI-friendly farm result without changing the CLI API."""
        if isinstance(result, dict):
            normalized = dict(result)
        elif result is False:
            normalized = {'success': False, 'failed': True}
        else:
            return result
        if (normalized.get('failed') or normalized.get('success') is False):
            detail = getattr(self._farm, 'last_stage_error', None)
            if isinstance(detail, dict) and detail:
                normalized.setdefault('error', dict(detail))
                normalized.setdefault('stage_id', detail.get('stage_id'))
                normalized.setdefault('status', detail.get('status'))
                normalized.setdefault('phase', detail.get('phase'))
        return normalized

    def _dispatch(self, action, payload):
        network_actions = self.FARM_ACTIONS | ({'accept_all_gifts', 'accept_all_missions', 'account_summary', 'auto_build_team', 'autotraining', 'build_team', 'execute_summons', 'link_bandai', 'list_event_catalog', 'list_roster', 'list_summon_portals', 'list_teams'})
        cached_summary = (action == 'account_summary' and payload.get('refresh') is False)
        if action in network_actions and not cached_summary and getattr(self._farm, '_connection_broken', False) is True:
            import config
            if config.loaded:
                self.log_message.emit('warning', 'DBL connection lost: reconnecting before the next action…')
                try:
                    if not self._farm.login(False):
                        raise ConnectionError('DBL connection not confirmed.')
                except Exception:
                    config.loaded = False
                    self.backend_event.emit({'type': 'account_loaded', 'account': {'loaded': False}})
                    raise
        account_required_actions = self.FARM_ACTIONS | {'accept_all_gifts', 'accept_all_missions', 'auto_build_team', 'autotraining', 'build_team', 'execute_summons', 'link_bandai', 'list_roster', 'list_teams'}
        if action in account_required_actions:
            import config
            if not getattr(config, 'loaded', False):
                raise RuntimeError('No account loaded. Load or connect an account first.')
        farm = self._farm
        if action == 'list_accounts':
            from main import get_save_entries
            return get_save_entries()
        if action == 'save_current_account':
            return farm.save_current_account(str(payload.get('save_name', '')).strip(), overwrite=False)
        if action == 'load_account':
            save_name = str(payload.get('save_name', '')).strip()
            if not save_name:
                raise ValueError('Select a save.')
            method = getattr(farm, 'load_account', None)
            if callable(method):
                return self._filtered_call(method, save_name=save_name)
            import config
            if not farm.load_save_for_test(save_name):
                return False
            config.loaded = True
            return farm.try_login(False)
        if action == 'load_ecd_file':
            return self._load_ecd_file(payload)
        if action == 'create_fresh_account':
            method = self._require_method('create_fresh_account')
            return self._filtered_call(method, region=payload.get('region', 'gb'), platform=payload.get('platform', 'android'), save_name=payload.get('save_name'), non_interactive=True)
        if action == 'login_bandai':
            method = self._require_method('login_bandai_flow')
            params = inspect.signature(method).parameters
            non_interactive_keys = {'confirm_import', 'interactive', 'non_interactive', 'save_name'}
            if not non_interactive_keys.intersection(params):
                raise FeatureUnavailable('The engine Bandai flow is still interactive; the GUI refuses to call input().')
            return self._filtered_call(method, region=payload.get('region', 'gb'), platform=payload.get('platform', 'android'), code=payload.get('code'), save_name=payload.get('save_name'), confirm_import=True, non_interactive=True, interactive=False)
        if action == 'link_bandai':
            method = self._require_method('link_bandai_account')
            return self._filtered_call(method, code=payload.get('code'), non_interactive=True)
        if action == 'account_summary':
            method = getattr(farm, 'account_summary', None)
            if not callable(method):
                method = getattr(farm, 'get_account_summary', None)
            if callable(method):
                return self._filtered_call(method, refresh=payload.get('refresh', True))
            return self._fallback_account_summary()
        if action == 'run_story':
            return self._farm_result_with_diagnostics(farm.run_all_quests(bool(payload.get('hard', False)), part_filter=payload.get('part_filter')))
        if action == 'run_events':
            return self._farm_result_with_diagnostics(farm.run_all_events(False, bool(payload.get('hard', False))))
        if action == 'run_all_farm':
            method = getattr(farm, 'run_all_farm', None)
            if callable(method):
                return self._farm_result_with_diagnostics(method())
            jobs = [('story_normal', (lambda: farm.run_all_quests(False))), ('story_hard', (lambda: farm.run_all_quests(True))), ('events_normal', (lambda: farm.run_all_events(False, False))), ('events_hard', (lambda: farm.run_all_events(False, True)))]
            results, first_error = {}, None
            for name, callback in jobs:
                if self._cancel_event.is_set():
                    break
                results[name] = callback() is not False
                if not results[name]:
                    if first_error is None:
                        detail = getattr(farm, 'last_stage_error', None)
                        first_error = dict(detail) if isinstance(detail, dict) and detail else {'phase': name, 'message': f"{name}: farm failed."}
                    if name == 'story_normal':
                        break
                continue
            stopped = self._cancel_event.is_set()
            success = ((not stopped) and all(results.values()))
            result = {'success': success, 'failed': ((not stopped) and (not success)), 'stopped': stopped, 'results': results, 'skipped': [name for name, _callback in jobs if name not in results]}
            if result['failed'] and first_error:
                result['error'] = first_error
            return self._farm_result_with_diagnostics(result)
        if action == 'run_stage_repeated':
            method = getattr(farm, 'run_stage_repeated', None)
            if callable(method):
                return self._farm_result_with_diagnostics(self._filtered_call(method, stage_id=int(payload['stage_id']), difficulty=payload.get('difficulty', 'NORMAL'), count=int(payload.get('count', 1))))
            return self._farm_result_with_diagnostics(self._fallback_stage_repeated(payload))
        if action == 'accept_all_missions':
            return farm.accept_all_missions()
        if action == 'accept_all_gifts':
            return farm.accept_all_gifts()
        if action == 'run_boss_rush':
            return self._farm_result_with_diagnostics(self._require_method('run_boss_rush')(max_layers=max(1, min(1000, int(payload.get('max_layers', 100))))))
        if action == 'run_raid_auto':
            return self._farm_result_with_diagnostics(self._require_method('run_raid_auto')(
                partner_save=payload.get('partner_save') or None,
                max_battles=max(1, min(200, int(payload.get('max_battles', 20)))),
                auto_exchange_cc=bool(payload.get('auto_exchange_cc', True)),
            ))
        if action == 'run_coop_auto':
            return self._farm_result_with_diagnostics(self._require_method('run_coop_auto')(
                partner_save=payload.get('partner_save') or None,
                runs_per_stage=max(1, min(20, int(payload.get('runs_per_stage', 1)))),
                auto_exchange_cc=bool(payload.get('auto_exchange_cc', True)),
            ))
        if action == 'run_daily_spin':
            return self._farm_result_with_diagnostics(self._require_method('run_daily_spin_wheel')(max_spins=max(1, min(50, int(payload.get('max_spins', 10))))))
        if action == 'run_auto_missions':
            return self._farm_result_with_diagnostics(self._require_method('run_auto_missions')(max_battles=max(1, min(10000, int(payload.get('max_battles', 500))))))
        if action == 'automissions':
            return self._filtered_call(self._require_method('run_automissions'), stage_id=int(payload['stage_id']), difficulty=payload.get('difficulty', 'NORMAL'), count=int(payload.get('count', 1)), claim_every=int(payload.get('claim_every', 25)))
        if action == 'list_event_catalog':
            return self._require_method('list_event_catalog')()
        if action == 'list_teams':
            method = getattr(farm, 'get_team_summary', None)
            if callable(method):
                return method()
            return farm.teams()
        if action == 'list_roster':
            self.log_message.emit('info', 'Reading the DB Legends box (4144 pages, no blocking downloads)...')
            result = self._filtered_call(self._require_method('get_owned_roster'), download_images=False)
            count = result.get('count', 0) if isinstance(result, dict) else len((result or []))
            self.log_message.emit('success', f"Box loaded: {count} card(s).")
            characters = result.get('characters', []) if isinstance(result, dict) else (result or [])
            if characters:
                self._queue_roster_artwork(characters)
            return result
        if action == 'build_team':
            return farm.build_team(int(payload.get('party_id', 0)), str(payload.get('party_name', 'DBL')), [int(value) for value in payload.get('character_ids', [])])
        if action == 'auto_build_team':
            method = self._require_method('auto_build_team')
            return self._filtered_call(method, party_id=int(payload.get('party_id', 0)), party_name=str(payload.get('party_name', 'DBL Auto')))
        if action == 'autotraining':
            return self._require_method('run_autotraining')()
        if action == 'list_summon_portals':
            return self._require_method('list_summon_portals')()
        if action == 'execute_summons':
            if not payload.get('confirmed'):
                raise PermissionError('Confirmation is required before any summon.')
            return self._filtered_call(self._require_method('execute_summons'), gasha_id=int(payload['gasha_id']), count=int(payload.get('count', 1)), confirmed=True, confirmed_cost=payload.get('confirmed_cost'), confirmed_step=payload.get('confirmed_step'))
        if action == 'get_settings':
            from utils import funcs
            settings = funcs.get_settings()
            self._gui_language = settings.get('gui_language', self._gui_language)
            return settings
        if action == 'save_settings':
            self._gui_language = payload.get('settings', {}).get('gui_language', self._gui_language)
            method = getattr(farm, 'update_gui_settings', None)
            if callable(method):
                return method(**payload.get('settings', {}))
            from utils import funcs
            settings = funcs.get_settings()
            settings.update(payload.get('settings', {}))
            return {'saved': bool(funcs.save_settings(settings)), 'settings': settings}
        raise ValueError(f"Unknown GUI action: {action}")

    def _fallback_account_summary(self):
        import config
        from utils import crypto
        farm = self._farm
        home = farm.GetHomeInfoRequest()
        items = {}
        try:
            response = farm.GetUserItemAndPointProtoRequest(1)
            items = crypto.unserialize_user_item_and_point(response.get('_items', []))
        except Exception:
            pass
        user = home.get('_userStatus', {}) if isinstance(home, dict) else {}
        stamina = home.get('_staminaInfo', {}) if isinstance(home, dict) else {}
        return {'loaded': bool(getattr(config, 'loaded', False)), 'rank': user.get('_zlv'), 'player_name': (user.get('_playerName') or farm.ecd.get('playerName_', 'PLAYER')), 'player_id': (user.get('_playerId') or farm.ecd.get('playerId_') or farm.ecd.get('uid_')), 'cc': (items.get('_stones', {}).get('_freeStone', 0)) + (items.get('_stones', {}).get('_paidStone', 0)), 'zeni': items.get('_zeni', 0), 'energy': stamina.get('_currentSubtank', 0), 'stamina': stamina.get('_currentStamina', 0), 'stamina_max': stamina.get('_maxStamina', 10), 'region': getattr(config, 'region', ''), 'platform': getattr(config, 'acc_os', '')}

    def _load_ecd_file(self, payload):
        """Read an arbitrary ECD without copying, replacing or saving its source."""
        import config
        from api import api
        if self._cancel_event.is_set():
            return {'cancelled': True}
        path = Path(str((payload.get('path') or '')))
        if (not str((payload.get('path') or '')).strip() or not path.is_file()):
            raise ValueError('The selected ECD file was not found.')
        if not (0 < path.stat().st_size <= 1048576):
            raise ValueError('ECD file is empty or too large (max 1 MB).')
        try:
            ecd = api.get_ecd_(str(path))
            valid = (isinstance(ecd, dict) and all(((isinstance(ecd.get(key), str) and ecd[key].strip()) for key in ('guid_', 'key_', 'region_', 'loginLanguage_'))) and int(ecd.get('uid_', -1)) >= 0)
        except Exception:
            valid = False
        if not valid:
            raise ValueError('Invalid ECD file or unsupported format.') from None
        region = str((payload.get('region') or 'gb')).lower()
        platform = str((payload.get('platform') or 'android')).lower()
        if region not in config.regions or platform not in config.plats:
            raise ValueError('Choose a valid region and platform for the ECD file.')
        detected_region = 'jp' if ecd['region_'].upper() == 'JP' else 'gb'
        if region != detected_region:
            raise ValueError('The selected region does not match the ECD file (GB/JP).')
        if self._cancel_event.is_set():
            return {'cancelled': True}
        farm = self._farm
        config.loaded = False
        config.region, config.acc_os = region, platform
        farm.ecd = dict(ecd)
        farm._story_party_cache = None
        farm._owned_roster_gui_cache = None
        farm._auto_team_cache = None
        self.backend_event.emit({'type': 'account_summary', 'account': {'loaded': False}})
        self.log_message.emit('info', 'ECD read. Connecting to DB Legends…')
        try:
            config.loaded = True
            connected = farm.try_login(False)
        except Exception:
            config.loaded = False
            raise RuntimeError('DB Legends connection with this ECD file failed.') from None
        if self._cancel_event.is_set():
            config.loaded = False
            self.backend_event.emit({'type': 'account_summary', 'account': {'loaded': False}})
            return {'cancelled': True}
        config.loaded = bool(connected)
        if not connected:
            raise RuntimeError('ECD connection refused. Check the region, platform and file validity.')
        try:
            summary = self._dispatch('account_summary', {})
        except Exception as exc:
            if not config.loaded:
                raise RuntimeError('ECD connection lost while validating the account information.') from None
            self.log_message.emit('warning', f"ECD account info temporarily unavailable ({type(exc).__name__}); you can retry.")
            summary = {'loaded': True, 'refresh_confirmed': False, 'name': str((ecd.get('playerName_') or 'PLAYER')), 'player_name': str((ecd.get('playerName_') or 'PLAYER')), 'player_id': str((ecd.get('playerId_') or ecd.get('uid_') or '')), 'rank': None, 'cc': None, 'zeni': None, 'energy': None, 'stamina': None, 'stamina_max': None, 'region': config.region, 'platform': config.acc_os}
        self.backend_event.emit({'type': 'account_loaded', 'account': summary})
        return True

    def _fallback_stage_repeated(self, payload):
        farm = self._farm
        stage_id = int(payload['stage_id'])
        difficulty = farm._normalize_difficulty(payload.get('difficulty', 'NORMAL'))
        count = max(1, int(payload.get('count', 1)))
        story = farm.getStory(stage_id)
        if not story:
            raise ValueError(f"Stage {stage_id} was not found.")
        condition = farm.handle_condition(story)
        if condition is None or condition is False:
            raise RuntimeError('The sortie conditions for this stage are not met.')
        leader = condition if isinstance(condition, int) and not isinstance(condition, bool) else farm.get_leader()
        if leader is None:
            raise RuntimeError('No usable leader.')
        cleared = 0
        for _ in range(count):
            if self._cancel_event.is_set():
                break
            if not farm.run_stage(stage_id, difficulty, leader, 0):
                break
            cleared += 1
        return {'cleared': cleared, 'requested': count}

