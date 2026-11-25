"""Natural-language plans exercise real selections and separately granted opens."""
from localmind.agent import prepare_reply
from localmind.conversations import Conversation
from localmind.file_access import FileAccess


def test_search_then_location_uses_observed_result(tmp_path, monkeypatch):
    document = tmp_path / 'LocalMind.txt'
    document.write_text('Safe fixture', encoding='utf-8')
    access = FileAccess(lambda: tmp_path)
    access.set_personal_mode(True, [str(tmp_path)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    reply = prepare_reply('Найди файл LocalMind и покажи, где он лежит',
                          actions_authorized=True, conversation=Conversation('owner', 0))
    results = reply.initial['action_results']
    assert [row['action'] for row in results] == ['files.smart_search', 'files.show_file_metadata']
    assert results[0]['data']['file_id'] == results[1]['data']['file_id']
    assert results[1]['data']['path'] == str(document)


def test_missing_first_step_skips_open_and_does_not_reuse_old_file(tmp_path, monkeypatch):
    opened = []
    access = FileAccess(lambda: tmp_path, opener=opened.append)
    source = tmp_path / 'LocalMind.txt'
    source.write_text('Safe fixture', encoding='utf-8')
    access.set_personal_mode(True, [str(tmp_path)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    conversation = Conversation('owner', 0)
    old = prepare_reply('Найди файл LocalMind', actions_authorized=True, conversation=conversation)
    conversation.remember(old.text, old.initial, old.reference)
    reply = prepare_reply('Найди последнюю презентацию по физике и открой её',
                          actions_authorized=True, conversation=conversation)
    assert reply.initial['action_results'][0]['execution_status'] == 'not_found'
    assert reply.initial['steps'][1]['actual_result'] == 'skipped'
    assert not opened


def test_unobserved_open_does_not_focus_an_unrelated_window(tmp_path, monkeypatch):
    from test_smart_search import write_pdf, run_turn
    opened = []
    access = FileAccess(lambda: tmp_path, opener=opened.append)
    access.set_personal_mode(True, [str(tmp_path)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    first, second = tmp_path / 'a.pdf', tmp_path / 'b.pdf'
    write_pdf(first, 'One')
    write_pdf(second, 'Two')
    conversation = Conversation('owner', 0)
    result = run_turn(conversation, 'Покажи последние PDF в загрузках')
    reply = prepare_reply('Открой второй PDF и покажи его окно', actions_authorized=True, conversation=conversation)
    assert reply.initial['action_results'][0]['execution_status'] == 'request_accepted'
    assert str(opened[0]) == result['data']['files'][1]['path']
    assert reply.initial['steps'][1]['actual_result'] == 'skipped'


def test_reordered_model_plan_is_rejected_before_search(tmp_path, monkeypatch):
    from localmind import agent
    doc = tmp_path / 'LocalMind.txt'
    doc.write_text('Safe fixture', encoding='utf-8')
    access = FileAccess(lambda: tmp_path)
    access.set_personal_mode(True, [str(tmp_path)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    monkeypatch.setattr(agent, 'ollama_chat', lambda *args, **kwargs: {'content': '{"steps":[2,1]}'})
    reply = agent.prepare_reply('Найди файл LocalMind и покажи, где он лежит', actions_authorized=True,
                                llm_first=True, conversation=Conversation('owner', 0))
    assert reply.initial['engine'] == 'validation'
    assert not reply.initial['action_results']
    assert not access._selected


def test_file_open_rechecks_grant_after_search(tmp_path, monkeypatch):
    opened = []
    (tmp_path / 'Физика.pptx').write_bytes(b'Metadata fixture')
    access = FileAccess(lambda: tmp_path, opener=opened.append)
    access.personal_mode.configure('restricted', [str(tmp_path)], ['search', 'read'])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    reply = prepare_reply('Найди последнюю презентацию по физике и открой её', actions_authorized=True,
                          conversation=Conversation('owner', 0))
    assert [step['actual_result'] for step in reply.initial['steps']] == ['observed', 'permission_required']
    assert not opened


def test_conditional_launch_does_not_duplicate_or_treat_unknown_as_absent(tmp_path):
    from contextlib import contextmanager
    from localmind.results import ActionResult
    from localmind.window_tools import AppTarget, WindowTools

    @contextmanager
    def target(app_id):
        yield AppTarget(app_id, 'Test app', tmp_path / 'app', 'test')

    class Backend:
        def process_running(self, path):
            return self.running

    backend = Backend()
    controller = WindowTools(backend=backend, target_provider=target)
    calls = []

    def launch(app_id):
        calls.append(app_id)
        return ActionResult(True, 'open_app', app_id, 'process_created', 'running_process')

    for running, expected in ((True, 'observed'), (None, 'inspection_unavailable'), (False, 'process_created')):
        backend.running = running
        assert controller.open_if_stopped('app', launch).execution_status == expected
    assert calls == ['app']


def test_app_sequence_resolves_named_targets_in_order(monkeypatch):
    from localmind import agent
    from localmind.natural_actions import understand

    monkeypatch.setattr(agent, '_all_app_aliases', lambda: {'app-zen': ('zen',), 'app-vesktop': ('vesktop',)})
    steps = understand('Запусти Zen, а потом переключись на Vesktop', Conversation('owner', 0), agent.assess_action)
    assert [(step.tool, step.args['app_id']) for step in steps] == [
        ('apps.open', 'app-zen'), ('apps.focus', 'app-vesktop')]


def test_document_window_followup_refuses_without_matching_window(tmp_path, monkeypatch):
    from test_smart_search import run_turn, write_pdf
    from localmind.window_tools import WindowTools

    write_pdf(tmp_path / 'LocalMind.pdf', 'Test PDF')
    access = FileAccess(lambda: tmp_path, opener=lambda path: None)
    access.set_personal_mode(True, [str(tmp_path)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    monkeypatch.setattr('localmind.capabilities._windows', lambda: WindowTools())
    conversation = Conversation('owner', 0)
    found = run_turn(conversation, 'Найди файл LocalMind')
    opened = run_turn(conversation, 'Открой его')
    assert opened['execution_status'] == 'request_accepted'
    result = run_turn(conversation, 'Покажи его окно')
    assert result['action'] == 'files.focus_selected_document'
    assert result['resolved_target'] == found['data']['file_id']
    assert result['execution_status'] == 'window_unconfirmed'
    assert 'вручную' in result['status_text']


def test_luna_electron_process_title_is_exact():
    from localmind.hyprland_windows import _luna_command

    assert _luna_command(b'/opt/luna-mod/electron\0/opt/luna-mod/resources/app.asar\0')
    assert _luna_command(b'/opt/luna-mod/electron --ozone-platform=wayland /opt/luna-mod/resources/app.asar\0')
    assert not _luna_command(b'/opt/luna-mod/electron --ozone-platform=wayland /tmp/app.asar\0')
    assert not _luna_command(b'/opt/luna-mod/electron --ozone-platform=wayland /opt/luna-mod/resources/app.asar.backup\0')
