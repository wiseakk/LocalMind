"""Explicit, local workspace grants. Selecting a directory does not scan it."""
from contextlib import closing, contextmanager
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from threading import Lock

from .file_access import _checked, _directory_fd
from .paths import APP_ROOT, DATA_ROOT, PRIVATE, python_runtime
from .personal_permissions import ordinary_path


class WorkspaceError(ValueError):
    pass


def allowed_path(path):
    # Opt-in project reading includes this checkout's source code. The priority
    # exclusions still apply to state, installation, secrets and build products.
    blocked = {'.cache', '__pycache__', '.venv', 'venv', 'node_modules', 'dist', 'build',
               'target', '.test-artifacts', 'runtime', 'models', 'offline-assets', 'private'}
    if any(part.casefold() in blocked or part.startswith('.') and part != '.github'
           for part in path.parts if part != path.anchor):
        return False
    if ordinary_path(path):
        return True
    if not path.is_relative_to(APP_ROOT) or path.is_relative_to(DATA_ROOT):
        return False
    # Reuse the central secret rules without its special APP_ROOT exclusions.
    return ordinary_path(Path('/tmp') / path.relative_to(APP_ROOT))


class Workspaces:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.lock = Lock()
        self.jobs = {}

    @contextmanager
    def registry(self):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(self.directory / 'grants.sqlite')) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('''CREATE TABLE IF NOT EXISTS workspaces (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, root TEXT UNIQUE NOT NULL,
                device INTEGER NOT NULL, inode INTEGER NOT NULL, granted INTEGER NOT NULL,
                updated REAL, count INTEGER DEFAULT 0)''')
            yield db

    def list(self):
        with self.lock, self.registry() as db:
            rows = [dict(row) for row in db.execute('SELECT id,name,root,granted,updated,count FROM workspaces ORDER BY name,id')]
            for row in rows:
                job = self.jobs.get(row['id'])
                row.update(job.public() if job else {'status': 'ready' if row['updated'] else 'idle'})
                if not row['granted']:
                    row.update(status='revoked', count=0, updated=None)
            return rows

    def grant(self, root):
        if sys.platform != 'linux':
            raise WorkspaceError('Подключение пространства доступно в Linux Desktop.')
        path = _checked(Path(root))
        home = Path.home()
        if (path in (Path('/'), Path('/tmp')) or path == home or path in home.parents
                or not allowed_path(path) or DATA_ROOT.is_relative_to(path)
                or PRIVATE.is_relative_to(path) or (path.is_relative_to('/home') and not path.is_relative_to(home))):
            raise WorkspaceError('Выбери конкретную папку проекта.')
        with _directory_fd(path) as fd:
            identity = os.fstat(fd)
            if identity.st_uid != os.getuid():
                raise WorkspaceError('Папка принадлежит другому пользователю.')
        key = secrets.token_hex(16)
        with self.lock, self.registry() as db:
            old = db.execute('SELECT id,granted,device,inode FROM workspaces WHERE root=?', (str(path),)).fetchone()
            if old:
                if old['granted'] and (old['device'], old['inode']) == (identity.st_dev, identity.st_ino):
                    return old['id']
                previous_job = self.jobs.get(old['id'])
                if previous_job:
                    previous_job.cancel.set()
                self.index_path(old['id']).unlink(missing_ok=True)
                db.execute('DELETE FROM workspaces WHERE id=?', (old['id'],))
            if db.execute('SELECT count(*) FROM workspaces').fetchone()[0] >= 64:
                raise WorkspaceError('Лимит 64 рабочих пространства. Удали неиспользуемое пространство.')
            db.execute('INSERT INTO workspaces VALUES (?,?,?,?,?,1,NULL,0)',
                       (key, path.name, str(path), identity.st_dev, identity.st_ino))
        return key

    def granted(self, key):
        with self.registry() as db:
            row = db.execute('SELECT * FROM workspaces WHERE id=? AND granted=1', (key,)).fetchone()
        if row is None:
            raise WorkspaceError('Доступ к этому пространству не выдан или отозван.')
        with _directory_fd(Path(row['root'])) as fd:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != (row['device'], row['inode']):
                raise WorkspaceError('Папка проекта заменена. Подключи её повторно.')
        return row

    def index_path(self, key):
        if len(key) != 32 or any(char not in '0123456789abcdef' for char in key):
            raise WorkspaceError('Неизвестное пространство.')
        return self.directory / (key + '.sqlite')

    def revoke(self, key, *, delete=False):
        path = self.index_path(key)
        with self.lock:
            job = self.jobs.get(key)
            if job:
                job.cancel.set()
            with self.registry() as db:
                if delete:
                    db.execute('DELETE FROM workspaces WHERE id=?', (key,))
                else:
                    db.execute('UPDATE workspaces SET granted=0,updated=NULL,count=0 WHERE id=?', (key,))
            # Database uses rollback journaling; indexer stages data separately.
            for item in (path, path.with_name(path.name + '-journal')):
                item.unlink(missing_ok=True)


manager = Workspaces(PRIVATE / 'workspaces')
_picker = Lock()


def choose_directory():
    if sys.platform != 'linux' or not (os.environ.get('WAYLAND_DISPLAY') or os.environ.get('DISPLAY')):
        raise WorkspaceError('Системный выбор папки недоступен в этом сеансе.')
    if not _picker.acquire(blocking=False):
        raise WorkspaceError('Диалог выбора папки уже открыт.')
    try:
        result = subprocess.run([str(python_runtime()), '-m', 'localmind.workspace_picker'],
                                capture_output=True, timeout=120, check=False)
        if result.returncode or len(result.stdout) > 4096:
            raise WorkspaceError('Не удалось открыть системный выбор папки.')
        import json
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        if isinstance(exc, WorkspaceError):
            raise
        raise WorkspaceError('Не удалось завершить системный выбор папки.') from exc
    finally:
        _picker.release()
