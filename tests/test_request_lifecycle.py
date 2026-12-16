"""Lifecycle regressions exercised with local, side-effect-free turns."""
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest

from localmind import requests
from localmind.requests import RequestBusy, RequestConflict, RequestStore


def prepared(finish=None):
    return SimpleNamespace(initial={'answer': 'pending'}, finish_turn=finish)


def test_cancellation_during_persistence_is_too_late():
    store = RequestStore(workers=1)
    writing, release = Event(), Event()
    saved = []

    def persist(final):
        writing.set()
        assert release.wait(5)
        saved.append(final.copy())

    try:
        entry = store.begin('current', 'fingerprint', lambda: prepared(persist),
                            lambda _: {'answer': 'done'})
        assert writing.wait(5)
        assert not store.cancel('current')
        store.cancel_all()
        assert not entry.cancelled.is_set()
        assert store.running()
        release.set()
        assert entry.final.result(5) == {'answer': 'done'}
        assert saved == [{'answer': 'done'}]
    finally:
        release.set()
        store.close()


def test_cancellation_before_persistence_is_saved_and_replayed():
    store = RequestStore(workers=1)
    completing, release = Event(), Event()
    saved = []

    def complete(_):
        completing.set()
        assert release.wait(5)
        return {'answer': 'done'}

    try:
        entry = store.begin('current', 'fingerprint', lambda: prepared(saved.append), complete)
        assert completing.wait(5)
        assert store.cancel('current')
        release.set()
        result = entry.final.result(5)
        assert result['cancelled'] is True and result['engine'] == 'cancelled'
        assert saved == [result]
        assert store.begin('current', 'fingerprint', prepared, complete) is entry
        assert store.begin('current', 'fingerprint', prepared, complete).final.result(5) == result
    finally:
        release.set()
        store.close()


def test_expired_ids_remain_reserved_without_limiting_new_turns(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(requests, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    store = RequestStore(capacity=128, workers=1, ttl=1)
    completed = 0

    def complete(_):
        nonlocal completed
        completed += 1
        return {'answer': 'done'}

    try:
        for i in range(8193):
            assert store.begin(f'turn-{i}', 'fingerprint', prepared, complete).final.result(5) == {'answer': 'done'}
            # A single-worker queue puts this barrier after the finished timestamp.
            store._pool.submit(lambda: None).result(5)
            if i % 128 == 127:
                clock.now += 2
        store.close()
        store.reopen()
        clock.now += 2

        for expired_id in ('turn-0', 'turn-8192'):
            with pytest.raises(RequestConflict):
                store.begin(expired_id, 'fingerprint', prepared, complete)
        assert completed == 8193

        fresh = store.begin('fresh', 'fingerprint', prepared, complete)
        assert fresh.final.result(5) == {'answer': 'done'}
        assert store.begin('fresh', 'fingerprint', prepared, complete) is fresh
        assert completed == 8194
    finally:
        store.close()


def test_retirement_storage_failure_keeps_ids_reserved(monkeypatch):
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(requests, 'time', SimpleNamespace(monotonic=lambda: clock.now))
    store = RequestStore(workers=1, ttl=1)
    completed = []

    def complete(_):
        completed.append('done')
        return {'answer': 'done'}

    def unavailable(*args, **kwargs):
        raise sqlite3.OperationalError('temporary storage unavailable')

    try:
        assert store.begin('old', 'fingerprint', prepared, complete).final.result(5) == {'answer': 'done'}
        store._pool.submit(lambda: None).result(5)
        clock.now += 2
        with monkeypatch.context() as patch:
            patch.setattr(requests.sqlite3, 'connect', unavailable)
            for key in ('fresh', 'old'):
                with pytest.raises(RequestBusy):
                    store.begin(key, 'fingerprint', prepared, complete)
            assert completed == ['done']
        with pytest.raises(RequestConflict):
            store.begin('old', 'fingerprint', prepared, complete)
        assert store.begin('fresh', 'fingerprint', prepared, complete).final.result(5) == {'answer': 'done'}
        assert completed == ['done', 'done']
    finally:
        store.close()


def test_cancellation_after_publishing_failure_is_too_late():
    store = RequestStore(workers=1)
    preparing, release = Event(), Event()
    cancellation = []

    def fail():
        preparing.set()
        assert release.wait(5)
        raise ValueError('prepare failed')

    try:
        entry = store.begin('failed', 'fingerprint', fail, lambda _: None)
        assert preparing.wait(5)
        entry.initial.add_done_callback(lambda _: cancellation.append(store.cancel('failed')))
        release.set()
        with pytest.raises(ValueError, match='prepare failed'):
            entry.final.result(5)
        assert cancellation == [False]
    finally:
        release.set()
        store.close()
