"""Bounded matching and natural-language intents for local file search."""
from datetime import date, datetime, time, timedelta
from difflib import SequenceMatcher
import re
import unicodedata

PRESENTATIONS = frozenset(('.ppt', '.pptx', '.odp'))
FORMATS = ('any', 'presentation', 'document', 'pdf', 'txt', 'md', 'docx', 'csv', 'json', 'tsv')
SEARCH_ARGS = ('mode', 'query', 'format', 'scope', 'sort_by', 'day')
METADATA_FORMATS = {
    'archive': frozenset(('.zip', '.7z', '.rar', '.tar', '.gz', '.bz2', '.xz')),
    'image': frozenset(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.svg', '.heic', '.avif')),
}
FORMAT_WORDS = {
    'pdf': r'pdf|пдф\w*', 'zip': r'zip|зип\w*', '7z': r'7z', 'rar': r'rar|рар\w*',
    'archive': r'архив\w*', 'png': r'png', 'jpg': r'jpe?g', 'webp': r'webp',
    'image': r'картинк\w*|изображени\w*|фото\w*',
    'presentation': r'презентаци\w*',
}
DOWNLOADS = r'загрузк\w*|downloads?|даунлоад\w*|скач[аи]\w*'
SEARCH_LANGUAGE = r'найди|найдите|поищи|поищите|покажи|покажите|где|какие|отыщ\w*|ищи|выведи'


def file_search_hints(text):
    """Identify a read-only search domain and constraints expressed by the user."""
    def has(pattern):
        return re.search(r'\b(?:' + pattern + r')\b', text, re.I)

    if not has(SEARCH_LANGUAGE) or has(r'откр\w*|удал\w*|перемести|запуст\w*|переименуй|закрой'):
        return None
    if has(r'если|когда|якобы|например|допустим'):
        return None
    if has(r'как|что такое') and not has(r'найди|поищи|покажи|отыщи'):
        return None
    formats = [key for key, pattern in FORMAT_WORDS.items() if has(pattern)]
    specific = [key for key in formats if key in ('pdf', 'zip', '7z', 'rar', 'png', 'jpg', 'webp')]
    explicit_extensions = [ext if ext in FORMATS else 'ext:' + ext for ext in
                           (ext.casefold() for ext in
                           re.findall(r'(?<![\w.])\.([a-z0-9]{1,16})(?![\w.])', text, re.I))]
    formats = explicit_extensions or specific or formats
    if not formats and not has(r'файл\w*|документ\w*|' + DOWNLOADS):
        return None
    content = bool(has(r'содержим\w*|внутри|написано|упомина\w*|говорится'))
    recent = bool(has(r'последн\w*|недавно|свеж\w*|вчера'))
    size = bool(has(r'крупн\w*|больш\w*|тяжел\w*'))
    return {
        'mode': ['content' if content else 'name'],
        'format': formats or ['any'],
        'scope': ['downloads' if has(DOWNLOADS) else 'approved'],
        'sort_by': ['size' if size else 'modified' if recent else 'relevance'],
        'day': ['yesterday' if has('вчера') else 'any'],
    }

WORDS = re.compile(r'[^\W_]+', re.UNICODE)


def type_only_request(text):
    """Detect listing requests that do not specify a name or topic."""
    vocabulary = '|'.join((SEARCH_LANGUAGE, DOWNLOADS, *FORMAT_WORDS.values(),
                           r'в|из|на|у|по|мне|я|мой|моя|мои|моих|пожалуйста|папк\w*|'
                           r'файл\w*|документ\w*|последн\w*|свеж\w*|недавно|вчера|'
                           r'больш\w*|тяжел\w*|крупн\w*|сам\w*|измен[её]н\w*'))
    remainder = re.sub(r'(?<![\w.])\.[a-z0-9]{1,16}(?![\w.])', '', text, flags=re.I)
    return not words(re.sub(r'\b(?:' + vocabulary + r')\b', '', remainder, flags=re.I))


def normalized(value):
    return unicodedata.normalize('NFKC', value).casefold().replace('ё', 'е')


def words(value):
    return WORDS.findall(normalized(value))


def same_word(left, right):
    if left == right:
        return 100
    # Common inflections without applying typo matching to document text.
    prefix = min(len(left), len(right)) - 2
    if prefix >= 4 and abs(len(left) - len(right)) <= 2 and left[:prefix] == right[:prefix]:
        return 85
    return 0


def filename_score(query, path, root):
    terms = words(query)
    if not terms:
        return 0
    name = normalized(path.stem)
    relative = normalized(str(path.relative_to(root)))
    tokens = words(relative)
    scores = []
    for term in terms:
        if term in name:
            scores.append(100)
        elif term in relative:
            scores.append(90)
        else:
            score = max((same_word(term, token) or
                         (75 if len(term) >= 5 and SequenceMatcher(None, term, token).ratio() >= .8 else 0)
                         for token in tokens), default=0)
            if not score:
                return 0
            scores.append(score)
    return sum(scores) // len(scores)


def content_match(query, text):
    terms = words(query)
    if not terms:
        return None
    # A phrase must appear in the extracted text in order and without skipped words.
    tokens = list(WORDS.finditer(text))
    for position, token in enumerate(tokens):
        if not same_word(terms[0], normalized(token.group())):
            continue
        window = tokens[position:position + len(terms)]
        if len(window) != len(terms):
            break
        scores = [same_word(term, normalized(actual.group())) for term, actual in zip(terms, window)]
        if all(scores):
            start, end = token.start(), window[-1].end()
            excerpt = ' '.join(text[max(0, start - 70):min(len(text), end + 100)].split())
            return sum(scores) // len(scores), excerpt[:400]
    return None


def yesterday():
    today = date.today()
    return tuple(datetime.combine(day, time.min).timestamp() for day in (today - timedelta(days=1), today))


def search_request(text):
    """Ground scope, filters and query in the user's explicit request."""
    from .capabilities import ToolIntent
    text = text.strip().rstrip('.!?').strip()
    text = re.sub(r'^пожалуйста[, ]+', '', text, flags=re.I)
    match = re.fullmatch(r'(?:найди|поищи|покажи|где\s+(?:лежит|находится))\s+(.{1,180})', text, re.I)
    if not match:
        return None
    body = match[1]
    if re.search(r'[/\\;:`"«»]|\b(?:если|когда|а затем|а потом|и открой|и удали)\b', body, re.I):
        return None
    scope = 'approved'
    if selected := re.search(r'\s+в\s+(?:папке\s+)?(загрузках|загрузки|downloads|разреш[её]нных папках)$', body, re.I):
        scope = 'approved' if normalized(selected[1]).startswith('разреш') else 'downloads'
        body = body[:selected.start()]
    elif selected := re.search(r'\s+в\s+папке(?:\s+([\w .()-]{1,80}))?$', body, re.I):
        scope = 'folder:' + normalized(selected[1]) if selected[1] else 'folder'
        body = body[:selected.start()]
    mode, form, sort, day, query = 'name', 'any', 'relevance', 'any', ''
    if found := re.fullmatch(r'(?:файл(?:ы)?|документ(?:ы)?)\s*,?\s*(?:в\s+котор(?:ом|ых)\s+(?:написано|говорится|упоминается)|с\s+упоминанием)\s+(?:про\s+|о\s+)?(.+)', body, re.I):
        mode, query = 'content', found[1]
    elif found := re.fullmatch(r'(?:(последнюю|новую)\s+)?(?:презентацию|презентации)\s+(?:по\s+|про\s+)?(.+)', body, re.I):
        form, query = 'presentation', found[2]
        if found[1]:
            sort = 'modified'
    elif found := re.fullmatch(r'последние\s+(pdf|пдф)(?:[- ]файлы)?', body, re.I):
        form, sort = 'pdf', 'modified'
    elif re.fullmatch(r'(?:документы|файлы),?\s+измен[её]нные\s+вчера', body, re.I):
        form, sort, day = ('document' if body.casefold().startswith('документ') else 'any'), 'modified', 'yesterday'
    elif re.fullmatch(r'самые\s+большие\s+файлы', body, re.I):
        sort = 'size'
    elif found := re.fullmatch(r'(?:файл(?:ы)?|документ(?:ы)?)\s+(?:с\s+именем\s+|под\s+названием\s+)?([\w .()\-]{1,128})', body, re.I):
        # Preserve the legacy singular PDF/ranking grammar.
        if re.fullmatch(r'(?:pdf|пдф)', found[1], re.I):
            return None
        query = found[1]
    else:
        return None
    if len(query) > 128 or (query and not words(query)):
        return None
    return ToolIntent('files.smart_search', dict(zip(SEARCH_ARGS, (mode, query, form, scope, sort, day))))


ORDINALS = ('первый', 'второй', 'третий', 'четвертый', 'пятый', 'шестой',
            'седьмой', 'восьмой', 'девятый', 'десятый')


def followup(text, conversation):
    from .capabilities import ToolIntent
    from .conversations import Reference
    value = normalized(text.strip().rstrip('.!?'))
    ordinal = re.fullmatch(r'открой\s+(\w+)(?:\s+(результат|файл|pdf(?:-файл)?|пдф))?', value)
    if ordinal and ordinal[1] in ORDINALS:
        number = ORDINALS.index(ordinal[1])
        selected = conversation.file_results
        if ordinal[2] and ordinal[2] not in ('результат', 'файл'):
            filenames = getattr(conversation, 'file_result_names', {})
            selected = tuple(key for key in selected if filenames.get(key, '').casefold().endswith('.pdf'))
        if number >= len(selected):
            return None, 'В последнем поиске нет результата с таким номером.', None
        file_id = selected[number]
        return ToolIntent('files.open_selected_file', {'file_id': file_id}), None, Reference('file', file_id)
    if re.fullmatch(r'(?:покажи|сфокусируй|активируй)\s+(?:(?:его|ее)\s+окно|окно\s+(?:этого документа|этого файла))', value):
        ref = conversation.references.get('file') if conversation.focus == 'file' else None
        if ref:
            return ToolIntent('files.focus_selected_document', {'file_id': ref.id}), None, ref
    if re.fullmatch(r'(?:а\s+)?(?:покажи\s+(?:его\s+расположение|где\s+он\s+лежит)|где\s+он\s+лежит|когда\s+он\s+был\s+изменен)', value):
        ref = conversation.references.get('file') if conversation.focus == 'file' else None
        if not ref:
            return None, 'Сначала выбери файл через поиск.', None
        return ToolIntent('files.show_file_metadata', {'file_id': ref.id}), None, ref
    return None, None, None
