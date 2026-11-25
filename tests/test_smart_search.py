from datetime import datetime, timedelta
import os

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from localmind.agent import prepare_reply
from localmind.conversations import Conversation
from localmind.file_access import FileAccess


def write_pdf(path, text):
    writer = PdfWriter()
    page = writer.add_blank_page(400, 300)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    stream = DecodedStreamObject()
    stream.set_data(f'BT /F1 12 Tf 25 120 Td ({text}) Tj ET'.encode('ascii'))
    page.replace_contents(stream)
    writer.write(path)


def populate(root):
    nested = root / 'Школа'
    nested.mkdir()
    presentation = nested / 'Физика — практика.pptx'
    presentation.write_bytes(b'Metadata-only fixture for presentation search')
    old = root / 'LocalMind guide.pdf'
    new = root / 'Механические колебания.pdf'
    write_pdf(old, 'A study of mechanical oscillations in the laboratory.')
    write_pdf(new, 'This document is about plants.')
    yesterday = datetime.now() - timedelta(days=1)
    os.utime(old, (yesterday.timestamp(), yesterday.timestamp()))
    (nested / 'Материалы.md').write_text('Тема: механические колебания маятника.', encoding='utf-8')
    (nested / 'Локальный опыт.txt').write_text('Говорим о механических колебаниях.', encoding='utf-8')
    (nested / 'ложный.txt').write_text('Механические часы показывают колебания температуры.', encoding='utf-8')
    (nested / 'secret.txt').write_text('Механические колебания. Не показывать.', encoding='utf-8')
    big = nested / 'samples.bin'
    with big.open('wb') as out:
        out.truncate(65 * 1024 * 1024)
    return presentation, old, new, big


def run_turn(conversation, text, *, llm_first=False):
    turn = prepare_reply(text, actions_authorized=True, compose_actions=False,
                         conversation=conversation, llm_first=llm_first)
    conversation.remember(text, turn.initial, turn.reference)
    return turn.initial['action_results'][0]


def test_russian_queries_against_real_files(tmp_path, monkeypatch):
    presentation, old, new, big = populate(tmp_path)
    opened = []
    access = FileAccess(lambda: tmp_path, opener=opened.append)
    access.set_personal_mode(True, [str(tmp_path)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    conversation = Conversation('owner', 0)

    result = run_turn(conversation, 'Найди презентацию по физике')
    assert [row['path'] for row in result['data']['files']] == [str(presentation)]
    result = run_turn(conversation, 'Где лежит файл LocalMind?')
    assert result['data']['path'] == str(old)
    result = run_turn(conversation, 'Найди файл LoclMind')
    assert 0 < result['data']['relevance'] < 100
    result = run_turn(conversation, 'Покажи последние PDF в загрузках')
    assert [row['path'] for row in result['data']['files']] == [str(new), str(old)]
    result = run_turn(conversation, 'Открой второй результат')
    assert result['execution_status'] == 'request_accepted'
    assert opened == [old]
    result = run_turn(conversation, 'Покажи его расположение')
    assert result['data']['path'] == str(old)
    result = run_turn(conversation, 'А когда он был изменён?')
    assert 'Изменён' in result['status_text']
    result = run_turn(conversation, 'Найди документы, изменённые вчера')
    assert [row['path'] for row in result['data']['files']] == [str(old)]
    result = run_turn(conversation, 'Найди файл, в котором написано про механические колебания')
    excerpts = {row['filename']: row['excerpt'] for row in result['data']['files']}
    assert excerpts == {'Материалы.md': 'Тема: механические колебания маятника.',
                        'Локальный опыт.txt': 'Говорим о механических колебаниях.'}
    result = run_turn(conversation, 'Найди документ, в котором говорится о mechanical oscillations')
    assert result['data']['files'][0]['path'] == str(old)
    assert 'mechanical oscillations' in result['data']['files'][0]['excerpt']
    result = run_turn(conversation, 'Покажи самые большие файлы в папке')
    assert result['data']['files'][0]['path'] == str(big)


def test_search_only_does_not_read_and_revoke_invalidates_references(tmp_path, monkeypatch):
    source = tmp_path / 'Колебания.txt'
    source.write_text('Механические колебания', encoding='utf-8')
    access = FileAccess(lambda: tmp_path)
    access.personal_mode.configure('restricted', [str(tmp_path)], ['search'])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    conversation = Conversation('owner', 0)
    result = run_turn(conversation, 'Найди файл Колебания')
    file_id = result['data']['file_id']
    assert result['data']['sha256'] is None
    assert not access.open_selected('other', file_id).success
    result = run_turn(conversation, 'Найди файл, в котором написано про механические колебания')
    assert not result['success'] and 'без разрешения на чтение' in result['error']
    assert not run_turn(conversation, 'Открой второй')['success']
    access.set_personal_mode(False)
    assert not access.open_selected('owner', file_id).success


def test_named_roots_and_unsafe_targets(tmp_path, monkeypatch):
    import pytest
    from localmind.file_access import FileAccessError

    permitted = tmp_path / 'Материалы'
    permitted.mkdir()
    second = tmp_path / 'Архив'
    second.mkdir()
    private = tmp_path / 'unapproved.txt'
    private.write_text('Механические колебания.', encoding='utf-8')
    doc = permitted / 'План.md'
    doc.write_text('Механические колебания.', encoding='utf-8')
    if os.name != 'nt':
        (permitted / 'Ссылка.txt').symlink_to(private)
        os.link(private, permitted / 'Копия.txt')
    access = FileAccess(lambda: permitted)
    access.set_personal_mode(True, [str(permitted), str(second)])
    monkeypatch.setattr('localmind.file_access.file_access', access)
    conversation = Conversation('owner', 0)
    ambiguous = run_turn(conversation, 'Покажи самые большие файлы в папке')
    assert not ambiguous['success'] and 'Уточни' in ambiguous['error']
    scoped = run_turn(conversation, 'Покажи самые большие файлы в папке Материалы')
    assert [row['path'] for row in scoped['data']['files']] == [str(doc)]
    key = scoped['data']['file_id']
    with pytest.raises(FileAccessError):
        access.selected_info('another-chat', key)
    doc.write_text('Новый текст.', encoding='utf-8')
    with pytest.raises(FileAccessError, match='изменился'):
        access.selected_info(conversation.id, key)
