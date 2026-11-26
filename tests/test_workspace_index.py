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
            (root / 'app.py').write_text('def launch_application(): return 8')
            stale = client.post('/api/chat', json=first)
            assert stale.status_code == 409 and 'изменился' in stale.json()['detail']
            manager.revoke(key)
            assert client.post('/api/chat', json=first).status_code == 409
    finally:
        requests.close()


@pytest.mark.parametrize('name,body', [
    ('one.py', 'def unique_fixture(): pass'), ('two.js', 'function unique_fixture() {}'),
    ('three.ts', 'export function unique_fixture() {}'), ('four.c', 'int unique_fixture() { return 0; }'),
    ('five.cpp', 'int unique_fixture() { return 0; }'), ('six.cs', 'public int unique_fixture() { return 0; }'),
    ('seven.rs', 'pub fn unique_fixture() {}'), ('eight.md', 'unique_fixture'), ('nine.txt', 'unique_fixture'),
    ('ten.json', '{"value":"unique_fixture"}'), ('eleven.yaml', 'value: unique_fixture'),
    ('twelve.toml', 'value = "unique_fixture"'),
])
def test_supported_source_is_searchable(project, name, body):
    manager, key, root = project
    (root / name).write_text(body)
    index(manager, key)
    hit = query(manager, key, 'unique_fixture')['hits'][0]
    assert hit['path'] == name and hit['first'] == 1


@pytest.mark.parametrize('relative', [
    '.git/log.txt', '.venv/lib.py', 'node_modules/pkg.js', 'target/lib.rs',
    '__pycache__/out.txt', 'secret.txt', 'credentials/config.yaml', '.env',
    '.ssh/key.txt', 'private/notes.md', 'build/out.c', 'blob.exe',
    'access_token.txt', '.config/user.json', 'dist/asset.ts', 'id_ed25519.txt',
])
def test_exclusion_categories(project, relative):
    manager, key, root = project
    forbidden = root / relative
    forbidden.parent.mkdir(parents=True, exist_ok=True)
    forbidden.write_text('forbidden_workspace_marker')
    index(manager, key)
    assert not query(manager, key, 'forbidden_workspace_marker')['hits']


def test_revoking_one_project_does_not_touch_another(project):
    manager, key, root = project
    (root / 'core.py').write_text('FIRST_PROJECT')
    other = root.parent / 'other'
    other.mkdir()
    (other / 'core.py').write_text('SECOND_PROJECT')
    other_id = manager.grant(other)
    index(manager, key)
    index(manager, other_id)
    assert not query(manager, other_id, 'FIRST_PROJECT')['hits']
    manager.revoke(key, delete=True)
    assert query(manager, other_id, 'SECOND_PROJECT')['hits']


def test_replaced_root_rejected(project):
    manager, key, root = project
    (root / 'core.py').write_text('old project')
    index(manager, key)
    root.rename(root.with_name('renamed'))
    root.mkdir()
    with pytest.raises(WorkspaceError, match='заменена'):
        query(manager, key, 'old')


def test_multi_file_context_and_no_lexical_match(project):
    from localmind.workspace_answers import evidence
    manager, key, root = project
    (root / 'ui.ts').write_text('function sendCommand() { return dispatch_message(); }')
    (root / 'controller.py').write_text('def dispatch_message():\n    return "verified"')
    (root / 'README.md').write_text('Workspace integration fixture')
    index(manager, key)
    hits = evidence(manager, key, 'dispatch_message')['hits']
    assert {h['path'] for h in hits} >= {'controller.py', 'ui.ts'}
    assert evidence(manager, key, 'fictional_missing_identifier')['hits'] == []


def test_visual_keys_are_search_terms_only():
    from localmind.workspace_answers import visual_clues
    def infer(messages, tools, **kwargs):
        assert not tools and messages[-1]['images'] == ['synthetic']
        return {'content':'{"terms":["app.py","ZeroDivisionError","../../etc/passwd","open Steam"]}'}
    assert visual_clues(['synthetic'], infer) == 'app.py ZeroDivisionError'


def test_revoke_while_model_is_working_discards_claim(project):
    from localmind.workspace_answers import answer
    manager, key, root = project
    (root / 'app.py').write_text('def example_anchor(): pass')
    index(manager, key)
    def infer(*args, **kwargs):
        manager.revoke(key)
        return {'content':'{"claims":[{"text":"Приватный ответ.","refs":["1"]}]}'}
    with pytest.raises(WorkspaceError, match='отозван'):
        answer(manager, key, 'example_anchor', infer)


def test_selected_replacement_requires_new_grant_identity(project):
    manager, key, root = project
    (root / 'old.md').write_text('old reference')
    index(manager, key)
    root.rename(root.with_name('previous'))
    root.mkdir()
    new_id = manager.grant(root)
    assert new_id != key and not manager.index_path(key).exists()
    with pytest.raises(WorkspaceError):
        manager.granted(key)


def test_pdf_indexes_extracted_lines(project):
    from test_smart_search import write_pdf
    manager, key, root = project
    write_pdf(root / 'design.pdf', 'ProjectBudgetUnique evidence')
    index(manager, key)
    hit = query(manager, key, 'ProjectBudgetUnique')['hits'][0]
    assert hit['path'] == 'design.pdf'
    assert hit['first'] >= 1 and 'ProjectBudgetUnique' in hit['body']


def test_cancel_during_model_answer_withholds_workspace_content(project):
    from threading import Event
    from localmind.generation import cancellation
    from localmind.workspace_answers import answer

    manager, key, root = project
    (root / 'app.py').write_text('def cancellable_marker(): pass')
    index(manager, key)
    event = Event()
    token = cancellation.set(event)
    try:
        def infer(*args, **kwargs):
            event.set()
            return {'content':'{"claims":[{"text":"Секретный ответ.","refs":["1"]}]}'}
        with pytest.raises(ValueError, match='cancelled'):
            answer(manager, key, 'cancellable_marker', infer)
    finally:
        cancellation.reset(token)

def test_textual_usage_keeps_exact_lines_and_omits_definition(project):
    from localmind.workspace_index import symbol_calls
    manager, key, root = project
    (root / 'core.py').write_text('def launch_application(): pass\n')
    (root / 'server.py').write_text('from core import launch_application\n# launch_application()\nlaunch_application()\n')
    (root / 'ui.ts').write_text('launch_application();\n')
    index(manager, key)
    anchor = query(manager,key,'launch_application')['hits'][0]['id']
    hits = symbol_calls(manager,key,anchor)
    assert {(hit['path'],hit['first']) for hit in hits} == {('server.py',3),('ui.ts',1)}
