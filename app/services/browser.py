import asyncio
import json
import re
from typing import Optional
import random
from playwright.async_api import (
    async_playwright,
    Browser as PlaywrightBrowser,
    Page,
    Playwright,
)
from app.core.logger import logger
from app.core.performance import monitor_performance
from app.models.schemas import TaskRequest, TaskResponse


class Browser:
    """Класс для управления браузером OctoBrowser через Playwright CDP.

    Обрабатывает запросы, управляет состоянием браузера, выполняет восстановление
    после обнаружения капчи или ошибок подключения.
    """

    def __init__(self, profile_uuid: str,
                 ws_endpoint: str,
                 title: Optional[str] = None,
                 start_page: Optional[str] = None,
                 browser_pid: Optional[int] = None,
                 on_captcha_callback=None):
        """Инициализация экземпляра браузера.

        Args:
            profile_uuid: UUID профиля в OctoBrowser.
            ws_endpoint: WebSocket адрес для подключения через CDP.
            title: Название профиля браузера.
            start_page: Стартовая страница для проверки работоспособности.
            browser_pid: PID процесса браузера.
            on_captcha_callback: Callback для обработки обнаружения капчи.
        """
        self.profile_uuid = profile_uuid
        self.ws_endpoint = ws_endpoint
        self.playwright: Optional[Playwright] = None
        self.browser: Optional[PlaywrightBrowser] = None
        self.page: Optional[Page] = None
        self._busy = False
        self.title = title
        self.browser_pid = browser_pid
        self.start_page = start_page
        self._connected = False
        self._broken = False
        self._recovering = False
        self._connection_lock = asyncio.Lock()
        self._state_lock = asyncio.Lock()
        self.max_retries = 3
        self.max_request_count = random.randint(500, 1000)
        self._request_count = 0
        self._refreshing = False
        self._refresh_requested = False
        self._connection_error_count = 0
        self._max_connection_errors = 20
        self.on_captcha_callback = on_captcha_callback

    async def _schedule_refresh(self, reason: str) -> None:
        """Запланировать обновление браузера.

        Args:
            reason: Причина обновления браузера.
        """
        async with self._state_lock:
            if not self._refreshing:
                self._refreshing = True
                self._refresh_requested = True
                logger.info(
                    f"Планирование обновления браузера "
                    f"profile={self.profile_uuid} причина={reason}"
                )

    async def _connect_to_browser(self) -> bool:
        """Подключиться к браузеру через CDP.

        Returns:
            True если подключение успешно, False в противном случае.
        """
        if self._connected and self.browser:
            return True

        async with self._connection_lock:
            for attempt in range(self.max_retries):
                try:
                    logger.info(
                        f"Подключение к браузеру profile={self.profile_uuid} "
                        f"ws={self.ws_endpoint} попытка={attempt + 1}"
                    )
                    self.playwright = await async_playwright().start()
                    self.browser = await (
                        self.playwright.chromium.connect_over_cdp(
                            self.ws_endpoint
                        )
                    )
                    contexts = self.browser.contexts
                    if contexts:
                        context = contexts[0]
                        pages = context.pages
                        if pages:
                            self.page = pages[0]
                            logger.info(
                                "Использование существующей страницы из контекста")
                        else:
                            self.page = await context.new_page()
                            logger.info(
                                "Создана новая страница в существующем контексте")
                    else:
                        context = await self.browser.new_context()
                        self.page = await context.new_page()
                        logger.info("Созданы новый контекст и страница")

                    logger.info(
                        f"Браузер подключен profile={self.profile_uuid}, "
                        f"версия={self.browser.version}"
                    )
                    self._connected = True
                    return True

                except Exception as e:
                    logger.warning(
                        f"Попытка подключения {attempt + 1} не удалась "
                        f"profile={self.profile_uuid} ошибка={e}"
                    )
                    await self._cleanup_connection()

                    if attempt < self.max_retries - 1:
                        await asyncio.sleep(1)

            logger.error(
                f"Не удалось подключиться после {self.max_retries} попыток "
                f"profile={self.profile_uuid}"
            )
            self._connected = False
            await self._schedule_refresh("connection failure")
            return False

    async def _cleanup_connection(self):
        """Очистить подключение к браузеру."""
        try:
            if self.browser:
                await self.browser.close()
        except Exception as e:
            logger.info(f"Ошибка закрытия браузера при очистке: {e}")

        try:
            if self.playwright:
                await self.playwright.stop()
        except Exception as e:
            logger.info(f"Ошибка остановки Playwright при очистке: {e}")

        self.browser = None
        self.playwright = None
        self.page = None
        self._connected = False

    async def _ensure_connected(self) -> bool:
        """Убедиться что браузер подключен.

        Returns:
            True если браузер подключен и готов к работе.
        """
        if not self._connected or not self.browser:
            return await self._connect_to_browser()

        try:
            if not self.page or self.page.is_closed():
                contexts = self.browser.contexts
                if contexts:
                    context = contexts[0]
                else:
                    context = await self.browser.new_context()
                self.page = await context.new_page()
                logger.info(
                    f"Пересоздана страница для подключенного браузера "
                    f"profile={self.profile_uuid}"
                )
        except Exception as e:
            logger.warning(
                f"Не удалось обеспечить страницу; переподключение "
                f"profile={self.profile_uuid} ошибка={e}"
            )
            await self._cleanup_connection()
            return await self._connect_to_browser()

        return True

    def is_busy(self) -> bool:
        """Проверить занят ли браузер.

        Returns:
            True если браузер занят, восстанавливается, сломан или обновляется.
        """
        return (
            self._busy
            or self._recovering
            or self._broken
            or self._refreshing
        )

    def is_broken(self) -> bool:
        """Проверить сломан ли браузер.

        Returns:
            True если браузер сломан и не восстанавливается.
        """
        return self._broken and not self._recovering

    def is_recovering(self) -> bool:
        """Проверить восстанавливается ли браузер.

        Returns:
            True если браузер в процессе восстановления.
        """
        return self._recovering

    async def consume_refresh_request(self) -> bool:
        """Проверить и сбросить флаг запроса на обновление.

        Returns:
            True если был запрос на обновление браузера.
        """
        async with self._state_lock:
            if self._refresh_requested:
                self._refresh_requested = False
                return True
            return False

    @property
    def request_count(self) -> int:
        """Получить количество выполненных запросов.

        Returns:
            Количество запросов обработанных этим браузером.
        """
        return self._request_count

    def is_refreshing(self) -> bool:
        """Проверить обновляется ли браузер.

        Returns:
            True если браузер в процессе обновления.
        """
        return self._refreshing

    def reset_refresh_state(self) -> None:
        """Сбросить состояние обновления браузера.

        Очищает счетчики и устанавливает новый порог запросов.
        """
        self._refreshing = False
        self._refresh_requested = False
        self._request_count = 0
        self._connection_error_count = 0
        self.max_request_count = random.randint(50, 150)
        logger.info(
            f"Сброс состояния браузера с новым порогом "
            f"profile={self.profile_uuid} количество={self.max_request_count}"
        )

    async def close_tabs(self) -> None:
        """Закрыть все дополнительные вкладки перед обновлением браузера."""
        if not self._refreshing or not self.browser:
            return

        try:
            contexts = self.browser.contexts
            if not contexts:
                logger.debug(
                    f"Нет контекстов для закрытия вкладок "
                    f"profile={self.profile_uuid}"
                )
                return

            keep_page = None
            closed = 0
            total_pages = 0

            for context in contexts:
                pages = context.pages
                total_pages += len(pages)

                for page in pages:
                    if keep_page is None and not page.is_closed():
                        keep_page = page
                        continue

                    if page.is_closed():
                        continue

                    try:
                        await page.close()
                        closed += 1
                    except Exception as exc:
                        logger.debug(
                            f"Не удалось закрыть дополнительную вкладку "
                            f"profile={self.profile_uuid} ошибка={exc}"
                        )

            async with self._state_lock:
                if keep_page and (
                    self.page is None or self.page.is_closed()
                ):
                    self.page = keep_page

            if closed:
                logger.info(
                    f"Закрыто {closed}/{total_pages} дополнительных вкладок перед обновлением "
                    f"profile={self.profile_uuid}"
                )
        except Exception as exc:
            logger.error(
                f"Ошибка при закрытии вкладок во время "
                f"обновления profile={self.profile_uuid} ошибка={exc}"
            )

    async def _recover_broken_browser_wrapper(self) -> None:
        """Обертка для восстановления сломанного браузера с обработкой исключений."""
        try:
            await self._recover_broken_browser()
        except Exception as e:
            logger.error(
                f"Исключение в обертке восстановления сломанного браузера "
                f"profile={self.profile_uuid} ошибка={e}"
            )
            async with self._state_lock:
                self._recovering = False

    async def _cleanup_browser_internal(self) -> bool:
        """Внутренний метод для очистки данных браузера.

        Создает новую чистую страницу, закрывает старые, очищает cookies и кеш через CDP.

        Returns:
            True если очистка успешна, False в противном случае.
        """
        new_page = None

        try:
            logger.info(
                f"Начало очистки данных браузера profile={self.profile_uuid}"
            )

            if not await self._ensure_connected():
                logger.error(
                    f"Невозможно подключиться для очистки profile={self.profile_uuid}"
                )
                return False

            contexts = self.browser.contexts
            if not contexts:
                logger.error(
                    f"Нет доступных контекстов для очистки profile={self.profile_uuid}"
                )
                return False

            ctx = contexts[0]

            try:
                new_page = await ctx.new_page()
                await new_page.goto("about:blank", timeout=3000)
                logger.info(
                    f"Создана новая чистая страница profile={self.profile_uuid}"
                )
            except Exception as e:
                logger.error(
                    f"Не удалось создать новую страницу для очистки "
                    f"profile={self.profile_uuid}: {e}"
                )
                return False

            old_pages = ctx.pages
            closed_count = 0
            for page in old_pages:
                if page == new_page:
                    continue
                try:
                    if not page.is_closed():
                        await page.close()
                        closed_count += 1
                except Exception as e:
                    logger.debug(
                        f"Не удалось закрыть старую страницу при очистке "
                        f"profile={self.profile_uuid}: {e}"
                    )

            logger.info(
                f"Закрыто {closed_count} старых страниц при очистке "
                f"profile={self.profile_uuid}"
            )

            self.page = new_page
            cdp = None
            try:
                cdp = await ctx.new_cdp_session(self.page)
                try:
                    await cdp.send('Network.clearBrowserCookies')
                    logger.info(
                        "Cleared all browser cookies profile=%s",
                        self.profile_uuid
                    )
                except Exception as e:
                    logger.warning(
                        "Failed to clear browser cookies profile=%s: %s",
                        self.profile_uuid,
                        e
                    )
                try:
                    await cdp.send('Network.clearBrowserCache')
                    logger.info(
                        "Cleared browser cache profile=%s",
                        self.profile_uuid
                    )
                except Exception as e:
                    logger.warning(
                        "Failed to clear browser cache profile=%s: %s",
                        self.profile_uuid,
                        e
                    )

            except Exception as e:
                logger.warning(
                    f"Операции CDP не удались при очистке profile={self.profile_uuid}: {e}"
                )
            finally:
                if cdp:
                    try:
                        await cdp.detach()
                    except Exception as e:
                        logger.debug(
                            f"Ошибка отключения CDP profile={self.profile_uuid}: {e}"
                        )
            try:
                await ctx.clear_cookies()
                logger.info(
                    f"Очищены cookies контекста profile={self.profile_uuid}"
                )
            except Exception as e:
                logger.warning(
                    f"Не удалось очистить cookies контекста profile={self.profile_uuid}: {e}"
                )

            logger.info(
                f"Очистка данных браузера завершена profile={self.profile_uuid}"
            )
            return True

        except Exception as e:
            logger.error(
                f"Исключение при очистке profile={self.profile_uuid} ошибка={e}"
            )

            if new_page and not new_page.is_closed():
                try:
                    await new_page.close()
                except Exception:
                    pass

            return False

    async def cleanup_browser_data(self) -> bool:
        """Очистить данные браузера без проверки start_page.

        Используется WorkerManager для восстановления после капчи.

        Returns:
            True если очистка успешна, False в противном случае.
        """
        return await self._cleanup_browser_internal()

    async def test_start_page(self) -> bool:
        """Протестировать стартовую страницу на наличие капчи.

        Returns:
            True если страница загружается без капчи, False если капча обнаружена.
        """
        if not self.start_page:
            logger.info(
                f"start_page не определена, тест пройден "
                f"profile={self.profile_uuid}"
            )
            return True

        try:
            logger.info(
                f"Тестирование start_page profile={self.profile_uuid} "
                f"url={self.start_page}"
            )

            await self.page.goto(
                self.start_page,
                timeout=15000,
                wait_until='domcontentloaded'
            )

            html_content = await self.page.content()
            current_url = self.page.url

            has_captcha_html = self.is_captcha_html(html_content)
            has_captcha_url = self.is_captcha_response(current_url)

            if has_captcha_html or has_captcha_url:
                logger.warning(
                    f"❌ Капча все еще присутствует в тесте start_page "
                    f"profile={self.profile_uuid} url={current_url} "
                    f"(html={has_captcha_html}, url={has_captcha_url})"
                )
                return False
            else:
                logger.info(
                    f"✅ Тест start_page пройден, капча не обнаружена "
                    f"profile={self.profile_uuid} url={current_url}"
                )
                return True

        except Exception as e:
            logger.error(
                f"Тест start_page не удался profile={self.profile_uuid} "
                f"url={self.start_page} ошибка={e}"
            )
            return False

    async def _recover_broken_browser(self) -> bool:
        """Восстановить сломанный браузер после обнаружения капчи.

        Использует общий метод очистки _cleanup_browser_internal(), затем проверяет start_page.
        Устраняет дублирование кода между методами очистки.

        Returns:
            True если восстановление успешно, False в противном случае.
        """
        async with self._state_lock:
            if not self._recovering:
                logger.warning(
                    f"Вызвано восстановление но флаг не "
                    f"установлен profile={self.profile_uuid}"
                )
                return False

            if not self._broken:
                self._recovering = False
                return True

        recovery_success = False

        try:
            logger.info(
                f"Начало восстановления сломанного браузера "
                f"profile={self.profile_uuid}"
            )
            if not await self._cleanup_browser_internal():
                logger.error(
                    f"Не удалось очистить браузер для восстановления "
                    f"profile={self.profile_uuid}"
                )
                return False

            if not self.start_page:
                logger.warning(
                    f"start_page не определена, используется about:blank "
                    f"profile={self.profile_uuid}"
                )
                recovery_success = True
                return recovery_success

            try:
                logger.info(
                    f"Навигация к start_page для проверки "
                    f"profile={self.profile_uuid} url={self.start_page}"
                )

                await self.page.goto(
                    self.start_page,
                    timeout=15000,
                    wait_until='domcontentloaded'
                )

                html_content = await self.page.content()
                current_url = self.page.url

                has_captcha_html = self.is_captcha_html(html_content)
                has_captcha_url = self.is_captcha_response(current_url)

                if has_captcha_html or has_captcha_url:
                    logger.error(
                        f"❌ Капча обнаружена после восстановления profile={self.profile_uuid} "
                        f"url={current_url} (html={has_captcha_html}, url={has_captcha_url})"
                    )
                    recovery_success = False
                else:
                    logger.info(
                        f"✅ Капча не обнаружена, восстановление "
                        f"успешно profile={self.profile_uuid} url={current_url}"
                    )
                    recovery_success = True

            except Exception as e:
                logger.error(
                    f"Навигация к start_page при восстановлении не удалась "
                    f"profile={self.profile_uuid} url={self.start_page} ошибка={e}"
                )
                recovery_success = False

            return recovery_success

        except Exception as e:
            logger.error(
                f"Исключение при восстановлении profile={self.profile_uuid} ошибка={e}"
            )
            return False
        finally:
            async with self._state_lock:
                self._recovering = False
                if recovery_success:
                    self._broken = False
                    logger.info(
                        f"✅ Восстановление браузера успешно profile={self.profile_uuid}"
                    )
                else:
                    self._broken = False
                    logger.error(
                        f"❌ Восстановление браузера не удалось, "
                        f"сброс состояния profile={self.profile_uuid}"
                    )

    @monitor_performance
    async def process_request(self, request: TaskRequest) -> TaskResponse:
        self._busy = True
        status_code = 0
        increment_request = False
        response = None
        html = ""
        html_snippet = ""

        try:
            if not await self._ensure_connected():
                await self._schedule_refresh("ensure connection failure")
                raise ConnectionError(
                    f"Cannot connect to browser {self.profile_uuid}"
                )

            logger.info(f"Обработка запроса profile={self.profile_uuid} "
                        f"url={request.url}")

            if request.cookies:
                j_cookies = (json.loads(request.cookies)
                             if isinstance(request.cookies, str)
                             else request.cookies)
                await self.page.context.add_cookies(j_cookies)

            response = await self.page.goto(
                request.url,
                timeout=request.timeout * 1000,
                wait_until='domcontentloaded'
            )

            if request.selector:
                await self.page.wait_for_selector(
                    request.selector,
                    timeout=request.timeout * 1000
                )
                element = await self.page.query_selector(request.selector)
                html = await element.inner_html() if element else ""
            else:
                html = await self.page.content()

            cookies = {}
            for cookie in await self.page.context.cookies():
                cookies[cookie["name"]] = cookie["value"]

            status_code = response.status if response else 0
            result = TaskResponse(
                url=response.url if response else request.url,
                html=html,
                cookies=cookies,
                status_code=status_code
            )

            increment_request = True

            async with self._state_lock:
                if self._connection_error_count > 0:
                    logger.info(
                        f"Сброс счетчика ошибок подключения "
                        f"(было {self._connection_error_count}) profile={self.profile_uuid}"
                    )
                    self._connection_error_count = 0

            html_size = len(html)
            logger.info(
                f"Запрос выполнен profile={self.profile_uuid} "
                f"status={status_code} html_size={html_size} байт"
            )

            html_snippet = html[:5000] if len(html) > 5000 else html
            del html
            return result

        except Exception as e:
            error_msg = str(e).lower()
            is_connection_error = any(
                term in error_msg for term in [
                    'connection',
                    'websocket',
                    'browser',
                    'disconnected',
                    'target page',
                    'context or browser has been closed'
                ]
            )

            if is_connection_error:
                async with self._state_lock:
                    self._connection_error_count += 1

                logger.warning(
                    f"Обнаружена ошибка подключения #{self._connection_error_count} "
                    f"profile={self.profile_uuid}: {e}"
                )
                self._connected = False

                try:
                    await self._cleanup_connection()
                except Exception as cleanup_err:
                    logger.error(
                        f"Не удалось выполнить очистку после ошибки подключения "
                        f"profile={self.profile_uuid}: {cleanup_err}"
                    )

                if self._connection_error_count >= self._max_connection_errors:
                    logger.error(
                        f"Превышен порог ошибок подключения "
                        f"({self._connection_error_count} >= "
                        f"{self._max_connection_errors}) "
                        f"profile={self.profile_uuid}, планирование обновления"
                    )
                    await self._schedule_refresh(
                        f"connection errors: {self._connection_error_count}"
                    )
                else:
                    logger.info(
                        f"Количество ошибок подключения: "
                        f"{self._connection_error_count}/{self._max_connection_errors}, "
                        f"продолжение без обновления profile={self.profile_uuid}"
                    )

            logger.error(f"Запрос не удался profile={self.profile_uuid} "
                         f"url={request.url} ошибка={e}")
            raise
        finally:
            should_recover = False
            async with self._state_lock:
                self._busy = False
                if increment_request:
                    self._request_count += 1

                if (
                    self._request_count >= self.max_request_count
                    and not self._refreshing
                ):
                    self._refreshing = True
                    self._refresh_requested = True
                    logger.info(
                        f"Браузер достиг максимального количества запросов "
                        f"(текущее={self._request_count}, макс={self.max_request_count}); планирование обновления profile={self.profile_uuid}"
                    )

                if status_code == 403 and not self._broken:
                    self._broken = True
                    self._recovering = True
                    should_recover = True
                    logger.warning(
                        f"Браузер помечен как сломанный из-за ошибки 403 "
                        f"profile={self.profile_uuid}")

                logger.debug(
                    f"Браузер освобожден profile={self.profile_uuid} "
                    f"(broken={self._broken}, recovering={self._recovering})"
                )

                if html_snippet and not self._broken:
                    if self.is_captcha_html(html_snippet):
                        self._broken = True
                        self._recovering = True
                        should_recover = True
                        logger.warning(
                            f"Браузер помечен как сломанный из-за капчи в HTML "
                            f"profile={self.profile_uuid} url={request.url} snippet_size={len(html_snippet)}"
                        )

                if response and self.page and not self._broken:
                    try:
                        current_url = self.page.url
                        if self.is_captcha_response(current_url):
                            self._broken = True
                            self._recovering = True
                            should_recover = True
                            logger.warning(
                                f"Браузер помечен как сломанный из-за капчи в URL "
                                f"profile={self.profile_uuid} requested={request.url} actual={current_url}"
                            )
                    except Exception as url_err:
                        logger.debug(
                            f"Не удалось проверить URL страницы profile={self.profile_uuid}: {url_err}"
                        )

            if should_recover:
                if self.on_captcha_callback:
                    try:
                        asyncio.create_task(
                            self.on_captcha_callback(self)
                        )
                    except Exception as e:
                        logger.error(
                            f"Ошибка вызова callback капчи profile={self.profile_uuid}: {e}"
                        )
                else:
                    task = asyncio.create_task(
                        self._recover_broken_browser_wrapper()
                    )
                    task.add_done_callback(
                        lambda t: logger.debug(
                            f"Задача восстановления завершена profile={self.profile_uuid}"
                        ) if not t.cancelled() else None
                    )

    @staticmethod
    def is_captcha_response(url: str):
        """Проверить содержит ли URL паттерны капчи.

        Использует регулярные выражения для обнаружения известных паттернов капчи в URL.

        Args:
            url: URL для проверки.

        Returns:
            True если найдены паттерны капчи, False в противном случае.
        """
        captcha_patterns = [
            r"/exhkqyad",
            r"/xpvnsulc",
        ]
        for pattern in captcha_patterns:
            if re.search(pattern, url):
                logger.warning(
                    "🔍 Captcha pattern '%s' found in URL: %s",
                    pattern,
                    url
                )
                return True
        return False

    @staticmethod
    def is_captcha_html(html: str) -> bool:
        """Проверить содержит ли HTML индикаторы капчи.

        Использует регулярные выражения для поиска паттернов капчи в HTML-коде,
        включая servicepipe.ru и специальные ID фреймов.

        Args:
            html: HTML-код для проверки.

        Returns:
            True если найдены индикаторы капчи, False в противном случае.
        """
        captcha_indicators = [
            r'servicepipe\.ru',      # ServicePipe captcha service
            r'/xpvnsulc/',           # Captcha path in HTML
            r'/exhkqyad',            # Alternative captcha path
            r'id_captcha_frame',     # Captcha frame ID
            r'back_location=',       # Redirect parameter
            r'request_datetime=',    # Captcha request params
        ]

        for pattern in captcha_indicators:
            if re.search(pattern, html, re.IGNORECASE):
                logger.warning(
                    "🔍 Captcha indicator '%s' found in HTML",
                    pattern
                )
                return True
        return False

    async def close(self) -> None:
        """Закрыть браузер и очистить все ресурсы.

        Выполняет полную очистку браузера:
        - Очищает cookies и кеш через CDP
        - Закрывает все страницы и контексты
        - Останавливает Playwright
        - Сбрасывает все внутренние флаги
        """
        async with self._state_lock:
            if self._broken or self._recovering:
                logger.warning(
                    f"Закрытие браузера в сломанном/восстанавливающемся "
                    f"состоянии profile={self.profile_uuid}"
                )

            self._connected = False
            self._busy = False
            self._broken = False
            self._recovering = False
            self._refreshing = False
            self._refresh_requested = False
            self._request_count = 0
            self._connection_error_count = 0

            browser_ref = self.browser
            playwright_ref = self.playwright

        try:
            if browser_ref:
                contexts = browser_ref.contexts
                total_pages = 0

                if contexts and contexts[0].pages:
                    first_page = contexts[0].pages[0]
                    if not first_page.is_closed():
                        cdp = None
                        try:
                            cdp = await contexts[0].new_cdp_session(
                                first_page
                            )
                            await cdp.send('Network.clearBrowserCache')
                            await cdp.send('Network.clearBrowserCookies')
                            logger.info(
                                f"Очищены cache/cookies браузера profile={self.profile_uuid}"
                            )
                        except Exception as e:
                            logger.debug(
                                f"Очистка CDP при закрытии не удалась "
                                f"profile={self.profile_uuid}: {e}"
                            )
                        finally:
                            if cdp:
                                try:
                                    await cdp.detach()
                                except Exception:
                                    pass

                for context in contexts:
                    pages = context.pages
                    total_pages += len(pages)
                    try:
                        await context.clear_cookies()
                    except Exception as e:
                        logger.debug(
                            f"Не удалось очистить cookies контекста profile={self.profile_uuid}: {e}"
                        )

                    for page in pages:
                        try:
                            if not page.is_closed():
                                await page.close()
                        except Exception as e:
                            logger.debug(
                                f"Не удалось закрыть страницу profile={self.profile_uuid}: {e}"
                            )

                logger.info(
                    f"Закрыто {total_pages} страниц из {len(contexts)} "
                    f"контекстов profile={self.profile_uuid}"
                )

                try:
                    await browser_ref.close()
                except Exception as e:
                    logger.debug(
                        f"Ошибка закрытия браузера profile={self.profile_uuid}: {e}"
                    )

            if playwright_ref:
                try:
                    await playwright_ref.stop()
                except Exception as e:
                    logger.debug(
                        f"Ошибка остановки playwright profile={self.profile_uuid}: {e}"
                    )

            self.browser = None
            self.playwright = None
            self.page = None

            logger.info(f"Очистка браузера завершена profile={self.profile_uuid}")
        except Exception as e:
            logger.error(f"Ошибка закрытия браузера profile={self.profile_uuid} ошибка={e}")
