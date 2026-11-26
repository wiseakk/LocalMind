"""Local HTTP controls for explicit workspace grants and verified source cards."""
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .workspace_index import source, start
from .workspaces import WorkspaceError, choose_directory, manager


class WorkspaceSelection(BaseModel):
    id: str = Field(pattern=r'^[0-9a-f]{32}$')


def install(app, authorize):
    router = APIRouter(prefix='/api/workspaces')

    @router.get('')
    def listing(x_localmind_key: Annotated[str | None, Header()] = None):
        authorize(x_localmind_key)
        return {'workspaces': manager.list()}

    @router.post('/choose')
    def choose(request: Request, x_localmind_key: Annotated[str | None, Header()] = None):
        authorize(x_localmind_key)
        if not request.headers.get('origin') or request.headers.get('sec-fetch-site') not in (None, 'same-origin'):
            raise HTTPException(403, 'Выбери папку из локального интерфейса.')
        try:
            root = choose_directory()
            return {'id': manager.grant(root) if root else None}
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc) if isinstance(exc, WorkspaceError) else 'Не удалось проверить папку.') from exc

    @router.post('/{operation}')
    def action(operation: str, data: WorkspaceSelection, x_localmind_key: Annotated[str | None, Header()] = None):
        authorize(x_localmind_key)
        try:
            if operation == 'index':
                return start(manager, data.id).public()
            if operation == 'cancel':
                with manager.lock:
                    job = manager.jobs.get(data.id)
                    if job and job.status == 'indexing':
                        job.cancel.set()
                return {'ok': True}
            if operation in ('revoke', 'delete'):
                manager.revoke(data.id, delete=operation == 'delete')
                return {'ok': True}
            raise HTTPException(404, 'Неизвестная операция.')
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc) if isinstance(exc, WorkspaceError) else 'Пространство недоступно.') from exc

    @router.get('/{key}/source/{source_id}')
    def get_source(key: str, source_id: str, x_localmind_key: Annotated[str | None, Header()] = None):
        authorize(x_localmind_key)
        try:
            return source(manager, key, source_id)
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc) if isinstance(exc, WorkspaceError) else 'Источник недоступен.') from exc

    app.include_router(router)
