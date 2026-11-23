"""User-scoped, hash-pinned voice dependencies for the Arch package."""
import hashlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile

from .paths import APP_ROOT, PRIVATE, ordinary_tree
from .resource_lock import resource_download_lock

LOCK = APP_ROOT / 'voice-cpu-wheels.lock'


class VoiceRuntimeError(ValueError):
    pass


def supported():
    return sys.platform == 'linux' and sys.version_info[:2] == (3, 14) and (
        platform.machine() == 'x86_64' and LOCK.is_file()
    )


def _destination():
    digest = hashlib.sha256(ordinary_tree(LOCK).read_bytes()).hexdigest()[:20]
    return ordinary_tree(PRIVATE / ('voice-runtime-' + digest))


def location():
    if supported():
        try:
            target = _destination()
            if ordinary_tree(target / '.ready').is_file():
                return target
        except (OSError, ValueError):
            pass
    return None


def has_module(name):
    target = location()
    try:
        if target is not None:
            return importlib.machinery.PathFinder.find_spec(name, [str(target)]) is not None
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def environment(base=None, *, staged=None):
    result = dict(os.environ if base is None else base)
    target = staged if staged is not None else location()
    if target is not None:
        result.update(PYTHONPATH=str(target), PYTHONNOUSERSITE='1')
    return result


def install(cancel, run):
    """Commit only a complete, import-verified runtime. Retry uses a fresh stage."""
    if not supported():
        raise VoiceRuntimeError('Восстановите установку LocalMind с помощью пакета вашей системы.')
    if location() is not None:
        return
    with resource_download_lock(PRIVATE, 'voice-runtime:cpu'):
        if location() is not None:
            return
        if cancel.is_set():
            raise InterruptedError()
        target = _destination()
        if shutil.disk_usage(target.parent).free < 3 * 1024**3:
            raise VoiceRuntimeError('Для библиотек голоса нужно 3 ГиБ свободного места. Освободите место и нажмите «Повторить».')
        with tempfile.TemporaryDirectory(prefix='.voice-stage-', dir=target.parent) as directory:
            stage = Path(directory) / 'runtime'
            result = run([sys.executable, '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check',
                          'install', '--no-cache-dir', '--timeout', '20', '--retries', '2',
                          '--only-binary=:all:', '--no-deps', '--require-hashes',
                          '--index-url', 'https://pypi.org/simple', '--extra-index-url',
                          'https://download.pytorch.org/whl/cpu', '--target', str(stage),
                          '-r', str(ordinary_tree(LOCK))], environment({**os.environ, 'TMPDIR': directory}), 900)
            if result.returncode:
                raise VoiceRuntimeError('Не удалось скачать проверенные библиотеки голоса. Проверьте интернет и нажмите «Повторить».')
            result = run([sys.executable, '-c', 'import av, ctranslate2, faster_whisper, torch, numpy, piper'],
                         environment(staged=stage), 90)
            if result.returncode:
                raise VoiceRuntimeError('Библиотеки скачались, но не запустились. Проверьте обновления LocalMind и нажмите «Повторить».')
            (stage / '.ready').touch()
            # Never replace a working runtime or a path the user created.
            if target.exists():
                raise VoiceRuntimeError('Каталог библиотек занят. Проверьте диагностику и путь профиля LocalMind.')
            stage.rename(target)
