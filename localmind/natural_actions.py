"""Small, validated plans with explicit dependencies on observed results."""
from dataclasses import dataclass, replace
import json
import re

from .capabilities import ToolIntent, registry
from .conversations import Reference
from .generation import check_cancelled, effective_generation, text_delta
from .intents import action_clause, command_negated
from .results import output_channels, refused
from .smart_search import ORDINALS, normalized, search_request


@dataclass(frozen=True)
class Step:
    tool: str
    args: dict
    input_slot: str | None = None


def understand(text, conversation, assess):
    from .orchestration import pc_intent
    text = action_clause(text).rstrip('.!?')
    if command_negated(text) or re.search(r'["«»`;/\\]|\b(?:или|либо)\b', text):
        return None
    conditional = re.fullmatch(r'(открой\s+.+?),?\s+если\s+(?:он[ао]?\s+)?ещ[её]\s+не\s+(?:запущен[ао]?|работает)', text, re.I)
    if conditional:
        assessment = assess(conditional[1])
        if assessment.grant and assessment.grant.name == 'open_app':
            return [Step('apps.open_if_stopped', {'app_id': assessment.grant.arguments['app']})]
        return []
    clauses = re.split(r'\s*,?\s+(?:и\s+(?=открой|покажи)|(?:а\s+)?(?:потом|затем)\s+)', text, flags=re.I)
    if not 2 <= len(clauses) <= 4:
        return None
    steps = []
    for clause in clauses:
        clause = clause.strip(' ,')
        value = normalized(clause)
        previous = steps[-1].tool if steps else None
        if previous == 'files.smart_search' and re.fullmatch(r'открой\s+(?:его|ее|этот файл|эту презентацию)', value):
            steps.append(Step('files.open_selected_file', {}, 'file'))
        elif previous == 'files.smart_search' and re.fullmatch(r'покажи\s*,?\s*(?:где\s+(?:он|она)\s+лежит|его расположение)', value):
            steps.append(Step('files.show_file_metadata', {}, 'file'))
        elif previous == 'files.open_selected_file' and re.fullmatch(r'покажи\s+(?:его|ее)\s+окно', value):
            steps.append(Step('apps.focus_window', {}, 'window'))
        elif search := search_request(clause):
            steps.append(Step(search.name, search.arguments))
        elif ordinal := re.fullmatch(r'открой\s+(\w+)\s+(pdf|пдф|результат|файл)', value):
            if ordinal[1] not in ORDINALS:
                return []
            idx = ORDINALS.index(ordinal[1])
            if idx >= len(conversation.file_results):
                return []
            steps.append(Step('files.open_selected_file', {'file_id': conversation.file_results[idx]},
                              'checked_pdf' if ordinal[2] in ('pdf', 'пдф') else None))
        elif re.match(r'^(?:открой|запусти|переключись|активируй|сфокусируй)\b', value):
            intent, _, _ = pc_intent(clause, conversation, assess(clause))
            if not intent or intent.name not in ('apps.open', 'apps.focus'):
                return []
            steps.append(Step(intent.name, intent.arguments))
        else:
            # Leave historical mixed dialogue plans on their existing route.
            return [] if any(step.tool.startswith('files.') for step in steps) else None
    return steps


def propose(text, steps, generation, chat):
    """The model selects a sequence of declared slots. IDs stay in the executor."""
    declared = [{'slot': i, 'tool': step.tool, 'input_from_previous': step.input_slot in ('file', 'window')}
                for i, step in enumerate(steps, 1)]
    expected = list(range(1, len(steps) + 1))
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['steps'],
              'properties': {'steps': {'type': 'array', 'minItems': 0, 'maxItems': len(steps),
                                       'items': {'type': 'integer', 'enum': expected}}}}
    token = effective_generation.set(replace(generation, reasoning='off', response_tokens=128))
    delta = text_delta.set(None)
    try:
        reply = chat([{'role': 'system', 'content': 'Построй последовательность шагов по запросу. '
                       'Верни JSON со steps: массив номеров подходящих шагов в порядке выполнения. '
                       'Верни пустой массив, если последовательность не выражена однозначно.'},
                      {'role': 'user', 'content': json.dumps({'request': text, 'available': declared}, ensure_ascii=False)}],
                     [], response_format=schema)
    except Exception:
        return 'deterministic'
    finally:
        text_delta.reset(delta)
        effective_generation.reset(token)
    try:
        value = json.loads(reply['content'])
        if (type(value) is dict and set(value) == {'steps'} and type(value['steps']) is list
                and all(type(item) is int for item in value['steps']) and value['steps'] == expected):
            return 'LLM'
    except (ValueError, TypeError, KeyError):
        pass
    return None


def prepare(prepared, authorized, assess, chat=None):
    steps = understand(prepared.text, prepared.conversation, assess)
    if steps is None:
        return False
    base = prepared.initial
    if not steps:
        base.update(engine='validation', answer='Уточни шаги или сначала выбери нужный файл и приложение.')
        return True
    if not authorized:
        base.update(engine='action-review', answer='Проверь и подтверди последовательность.', confirmation_required=True)
        return True
    source = propose(prepared.text, steps, prepared.generation, chat) if chat else 'deterministic'
    if source is None:
        base.update(engine='validation', answer='Порядок шагов не прошёл проверку. Действия не начаты.')
        return True
    results, trace, messages = [], [], []
    previous = None
    stopped = False
    for number, step in enumerate(steps, 1):
        row = {'step': number, 'intent': step.tool, 'selected_tool': step.tool, 'source': source}
        trace.append(row)
        if stopped:
            row['actual_result'] = 'skipped'
            messages.append(f'{number}. Пропущено: предыдущий шаг не подтверждён.')
            continue
        try:
            check_cancelled()
            result = execute(step, previous, prepared.conversation.id)
        except ValueError:
            result = refused(step.tool, None, 'Выполнение прервано или истекло время.', status='cancelled')
        previous = result.data or {}
        if result.success and result.action.startswith('files.') and previous.get('file_id'):
            prepared.reference = Reference('file', previous['file_id'])
        elif result.success and 'app_id' in step.args:
            prepared.reference = Reference('application', step.args['app_id'])
        result_data = result.to_dict()
        results.append(result_data)
        row.update(actual_result=result.execution_status, observed_state=result.observed_state, failure_reason=result.error)
        messages.append(f'{number}. {result.status_text}')
        stopped = not result.success or not observed(result)
    answer = '\n'.join(messages)
    prepared.compose_actions = False
    base.update(engine='natural-actions', answer=answer, status=answer, action_results=results, steps=trace,
                actions=[item['status_text'] for item in results], **output_channels(answer, results))
    return True


def observed(result):
    if result.action == 'files.open_selected_file':
        return result.execution_status == 'observed' and bool(result.data and result.data.get('window_id'))
    if result.execution_status == 'observed':
        return not (result.action == 'files.smart_search' and not result.data.get('scan_complete'))
    return result.action == 'apps.open' and result.observed_state in ('foreground_window', 'visible_window', 'running_process', 'background')


def execute(step, previous, owner):
    from .file_access import FileAccessError, file_access
    args = dict(step.args)
    if step.input_slot == 'file':
        args['file_id'] = previous['file_id']
    elif step.input_slot == 'window':
        from .capabilities import _windows
        try:
            current = file_access.selected_info(owner, previous['file_id'])
        except (FileAccessError, OSError):
            current = None
        window_id = previous.get('window_id')
        if not current or not window_id or _windows().document_window(current['path']) != window_id:
            return refused(step.tool, None, 'Связь документа с окном больше не подтверждается.', status='stale_target')
        args['window_id'] = window_id
    elif step.input_slot == 'checked_pdf':
        try:
            info = file_access.selected_info(owner, args['file_id'])
        except (FileAccessError, OSError):
            return refused(step.tool, None, 'Результат устарел. Повтори поиск.', status='stale_target')
        if not info['filename'].casefold().endswith('.pdf'):
            return refused(step.tool, None, 'Указанный результат не PDF. Сначала найди PDF.', status='wrong_file_type')
    intent = ToolIntent(step.tool, args)
    result = registry.execute(intent, intent, owner)
    if step.tool == 'files.open_selected_file' and result.execution_status == 'request_accepted':
        return observe_document(result, owner)
    return result


def observe_document(result, owner):
    from .capabilities import _windows
    from .file_access import file_access
    from .hyprland_windows import available
    if not available() or not file_access._linux_portal:
        return result
    from time import monotonic, sleep
    deadline = monotonic() + 5
    while monotonic() < deadline:
        try:
            check_cancelled()
            data = file_access.selected_info(owner, result.data['file_id'])
        except (ValueError, OSError):
            break
        window_id = _windows().document_window(data['path'])
        if window_id:
            return replace(result, execution_status='observed', observed_state='visible_window',
                           status_text='Проверенное окно документа обнаружено.',
                           data={**result.data, 'window_id': window_id})
        sleep(.3)
    return result
