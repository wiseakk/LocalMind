"""Bounded in-process request idempotency; workers outlive HTTP disconnects.

Results are replayable for five minutes after completion and never evicted
while executing. Expired IDs stay reserved for the lifetime of the store. A
browser must not automatically retry a request after restarting the server.
"""
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Lock, Condition, Event
import sqlite3
import time
import uuid
from weakref import finalize
from .generation import cancellation, turn_deadline


class RequestConflict(Exception):
    pass


class RequestBusy(Exception):
    pass


@dataclass
class RequestEntry:
    fingerprint: str
    initial: Future = field(default_factory=Future)
    final: Future = field(default_factory=Future)
    finished: float | None = None
    deltas: list[str] = field(default_factory=list)
    delta_chars: int = 0
    changed: Condition = field(default_factory=Condition)
    cancelled: Event = field(default_factory=Event)
    committing: bool = False  # Guarded by RequestStore._lock, like finished.

    def publish(self, delta):
        with self.changed:
            if self.cancelled.is_set():
                raise ValueError('Generation cancelled')
            if not isinstance(delta, str) or not delta or self.delta_chars + len(delta) > 8192:
                return
            self.deltas.append(delta)
            self.delta_chars += len(delta)
            self.changed.notify_all()

    def read_deltas(self, offset):
        with self.changed:
            if len(self.deltas) == offset and not self.final.done():
                self.changed.wait(timeout=1)
            return self.deltas[offset:], self.final.done()

    def __post_init__(self):
        # An HTTP task may cancel an asyncio wrapper when its client leaves.
        # These results belong to the execution, not that connection: marking
        # them running prevents cancellation from destroying later replays.
        self.initial.set_running_or_notify_cancel()
        self.final.set_running_or_notify_cancel()


class RequestStore:
    def __init__(self, capacity=128, workers=4, ttl=300):
        if capacity < 1 or workers < 1 or ttl <= 0:
            raise ValueError('Request store limits must be positive')
        self.capacity, self.workers, self.ttl = capacity, workers, ttl
        self._entries: dict[str, RequestEntry] = {}
        # Keep only IDs (not their payloads) in a private temporary SQLite index.
        # It belongs to this store, not to an executor/ASGI lifespan.
        self._retired: sqlite3.Connection | None = None
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='localmind-chat')
        self._closing = False

    def _retire_expired(self, now):
        # Caller holds _lock for storage operations and admission.
        expired = [key for key, entry in self._entries.items()
                   if entry.finished is not None and now - entry.finished >= self.ttl]
        if not expired:
            return
        if self._retired is None:
            # Empty filename requests SQLite's own private, auto-deleted temp
            # database. This avoids named temp file locking issues on Windows.
            db = sqlite3.connect('', check_same_thread=False)
            try:
                db.execute('PRAGMA temp_store=FILE')
                db.execute('PRAGMA cache_size=-256')
                db.execute('CREATE TABLE retired (id TEXT PRIMARY KEY) WITHOUT ROWID')
            except BaseException:
                db.close()
                raise
            self._retired = db
            finalize(self, db.close)
        with self._retired:
            self._retired.executemany('INSERT OR IGNORE INTO retired VALUES (?)', ((key,) for key in expired))
        # Commit before releasing any in-memory identities: if storage fails,
        # later calls can retry retirement without ever re-executing an old ID.
        for key in expired:
            del self._entries[key]

    def begin(self, request_id: str | None, fingerprint: str, prepare, complete, *, admit=None) -> RequestEntry:
        key = request_id or uuid.uuid4().hex
        with self._lock:
            if self._closing:
                raise RequestBusy('LocalMind завершает работу. Новый запрос недоступен.')
            now = time.monotonic()
            entry = self._entries.get(key)
            if entry is not None and (entry.finished is None or now - entry.finished < self.ttl):
                if entry.fingerprint != fingerprint:
                    raise RequestConflict('Этот идентификатор уже использован для другого запроса.')
                return entry
            try:
                self._retire_expired(now)
                retired = self._retired is not None and self._retired.execute(
                    'SELECT 1 FROM retired WHERE id = ?', (key,)).fetchone() is not None
            except sqlite3.Error as exc:
                raise RequestBusy('Журнал идентификаторов временно недоступен. Новый запрос не запущен.') from exc
            if retired:
                raise RequestConflict('Срок запроса истёк. Проверь результат вручную и отправь новый запрос с новым ID.')
            if len(self._entries) >= self.capacity:
                # Never evict an unexpired ID: a delayed retry must not execute twice.
                raise RequestBusy('Кэш запросов заполнен. Подожди несколько минут.')
            if sum(v.finished is None for v in self._entries.values()) >= self.workers:
                raise RequestBusy('Все обработчики заняты. Подожди завершения ответа.')
            if admit is not None:
                admit()  # Rejected busy requests never reserve their retry ID.
            entry = self._entries[key] = RequestEntry(fingerprint)
            self._pool.submit(self._run, entry, prepare, complete)
            return entry

    def _run(self, entry, prepare, complete):
        prepared, final = None, None
        token = cancellation.set(entry.cancelled)
        deadline_token = turn_deadline.set(time.monotonic() + 90)
        try:
            if entry.cancelled.is_set():
                raise ValueError('Generation cancelled')
            prepared = prepare()
            prepared.on_delta = entry.publish
            entry.initial.set_result(prepared.initial)
            try:
                # Shutdown may arrive during prepare, after trusted actions.
                # Preserve those results without entering another model/tool step.
                final = dict(prepared.initial) if entry.cancelled.is_set() else complete(prepared)
            except Exception:
                # Generation is downstream of execution. Even an unexpected
                # composer defect must not erase the already trusted outcome
                # or invite the caller to execute again to obtain a response.
                final = dict(prepared.initial)
                final['commentary_error'] = 'Не удалось сформировать комментарий. Результат проверки сохранён.'
                if not final.get('action_results') and final.get('engine') == 'pending':
                    final.update(answer='Не удалось сформировать ответ локальной модели.', engine='offline-error')
            # Cancellation and the handoff to persistence have one arbiter.
            # Do not keep the lock during disk writes or Future callbacks.
            with self._lock:
                entry.committing = True
                cancelled = entry.cancelled.is_set()
            if cancelled:
                final['cancelled'] = True
                if not final.get('action_results'):
                    final.update(answer='Ответ прерван.', engine='cancelled')
            if 'display_text' in prepared.initial:
                from .results import output_channels
                speech = final.get('speech_text')
                if not final.get('action_results') and final.get('engine') in ('offline-error', 'cancelled'):
                    speech = final['answer']
                final.update(output_channels(final['answer'], final.get('action_results', []), speech))
            # A successful response means the turn is durably committed. Hold
            # the conversation lock until this finishes; replays use this same
            # Future even when the HTTP connection has already gone away.
            if getattr(prepared, 'finish_turn', None):
                finish = prepared.finish_turn
                prepared.finish_turn = None
                finish(final)
            entry.final.set_result(final)
        except Exception as exc:
            with self._lock:
                entry.committing = True
            if not entry.initial.done():
                entry.initial.set_exception(exc)
            entry.final.set_exception(exc)
        finally:
            try:
                if prepared is not None and getattr(prepared, 'finish_turn', None):
                    prepared.finish_turn(final)
            finally:
                cancellation.reset(token)
                turn_deadline.reset(deadline_token)
                with entry.changed:
                    entry.changed.notify_all()
                with self._lock:
                    entry.finished = time.monotonic()

    def cancel(self, request_id):
        with self._lock:
            entry = self._entries.get(request_id)
            if entry is None or entry.committing or entry.finished is not None:
                return False
            entry.cancelled.set()
            return True

    def running(self):
        with self._lock:
            # finish_turn can persist settings/audit after final.set_result.
            return any(entry.finished is None for entry in self._entries.values())

    def close(self):
        self.cancel_all()
        self._pool.shutdown(wait=True)

    def cancel_all(self):
        """Close admission before signalling active turns and downstream tools."""
        with self._lock:
            self._closing = True
            for entry in self._entries.values():
                if not entry.committing and entry.finished is None:
                    entry.cancelled.set()
                    with entry.changed:
                        entry.changed.notify_all()

    def reopen(self):
        """A new ASGI lifespan may reuse this module, never the old executor."""
        with self._lock:
            if any(entry.finished is None for entry in self._entries.values()):
                raise RequestBusy('Предыдущий запрос ещё завершает работу.')
            if self._closing:
                self._pool = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix='localmind-chat')
                self._closing = False
