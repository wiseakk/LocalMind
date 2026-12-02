import base64
from io import BytesIO
import json
import os
from pathlib import Path
from zipfile import ZipFile

from PIL import Image

from localmind.attachments import ImageAttachment
from localmind.conversation_export import encode
from localmind.conversations import ConversationStore


def test_archive_reopens_messages_diagnostics_and_real_images(tmp_path):
    store = ConversationStore(path=tmp_path / 'history.sqlite')
    key = store.create()
    image_ids = ['a' * 32, 'b' * 32]
    unavailable = 'c' * 32
    conversation = store.acquire(key)
    try:
        for index, image_id in enumerate(image_ids):
            raster = BytesIO()
            Image.new('RGB', (12, 12), ('blue', 'green')[index]).save(raster, format='JPEG')
            conversation.attachments[image_id] = ImageAttachment(image_id, 'synthetic.jpeg', len(raster.getvalue()),
                base64.b64encode(raster.getvalue()).decode(), 12, 12)
        for index in range(32):
            conversation.remember(f'Вопрос {index}', {
                'answer': f'Ответ {index}\n' + 'Подробный текст. ' * 128,
                'actual_model': 'gemma4:12b-it-q4_K_M', 'engine': 'ollama',
                'metrics': {'load_ms': 100, 'api_key': 'SECRET_VALUE'},
                'action_results': [{'action': 'files.search', 'execution_status': 'permission_required',
                                    'data': {'path': '/private/path'}, 'success': False}],
                'context_sources': [{'kind': 'image', 'id': image_id} for image_id in (*image_ids, unavailable)],
            })
        conversation.remember('Снимок в памяти', {'answer': 'Личный ответ по снимку'}, private=True)
    finally:
        store.release(conversation)
    snapshot = store.export_snapshot(key, include_session=True)
    payload = encode(snapshot, 'zip', True, True)
    if output := os.environ.get('LOCALMIND_TEST_EXPORT'):
        Path(output).write_bytes(payload)
    with ZipFile(BytesIO(payload)) as archive:
        assert archive.testzip() is None
        restored = json.loads(archive.read('conversation.json'))
        assert len(restored['messages']) == 66
        assert [row['content'] for row in restored['messages'][0:64:2]] == [f'Вопрос {i}' for i in range(32)]
        assert restored['messages'][-1]['content'] == 'Личный ответ по снимку'
        markdown = archive.read('conversation.md').decode()
        for image_id in image_ids:
            entry = f'attachments/{image_id}.jpeg'
            assert entry in markdown
            Image.open(BytesIO(archive.read(entry))).verify()
        assert next(row for row in restored['attachments'] if row['id'] == unavailable)['status'] == 'unavailable'
        diagnostic = archive.read('diagnostics.jsonl').decode()
        assert 'permission_required' in diagnostic and 'SECRET_VALUE' not in diagnostic and '/private/path' not in diagnostic
    reopened = ConversationStore(path=tmp_path / 'history.sqlite')
    clean_json = encode(reopened.export_snapshot(key), 'json', False, False)
    assert len(json.loads(clean_json)['messages']) == 64
    assert 'diagnostics' not in json.loads(clean_json)
    for format in ('md', 'txt'):
        assert 'Вопрос 31' in encode(reopened.export_snapshot(key), format, False, False).decode()
