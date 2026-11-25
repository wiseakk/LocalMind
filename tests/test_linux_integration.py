from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from localmind import file_access, hyprland_windows, linux_apps, linux_paths, secret_store
from localmind.apps import AppError
from localmind.windows_state import ApplicationState, VerifiedWindow

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux platform boundary')


@pytest.mark.parametrize('command', ('sh -c id', 'kitty --hold', 'env kitty', 'kitty %i'))
def test_desktop_entry_cannot_supply_launch_arguments(tmp_path, monkeypatch, command):
    entry = tmp_path / 'fixture.desktop'
    entry.write_text(f'[Desktop Entry]\nName=Fixture\nType=Application\nExec={command}\n')
    monkeypatch.setattr(linux_apps, '_ordinary', lambda *_: None)
    with pytest.raises(AppError, match='дополнительных аргументов'):
        linux_apps._read(entry)


def test_a_new_user_override_invalidates_an_existing_catalog_source(tmp_path, monkeypatch):
    user = tmp_path / 'user'
    system = tmp_path / 'system'
    for root in (user, system):
        (root / 'applications').mkdir(parents=True)
    system_entry = system / 'applications/example.desktop'
    system_entry.touch()
    monkeypatch.setattr(linux_apps, 'data_directories', lambda: (user, system))
    monkeypatch.setattr(linux_apps, '_read', lambda _: ('Fixture', Path('/usr/bin/kitty'), 'digest', False, ()))
    [source] = linux_apps.discover(None)
    assert source.read()[2] == 'digest'
    (user / 'applications/example.desktop').touch()
    with pytest.raises(AppError, match='Приоритет'):
        source.read()


def test_nested_xdg_override_matches_flat_desktop_id(tmp_path, monkeypatch):
    user, system = [tmp_path / name for name in ('user', 'system')]
    (user / 'applications' / 'vendor').mkdir(parents=True)
    (system / 'applications').mkdir(parents=True)
    (system / 'applications/vendor-demo.desktop').touch()
    monkeypatch.setattr(linux_apps, 'data_directories', lambda: (user, system))
    monkeypatch.setattr(linux_apps, '_read', lambda _: ('Demo', Path('/usr/bin/kitty'), 'digest', False, ()))
    [source] = linux_apps.discover(None)
    (user / 'applications/vendor/demo.desktop').touch()
    with pytest.raises(AppError, match='Приоритет'):
        source.read()


def test_vetted_vesktop_wrapper_matches_only_its_installed_image(monkeypatch):
    monkeypatch.setattr(linux_apps, '_ordinary', lambda *_: None)
    target = Path('/usr/bin/vesktop')
    assert hyprland_windows._matches(target, Path('/opt/vesktop/vesktop'), 42)
    assert not hyprland_windows._matches(target, Path('/tmp/vesktop'), 42)


def test_desktop_entry_dbus_marker_can_use_only_a_validated_exec_fallback(tmp_path, monkeypatch):
    entry = tmp_path / 'fixture.desktop'
    base = '[Desktop Entry]\nType=Application\nName=Fixture\nDBusActivatable=true\n'
    monkeypatch.setattr(linux_apps, '_ordinary', lambda *_: None)
    monkeypatch.setattr(linux_apps, '_executable', lambda _: Path('/usr/bin/kitty'))
    entry.write_text(base)
    with pytest.raises(AppError, match='нет проверяемого Exec'):
        linux_apps._read(entry)
    entry.write_text(base+'Name[ru_RU]=Китти\nExec=kitty %U\n')
    name, target, _, _, argv = linux_apps._read(entry)
    assert (name, target, argv) == ('Китти', Path('/usr/bin/kitty'), ())


def test_only_system_entry_can_use_vetted_fixed_browser_options(tmp_path, monkeypatch):
    entry = tmp_path / 'zen.desktop'
    entry.write_text('[Desktop Entry]\nType=Application\nName=Zen\nExec=zen --blank-window %u\n')
    monkeypatch.setattr(linux_apps, '_ordinary', lambda *_: None)
    monkeypatch.setattr(linux_apps, '_executable', lambda _: Path('/opt/zen-browser-bin/zen-bin'))
    actual_stat = Path.stat
    owner = SimpleNamespace(st_uid=1000)
    monkeypatch.setattr(Path, 'stat', lambda path, **options: owner if path == entry else actual_stat(path, **options))
    with pytest.raises(AppError, match='не проверены'):
        linux_apps._read(entry)
    owner.st_uid = 0
    assert linux_apps._read(entry)[-1] == ('--blank-window',)


def test_xdg_download_directory_does_not_execute_shell(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    config = tmp_path / 'user-dirs.dirs'
    config.write_text('XDG_DOWNLOAD_DIR="$HOME/Мои загрузки"\n', encoding='utf-8')
    assert linux_paths.user_directory('downloads') == tmp_path / 'Мои загрузки'
    config.write_text('XDG_DOWNLOAD_DIR="$HOME/$(touch unwanted)"\n', encoding='utf-8')
    assert linux_paths.user_directory('downloads') == tmp_path / 'Downloads'


def test_opened_document_rejects_replaced_parent(tmp_path):
    folder = tmp_path / 'approved'
    folder.mkdir()
    document = folder / 'file.txt'
    document.write_text('approved')
    identity = file_access._identity(document)
    moved = folder.rename(tmp_path / 'elsewhere')
    folder.symlink_to(moved, target_is_directory=True)
    with pytest.raises(OSError), file_access._read_handle(document, identity):
        pytest.fail('followed a replaced parent directory')


def test_hyprland_focus_checks_target_and_active_after_dispatch(monkeypatch):
    backend = hyprland_windows.HyprlandWindowBackend()
    target = Path('/usr/bin/kitty')
    window = VerifiedWindow(0xABC, 42, 321, 0)
    calls = []
    monkeypatch.setattr(backend, 'inspect', lambda _: ApplicationState('visible_window', windows=(window,)))
    monkeypatch.setattr(hyprland_windows, '_ipc', lambda *args: calls.append(args)
                        or (b'{"tag":"v0.55.1"}' if args == ('-j', 'version') else b'ok'))
    monkeypatch.setattr(backend, 'is_active', lambda *_: False)
    assert backend.operate(target, window, '', 0, 'focus') == 'foreground_denied'
    assert calls == [('-j', 'version'), ('dispatch', 'hl.dsp.focus({ window = "address:0xabc" })')]
    assert backend.operate(target, VerifiedWindow(0xABC, 42, 322, 0), '', 0, 'focus') == 'stale'
    assert len(calls) == 2


def test_secret_service_never_puts_token_in_command_line(monkeypatch):
    calls = []
    monkeypatch.setattr(secret_store.subprocess, 'run',
                        lambda args, **kwargs: calls.append((args, kwargs)) or type('Result', (), {'stdout': b'my-test-token\n'})())
    reference = secret_store.protect('my-test-token')
    assert secret_store.unprotect(reference) == 'my-test-token'
    assert calls[0][1]['input'] == b'my-test-token'
    assert all('my-test-token' not in arg for args, _ in calls for arg in args)
    with pytest.raises(OSError):
        secret_store.unprotect('arbitrary plaintext')


def test_discovered_linux_calculator_takes_its_exact_name(monkeypatch):
    from localmind import agent

    monkeypatch.setattr(agent.catalog, 'aliases', lambda: {'app-linux-calc': ('калькулятор',)})
    monkeypatch.setattr(agent.catalog, 'linux_calculator_id', lambda: 'app-linux-calc')
    result = agent.assess_action('Открой калькулятор')
    assert result.grant is not None
    assert result.grant.arguments == {'app': 'app-linux-calc'}
    assert agent.assess_action('Не открывай калькулятор').grant is None
