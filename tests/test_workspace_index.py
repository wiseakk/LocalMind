from pathlib import Path
import os
import sys
import tempfile

import pytest

from localmind.workspace_index import IndexJob, build, query, source
from localmind.workspaces import WorkspaceError, Workspaces

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='POSIX workspace index')


@pytest.fixture
def project():
    with tempfile.TemporaryDirectory(prefix='lm-workspace-test.') as temporary:
        base = Path(temporary)
        root = base / 'project'
        root.mkdir()
        manager = Workspaces(base / 'private')
        key = manager.grant(root)
        yield manager, key, root


def index(manager, key):
    job = IndexJob()
    build(manager, key, job)
    assert job.status == 'ready', job.error
    return job


def test_incremental_deletion_and_stale_source(project):
    manager, key, root = project
    file = root / 'app.py'
    file.write_text('def launch_application():\n    return "fixture"\n')
    other = root / 'README.md'
    other.write_text('Fixture docs')
    assert index(manager, key).changed == 2
    old = query(manager, key, 'launch_application')['hits'][0]
    assert (old['path'], old['first'], old['last']) == ('app.py', 1, 2)
    assert index(manager, key).changed == 0
    file.write_text('def restart_application():\n    return "changed"\n')
    with pytest.raises(WorkspaceError):
        source(manager, key, old['id'])
    other.unlink()
    assert index(manager, key).changed == 1
    assert query(manager, key, 'restart_application')['hits'][0]['path'] == 'app.py'
    assert not query(manager, key, 'fixture')['hits']


def test_excludes_links_and_sensitive_material(project):
    manager, key, root = project
    outside = root.parent / 'outside.py'
    outside.write_text('UNAPPROVED_KEYWORD')
    (root / 'symlink.py').symlink_to(outside)
    os.link(outside, root / 'hardlink.py')
    (root / '.env').write_text('UNAPPROVED_KEYWORD')
    (root / 'app.py').write_text('password = "very-long-password"\nUNAPPROVED_KEYWORD')
    (root / 'safe.ts').write_text('export function run() { return 1 }')
    index(manager, key)
    assert not query(manager, key, 'UNAPPROVED_KEYWORD')['hits']
    assert query(manager, key, 'run')['hits'][0]['path'] == 'safe.ts'


def test_revoke_removes_access_and_index(project):
    manager, key, root = project
    (root / 'README.md').write_text('workspace')
    index(manager, key)
    assert manager.index_path(key).exists()
    manager.revoke(key)
    assert not manager.index_path(key).exists()
    with pytest.raises(WorkspaceError):
        query(manager, key)
    assert manager.list()[0]['status'] == 'revoked'


def test_cancel_preserves_previous_index(project):
    manager, key, root = project
    (root / 'README.md').write_text('stable fixture')
    index(manager, key)
    job = IndexJob()
    job.cancel.set()
    build(manager, key, job)
    assert job.status == 'cancelled'
    assert query(manager, key, 'fixture')['hits']


def test_model_citations_are_verified(project):
    from localmind.workspace_answers import answer
    manager, key, root = project
    (root / 'app.py').write_text('def launch_application():\n    return 7\n')
    index(manager, key)

    def infer(messages, tools, **kwargs):
        assert not tools and 'def launch_application' in messages[-1]['content']
        return {'content':'{"claims":[{"text":"Функция возвращает семь.","refs":["1"]}]}'}

    text, citations, _ = answer(manager, key, 'launch_application', infer)
    assert '[1]' in text and citations[0]['first'] == 1
    with pytest.raises(WorkspaceError):
        answer(manager, key, 'launch_application',
               lambda *args, **kwargs: {'content':'{"claims":[{"text":"Придуманное","refs":["99"]}]}'})


def test_workspace_turn_context_cannot_cross_revocation(project, monkeypatch):
    from fastapi.testclient import TestClient
    from localmind import agent, server, workspaces
    from localmind.conversations import ConversationStore
    from localmind.requests import RequestStore

    manager, key, root = project
    (root / 'app.py').write_text('def launch_application():\n    return 7\n')
    index(manager, key)
    monkeypatch.setattr(workspaces, 'manager', manager)
    conversations, requests = ConversationStore(path=root.parent / 'chat.sqlite'), RequestStore()
    monkeypatch.setattr(server, 'conversations', conversations)
    monkeypatch.setattr(server, 'store', requests)
    calls = []
    def infer(messages, tools, **kwargs):
        assert not tools
        calls.append(messages[-1]['content'])
        return {'content': '{"claims":[{"text":"Возвращает семь.","refs":["1"]}]}'}
    monkeypatch.setattr(agent, 'ollama_chat', infer)
    try:
        with TestClient(server.app, base_url='http://127.0.0.1', client=('127.0.0.1', 321)) as client:
            chat = {'conversation_id': conversations.create(), 'workspace_id': key}
            first = {**chat, 'text': 'Найди функцию launch_application', 'request_id': 'work-test-1'}
            initial = client.post('/api/chat', json=first)
            assert initial.status_code == 200, initial.text
            assert initial.json()['workspace_sources'][0]['path'] == 'app.py'
            second = client.post('/api/chat', json={**chat, 'text': 'А где она вызывается?'})
            assert second.json()['workspace_sources'][0]['path'] == 'app.py'
            assert 'launch_application' in calls[-1]
            assert client.post('/api/chat', json={**chat, 'text': 'Открой этот файл'}).json()['workspace_open']
            assert not conversations.read(chat['conversation_id'])['messages']
            manager.revoke(key)
            assert client.post('/api/chat', json=first).status_code == 409
    finally:
        requests.close()
