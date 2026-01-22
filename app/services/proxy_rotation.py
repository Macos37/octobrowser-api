import asyncio
from typing import Optional

import httpx
from app.core.logger import logger
from app.core.config import settings


class ProxyRotationService:
    """Сервис для автоматической ротации прокси.

    Периодически обращается к URL ротации прокси для обновления IP-адресов.
    """

    def __init__(self):
        """Инициализация сервиса ротации прокси."""
        self.rotation_urls = settings.proxy_rotation_urls
        self.interval_seconds = settings.proxy_rotation_interval
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._http_client: Optional[httpx.AsyncClient] = None

    async def start(self) -> None:
        """Запустить сервис ротации прокси.

        Создает HTTP клиент и запускает фоновую задачу для периодической ротации.
        """
        if self._running:
            logger.warning("Ротация прокси уже запущена")
            return

        if not self.rotation_urls:
            logger.warning(
                "URL ротации прокси не настроены, пропуск сервиса ротации")
            return

        self._running = True
        timeout = httpx.Timeout(
            connect=10.0,
            read=120.0,
            write=10.0,
            pool=32.0,
        )
        limits = httpx.Limits(
            max_keepalive_connections=50,
            max_connections=200,
            keepalive_expiry=30.0
        )
        self._http_client = httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            follow_redirects=True
        )

        self._task = asyncio.create_task(self._rotation_loop())
        logger.info(
            f"Сервис ротации прокси запущен с {len(self.rotation_urls)} URL, "
            f"интервал={self.interval_seconds}s"
        )

    async def stop(self) -> None:
        """Остановить сервис ротации прокси.

        Отменяет фоновую задачу и закрывает HTTP клиент.
        """
        if not self._running:
            return

        self._running = False

        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                logger.info("Задача ротации прокси отменена")

        if self._http_client:
            await self._http_client.aclose()
            self._http_client = None

        logger.info("Сервис ротации прокси остановлен")

    async def _rotation_loop(self) -> None:
        """Основной цикл ротации прокси.

        Выполняет ротацию с заданным интервалом до остановки сервиса.
        """
        while self._running:
            try:
                await self._rotate_all_proxies()
                await asyncio.sleep(self.interval_seconds)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in rotation loop: {e}")
                await asyncio.sleep(self.interval_seconds)

    async def _rotate_all_proxies(self) -> None:
        """Выполнить ротацию всех настроенных прокси.

        Параллельно обращается ко всем URL ротации и логирует результаты.
        """
        urls = [url for urls in self.rotation_urls.values() for url in urls]

        if not urls:
            logger.debug(f"Ротация прокси пропущена: URL не настроены")
            return

        tasks = [self._rotate_proxy(url) for url in urls]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        success_count = sum(1 for result in results if result is True)
        failure_count = sum(1 for result in results if result is False)
        error_count = sum(
            1 for result in results if isinstance(result, Exception)
        )

        logger.info(
            f"Ротация прокси завершена: успех={success_count}, неудач={failure_count}, ошибок={error_count}, "
            f"всего={len(urls)}"
        )

    async def _rotate_proxy(self, url: str) -> bool:
        """Выполнить ротацию одного прокси.

        Args:
            url: URL для ротации прокси.

        Returns:
            True если ротация успешна, False при ошибке.

        Raises:
            Exception: При ошибках сети или таймауте.
        """
        try:
            response = await self._http_client.get(url)
            if response.status_code == 200:
                # logger.debug(f"Successfully rotated proxy url={url}")
                return True
            else:
                logger.warning(
                    f"Ротация прокси не удалась url={url} "
                    f"status={response.status_code}"
                )
                return False
        except httpx.TimeoutException:
            logger.warning(f"Таймаут ротации прокси url={url}")
            raise
        except httpx.RequestError as e:
            logger.error(
                f"Ошибка запроса ротации прокси url={url} error={e}")
            raise
        except Exception as e:
            logger.error(
                f"Неожиданная ошибка ротации прокси url={url} error={e}")
            raise

    def is_running(self) -> bool:
        """Проверить запущен ли сервис ротации.

        Returns:
            True если сервис запущен, иначе False.
        """
        return self._running
