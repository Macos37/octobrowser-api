import time
import functools
from app.core.logger import logger


def monitor_performance(func):
    """Декоратор для мониторинга времени выполнения асинхронных функций.

    Логирует время начала, завершения и общую продолжительность выполнения.

    Args:
        func: Асинхронная функция для мониторинга.

    Returns:
        Обернутая функция с мониторингом.
    """
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        start_time = time.perf_counter()
        try:
            result = await func(*args, **kwargs)
            elapsed = time.perf_counter() - start_time
            logger.info(
                f"Performance: {func.__name__} completed in {elapsed:.3f}s"
            )
            return result
        except Exception as e:
            elapsed = time.perf_counter() - start_time
            logger.error(
                f"Performance: {func.__name__} failed after "
                f"{elapsed:.3f}s: {e}"
            )
            raise
    return wrapper


def monitor_sync_performance(func):
    """Декоратор для мониторинга времени выполнения синхронных функций.

    Логирует время начала, завершения и общую продолжительность выполнения.

    Args:
        func: Синхронная функция для мониторинга.

    Returns:
        Обернутая функция с мониторингом.
    """
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        start_time = time.perf_counter()
        try:
            result = func(*args, **kwargs)
            elapsed = time.perf_counter() - start_time
            logger.debug(
                f"Performance: {func.__name__} completed in {elapsed:.3f}s"
            )
            return result
        except Exception as e:
            elapsed = time.perf_counter() - start_time
            logger.error(
                f"Performance: {func.__name__} failed after "
                f"{elapsed:.3f}s: {e}"
            )
            raise
    return wrapper
