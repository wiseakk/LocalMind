"""Management routes inherit the existing trusted server middleware."""
from typing import Literal
import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from .download_errors import record_download_error, diagnostics
from pydantic import BaseModel, Field
from . import model_catalog as catalog
from .model_benchmark import benchmarks, BenchmarkBusy

router = APIRouter(prefix='/api/models')


class ModelRemoval(BaseModel):
    model_config = {'extra': 'forbid'}
    model: str
    digest: str = Field(pattern=r'^(?:sha256:)?[a-f0-9]{64}$')
    confirmed: Literal[True]


@router.post('/remove')
def remove_model(data: ModelRemoval):
    from .agent import _inference_slot, _local_ollama_url
    from .download_store import ACTIVE
    from .model_manager import installed_detail, manager, ollama_json

    try:
        with _inference_slot(), catalog.downloads.lock:
            if manager.active == data.model:
                raise ValueError('Сначала выбери другую модель в настройках.')
            tags = ollama_json('GET', 'tags').get('models', [])
            known = installed_detail(data.model, tags)
            if known.get('digest') != data.digest:
                raise ValueError('Модель изменилась. Обнови каталог и подтверди повторно.')
            loaded = ollama_json('GET', 'ps').get('models')
            if not isinstance(loaded, list) or any(row.get('name') == data.model for row in loaded):
                raise ValueError('Убедись, что модель выгружена, и повтори.')
            if any(row['status'] in ACTIVE for row in catalog.downloads.snapshot()):
                raise ValueError('Дождись завершения текущей загрузки.')
            with httpx.Client(timeout=12, trust_env=False, follow_redirects=False) as client:
                response = client.request('DELETE', _local_ollama_url() + '/api/delete', json={'model': data.model})
                response.raise_for_status()
            remaining = ollama_json('GET', 'tags').get('models')
            if not isinstance(remaining, list) or any(row.get('name') == data.model for row in remaining):
                raise ValueError('Сервис пока не подтвердил удаление. Обнови список моделей.')
        return {'removed': True}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (httpx.HTTPError, OSError, TypeError, AttributeError) as exc:
        raise HTTPException(503, 'Не удалось подтвердить удаление модели. Проверь подключение и обнови каталог.') from exc


@router.get('/catalog')
def catalog_list(context: int = 4096):
    try:
        return {'models': catalog.curated(context), 'source': 'ollama', 'network': False}
    except (ValueError, TypeError):
        raise HTTPException(422, 'Недопустимые параметры каталога.')


@router.get('/hub/search')
def hub_search(query: str = Query(min_length=1, max_length=100)):
    try:
        return {'models': catalog.search_hub(query)}
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        cause = record_download_error(exc, 'hf_search')
        return JSONResponse({'detail': cause['message'], 'diagnostic': cause}, status_code=503)


@router.get('/hub/variants')
def hub_variants(repo: str = Query(min_length=3, max_length=193), context: int = 4096):
    try:
        return {'models': catalog.hub_variants(repo, context)}
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        cause = record_download_error(exc, 'hf_metadata')
        return JSONResponse({'detail': cause['message'], 'diagnostic': cause}, status_code=409)


class PullRequest(BaseModel):
    source: Literal['ollama', 'huggingface']
    identity: str = Field(min_length=1, max_length=193)
    quantization: str = Field(min_length=1, max_length=16)
    context: Literal[2048, 4096, 8192] = 4096
    accept_license: bool = False
    acknowledge_unknown_disk: bool = False
    fingerprint: str = Field(min_length=64, max_length=64, pattern=r'^[a-f0-9]{64}$')


@router.post('/downloads')
def start_pull(data: PullRequest):
    try:
        return catalog.downloads.start(data.source, data.identity, data.quantization, data.context,
            accept_license=data.accept_license, acknowledge_unknown_disk=data.acknowledge_unknown_disk, fingerprint=data.fingerprint)
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OSError) as exc:
        diagnostic = record_download_error(exc, 'metadata_validation')
        message = str(exc) if isinstance(exc, ValueError) else diagnostic['message']
        return JSONResponse({'detail': message, 'diagnostic': diagnostic}, status_code=409)


@router.get('/downloads')
def list_pulls():
    try:
        jobs = catalog.downloads.snapshot()
        for job in jobs:
            previous = job.get('asr_mirror')
            if isinstance(previous, dict) and previous.get('fingerprint'):
                from .resource_setup import mirror_offer
                offer = mirror_offer(job.get('profile'))
                job['asr_mirror'] = offer if offer and offer['fingerprint'] == previous['fingerprint'] else None
        return {'jobs': jobs}
    except ValueError:
        raise HTTPException(503, 'Журнал загрузок повреждён или недоступен. Восстановите хранилище приложения.')


@router.post('/downloads/{job_id}/cancel')
def cancel_pull(job_id: str):
    try:
        job = catalog.downloads.snapshot(job_id)
        if job.get('kind') in ('asr', 'tts'):
            from .resource_setup import cancel
            return cancel(job_id)
        if job.get('kind') == 'llm_offline':
            from .offline_model import cancel
            return cancel(job_id)
        return catalog.downloads.cancel(job_id)
    except ValueError:
        raise HTTPException(409, 'Задача уже завершена или недоступна. Обновите список.')


class BenchmarkRequest(BaseModel):
    models: list[str] = Field(min_length=1, max_length=2)


@router.post('/benchmarks')
def start_benchmark(data: BenchmarkRequest):
    try:
        return benchmarks.start(data.models)
    except BenchmarkBusy:
        raise HTTPException(429, 'Inference занят. Дождитесь окончания ответа, переключения или другого теста.')
    except (httpx.HTTPError, ValueError, TypeError, KeyError, OSError):
        raise HTTPException(409, 'Тест не начат. Выберите разные установленные локальные chat-модели; дождитесь свободного inference и проверьте место для результатов.')


@router.get('/benchmarks')
def list_benchmarks():
    try:
        return {'jobs': benchmarks.snapshot()}
    except (OSError, ValueError):
        raise HTTPException(503, 'История тестов временно недоступна.')


@router.get('/benchmarks/{job_id}')
def benchmark_result(job_id: str):
    try:
        return benchmarks.snapshot(job_id)
    except (ValueError, OSError, KeyError, TypeError):
        raise HTTPException(404, 'Результат теста недоступен.')


@router.post('/benchmarks/{job_id}/cancel')
def cancel_benchmark(job_id: str):
    try:
        return benchmarks.cancel(job_id)
    except ValueError:
        raise HTTPException(409, 'Тест уже завершён или недоступен.')


class RatingRequest(BaseModel):
    model: str = Field(min_length=1, max_length=240)
    rating: int = Field(ge=1, le=5, strict=True)


@router.post('/benchmarks/{job_id}/rating')
def rate_benchmark(job_id: str, data: RatingRequest):
    try:
        return benchmarks.rate(job_id, data.model, data.rating)
    except (ValueError, OSError, KeyError, TypeError):
        raise HTTPException(409, 'Рейтинг не сохранён. Дождитесь завершения теста и выберите протестированную модель.')


@router.post('/downloads/{job_id}/retry')
def retry_pull(job_id: str):
    try:
        job = catalog.downloads.snapshot(job_id)
        if job['status'] not in ('failed', 'interrupted', 'cancelled', 'cancelled_unverified'):
            raise ValueError('Повтор доступен для прерванной или неудачной загрузки.')
        if job.get('kind') in ('asr', 'tts'):
            from .resource_setup import start
            if job.get('asr_source') == 'local':
                raise ValueError('Выберите файл или папку снова.')
            if job.get('asr_source') in ('yandex', 'direct_https', 'verified_files'):
                return start('asr', job['profile'], source=job['asr_source'], fingerprint=job['mirror_fingerprint'])
            return start(job['kind'], **({'profile': job['profile']} if job.get('profile') else {}))
        if job.get('kind') == 'llm_offline':
            from .offline_model import start
            return start(True, expected_artifact=job.get('accepted_artifact'),
                         acknowledge_unknown_disk=job.get('acknowledge_unknown_disk', False), retry=True)
        request = PullRequest(**job['request'])
        return start_pull(request)
    except (ValueError, KeyError, OSError):
        raise HTTPException(409, 'Повтор недоступен. Откройте карточку модели и подтвердите актуальные сведения.')


@router.post('/downloads/{job_id}/dismiss')
def dismiss_pull(job_id: str):
    try:
        return catalog.downloads.journal.dismiss(job_id)
    except (ValueError, KeyError, OSError):
        raise HTTPException(409, 'Нельзя скрыть выполняющуюся или недоступную задачу.')


unified_router = APIRouter(prefix='/api/downloads')
unified_router.add_api_route('', list_pulls, methods=['GET'])
unified_router.add_api_route('/{job_id}/cancel', cancel_pull, methods=['POST'])
unified_router.add_api_route('/{job_id}/retry', retry_pull, methods=['POST'])
unified_router.add_api_route('/{job_id}/dismiss', dismiss_pull, methods=['POST'])
unified_router.add_api_route('/diagnostics', lambda: {'diagnostics': diagnostics()}, methods=['GET'])
