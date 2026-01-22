from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from app.models.schemas import TaskRequest, TaskResponse
from app.api.dependencies import verify_token
from app.services.worker_manager import WorkerManager
from app.core.logger import logger

router = APIRouter()


def get_worker_manager(request: Request) -> WorkerManager:
    """Получить экземпляр WorkerManager из состояния приложения.

    Args:
        request: FastAPI запрос.

    Returns:
        Экземпляр WorkerManager.

    Raises:
        HTTPException: Если WorkerManager не инициализирован.
    """
    worker_manager = getattr(request.app.state, 'worker_manager', None)
    if worker_manager is None:
        raise HTTPException(
            status_code=503,
            detail="Service unavailable: WorkerManager not initialized"
        )
    return worker_manager


@router.get("/get", response_model=TaskResponse)
async def scrape(
    url: str = Query(...),
    timeout: int = Query(30),
    selector: Optional[str] = Query(None),
    spider: Optional[str] = Query('spider_default'),
    worker_manager: WorkerManager = Depends(get_worker_manager),
    cookies: Optional[str] = Query(None),
    _token: str = Depends(verify_token),
):
    """Эндпоинт для скрейпинга веб-страниц.

    Выполняет загрузку страницы через пул браузеров OctoBrowser.

    Args:
        url: URL страницы для скрейпинга.
        timeout: Таймаут загрузки в секундах (по умолчанию 30).
        selector: CSS селектор для ожидания элемента (необязательно).
        spider: Имя пула браузеров (по умолчанию 'spider_default').
        worker_manager: Менеджер браузеров.
        cookies: Куки для запроса (необязательно).
        _token: Токен аутентификации.

    Returns:
        Ответ с HTML содержимым, куками и статусом.

    Raises:
        HTTPException: При ошибках обработки запроса.
    """
    logger.info(
        f"Processing scrape request url={url} timeout={timeout} "
        f"selector={selector} spider={spider}"
    )

    request = TaskRequest(url=url, timeout=timeout,
                          selector=selector, cookies=cookies)
    try:
        result = await worker_manager.process_task(request, pool=spider)
        if result:
            logger.info(f"Scrape request completed successfully url={url} "
                        f"status_code={result.status_code} "
                        f"html_length={len(result.html)}")
            return result
        else:
            raise HTTPException(
                status_code=502,
                detail="Browser processing failed: no result returned"
            )
    except ConnectionError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Browser connection error: {e}"
        ) from e
    except TimeoutError as e:
        raise HTTPException(
            status_code=408,
            detail=f"Request timeout: {e}"
        ) from e
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error: {e}"
        ) from e
