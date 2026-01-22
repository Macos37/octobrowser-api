from fastapi import APIRouter, Depends, Request
from app.services.worker_manager import WorkerManager

router = APIRouter()


def get_worker_manager(request: Request) -> WorkerManager:
    """Получить экземпляр WorkerManager из состояния приложения.

    Args:
        request: FastAPI запрос.

    Returns:
        Экземпляр WorkerManager или None если не инициализирован.
    """
    return getattr(request.app.state, 'worker_manager', None)


@router.get("/health")
async def health_check(
    worker_manager: WorkerManager = Depends(get_worker_manager)
):
    """Эндпоинт проверки здоровья сервиса.

    Проверяет состояние WorkerManager и доступность браузеров.

    Args:
        worker_manager: Менеджер браузеров.

    Returns:
        Словарь со статусом healthy, degraded или unhealthy.
    """
    if not worker_manager:
        return {
            "status": "unhealthy",
            "message": "WorkerManager not initialized"
        }

    status = worker_manager.get_status()

    is_healthy = (
        status["total_browsers"] > 0 and
        status["available_browsers"] > 0
    )

    return {
        "status": "healthy" if is_healthy else "degraded",
        "worker_manager": status
    }


@router.get("/status")
async def get_status(
    worker_manager: WorkerManager = Depends(get_worker_manager)
):
    """Эндпоинт получения детального статуса сервиса.

    Возвращает подробную информацию о состоянии WorkerManager.

    Args:
        worker_manager: Менеджер браузеров.

    Returns:
        Словарь с детальным статусом всех компонентов.
    """
    if not worker_manager:
        return {
            "error": "WorkerManager not initialized"
        }

    return worker_manager.get_status()
