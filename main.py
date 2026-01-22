import asyncio
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.api.router import api_router
from app.core.config import settings
from app.core.logger import logger
from app.services.worker_manager import WorkerManager


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Управление жизненным циклом приложения:
    инициализация и очистка ресурсов.
    """
    logger.info("Запуск, инициализация WorkerManager...")
    worker_manager = WorkerManager(settings.count_workers)

    # ВАЖНО: Указывайте правильные названия пулов браузеров!
    # Названия должны соответствовать префиксу title профилей в OctoBrowser
    # Например, если профили называются 'ozon_1', 'ozon_2',
    # 'wildberries_1' и т.д., то указываем пулы: ['ozon', 'wildberries']
    pool_names = ['ozon', 'wildberries']
    if not pool_names:
        logger.error(
            "❌ ОШИБКА: Не указаны названия пулов браузеров! "
            "Задайте pool_names в main.py, например: "
            "['ozon', 'wildberries']"
        )
        raise ValueError(
            "Необходимо указать хотя бы один пул браузеров в pool_names"
        )

    logger.info(f"Запуск с пулами браузеров: {pool_names}")
    await worker_manager.start(pool_names)
    # await worker_manager.start_one(ozon)
    app.state.worker_manager = worker_manager
    try:
        yield
    finally:
        logger.info("Остановка, очистка ресурсов...")
        try:
            await asyncio.wait_for(
                worker_manager.cleanup(),
                timeout=30.0
            )
            await asyncio.wait_for(
                worker_manager.octo_api.close(),
                timeout=5.0
            )
        except asyncio.TimeoutError:
            logger.error("Таймаут очистки превышен")
        except Exception as e:
            logger.error(f"Ошибка при очистке: {e}")

        await asyncio.sleep(0.5)
        logger.info("Остановка завершена")


app = FastAPI(
    title="OctoBrowser Service",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(api_router)


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level,
        reload=False,
        timeout_graceful_shutdown=60,
    )
