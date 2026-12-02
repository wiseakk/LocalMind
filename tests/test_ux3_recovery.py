from pathlib import Path
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from localmind import agent
from localmind.capabilities import registry
from localmind.hyprland_windows import HyprlandWindowBackend
from localmind.orchestration import new_window_intent
from localmind.results import ActionResult
from localmind.window_tools import AppTarget, WindowTools


@pytest.mark.parametrize('text', [
    'Открой новое окно терминала kitty', 'Создай ещё одно окно терминала',
    'Запусти новый экземпляр kitty',
])
def test_new_window_maps_to_distinct_exact_capability(monkeypatch, text):
    monkeypatch.setattr(agent, '_all_app_aliases', lambda: {'fixture-kitty': ('kitty', 'терминал')})
    intent, error, _ = new_window_intent(text)
    assert error is None
    assert intent.name == 'apps.launch_new_instance'
    assert intent.arguments == {'app_id': 'fixture-kitty'}
    assert registry.validate(intent)


@pytest.mark.parametrize('text', ['Не открывай новое окно kitty', 'Открой новое окно kitty; echo bad',
                                  '«Открой новое окно kitty»'])
def test_new_window_requires_complete_explicit_request(text):
    assert new_window_intent(text) == (None, None, None)


def test_new_window_observes_distinct_window_and_keeps_launch_grant(monkeypatch):
    target = AppTarget('test', 'Kitty', Path('/usr/bin/kitty'), 'known')
    tools = WindowTools(backend=HyprlandWindowBackend(), target_provider=lambda _: nullcontext(target))
    snapshots = iter([['old'], ['old', 'new']])
    def windows(_):
        return ActionResult(True, 'apps.list_running', 'test', 'observed',
                            data={'windows': [{'window_id': name} for name in next(snapshots)]})
    monkeypatch.setattr(tools, 'list_running', windows)
    launcher = Mock(return_value=ActionResult(True, 'open_app', 'test', 'process_created'))
    result = tools.launch_new_instance('test', launcher)
    assert result.success and result.data['window_id'] == 'new'
    launcher.assert_called_once_with('test')


def test_response_budget_does_not_publish_a_broken_code_fence():
    answer = 'Короткое объяснение.\n\n```python\nnumber = 4\n' + 'print(number + 1)\n' * 40 + '```'
    shown = agent._trim_answer(answer, 110)
    assert 'Короткое объяснение.' in shown
    assert 'Пример не поместился' in shown and '```' not in shown


def test_model_removal_denies_active_model_before_any_daemon_request(monkeypatch):
    from fastapi import HTTPException
    from localmind import model_manager, model_routes
    model = model_manager.manager.active
    daemon = Mock(side_effect=AssertionError('unexpected daemon call'))
    monkeypatch.setattr(model_manager, 'ollama_json', daemon)
    request = model_routes.ModelRemoval(model=model, digest='a' * 64, confirmed=True)
    with pytest.raises(HTTPException) as captured:
        model_routes.remove_model(request)
    assert captured.value.status_code == 409
    daemon.assert_not_called()


def test_second_pdf_is_an_ordinal_among_pdfs_only():
    from localmind.conversations import Conversation
    from localmind.smart_search import followup
    conversation = Conversation('test', 0, file_results=('a', 'b', 'c'),
                                file_result_names={'a':'a.pdf','b':'notes.md','c':'c.PDF'})
    intent, error, reference = followup('Открой второй PDF.', conversation)
    assert error is None and intent.arguments['file_id'] == reference.id == 'c'
