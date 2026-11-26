"""Transactional, bounded source indexing and permission-bound retrieval."""
from contextlib import closing
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
from threading import Event, Thread
import time

from .attachments import AttachmentError, extract_document
from .file_access import _directory_fd
from .workspaces import WorkspaceError, allowed_path

FORMATS = frozenset('.py .js .jsx .ts .tsx .c .h .cc .cpp .hpp .cs .rs .md .txt .json .yaml .yml .toml .pdf'.split())
MAX_FILE = 768 * 1024
MAX_TOTAL = 24 * 1024 * 1024
MAX_ENTRIES = 15000
WORDS = re.compile(r'[\w]+', re.UNICODE)
DECLARATION = re.compile(r'^\s*(?:(?:export|async|pub|static|public|private|internal|virtual)\s+)*'
                         r'(?:def|class|fn|struct|interface|function|enum|trait|record|type)\s+(\w+)')
TYPED_FUNCTION = re.compile(r'^\s*(?:static\s+|public\s+|private\s+|inline\s+|const\s+)*'
                            r'[\w:<>,*&\[\]]+\s+(\w+)\s*\([^;]*\)\s*(?:const\s*)?\{')
SENSITIVE = re.compile(r'-----BEGIN [^-\n]{0,50}PRIVATE KEY-----|\b(?:AKIA[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{30,}|'
                       r'sk-(?:proj-)?[A-Za-z0-9_-]{35,})\b|'
                       r'(?im:\b(?:api[_-]?key|password|client[_-]?secret|access[_-]?token)\s*[:=]\s*["\x27][^"\x27\n]{12,}["\x27])')
STOP = set('the and for this with from how what where какой как где эта этот это она его проект проекта проекте функцию функция функции код найди объясни используется находится устроен расскажи что почему'.split())


@dataclass
class IndexJob:
    cancel: Event = field(default_factory=Event)
    status: str = 'indexing'
    scanned: int = 0
    changed: int = 0
    skipped: int = 0
    elapsed_ms: int = 0
    error: str | None = None

    def public(self):
        return {key: value for key, value in vars(self).items() if key != 'cancel'}


def schema(db):
    db.execute('PRAGMA secure_delete=ON')
    db.execute('CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, stamp TEXT NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS chunks(
        id TEXT PRIMARY KEY, path TEXT, first INTEGER, last INTEGER, body TEXT, symbols TEXT)''')
    db.execute('CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path)')
    try:
        db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(id UNINDEXED,path,symbols,body)')
        return True
    except sqlite3.OperationalError:
        return False


def metadata(info):
    return ':'.join(str(x) for x in (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def text_file(fd, name, expected, suffix):
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or metadata(before) != expected:
            raise WorkspaceError('Файл изменился во время чтения.')
        data = stream.read(MAX_FILE + 1)
        if metadata(os.fstat(stream.fileno())) != expected or len(data) > MAX_FILE:
            raise WorkspaceError('Файл изменился во время чтения.')
    if suffix == '.pdf':
        return extract_document(data, 'workspace.pdf').text
    if b'\0' in data:
        raise WorkspaceError('Двоичный файл исключён.')
    return data.decode('utf-8-sig')


def chunks(text):
    lines = text.splitlines()
    position = 0
    while position < len(lines):
        end = position
        total = 0
        while end < min(position + 40, len(lines)) and total + min(len(lines[end]), 2000) <= 5000:
            total += min(len(lines[end]), 2000) + 1
            end += 1
        fragment = lines[position:end]
        names = [match[1] for line in fragment if (match := DECLARATION.match(line) or TYPED_FUNCTION.match(line))]
        if fragment:
            yield position + 1, end, '\n'.join(line[:2000] for line in fragment), ' '.join(names)
        position = end if end == len(lines) else max(position + 1, end - min(6, (end - position) // 3))


def remove(db, path, fts):
    if fts:
        db.execute('DELETE FROM search WHERE id IN (SELECT id FROM chunks WHERE path=?)', (path,))
    db.execute('DELETE FROM chunks WHERE path=?', (path,))
    db.execute('DELETE FROM files WHERE path=?', (path,))


def scan(db, root, identity, job, fts):
    known = dict(db.execute('SELECT path,stamp FROM files'))
    found = set()
    budget = 0
    deadline = time.monotonic() + 90

    def walk(fd, folder, depth):
        nonlocal budget
        if depth > 24:
            raise WorkspaceError('Слишком глубокое дерево проекта.')
        with os.scandir(fd) as entries:
            for entry in entries:
                job.scanned += 1
                if job.cancel.is_set():
                    raise InterruptedError
                if job.scanned > MAX_ENTRIES or time.monotonic() > deadline:
                    raise WorkspaceError('Лимит обхода. Выбери более узкую папку.')
                path = folder / entry.name
                if not allowed_path(root / path):
                    continue
                info = entry.stat(follow_symlinks=False)
                if info.st_dev != identity[0]:
                    job.skipped += 1
                    continue
                if stat.S_ISDIR(info.st_mode):
                    child = os.open(entry.name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=fd)
                    try:
                        opened = os.fstat(child)
                        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                            raise WorkspaceError('Папка изменилась во время обхода.')
                        walk(child, path, depth + 1)
                    finally:
                        os.close(child)
                    continue
                suffix = path.suffix.casefold()
                if suffix not in FORMATS or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    continue
                if info.st_size > MAX_FILE:
                    job.skipped += 1
                    continue
                budget += info.st_size
                if budget > MAX_TOTAL:
                    raise WorkspaceError('Проект превышает лимит 24 МиБ исходных материалов.')
                name, stamp = path.as_posix(), metadata(info)
                if known.get(name) != stamp:
                    try:
                        source = text_file(fd, entry.name, stamp, suffix)
                    except (AttachmentError, WorkspaceError, UnicodeError, OSError):
                        job.skipped += 1
                        continue
                    if SENSITIVE.search(source):
                        job.skipped += 1
                        continue
                    remove(db, name, fts)
                    db.execute('INSERT INTO files VALUES (?,?)', (name, stamp))
                    for first, last, body, symbols in chunks(source):
                        key = secrets.token_hex(16)
                        db.execute('INSERT INTO chunks VALUES (?,?,?,?,?,?)', (key, name, first, last, body, symbols))
                        if fts:
                            db.execute('INSERT INTO search VALUES (?,?,?,?)', (key, name, symbols, body))
                    job.changed += 1
                found.add(name)

    with _directory_fd(root) as descriptor:
        info = os.fstat(descriptor)
        if (info.st_dev, info.st_ino) != identity:
            raise WorkspaceError('Папка проекта была заменена.')
        walk(descriptor, Path(), 0)
    for missing in known.keys() - found:
        remove(db, missing, fts)
    db.commit()
    return len(found)


def build(manager, key, job):
    started = time.monotonic()
    dest = manager.index_path(key)
    staged = dest.with_suffix('.' + secrets.token_hex(8) + '.pending')
    try:
        with closing(sqlite3.connect(':memory:')) as memory:
            with manager.lock:
                grant = manager.granted(key)
                if dest.is_file():
                    with closing(sqlite3.connect(dest)) as old:
                        old.backup(memory)
            fts = schema(memory)
            count = scan(memory, Path(grant['root']), (grant['device'], grant['inode']), job, fts)
            with manager.lock:
                manager.granted(key)
                if job.cancel.is_set():
                    raise InterruptedError
                with closing(sqlite3.connect(staged)) as output:
                    memory.backup(output)
                os.replace(staged, dest)
                with manager.registry() as db:
                    db.execute('UPDATE workspaces SET updated=?,count=? WHERE id=?', (time.time(), count, key))
                job.status = 'ready'
    except InterruptedError:
        job.status = 'cancelled'
    except (WorkspaceError, ValueError, OSError, sqlite3.Error) as exc:
        job.status = 'cancelled' if job.cancel.is_set() else 'error'
        if job.status == 'error':
            job.error = str(exc) if isinstance(exc, WorkspaceError) else 'Не удалось безопасно обновить индекс.'
    finally:
        staged.unlink(missing_ok=True)
        job.elapsed_ms = round((time.monotonic() - started) * 1000)


def start(manager, key):
    with manager.lock:
        manager.granted(key)
        if any(job.status == 'indexing' for job in manager.jobs.values()):
            raise WorkspaceError('Обновление индекса уже выполняется.')
        job = manager.jobs[key] = IndexJob()
        Thread(target=build, args=(manager, key, job), daemon=True, name='localmind-index').start()
        return job


def live_file(grant, path, stamp):
    root = Path(grant['root'])
    target = root / path
    if not target.is_relative_to(root) or '..' in Path(path).parts or not allowed_path(target):
        return False
    try:
        with _directory_fd(target.parent) as directory:
            info = os.stat(target.name, dir_fd=directory, follow_symlinks=False)
        return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and metadata(info) == stamp
    except OSError:
        return False


def query(manager, key, text='', limit=8):
    started = time.monotonic()
    terms = list(dict.fromkeys(term.casefold() for term in WORDS.findall(text) if len(term) > 1 and term.casefold() not in STOP))[:18]
    path = manager.index_path(key)
    with manager.lock:
        grant = manager.granted(key)
        if not path.is_file():
            raise WorkspaceError('Сначала обнови индекс выбранного пространства.')
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            rows = {}
            def add(sql, args, weight):
                for row in db.execute(sql, args):
                    item = rows.setdefault(row['id'], [row, 0])
                    item[1] += weight
            select = 'SELECT c.*,f.stamp FROM chunks c JOIN files f USING(path)'
            for term in terms:
                add(select + ' WHERE instr(lower(c.path),?)>0 LIMIT 25', (term,), 8)
                add(select + " WHERE instr(' '||lower(c.symbols)||' ',' '||?||' ')>0 LIMIT 25", (term,), 24)
                if len(term) >= 4:
                    add(select + ' WHERE instr(lower(c.symbols),?)>0 LIMIT 25', (term,), 6)
            if terms and db.execute("SELECT 1 FROM sqlite_master WHERE name='search'").fetchone():
                add(select + ' JOIN search s ON s.id=c.id WHERE search MATCH ? ORDER BY bm25(search,0,4,6,1) LIMIT 48',
                    (' OR '.join('"' + term + '"' for term in terms),), 4)
            elif terms:
                for term in terms:
                    add(select + ' WHERE instr(lower(c.body),?)>0 LIMIT 25', (term,), 4)
            else:
                add(select + """ ORDER BY CASE WHEN lower(c.path) LIKE '%readme%' THEN 0
                    WHEN c.path LIKE '%/routes.%' OR c.path LIKE '%/composer.%' OR c.path LIKE '%/launcher.%' THEN 1
                    ELSE 2 END, c.first,length(c.path),c.path LIMIT 48""",
                    (), 1)
            hits, counts = [], {}
            for row, score in sorted(rows.values(), key=lambda item: -item[1]):
                name = row['path']
                if counts.get(name, 0) >= 2 or not live_file(grant, name, row['stamp']):
                    continue
                counts[name] = counts.get(name, 0) + 1
                hits.append({k: row[k] for k in ('id','path','first','last','body','symbols')})
                if len(hits) >= limit:
                    break
        return {'hits': hits, 'ms': round((time.monotonic() - started) * 1000), 'indexed_at': grant['updated']}


def source(manager, key, source_id):
    with manager.lock:
        grant = manager.granted(key)
        path = manager.index_path(key)
        if not path.is_file():
            raise WorkspaceError('Индекс отсутствует.')
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT c.*, f.stamp FROM chunks c JOIN files f USING(path) WHERE c.id=?',
                             (source_id,)).fetchone()
        if not row or not live_file(grant, row['path'], row['stamp']):
            raise WorkspaceError('Источник изменился, отсутствует или недоступен.')
        return {k: row[k] for k in ('id','path','first','last','body','symbols')}


def symbol_calls(manager, key, anchor):
    """Return checked textual call sites, without claiming semantic resolution."""
    declaration = source(manager, key, anchor)
    names = declaration['symbols'].split()
    if len(names) != 1:
        return []
    symbol = names[0]
    pattern = re.compile(r'(?<!\w)' + re.escape(symbol) + r'\s*\(')
    hits, seen = [], set()
    with manager.lock:
        grant = manager.granted(key)
        with closing(sqlite3.connect(manager.index_path(key))) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute('SELECT c.*,f.stamp FROM chunks c JOIN files f USING(path) '
                              'WHERE instr(c.body,?)>0 ORDER BY c.path,c.first LIMIT 300', (symbol,))
            for row in rows:
                if Path(row['path']).suffix.casefold() in ('.md','.txt','.pdf','.json','.toml','.yml','.yaml'):
                    continue
                if not live_file(grant, row['path'], row['stamp']):
                    continue
                for line_no, line in enumerate(row['body'].split('\n'), row['first']):
                    if not pattern.search(line) or line.lstrip().startswith(('#', '//', '*')):
                        continue
                    definition = DECLARATION.match(line) or TYPED_FUNCTION.match(line)
                    identity = (row['path'], line_no)
                    if identity in seen or (definition and definition[1] == symbol):
                        continue
                    seen.add(identity)
                    hits.append({'id': row['id'], 'path': row['path'], 'first': line_no, 'last': line_no,
                                 'symbols': symbol, 'ref': str(len(hits) + 1)})
                    if len(hits) == 10:
                        return hits
    return hits
