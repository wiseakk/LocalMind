"""Explicit, bounded conversation exports. Only approved diagnostic fields."""
import base64
from io import BytesIO
import json
import re
from zipfile import ZipFile, ZIP_DEFLATED

from .attachments import ImageAttachment

MAX_EXPORT_BYTES = 64 * 1024 * 1024
MIME_TYPES = {'md': 'text/markdown', 'txt': 'text/plain', 'json': 'application/json', 'zip': 'application/zip'}


def metadata(final):
    def identifier(value):
        return value if isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9._:/-]{1,240}', value) else None

    metrics = final.get('metrics') or {}
    fields = ('prompt_eval_count', 'eval_count', 'tokens_per_second', 'load_ms', 'ollama_ms')
    return {
        'request_id': identifier(final.get('request_id')),
        'engine': identifier(final.get('engine')),
        'model': identifier(final.get('actual_model')),
        'metrics': {key: metrics[key] for key in fields if type(metrics.get(key)) in (int, float)},
        'actions': [{'action': identifier(row.get('action')), 'status': identifier(row.get('execution_status')),
                     'success': row.get('success') is True} for row in final.get('action_results', []) if isinstance(row, dict)],
        'attachments': [{'id': identifier(source.get('id')), 'kind': source.get('kind')}
                        for source in final.get('context_sources', []) if isinstance(source, dict)
                        and source.get('kind') in ('image', 'document') and isinstance(source.get('id'), str)
                        and re.fullmatch(r'[a-zA-Z0-9_-]{32,64}', source['id'])],
    }


def encode(data, format, include_diagnostics, include_images):
    rows, files = [], {}
    for message in data['messages']:
        row = dict(message)
        information = row.pop('metadata', {})
        row['attachment_ids'] = [source['id'] for source in information.get('attachments', [])]
        if include_diagnostics and information:
            rows.append({'message_id': row['id'], **information})
        message.update(row)
        message.pop('metadata', None)
    attachments = data.pop('available')
    for key in sorted({item for row in data['messages'] for item in row['attachment_ids']} | set(attachments)):
        image = attachments.get(key)
        entry = {'id': key, 'status': 'unavailable'}
        if isinstance(image, ImageAttachment):
            entry.update(status='excluded', name=image.name)
            if format == 'zip' and include_images:
                path = f'attachments/{key}.jpeg'
                files[path] = base64.b64decode(image.encoded, validate=True)
                entry.update(status='included', path=path, representation='normalized JPEG')
        elif image is not None:
            entry.update(status='metadata_only', name=image.name)
        data['attachments'].append(entry)
    if include_diagnostics:
        data['diagnostics'] = rows
    if sum(map(len, files.values())) > MAX_EXPORT_BYTES:
        raise ValueError('Архив слишком большой. Экспортируй только текст.')
    title = data['title'].replace('\n', ' ').replace('\r', ' ')
    md, txt = ['# '+title], [title]
    manifest = {row['id']: row for row in data['attachments']}
    for row in data['messages']:
        heading = ('Вы' if row['role'] == 'user' else 'LocalMind') + ' · ' + (row['created_at'] or 'время неизвестно')
        md.extend((f'## {heading}', row['content']))
        txt.extend((heading, row['content']))
        for key in row['attachment_ids']:
            path = manifest[key].get('path')
            if path:
                md.append(f'[Снимок {key}]({path})')
    if manifest:
        md.append('## Вложения')
        txt.append('Вложения')
        state_labels = {'unavailable': 'больше недоступно', 'excluded': 'копия не включена',
                        'metadata_only': 'только метаданные'}
        for key, entry in manifest.items():
            path = entry.get('path')
            if path:
                md.append(f'- [Копия изображения {key}]({path})')
            else:
                description = state_labels.get(entry['status'], 'нет копии')
                md.append(f'- `{key}` — {description}')
                txt.append(f'{key} — {description}')
    if include_diagnostics and format in ('md', 'txt'):
        md.extend(('## Диагностика', '~~~json', json.dumps(rows, ensure_ascii=False, indent=2), '~~~'))
        txt.extend(('Диагностика', json.dumps(rows, ensure_ascii=False, indent=2)))
    markdown = '\n\n'.join(md).encode()
    if format == 'md':
        return markdown
    if format == 'txt':
        return '\n\n'.join(txt).encode()
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode()
    if format == 'json':
        return payload
    output = BytesIO()
    with ZipFile(output, 'w', compression=ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr('conversation.md', markdown)
        archive.writestr('conversation.json', payload)
        if include_diagnostics:
            archive.writestr('diagnostics.jsonl', ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))
        for path, content in files.items():
            archive.writestr(path, content)
    return output.getvalue()
