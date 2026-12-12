import sys
import time

import pytest

from localmind.agent import prepare_reply
from localmind.attachments import ImageAttachment
from localmind.conversations import Conversation, ConversationStore
from localmind.vision import CaptureError, consume_snapshot


@pytest.mark.skipif(sys.platform != 'linux', reason='Hyprland portal consumes files via Linux dir_fd and UID')
def test_screen_file_consumed(tmp_path):
    screen = tmp_path / 'xdph_screenshot_abc.png'
    screen.write_bytes(b'fixture')
    assert consume_snapshot(screen.as_uri(), tmp_path, time.time()) == b'fixture'
    assert not screen.exists()


def test_foreign_screen_path_untouched(tmp_path):
    other = tmp_path / 'personal.png'
    other.write_bytes(b'untouched')
    with pytest.raises(CaptureError):
        consume_snapshot(other.as_uri(), tmp_path, time.time())
    assert other.read_bytes() == b'untouched'


def test_screen_source_and_answer_are_not_durable(tmp_path):
    store = ConversationStore(path=tmp_path / 'test.sqlite')
    key = store.create()
    conversation = store.acquire(key)
    conversation.attachments['screen'] = ImageAttachment('screen', 'screen.png', 5, 'secret-pixels', 20, 20, True)
    conversation.context['attachment_ids'] = ['screen']
    conversation.remember('private question', {'answer': 'private response'}, private=True)
    assert conversation.screen_history[-1]['content'] == 'private response'
    store.release(conversation)
    restarted = ConversationStore(path=tmp_path / 'test.sqlite')
    state = restarted.read(key)
    assert not state['messages'] and not state['context']['attachment_ids']
    fresh = restarted.acquire(key)
    assert not fresh.attachments and not fresh.screen_history
    restarted.release(fresh)


def test_image_turn_cannot_plan_os_actions(monkeypatch):
    from localmind import agent

    def fail(*args, **kwargs):
        pytest.fail('Image turn must not reach action planner or registry')

    monkeypatch.setattr(agent.registry, 'execute', fail)
    monkeypatch.setattr('localmind.llm_planner.prepare', fail)
    response = prepare_reply('Открой Steam', actions_authorized=True, llm_first=True,
                             conversation=Conversation('vision', 0),
                             document_facts=[{'kind': 'image', 'images': ['encoded']}])
    assert response.dialogue and not response.initial['action_results']


def test_spoken_request_only_offers_explicit_capture(monkeypatch):
    monkeypatch.setattr('localmind.vision.capture', lambda: pytest.fail('Capture requires user click'))
    result = prepare_reply('Посмотри на экран', actions_authorized=True, llm_first=True,
                           conversation=Conversation('vision', 0))
    assert result.initial['engine'] == 'screen-consent-required'
    assert not result.initial['action_results']


def test_vision_reports_oom_without_returning_raw_diagnostics():
    import httpx
    from localmind.agent import VisionUnavailable, _check_ollama_response

    response = httpx.Response(500, text='cuda failed to allocate at internal-path', request=httpx.Request('POST', 'http://localhost'))
    with pytest.raises(VisionUnavailable, match='меньшую область') as error:
        _check_ollama_response(response, True)
    assert 'internal-path' not in str(error.value)


@pytest.mark.parametrize('prompt', [
    'Посмотри на эту ошибку', 'Что у меня не так в терминале?',
    'Посмотри на экран и объясни, что происходит', 'Объясни код в этом окне',
    'Что означает сообщение на экране?', 'Посмотри на этот график',
    'Что мне здесь нажать?', 'Прочитай текст с экрана',
    'LocalMind, посмотри на эту ошибку и объясни, что делать',
])
def test_explicit_visual_intent_keeps_question(prompt):
    from localmind.vision import screen_intent
    assert screen_intent(prompt) == 'inspect'
    response = prepare_reply(prompt, actions_authorized=True, llm_first=True)
    assert response.text == prompt
    assert response.initial['vision_intent']['name'] == 'vision.capture_and_analyze'


def test_unscoped_pronouns_and_refresh():
    from localmind.vision import screen_intent
    assert not screen_intent('Что это?')
    assert not screen_intent('Не посмотри на экран')
    assert not screen_intent('Что изменилось?')
    assert screen_intent('Что изменилось?', has_frame=True) == 'compare'
    for prompt in ('Посмотри ещё раз', 'Я исправил ошибку, проверь теперь', 'Обнови снимок'):
        assert screen_intent(prompt) == 'refresh'


def test_capture_binds_exact_question_frame_and_single_execution(tmp_path, monkeypatch):
    import uuid
    from fastapi.testclient import TestClient
    from localmind import agent, server
    from localmind.requests import RequestStore

    requests, memory = RequestStore(), ConversationStore(path=tmp_path / 'binding.sqlite')
    monkeypatch.setattr(server, 'store', requests)
    monkeypatch.setattr(server, 'conversations', memory)
    calls = []
    monkeypatch.setattr('localmind.vision.capture',
                        lambda: ImageAttachment('a' * 32, 'screen.png', 5, 'abc', 20, 20))
    def infer(messages, tools, **kwargs):
        assert not tools and messages[-1]['images'] == ['abc']
        calls.append(messages[-1]['content'])
        return {'content': '{"answer":"Снимок проанализирован."}'}
    monkeypatch.setattr(agent, 'ollama_chat', infer)
    try:
        client = TestClient(server.app, base_url='http://127.0.0.1', client=('127.0.0.1', 12345))
        key = memory.create()
        question = 'Посмотри на эту ошибку'
        initial = client.post('/api/chat', json={'conversation_id': key, 'text': question})
        assert initial.json()['vision_intent']['name'] == 'vision.capture_and_analyze' and not calls
        pending_id = str(uuid.uuid4())
        capture = client.post('/api/vision/capture', headers={'Origin': 'http://127.0.0.1'},
                              json={'conversation_id': key, 'vision_request_id': pending_id, 'question': question})
        assert capture.status_code == 200, capture.text
        turn = {'conversation_id': key, 'vision_request_id': pending_id,
                'attachment_ids': [capture.json()['id']], 'request_id': str(uuid.uuid4())}
        assert client.post('/api/chat', json={**turn, 'request_id': str(uuid.uuid4()), 'text': 'Новый вопрос'}).status_code == 409
        assert client.post('/api/chat', json={**turn, 'text': question}).json()['engine'] == 'ollama'
        assert client.post('/api/chat', json={**turn, 'text': question}).status_code == 200
        assert client.post('/api/chat', json={**turn, 'request_id': str(uuid.uuid4()), 'text': question}).status_code == 409
        assert calls == [question]
        import sys
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from localmind import workspaces
        with TemporaryDirectory(prefix='localmind-visual-workspace-') as folder:
            workspace = {}
            if sys.platform == 'linux':
                projects = workspaces.Workspaces(tmp_path / 'workspaces')
                root = Path(folder)
                (root / 'unrelated.py').write_text('def not_the_screen(): pass')
                workspace['workspace_id'] = projects.grant(root)
                monkeypatch.setattr(workspaces, 'manager', projects)
            for follow_up in ('Кратко объясни код на последнем скриншоте и приведи пример.', 'А как его исправить?'):
                follow = client.post('/api/chat', json={'conversation_id': key, 'text': follow_up, **workspace})
                assert follow.json()['engine'] == 'ollama'
        assert calls[-2:] == ['Кратко объясни код на последнем скриншоте и приведи пример.', 'А как его исправить?']
        compare = client.post('/api/chat', json={'conversation_id': key, 'text': 'Что изменилось?'})
        assert compare.json()['vision_intent']['mode'] == 'compare'
        active_rows = memory.read(key, include_session=True)['messages']
        assert len(active_rows) == 6 and len({row['id'] for row in active_rows}) == 6
        assert active_rows[-2]['content'] == 'А как его исправить?'
        assert not memory.read(key)['messages']
        monkeypatch.setattr(server, '_screen_enabled', lambda: False)
        blocked = client.post('/api/vision/capture', headers={'Origin': 'http://127.0.0.1'},
                              json={'conversation_id': key, 'vision_request_id': str(uuid.uuid4()), 'question': question})
        assert blocked.status_code == 403
        refusal = client.post('/api/chat', json={'conversation_id': key, 'text': question})
        assert refusal.json()['engine'] == 'screen-disabled' and 'vision_intent' not in refusal.json()
    finally:
        requests.close()
