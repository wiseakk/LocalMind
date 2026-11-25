import time

import pytest

from localmind.agent import prepare_reply
from localmind.attachments import ImageAttachment
from localmind.conversations import Conversation, ConversationStore
from localmind.vision import CaptureError, consume_snapshot


def test_screen_file_consumed_and_foreign_path_untouched(tmp_path):
    screen = tmp_path / 'xdph_screenshot_abc.png'
    screen.write_bytes(b'fixture')
    assert consume_snapshot(screen.as_uri(), tmp_path, time.time()) == b'fixture'
    assert not screen.exists()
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
