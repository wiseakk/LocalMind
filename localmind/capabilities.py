"""One declaration/validation/adapter boundary for PC capabilities.

Model planning can select a tool, never create a grant. llm_planner validates
operation/target grounding before this boundary; adapters independently recheck
OS identity and permissions before every side effect.
"""
from dataclasses import dataclass
from datetime import datetime
import os
import re
import sys

from .results import ActionResult, refused
from .generation import check_cancelled


@dataclass(frozen=True)
class ToolIntent:
    name: str
    arguments: dict


@dataclass(frozen=True)
class Capability:
    name: str
    arguments: tuple[str, ...]
    permission: str
    description: str
    adapter: object

    def schema(self):
        return {'type': 'object', 'additionalProperties': False,
                'properties': {k: {'type': 'string', 'minLength': 0 if self.name == 'files.smart_search' and k == 'query' else 1, 'maxLength':
                    1024 if self.name == 'files.list_directory' or self.name == 'files.read_file' and k == 'relative_path'
                    else 512 if self.name == 'files.prepare_mutation' and k == 'filename' else 128} for k in self.arguments},
                'required': list(self.arguments)}


def _windows():
    from .window_tools import window_tools
    from .agent import resolve_windows_app
    window_tools.configure_builtin_resolver(resolve_windows_app)
    return window_tools


def _open(args, owner):
    from .agent import open_app
    if sys.platform == 'linux':
        from .hyprland_windows import available
        if not available():
            return open_app(args['app_id'])
    return _windows().open_app(args['app_id'], open_app)


def _open_if_stopped(args, owner):
    from .agent import open_app
    return _windows().open_if_stopped(args['app_id'], open_app)


def _new_instance(args, owner):
    from .agent import open_app
    return _windows().launch_new_instance(args['app_id'], open_app)


def _focus_document(args, owner):
    from .file_access import file_access
    info = file_access.selected_info(owner, args['file_id'])
    controller = _windows()
    window_id = controller.document_window(info['path'])
    if not window_id:
        return refused('files.focus_selected_document', args['file_id'],
                       'Не удалось однозначно определить окно этого документа. Выбери его вручную в переключателе окон.', status='window_unconfirmed')
    from dataclasses import replace
    result = controller.focus_window(window_id)
    return replace(result, action='files.focus_selected_document',
                   data={**(result.data or {}), 'file_id': args['file_id']})


def _latest(args, owner):
    from .file_access import file_access
    return file_access.find_latest(owner)


def _file(args, owner):
    from .file_access import file_access
    return file_access.open_selected(owner, args['file_id'])


def _search(args, owner):
    from .file_access import file_access
    if (args['sort_by'] not in ('modified', 'created', 'size', 'name') or args['order'] not in ('asc', 'desc')
            or args['extension'] not in ('', 'pdf', 'txt', 'md', 'docx', 'csv', 'json', 'tsv')):
        return refused('files.search', None, 'Недопустимые фильтры поиска.')
    return file_access.search(owner, query=args['query'],
                              extensions=('.' + args['extension'],) if args['extension'] else None,
                              scope='all' if args['scope'] == 'approved' else args['scope'], sort_by=args['sort_by'], order=args['order'])


def _smart_search(args, owner):
    from .file_access import READABLE_EXTENSIONS, file_access
    from .smart_search import FORMATS, METADATA_FORMATS, PRESENTATIONS, words, yesterday
    mode, query, form, scope, sort, day = (args[key] for key in
                                          ('mode', 'query', 'format', 'scope', 'sort_by', 'day'))
    literal_extension = form.removeprefix('ext:') if form.startswith('ext:') else ''
    metadata_extension = form in METADATA_FORMATS or form in ('zip', '7z', 'rar', 'png', 'jpg', 'webp') or bool(literal_extension)
    if (mode not in ('name', 'content') or (form not in FORMATS and not metadata_extension)
            or (scope not in ('approved', 'downloads', 'folder') and not scope.startswith('folder:'))
            or sort not in ('relevance', 'modified', 'size') or day not in ('any', 'yesterday')
            or (mode == 'content' and (not words(query) or form == 'presentation'))):
        return refused('files.smart_search', None, 'Недопустимые параметры поиска.')
    if mode == 'content' and metadata_extension:
        return refused('files.smart_search', None, 'Для этого формата доступен поиск по имени и метаданным. Поиск внутри файла не поддерживается.',
                       status='unsupported_content_format')
    if literal_extension:
        extensions = ('.' + literal_extension,)
    elif form == 'jpg':
        extensions = ('.jpg', '.jpeg')
    elif form in METADATA_FORMATS:
        extensions = METADATA_FORMATS[form]
    elif form == 'presentation':
        extensions = PRESENTATIONS
    elif form in ('document', 'any'):
        extensions = READABLE_EXTENSIONS | PRESENTATIONS if mode == 'name' else READABLE_EXTENSIONS
    else:
        extensions = ('.md', '.markdown') if form == 'md' else ('.' + form,)
    if mode == 'name':
        query = re.sub(r'^(?:по|про|на тему)\s+', '', query.strip(), flags=re.I)
    return file_access.search(owner, query=query, extensions=extensions,
        scope='all' if scope == 'approved' else scope, sort_by=sort,
        recursive=True, mode=mode, any_format=form == 'any' and mode == 'name',
        modified=yesterday() if day == 'yesterday' else None)


def _metadata(args, owner):
    from .file_access import file_access
    from .results import _literal_name
    info = file_access.selected_info(owner, args['file_id'])
    modified = datetime.fromisoformat(info['modified_at']).astimezone().strftime('%d.%m.%Y %H:%M %Z')
    return ActionResult(True, 'files.show_file_metadata', args['file_id'], 'observed', 'file_metadata',
                        status_text=f"{_literal_name(info['filename'])} — {_literal_name(info['path'])}. Изменён {modified}.",
                        data=info)


def _read(args, owner):
    from .file_access import file_access
    return file_access.read_selected(owner, args['file_id'])


def _read_file(args, owner):
    from .file_access import file_access
    return file_access.read_file(owner, args['scope'], args['relative_path'])


def _list_directory(args, owner):
    from .file_access import file_access
    return file_access.list_directory(args['path'])


def _describe(args, owner):
    from .file_access import file_access
    info = file_access.selected_info(owner, args['file_id'])
    return ActionResult(True, 'files.describe_selected_file', args['file_id'], 'observed', 'file_metadata',
                        status_text=info['filename'] + '\n' + info['path'], data=info)


def _light(args, owner):
    from .devices import set_light
    return set_light(args['device_id'], args['state'])


class CapabilityRegistry:
    def __init__(self):
        from .desktop_tools import open_settings, open_bookmark, open_workspace, prepare_mutation
        from .devices import list_enabled
        from .smart_search import SEARCH_ARGS
        definitions = [
            Capability('apps.list_running', (), 'reviewed_request_and_app_grant', 'Список проверенных окон разрешённых приложений.', lambda a, o: _windows().list_running()),
            Capability('apps.open_if_stopped', ('app_id',), 'fingerprint_bound_app_grant',
                       'Запустить приложение, если проверенный процесс ещё не работает.', _open_if_stopped),
            Capability('apps.launch_new_instance', ('app_id',), 'fingerprint_bound_app_grant',
                       'Создать новое окно для приложения с поддерживаемым способом запуска.', _new_instance),
            Capability('apps.open', ('app_id',), 'fingerprint_bound_app_grant', 'Запустить разрешённое приложение или выбрать его проверенное окно.', _open),
            Capability('apps.focus', ('app_id',), 'fingerprint_bound_app_grant', 'Найти окно разрешённого приложения и один раз вывести на передний план; без always-on-top.', lambda a, o: _windows().focus_app(a['app_id'])),
            Capability('apps.focus_window', ('window_id',), 'verified_window_and_app_grant', 'Перевести проверенное окно на передний план, если Windows разрешает.', lambda a, o: _windows().focus_window(a['window_id'])),
            Capability('apps.minimize_window', ('window_id',), 'verified_window_and_app_grant', 'Свернуть проверенное окно.', lambda a, o: _windows().minimize_window(a['window_id'])),
            Capability('apps.restore_window', ('window_id',), 'verified_window_and_app_grant', 'Восстановить проверенное окно.', lambda a, o: _windows().restore_window(a['window_id'])),
            Capability('apps.close_window_safely', ('window_id',), 'verified_window_and_safe_close_policy', 'Мягко закрыть безопасное окно; для документов объяснить ограничение.', lambda a, o: _windows().close_window_safely(a['window_id'])),
            Capability('files.find_latest_pdf_in_downloads', (), 'explicit_downloads_read_grant', 'Найти PDF по времени изменения, без вложенных папок.', _latest),
            Capability('files.focus_selected_document', ('file_id',), 'verified_file_and_window_focus_grant',
                       'Сфокусировать подтверждённое окно выбранного документа.', _focus_document),
            Capability('files.open_selected_file', ('file_id',), 'separate_exact_file_open_grant', 'Открыть выбранный неизменённый документ.', _file),
            Capability('files.smart_search', SEARCH_ARGS, 'approved_search_and_optional_read',
                       'Поиск по имени, метаданным или тексту разрешённых файлов.', _smart_search),
            Capability('files.show_file_metadata', ('file_id',), 'approved_search_scope', 'Показать путь и дату изменения выбранного файла.', _metadata),
            Capability('files.search', ('query', 'extension', 'scope', 'sort_by', 'order'), 'approved_read_scope', 'Поиск обычных файлов с фильтрами и порядком сортировки.', _search),
            Capability('files.read_selected_file', ('file_id',), 'approved_read_scope', 'Прочитать фактическое содержимое выбранного файла.', _read),
            Capability('files.read_file', ('scope', 'relative_path'), 'approved_read_scope', 'Прочитать точно указанный файл в сохранённой разрешённой области.', _read_file),
            Capability('files.list_directory', ('path',), 'approved_search_scope',
                       'Перечислить непосредственное содержимое явно указанной разрешённой папки.', _list_directory),
            Capability('files.describe_selected_file', ('file_id',), 'approved_read_scope', 'Показать проверенное имя и путь выбранного файла.', _describe),
            Capability('files.prepare_mutation', ('operation', 'scope', 'filename', 'content', 'destination'), 'extended_and_separate_exact_confirmation', 'Подготовить изменение обычного файла в выбранной папке. Само изменение требует отдельной кнопки подтверждения.', prepare_mutation),
            Capability('system.open_settings', ('page_id',), 'extended_fixed_windows_page', 'Открыть страницу Экран или Звук; не изменяет настройки.', open_settings),
            Capability('browser.open_bookmark', ('bookmark_id',), 'extended_fixed_bookmark', 'Открыть заранее объявленную закладку в браузере.', open_bookmark),
            Capability('workspaces.open', ('workspace_id',), 'each_app_grant', 'Открыть окна рабочего пространства Учёба: Блокнот и Калькулятор.', open_workspace),
            Capability('set_light', ('device_id', 'state'), 'reviewed_request_and_configured_device', 'Включить или выключить разрешённую лампу; DEMO обозначается симуляцией.', _light),
            Capability('devices.list_enabled', (), 'configured_device_allowlist', 'Проверить, какие разрешённые light/switch сейчас включены.', lambda a, o: list_enabled()),
        ]
        self.tools = {d.name: d for d in definitions}

    def validate(self, intent):
        if not isinstance(intent, ToolIntent) or not isinstance(intent.name, str):
            return False
        tool = self.tools.get(intent.name)
        if intent.name == 'set_light':
            from .settings import DEVICES
            if (type(intent.arguments) is not dict or type(intent.arguments.get('device_id')) is not str
                    or intent.arguments['device_id'] not in DEVICES or intent.arguments.get('state') not in ('on', 'off')):
                return False
        return bool(tool and type(intent.arguments) is dict and set(intent.arguments) == set(tool.arguments)
                    and all(type(v) is str and (0 < len(v) <= (1024 if intent.name == 'files.list_directory'
                            or intent.name == 'files.read_file' and k == 'relative_path'
                            else 512 if intent.name == 'files.prepare_mutation' and k == 'filename' else 128) or
                            intent.name in ('files.search', 'files.smart_search') and k in ('query', 'extension') and v == '' or
                            intent.name == 'files.prepare_mutation' and k in ('content', 'destination') and len(v) <= 128)
                            for k, v in intent.arguments.items()))

    def execute(self, intent, authorization, owner):
        from .devices import DeviceError
        if not self.validate(intent) or intent != authorization or not owner:
            return refused('policy', None, 'Инструмент или точная цель не авторизованы проверенным запросом.')
        check_cancelled()
        try:
            result = self.tools[intent.name].adapter(intent.arguments, owner)
        except (ValueError, OSError, DeviceError) as exc:
            # Adapters use ValueError for user-readable policy failures; never
            # reflect arbitrary OS exception strings (which may contain secrets).
            from .file_access import FileAccessError
            result = refused(intent.name, None, str(exc) if isinstance(exc, FileAccessError)
                             else 'Операция недоступна или цель изменилась.', status='failed')
        if not isinstance(result, ActionResult):
            return refused(intent.name, None, 'Результат инструмента не подтверждён.', status='unknown')
        return result

    def snapshot(self):
        linux = set()
        if sys.platform == 'linux':
            from .hyprland_windows import available
            linux.update(('apps.open', 'files.search', 'files.read_selected_file', 'files.read_file',
                          'files.find_latest_pdf_in_downloads', 'files.open_selected_file', 'files.smart_search', 'files.show_file_metadata',
                          'files.list_directory', 'files.describe_selected_file', 'files.prepare_mutation',
                          'devices.list_enabled'))
            if available():
                linux.update(('apps.launch_new_instance', 'apps.list_running', 'apps.focus', 'apps.focus_window', 'apps.open_if_stopped', 'files.focus_selected_document'))
        return [{'name': t.name, 'arguments': t.schema(), 'permission': t.permission,
                 'available': t.name == 'set_light' or os.name == 'nt' or t.name in linux, 'description': t.description}
                for t in self.tools.values()]


registry = CapabilityRegistry()
