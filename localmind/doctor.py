"""Local diagnostic probes. Never record audio, capture the screen or inspect projects."""
import base64
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import time

from fastapi import APIRouter, HTTPException
import httpx
from pydantic import BaseModel

from .model_manager import installed_detail, manager, ollama_json
from .voice import VoiceError, synthesize_speech, transcribe_audio, voice_status

router = APIRouter(prefix='/api/doctor')
_slot = Lock()


class DoctorRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    run_tests: bool = False


def result(label, status, message, help_text, *, elapsed_ms=None):
    return dict(label=label, status=status, message=message, help=help_text, elapsed_ms=elapsed_ms)


def attempt(label, probe, help_text):
    started = time.monotonic()
    try:
        passed = probe()
    except (ValueError, OSError, RuntimeError, ImportError, subprocess.SubprocessError, httpx.HTTPError, VoiceError):
        passed = False
    return result(label, 'working' if passed else 'error',
                  'Пробная операция выполнена.' if passed else 'Пробная операция не завершилась.',
                  help_text, elapsed_ms=round((time.monotonic() - started)*1000))


def filesystem_test():
    from .file_access import FileAccess
    from .personal_permissions import known_folder

    # Windows normally puts temporary files under protected AppData.
    parent = known_folder('profile') if sys.platform == 'win32' else None
    with TemporaryDirectory(prefix='localmind-doctor-', dir=parent) as directory:
        root = Path(directory).resolve(strict=True)
        (root / 'doctor-sample.txt').write_text('Проверка поиска LocalMind', encoding='utf-8')
        access = FileAccess(lambda: root, persistence=root / 'policy.json')
        access.set_folder_permission(True, access.folder_info()['fingerprint'])
        found = access.search('doctor', 'doctor-sample', extensions=['txt'], mode='name')
        return found.success and len(found.data.get('files', [])) == 1


def workspace_test():
    from .workspaces import Workspaces
    from .workspace_index import IndexJob, build, query
    with TemporaryDirectory(prefix='localmind-doctor-') as directory:
        base = Path(directory)
        root = base / 'example'
        root.mkdir()
        (root / 'app.py').write_text('def doctor_symbol():\n    return 42\n', encoding='utf-8')
        projects = Workspaces(base / 'state')
        key = projects.grant(root)
        job = IndexJob()
        build(projects, key, job)
        return job.status == 'ready' and any(hit['path'] == 'app.py' and hit['first'] == 1
                                             for hit in query(projects, key, 'doctor_symbol')['hits'])


def vision_test(model):
    from PIL import Image
    from .agent import ollama_chat
    from .generation import GenerationSettings, effective_generation
    output = BytesIO()
    Image.new('RGB', (128, 128), (0, 70, 255)).save(output, 'PNG')
    context = effective_generation.set(GenerationSettings(model, response_tokens=64))
    try:
        response = ollama_chat([{'role': 'user', 'content': 'Назови цвет изображения одним словом.',
                                'images': [base64.b64encode(output.getvalue()).decode('ascii')]}], [])
        return any(word in response.get('content', '').casefold() for word in ('син', 'blue'))
    finally:
        effective_generation.reset(context)


def portal_owner():
    gdbus = shutil.which('gdbus')
    if not gdbus:
        return False
    try:
        return subprocess.run([gdbus, 'call', '--session', '--dest', 'org.freedesktop.DBus',
                               '--object-path', '/org/freedesktop/DBus', '--method',
                               'org.freedesktop.DBus.NameHasOwner', 'org.freedesktop.portal.Desktop'],
                              capture_output=True, timeout=2, check=True).stdout.strip() == b'(true,)'
    except (OSError, subprocess.SubprocessError):
        return False


@router.post('')
def doctor(request: DoctorRequest):
    if not _slot.acquire(blocking=False):
        raise HTTPException(409, 'Проверка уже выполняется.')
    try:
        return inspect(run_tests=request.run_tests)
    finally:
        _slot.release()


def inspect(*, run_tests=False):
    from . import hardware, hyprland_windows, vision
    model = manager.active
    detail = None
    rows = []
    try:
        tags = ollama_json('GET', 'tags').get('models', [])
        rows.append(result('Локальный AI', 'working', 'Движок ответил на проверку подключения.',
                           'Выбери модель и запусти пробный ответ.'))
        detail = installed_detail(model, tags)
    except (httpx.HTTPError, ValueError, TypeError):
        if not rows:
            rows.append(result('Локальный AI', 'error', 'LocalMind не может связаться с движком.',
                               'Открой первоначальную настройку, восстанови подключение и повтори проверку.'))
    verified = bool(detail and manager.verified(tags))
    model_state = 'working' if verified else 'unverified' if detail else 'setup'
    model_message = ('Модель уже ответила на пробный запрос.' if verified else
                     'Модель найдена. Ответ проверяется отдельно.' if detail else
                     'Готовая модель не выбрана или недоступна.')
    rows.append(result('Модель ассистента', model_state, model_message,
                       'Открой AI и выбери установленную модель.'))
    voice = voice_status()
    profile = next((p for p in voice['profiles'] if p['id'] == voice['default_profile'] and p['ready']), None)
    if profile is None:
        profile = next((p for p in voice['profiles'] if p['ready']), None)
    for label, ready in [('Распознавание речи', bool(profile)), ('Озвучивание', voice['tts_installed'])]:
        rows.append(result(label, 'unverified' if ready else 'setup',
                           'Компоненты найдены. Звук проверяется отдельно.' if ready else 'Компоненты голоса ещё не готовы.',
                           'Открой Голос и выбери «Подготовить голос / восстановить».'))
    rows.append(result('Микрофон и динамики', 'unverified', 'Требуется участие пользователя.',
                       'Проверь уровень микрофона и прослушай пример в разделе «Голос».'))
    desktop = sys.platform == 'linux' and hyprland_windows.available()
    if desktop:
        rows.append(attempt('Управление окнами', lambda: bool(hyprland_windows._ipc('-j', 'version')),
                            'Запусти Desktop в сеансе Hyprland. Успешный ответ подтверждает только связь с рабочим столом.'))
    else:
        rows.append(result('Управление окнами', 'unverified', 'Автоматическая проверка для этого сеанса недоступна.',
                           'Разреши конкретное приложение и попробуй открыть его из чата.'))
    portal = sys.platform == 'linux' and portal_owner()
    supported_capture = portal and vision.available()
    rows.append(result('Захват экрана', 'unverified' if supported_capture or sys.platform != 'linux' else 'setup',
                       'Портал найден. Выбор области проверяется вручную.' if supported_capture else
                       'Проверить захват экрана в этом сеансе пока не удалось.',
                       'Нажми «Анализ экрана» и подтверди выбор области в системном окне.'))
    stats = hardware.hardware_status()
    available = stats['ram_available']
    flags = 'Обнаружена видеокарта. Использование при ответе проверяется отдельно.' if stats['gpus'] else 'Использование видеокарты не подтверждено.'
    rows.append(result('Память компьютера', 'setup' if available is not None and available < 1024**3 else 'unverified',
                       (f'Свободно {available / 1024**3:.1f} ГиБ. ' if available is not None else 'Свободную память определить не удалось. ') + flags,
                       'Если модель не запускается, закрой тяжёлые приложения или выбери меньшую модель.'))
    rows.append(attempt('Поиск файлов', filesystem_test, 'Используется временный тестовый файл. Для своих файлов проверь разрешённые папки.'))
    if sys.platform == 'linux':
        rows.append(attempt('Индекс проектов', workspace_test, 'Используется искусственный проект. Подключённые проекты не сканируются.'))
    else:
        rows.append(result('Индекс проектов', 'unverified', 'Автоматическая проверка доступна в Linux.', 'Проверь индекс из панели «Проекты».'))
    if run_tests and detail:
        def probe():
            from .agent import _inference_slot
            from .model_memory import memory
            with _inference_slot(), memory.using(model):
                response = manager._probe(model)
            return response.get('model') == model and bool(response.get('message', {}).get('content', '').strip())
        rows.append(attempt('Пробный ответ AI', probe, 'Убедись, что модель установлена и хватает памяти.'))
        if 'vision' in detail['capabilities']:
            rows.append(attempt('Пробный анализ изображения', lambda: vision_test(model),
                                'Используется одноцветная картинка. Захват экрана проверяется отдельно.'))
    if run_tests and voice['tts_installed']:
        audio = None

        def speech():
            nonlocal audio
            audio = synthesize_speech('Проверка микрофона')
            return audio[:4] == b'RIFF' and audio[8:12] == b'WAVE'

        rows.append(attempt('Пробная озвучка', speech, 'Проверяется создание звука. Воспроизведение проверь в разделе «Голос».'))
        if profile and audio:
            def recognition():
                text = transcribe_audio(audio, '.wav', profile['id']).get('text', '').casefold()
                return 'проверка' in text or 'микрофон' in text

            rows.append(attempt('Распознавание пробной записи', recognition,
                                'Используется искусственная речь. Физический микрофон проверяется отдельно.'))
    return {'checks': rows}
