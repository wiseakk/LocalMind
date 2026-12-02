"""Explicit, single-shot Hyprland capture. No capture outside the portal."""
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from threading import Lock
import time
from urllib.parse import unquote, urlsplit

from .attachments import MAX_FILE_BYTES, extract_document

_slot = Lock()


class CaptureError(ValueError):
    pass


def screen_intent(text, *, has_frame=False):
    text = re.sub(r'^\s*(?:localmind|локал[- ]?майнд)[, :]+', '', text, flags=re.I)
    text = re.sub(r'^\s*пожалуйста[, ]+', '', text, flags=re.I).strip()
    if re.search(r'[«»"`]|\b(?:не (?:смотри|посмотри|читай|обновляй)|как (?:посмотреть|прочитать))\b', text, re.I):
        return None
    if re.match(r'^(?:обнови\s+снимок|посмотри\s+ещ[её]\s+раз|я\s+исправил[аи]?\s+ошибку[, ]+проверь\s+теперь)\b', text, re.I):
        return 'refresh'
    if has_frame and re.fullmatch(r'(?:а\s+)?что\s+изменилось[.!?]*', text, re.I):
        return 'compare'
    if re.match(r'^(?:'
                r'(?:посмотри|взгляни)\s+на\s+(?:(?:мой|эту|этот|это)\s+)?(?:экран|ошибку|график)\b|'
                r'что\s+у\s+меня\s+не\s+так\s+в\s+терминале\b|'
                r'объясни\s+код\s+(?:в\s+этом\s+окне|на\s+экране)\b|'
                r'что\s+(?:означает\s+сообщение|(?:ты\s+)?видишь)\s+на\s+экране\b|'
                r'что\s+мне\s+здесь\s+нажать\b|прочитай\s+текст\s+с\s+экрана\b'
                r')', text, re.I):
        return 'inspect'
    return None


def visual_reference(text):
    """Explicit source selection and common continuations of a visual turn."""
    return bool(re.search(
        r'(?:\b(?:на|по|с)\s+(?:(?:этом|этой|последн\w*)\s+)?'
        r'(?:экран\w*|скриншот\w*|снимк\w*|картинк\w*|изображени\w*)\b'
        r'|^(?:а\s+)?(?:как\s+(?:(?:его|е[её]|это)\s+)?исправить'
        r'|объясни\s+подробнее|приведи\s+пример|почему\s+(?:так|это)))', text.strip(), re.I))


def explicit_workspace(text):
    return bool(re.search(r'\b(?:в|по|мо[её]м)\s+(?:(?:мо[её]м|этом|активном)\s+)?'
                          r'(?:проект\w*|исходник\w*)\b', text, re.I))


def available():
    runtime = os.environ.get('XDG_RUNTIME_DIR', '')
    return (sys.platform == 'linux' and Path(runtime).is_absolute()
            and bool(os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'))
            and all(os.access(path, os.X_OK) for path in ('/usr/bin/grim', '/usr/bin/slurp')))


def consume_snapshot(uri, directory, started):
    parsed = urlsplit(uri)
    path = Path(unquote(parsed.path))
    if (parsed.scheme != 'file' or parsed.netloc or parsed.query or parsed.fragment
            or path.parent != directory or not re.fullmatch(r'xdph_screenshot_[a-f0-9]+\.png', path.name)):
        raise CaptureError('Портал вернул снимок в неподдерживаемом месте.')
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(descriptor, 'rb') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                    or info.st_mtime < started - 1):
                raise CaptureError('Портал вернул неподтверждённый снимок.')
            current = os.stat(path.name, dir_fd=directory_fd, follow_symlinks=False)
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise CaptureError('Портал заменил снимок во время чтения.')
            os.unlink(path.name, dir_fd=directory_fd)
            return source.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(directory_fd)


def capture():
    if not available():
        raise CaptureError('Интерактивный захват Hyprland недоступен. Добавь PNG или JPEG вручную.')
    if not _slot.acquire(blocking=False):
        raise CaptureError('Уже идёт выбор области экрана.')
    try:
        started = time.time()
        from .paths import python_runtime
        process = subprocess.run([str(python_runtime()), '-m', 'localmind.vision_portal'],
                                 capture_output=True, text=True, timeout=49, check=False)
        if process.returncode == 2:
            raise CaptureError('Захват отменён в системном диалоге.')
        if process.returncode == 3:
            raise CaptureError('Истекло время выбора области.')
        if process.returncode == 4:
            raise CaptureError('Портал отклонил разрешение на захват.')
        if process.returncode != 0:
            raise CaptureError('XDG Desktop Portal недоступен или не принял запрос.')
        data = consume_snapshot(process.stdout.strip(), Path(os.environ['XDG_RUNTIME_DIR']) / 'hypr', started)
        return extract_document(data, 'Снимок экрана.png')
    except subprocess.TimeoutExpired as exc:
        raise CaptureError('Истекло время ожидания системного портала.') from exc
    except OSError as exc:
        raise CaptureError('Снимок портала недоступен или не может быть удалён.') from exc
    finally:
        _slot.release()
