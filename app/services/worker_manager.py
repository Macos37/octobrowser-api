import asyncio
import gc
import random
import time
import uuid
from typing import Dict, List, Optional, Set
from app.core.logger import logger
from app.core.performance import monitor_performance
from app.services.octo_api import OctoAPI
from app.services.browser import Browser
from app.services.task_manager import TaskManager
from app.models.schemas import TaskRequest, TaskResponse
from app.services.proxy_rotation import ProxyRotationService


class WorkerManager:
    """Менеджер для управления пулом браузеров OctoBrowser.

    Управляет жизненным циклом браузеров, распределяет задачи и обрабатывает обновления.
    """

    def __init__(self, max_browsers: int = 1):
        """Инициализация менеджера браузеров.

        Args:
            max_browsers: Максимальное количество браузеров в пуле.
        """
        self.max_browsers = max_browsers
        self.browsers: List[Browser] = []
        self.octo_api = OctoAPI()
        self.task_manager = TaskManager()
        self._lock = asyncio.Lock()
        self._browser_last_used: Dict[str, float] = {}
        self.proxy_rotation_service = ProxyRotationService()
        self._background_tasks: Set[asyncio.Task] = set()
        self.browser_refresh_timeout = 60
        self._browser_pools: Dict[str, List[Browser]] = {}
        self._profile_pool_map: Dict[str, str] = {}

    @monitor_performance
    async def start(self, pool_name: list = None):
        logger.info(f"Запуск WorkerManager с max_browsers={self.max_browsers}")
        try:
            profiles = await self.octo_api.get_profiles()

            if not profiles:
                logger.error(
                    "Octo API не вернул профилей; "
                    "WorkerManager остается в режиме ожидания"
                )
                return

            logger.info(f"Найдено {len(profiles)} профилей")

            start_tasks = []
            for profile in profiles[:self.max_browsers]:
                title = profile.get("title", "")
                start_page = profile.get("start_pages", None)
                pool = self._extract_pool_name(title)
                if pool and pool in pool_name:
                    self._profile_pool_map[profile["uuid"]] = pool

                    start_page_url = (
                        start_page[0] if start_page else None
                    )
                    task = asyncio.create_task(
                        self._start_browser(
                            profile["uuid"],
                            pool,
                            title,
                            start_page_url
                        )
                    )
                    start_tasks.append(task)

            results = await asyncio.gather(
                *start_tasks, return_exceptions=True
            )

            successful = sum(1 for r in results if isinstance(r, Browser))
            failed = len(results) - successful

            logger.info(
                f"WorkerManager запущен с {len(self.browsers)} браузерами "
                f"({successful} успешно, {failed} неудачно)"
            )

            if self.browsers:
                await self.proxy_rotation_service.start()
        except Exception as e:
            logger.error(f"Ошибка запуска WorkerManager: {e}")

    @staticmethod
    def _extract_pool_name(title: str) -> Optional[str]:
        """Извлечь имя пула из заголовка профиля.

        Ожидается формат: 'pool_name_123'

        Args:
            title: Заголовок профиля.

        Returns:
            Имя пула или None.
        """
        if not title:
            return None
        parts = title.rsplit("_", 1)
        if len(parts) == 2 and parts[1].isdigit():
            return parts[0]
        return None

    async def _start_browser(
        self, profile_uuid: str,
        pool: Optional[str] = None,
        title: Optional[str] = None,
        start_page: Optional[str] = None
    ) -> Optional[Browser]:
        try:
            logger.info(
                f"Запуск браузера profile={profile_uuid} "
                f"pool={pool or 'default'}")

            ws_endpoint = await self.octo_api.start_profile(profile_uuid)
            if ws_endpoint:
                browser = Browser(
                    profile_uuid=profile_uuid,
                    ws_endpoint=ws_endpoint['ws_endpoint'],
                    title=title,
                    browser_pid=ws_endpoint['browser_pid'],
                    start_page=start_page,
                    on_captcha_callback=self._handle_browser_captcha,
                )
                self.browsers.append(browser)

                if pool:
                    if pool not in self._browser_pools:
                        self._browser_pools[pool] = []
                    self._browser_pools[pool].append(browser)

                self._browser_last_used[profile_uuid] = 0.0
                logger.info(f"Браузер запущен успешно "
                            f"profile={profile_uuid} pool={pool or 'default'}")
                return browser
            else:
                logger.warning(f"Не удалось запустить браузер "
                               f"profile={profile_uuid}")
                return None
        except Exception as e:
            logger.error(
                f"Исключение при запуске браузера profile={profile_uuid}: {e}")
            return None

    async def start_one(self, name: str = 'default'):
        try:
            profile = await self.octo_api.get_profile_by_name(name)

            if not profile:
                logger.error(
                    "Octo API не вернул профилей; "
                    "WorkerManager остается в режиме ожидания"
                )
                return

            logger.info(
                f"Найден профиль: {profile['title']}, uuid={profile['uuid']}")

            title = profile.get("title", "")
            pool = self._extract_pool_name(title)
            if pool:
                self._profile_pool_map[profile["uuid"]] = pool

            start_page = profile.get("start_pages", None)
            start_page_url = start_page[0] if start_page else None
            browser = await self._start_browser(
                profile["uuid"],
                pool,
                title,
                start_page_url
            )
            if browser:
                logger.info(
                    "WorkerManager запущен с 1 браузером успешно"
                )
                await self.proxy_rotation_service.start()
            else:
                logger.error(
                    "Не удалось запустить браузер; WorkerManager в режиме ожидания")
        except Exception as e:
            logger.error(f"Ошибка запуска WorkerManager: {e}")

    async def get_available_browser(
        self, pool: Optional[str] = None
    ) -> Optional[Browser]:
        async with self._lock:
            if pool:
                candidate_browsers = self._browser_pools.get(pool, [])
                if not candidate_browsers:
                    logger.warning(f"Нет браузеров в пуле pool={pool}")
                    return None
            else:
                if self._browser_pools:
                    available_pools = [
                        p for p, browsers in self._browser_pools.items()
                        if any(not b.is_busy() for b in browsers)
                    ]
                    if available_pools:
                        pool = random.choice(available_pools)
                        candidate_browsers = self._browser_pools[pool]
                        logger.info(
                            f"Пул не указан; случайно выбран pool={pool}"
                        )
                    else:
                        candidate_browsers = self.browsers
                else:
                    candidate_browsers = self.browsers

            if not candidate_browsers:
                logger.warning("Браузеры не инициализированы")
                return None

            current_time = time.time()
            min_interval = 4.0

            available_browsers = [
                b for b in candidate_browsers
                if not b.is_busy() and (
                    current_time - self._browser_last_used.get(
                        b.profile_uuid, 0.0
                    ) >= min_interval
                )
            ]

            if not available_browsers:
                fallback_browsers = [
                    b for b in candidate_browsers if not b.is_busy()
                ]

                if not fallback_browsers:
                    logger.warning(
                        f"Нет доступных браузеров в пуле pool={pool or 'all'}, все заняты"
                    )
                    return None

                browser = max(
                    fallback_browsers,
                    key=lambda b: self._browser_last_used.get(
                        b.profile_uuid, 0.0
                    )
                )

                idle_time = current_time - self._browser_last_used.get(
                    browser.profile_uuid, 0.0
                )
                logger.warning(
                    f"⚠️ Использование браузера до истечения min_interval "
                    f"profile={browser.profile_uuid} "
                    f"(простой: {idle_time:.2f}s < {min_interval:.2f}s)"
                )
            else:
                browser = min(
                    available_browsers,
                    key=lambda b: self._browser_last_used.get(
                        b.profile_uuid, 0.0
                    )
                )

                idle_time = current_time - self._browser_last_used.get(
                    browser.profile_uuid, 0.0
                )

                logger.info(
                    f"Назначен браузер profile={browser.profile_uuid} "
                    f"(простой {idle_time:.2f}s)"
                )

            async with browser._state_lock:
                browser._busy = True

            self._browser_last_used[browser.profile_uuid] = current_time

            return browser

    async def process_task(
        self, request: TaskRequest, pool: Optional[str] = None,
        timeout: int = 120
    ) -> Optional[TaskResponse]:
        task_uuid = uuid.uuid4()
        self.task_manager.add_task(task_uuid)
        logger.info(
            f"Создана задача {task_uuid} для url={request.url} "
            f"pool={pool or 'default'}")

        execute_task = asyncio.create_task(
            self._execute_task(task_uuid, request, pool)
        )
        self._background_tasks.add(execute_task)
        execute_task.add_done_callback(self._background_tasks.discard)

        try:
            result_data = await asyncio.wait_for(
                self.task_manager.get_task_result(task_uuid),
                timeout=timeout
            )

            if "error" in result_data:
                logger.error(
                    f"Задача {task_uuid} не удалась: {result_data['error']}")
                return None

            return TaskResponse(
                url=result_data["url"],
                html=result_data["html"],
                cookies=result_data["cookies"],
                status_code=result_data["status_code"]
            )

        except asyncio.TimeoutError:
            self.task_manager.task_storage.pop(task_uuid, None)
            logger.error(
                f"Задача {task_uuid} превысила время ожидания после {timeout}s")
            return None
        except Exception as e:
            self.task_manager.task_storage.pop(task_uuid, None)
            logger.error(f"Ошибка ожидания задачи {task_uuid}: {e}")
            return None

    async def _execute_task(
        self, task_uuid: uuid.UUID, request: TaskRequest,
        pool: Optional[str] = None
    ):
        browser: Optional[Browser] = None

        try:
            browser = await self.get_available_browser(pool)
            if not browser:
                self.task_manager.set_task_done(
                    task_uuid,
                    error=f"No available browsers in pool={pool or 'all'}"
                )
                return

            logger.info(
                f"Выполнение задачи {task_uuid} с браузером "
                f"{browser.profile_uuid} pool={pool or 'default'}")

            try:
                result = await browser.process_request(request)

                self.task_manager.set_task_done(
                    task_uuid,
                    url=result.url,
                    html=result.html,
                    cookies=result.cookies,
                    status_code=result.status_code
                )

                logger.info(f"Задача {task_uuid} выполнена успешно")

            except Exception as e:
                logger.error(
                    f"Ошибка обработки браузером для задачи {task_uuid}: {e}")
                self.task_manager.set_task_done(
                    task_uuid,
                    error=f"Browser processing failed: {e}"
                )

        except Exception as e:
            logger.error(f"Выполнение задачи не удалось для {task_uuid}: {e}")
            self.task_manager.set_task_done(
                task_uuid,
                error=f"Task execution failed: {e}"
            )
        finally:
            if browser:
                if await browser.consume_refresh_request():
                    self._schedule_browser_refresh(browser)

    def get_status(self) -> dict:
        """Получить статус всех браузеров и пулов.

        Returns:
            Словарь с информацией о браузерах, пулах и активных задачах.
        """
        available_browsers = [b for b in self.browsers if not b.is_busy()]
        busy_browsers = [b for b in self.browsers if b.is_busy()]

        pool_stats = {}
        for pool_name, pool_browsers in self._browser_pools.items():
            pool_stats[pool_name] = {
                "total": len(pool_browsers),
                "available": sum(1 for b in pool_browsers if not b.is_busy()),
                "busy": sum(1 for b in pool_browsers if b.is_busy()),
            }

        return {
            "total_browsers": len(self.browsers),
            "available_browsers": len(available_browsers),
            "busy_browsers": len(busy_browsers),
            "active_tasks": self.task_manager.get_active_tasks_count(),
            "pools": pool_stats,
            "browser_profiles": [
                {
                    "profile_uuid": b.profile_uuid,
                    "title": b.title,
                    "browser_pid": b.browser_pid,
                    "is_busy": b.is_busy(),
                    "pool": self._profile_pool_map.get(b.profile_uuid),
                } for b in self.browsers
            ]
        }

    async def cleanup(self):
        logger.info("Очистка WorkerManager...")

        if self.proxy_rotation_service:
            try:
                await self.proxy_rotation_service.stop()
            except Exception as e:
                logger.error(f"Ошибка остановки ротации прокси: {e}")

        if self._background_tasks:
            for task in list(self._background_tasks):
                task.cancel()
            results = await asyncio.gather(
                *self._background_tasks,
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, Exception) and not isinstance(
                    result, asyncio.CancelledError
                ):
                    logger.error(
                        f"Ошибка фоновой задачи при очистке: {result}"
                    )
            self._background_tasks.clear()

        self.task_manager.set_all_task_done()

        await asyncio.sleep(5)

        close_tasks = []
        for browser in self.browsers:
            task = asyncio.create_task(self._cleanup_browser(browser))
            close_tasks.append(task)

        if close_tasks:
            results = await asyncio.gather(
                *close_tasks, return_exceptions=True
            )

            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    logger.error(
                        f"Очистка браузера не удалась: {result}"
                    )

        self.browsers.clear()
        self.task_manager.clear()
        self._browser_last_used.clear()
        self._browser_pools.clear()
        self._profile_pool_map.clear()

        await asyncio.sleep(0.5)
        gc.collect()
        logger.info(
            "Очистка WorkerManager завершена; принудительная сборка мусора"
        )

    async def _cleanup_browser(self, browser: Browser):
        try:
            await asyncio.wait_for(browser.close(), timeout=10.0)

            try:
                is_stopped = await asyncio.wait_for(
                    self.octo_api.stop_profile(browser.profile_uuid),
                    timeout=60,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    f"Таймаут остановки браузера profile={browser.profile_uuid}; "
                    "попытка принудительной остановки"
                )
            except Exception as exc:
                logger.error(
                    f"Ошибка остановки браузера {browser.profile_uuid}: {exc}"
                )

            if not is_stopped:
                try:
                    force_stopped = await asyncio.wait_for(
                        self.octo_api.force_stop_profile(
                            browser.profile_uuid
                        ),
                        timeout=15.0,
                    )
                except asyncio.TimeoutError:
                    logger.error(
                        f"Принудительная остановка превысила время ожидания "
                        f"profile={browser.profile_uuid}"
                    )
                    force_stopped = False
                except Exception as exc:
                    logger.error(
                        f"Ошибка принудительной остановки браузера "
                        f"{browser.profile_uuid}: {exc}"
                    )
                    force_stopped = False

                if force_stopped:
                    logger.info(
                        f"Принудительно остановлен браузер "
                        f"{browser.profile_uuid} во время очистки"
                    )
                else:
                    logger.warning(
                        f"Не удалось принудительно остановить браузер "
                        f"{browser.profile_uuid} во время очистки"
                    )
            else:
                logger.info(f"Браузер {browser.profile_uuid} очищен")
        except asyncio.TimeoutError:
            logger.error(
                f"Таймаут очистки браузера {browser.profile_uuid}"
            )
        except Exception as e:
            logger.error(f"Ошибка очистки браузера {browser.profile_uuid}: {e}")

    def _schedule_browser_refresh(self, browser: Browser) -> None:
        task = asyncio.create_task(self._refresh_browser(browser))
        self._background_tasks.add(task)

        def _on_done(finished: asyncio.Task) -> None:
            self._background_tasks.discard(finished)
            try:
                finished.result()
            except asyncio.CancelledError:
                logger.info(
                    f"Задача обновления браузера отменена profile={browser.profile_uuid}"
                )
            except Exception as exc:
                logger.error(
                    f"Задача обновления браузера не удалась "
                    f"profile={browser.profile_uuid} error={exc}"
                )

        task.add_done_callback(_on_done)

    async def _refresh_browser(self, browser: Browser) -> None:
        profile_uuid = browser.profile_uuid
        pool = self._profile_pool_map.get(profile_uuid)

        logger.info(
            f"Обновление браузера profile={profile_uuid} "
            f"pool={pool or 'default'} после {browser.request_count} запросов "
            f"(порог был {browser.max_request_count})"
        )

        async with self._lock:
            if browser in self.browsers:
                self.browsers.remove(browser)
            if pool and pool in self._browser_pools:
                pool_list = self._browser_pools[pool]
                if browser in pool_list:
                    pool_list.remove(browser)

        self._browser_last_used.pop(profile_uuid, None)

        try:
            try:
                await asyncio.wait_for(
                    browser.close_tabs(),
                    timeout=10.0,
                )
            except Exception as e:
                logger.debug(
                    f"close_extra_tabs вызвала ошибку profile={profile_uuid} error={e}"
                )

            await asyncio.wait_for(browser.close(), timeout=15.0)
        except asyncio.TimeoutError:
            logger.error(
                f"Таймаут закрытия браузера при обновлении profile={profile_uuid}"
            )
        except Exception as e:
            logger.error(
                f"Ошибка закрытия браузера при обновлении profile={profile_uuid} error={e}"
            )

        max_attempts = 3

        for attempt in range(1, max_attempts + 1):
            logger.info(
                f"Попытка обновления {attempt}/{max_attempts} для profile={profile_uuid}"
            )

            try:
                success = await asyncio.wait_for(
                    self.octo_api.force_stop_profile(profile_uuid),
                    timeout=30.0,
                )
            except asyncio.TimeoutError:
                logger.error(
                    f"Принудительная остановка превысила время ожидания profile={profile_uuid}"
                )
                success = False
            except Exception as e:
                logger.error(
                    f"Исключение принудительной остановки profile={profile_uuid} error={e}"
                )
                success = False

            if success:
                logger.info(
                    f"Принудительно остановлен profile={profile_uuid} перед перезапуском"
                )
            else:
                logger.warning(
                    f"Принудительная остановка сообщила о неудаче profile={profile_uuid}"
                )

            try:
                await asyncio.sleep(self.browser_refresh_timeout)
            except asyncio.CancelledError:
                logger.info(
                    f"Таймаут обновления браузера отменен profile={profile_uuid}"
                )
                raise

            new_browser = await self._start_browser(profile_uuid, pool)
            if not new_browser:
                logger.warning(
                    f"Попытка перезапуска {attempt}/{max_attempts} не удалась "
                    f"profile={profile_uuid}"
                )
                await asyncio.sleep(5)
                continue

            if await self._is_profile_active(profile_uuid):
                logger.info(
                    f"Браузер profile={profile_uuid} перезапущен успешно"
                )
                return

            logger.warning(
                f"Профиль {profile_uuid} не отмечен как активный после "
                f"попытки перезапуска {attempt}"
            )

            async with self._lock:
                if new_browser in self.browsers:
                    self.browsers.remove(new_browser)
                if pool and pool in self._browser_pools:
                    pool_list = self._browser_pools[pool]
                    if new_browser in pool_list:
                        pool_list.remove(new_browser)

            self._browser_last_used.pop(profile_uuid, None)

            try:
                await asyncio.wait_for(new_browser.close(), timeout=10.0)
            except Exception as e:
                logger.error(
                    f"Ошибка закрытия неуспешного экземпляра обновления "
                    f"profile={profile_uuid} error={e}"
                )

            await asyncio.sleep(5)

        logger.error(
            f"Не удалось перезапустить браузер profile={profile_uuid} после "
            f"{max_attempts} попыток"
        )

    async def _is_profile_active(self, profile_uuid: str) -> bool:
        try:
            profiles = await self.octo_api.list_active_profiles()
        except Exception as e:
            logger.error(
                f"Ошибка проверки активных профилей для {profile_uuid}: {e}"
            )
            return False

        if not profiles:
            return False

        for profile in profiles:
            profile_id = profile.get("uuid")
            is_started = profile.get("state") == "STARTED"
            if profile_id == profile_uuid and is_started:
                return True

        return False

    async def _handle_browser_captcha(self, browser) -> None:
        """
        Handle captcha detection in browser:
        1. Remove browser from pool
        2. Clean browser data
        3. Wait 60s for IP rotation
        4. Test start_page
        5. Add back to pool if test passes
        """
        try:
            profile_uuid = browser.profile_uuid
            pool = self._profile_pool_map.get(profile_uuid)

            logger.warning(
                f"🚫 Обработка капчи для браузера profile={profile_uuid} pool={pool or 'default'}"
            )
            async with self._lock:
                if browser in self.browsers:
                    logger.info(
                        f"Удаление браузера из основного пула profile={profile_uuid}"
                    )
                if pool and pool in self._browser_pools:
                    pool_list = self._browser_pools[pool]
                    if browser in pool_list:
                        pool_list.remove(browser)
                        logger.info(
                            f"Браузер удален из пула pool={pool} profile={profile_uuid}"
                        )
            logger.info(
                f"🧹 Начало очистки данных profile={profile_uuid}"
            )
            cleanup_success = await browser.cleanup_browser_data()

            if not cleanup_success:
                logger.error(
                    f"Очистка данных браузера не удалась profile={profile_uuid}, "
                    "планирование обновления"
                )
                self._schedule_browser_refresh(browser)
                return

            async with browser._state_lock:
                browser._recovering = False
                browser._busy = False
                browser._broken = False
                logger.info(
                    f"Состояние браузера сброшено после очистки profile={profile_uuid} "
                    f"(broken={browser._broken}, "
                    f"recovering={browser._recovering}, busy={browser._busy})"
                )

            logger.info(
                f"⌛ Ожидание 5s для ротации IP profile={profile_uuid}"
            )
            await asyncio.sleep(5)
            logger.info(
                f"🧪 Тестирование start_page после ротации IP profile={profile_uuid}"
            )
            test_success = await browser.test_start_page()

            async with self._lock:
                if test_success:
                    if pool and pool in self._browser_pools:
                        self._browser_pools[pool].append(browser)
                        logger.info(
                            f"✅ Браузер восстановлен и добавлен обратно в pool={pool} "
                            f"profile={profile_uuid} (доступно: {len(self._browser_pools[pool])})"
                        )
                    else:
                        logger.info(
                            f"✅ Браузер восстановлен "
                            f"profile={profile_uuid} (без конкретного пула)"
                        )
                else:
                    logger.error(
                        f"❌ Тест браузера не удался после ротации IP, "
                        f"планирование обновления profile={profile_uuid}"
                    )
                    async with browser._state_lock:
                        browser._refreshing = True
                    self._schedule_browser_refresh(browser)

        except Exception as e:
            logger.error(
                f"Ошибка в обработчике капчи profile={browser.profile_uuid}: {e}"
            )
            async with browser._state_lock:
                browser._refreshing = True
            self._schedule_browser_refresh(browser)
            self._schedule_browser_refresh(browser)
