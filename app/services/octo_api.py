import asyncio
from typing import Any, Dict, Optional

import httpx

from app.core.logger import logger
from app.core.octo import OctoConfig


class OctoAPI:
    """Клиент для взаимодействия с API OctoBrowser.

    Управляет HTTP-соединениями, запусками и остановками профилей браузера.
    """

    def __init__(self):
        """Инициализация клиента OctoAPI."""
        self.api_url_local = OctoConfig.api_url_local
        self.token = {"X-Octo-Api-Token": OctoConfig.token}
        self.headers = {'Content-Type': 'application/json'}
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        """Получить или создать HTTP клиент с пулом соединений.

        Returns:
            HTTP клиент с настроенным пулом соединений.
        """
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=60,
                limits=httpx.Limits(
                    max_keepalive_connections=10,
                    max_connections=20
                )
            )
        return self._client

    async def _request(
        self, method: str,
        endpoint: str,
        json_data: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        max_retries: int = 3
    ) -> Optional[Dict[str, Any]]:
        """Выполнить HTTP запрос с повторными попытками.

        Args:
            method: HTTP метод (GET, POST и т.д.).
            endpoint: URL эндпоинта.
            json_data: JSON данные для отправки.
            headers: HTTP заголовки.
            max_retries: Максимальное количество попыток.

        Returns:
            JSON ответ или None при ошибке.
        """
        client = await self._get_client()

        for attempt in range(max_retries):
            try:
                response = await client.request(
                    method.upper(),
                    endpoint,
                    headers=headers,
                    json=json_data,
                )

                response.raise_for_status()
                logger.info(f"Response data={response.json()}")
                return response.json()
            except httpx.HTTPStatusError as e:
                logger.warning(
                    f"HTTP error method={method} endpoint={endpoint} "
                    f"status={getattr(e.response, 'status_code', None)} error={e}"
                )
                return None
            except httpx.RequestError as e:
                if attempt < max_retries - 1:
                    logger.warning(
                        f"Request error (retry {attempt + 1}/{max_retries}) "
                        f"method={method} endpoint={endpoint} error={type(e).__name__}"
                    )
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue

                logger.error(
                    f"Request error method={method} endpoint={endpoint} "
                    f"error={e} type_error={type(e).__name__}"
                )
                return None
        return None

    async def start_profile(
        self, profile_uuid: str
    ) -> Optional[Dict[str, Any]]:
        """Запустить профиль браузера OctoBrowser.

        Args:
            profile_uuid: UUID профиля для запуска.

        Returns:
            Данные запущенного профиля включая ws_endpoint или None при ошибке.
        """
        json_data = {
            "uuid": profile_uuid,
            "headless": False,
            "debug_port": True,
            "timeout": 60,
            "only_local": True,
            "flags": [
                "--remote-debugging-address=0.0.0.0",
                "--start-maximized",
                "--disable-backgrounding-occluded-windows",
                (
                    "--disable-features="
                    "CalculateNativeWinOcclusion,OptimizationGuide"
                )
            ],
        }
        try:
            endpoint = (
                f"{OctoConfig.api_url_local}"
                f"{OctoConfig.post_start_profile}"
            )
            response = await self._request(
                "POST",
                endpoint,
                json_data=json_data,
                headers=self.headers
            )
        except Exception as e:
            logger.error(
                f"Exception starting profile_uuid={profile_uuid} error={e}")
            return None
        if response and response.get("ws_endpoint"):
            logger.info(f"Profile started profile_uuid={profile_uuid}")
            return response
        else:
            logger.error(f"Failed to start profile_uuid={profile_uuid}")
            return None

    async def stop_profile(self, profile_uuid: str) -> bool:
        """Остановить профиль браузера OctoBrowser.

        Args:
            profile_uuid: UUID профиля для остановки.

        Returns:
            True если профиль успешно остановлен, иначе False.
        """
        json_data = {"uuid": profile_uuid}
        try:
            logger.info(f"Request STOP_PROFILE headers ={self.headers}")
            response = await self._request(
                "POST",
                f"{OctoConfig.api_url_local}{OctoConfig.post_stop_profile}",
                json_data=json_data,
                headers=self.headers
            )
        except Exception as e:
            logger.error(
                f"Exception stopping profile_uuid={profile_uuid} error={e}")
            return False
        if response.get('msg') == 'Profile stopped':
            logger.info(f"Profile stopped profile_uuid={profile_uuid}")
            return True
        return False

    async def force_stop_profile(self, profile_uuid: str) -> bool:
        """Принудительно остановить профиль браузера OctoBrowser.

        Args:
            profile_uuid: UUID профиля для принудительной остановки.

        Returns:
            True если профиль успешно остановлен, иначе False.
        """
        endpoint = OctoConfig.force_stop_profile.format(uuid=profile_uuid)
        try:
            headers = self.headers.copy()
            headers.update(self.token)
            logger.info(f"Request STOP_FORCE headers={headers}")
            response = await self._request(
                "POST",
                endpoint,
                headers=headers,
            )
        except Exception as e:
            logger.error(
                f"Exception force stopping profile_uuid={profile_uuid} error={e}"
            )
            return False

        if not response:
            logger.warning(
                f"Force stop returned empty response profile_uuid={profile_uuid}"
            )
            return False

        success = response.get("success")
        message = response.get("msg")

        if success is True or (
            isinstance(message, str) and "Profile stopped" == message
        ):
            logger.info(f"Force stopped profile_uuid={profile_uuid}")
            return True

        logger.warning(
            f"Force stop failed profile_uuid={profile_uuid} response={response}"
        )
        return False

    async def list_active_profiles(self) -> list[Dict[str, Any]]:
        """Получить список активных профилей браузера.

        Returns:
            Список активных профилей или пустой список при ошибке.
        """
        try:
            endpoint = (
                f"{OctoConfig.api_url_local}"
                f"{OctoConfig.get_lst_active_profiles}"
            )
            response = await self._request(
                "GET",
                endpoint,
                headers=self.headers
            )
        except Exception as e:
            logger.error(f"Exception fetching active profiles error={e}")
            return []

        if isinstance(response, list):
            logger.info(f"Fetched {len(response)} active profiles")
            return response
        else:
            logger.info("No active profiles found")
            return []

    async def get_profile(self, profile_uuid: str) -> Optional[Dict[str, Any]]:
        """Получить информацию о профиле по UUID.

        Args:
            profile_uuid: UUID профиля.

        Returns:
            Данные профиля или None при ошибке.
        """
        url = OctoConfig.get_profile.format(uuid=profile_uuid)
        try:
            headers = self.headers.copy()
            headers.update(self.token)
            response = await self._request("GET", url, headers=headers)
        except Exception as e:
            logger.error(f"Exception fetching profile id={profile_uuid} error={e}")
            return None
        if response is not None:
            if response.get('success') is True:
                logger.info(
                    f"Fetched profile id={profile_uuid}, "
                    f"success: {response.get('success')}")
                return response.get('data')
            else:
                logger.error(
                    f"Failed to fetch profile id={profile_uuid}, "
                    f"success: {response.get('success')}")

    async def get_profiles(self) -> Optional[Dict[str, Any]]:
        """Получить список всех профилей.

        Returns:
            Словарь с данными профилей или None при ошибке.
            Пример структуры возвращаемых данных:
            [
                {"uuid": "4bbdc824762342f485bed4968533b28a"},
                {"uuid": "4565940d5b9b41f99341fae6f5f3d855"},
                {"uuid": "ded609bdffaa4a6582b1b1d78454d28e"},
                {"uuid": "abfe707260e74e9aaa1ab7ca0df80caa"},
            ]
        """
        try:
            headers = self.headers.copy()
            headers.update(self.token)
            response = await self._request("GET",
                                           OctoConfig.get_profiles,
                                           headers=headers)
        except Exception as e:
            logger.error(f"Exception fetching profiles list error={e}")
            return None
        if response is not None:
            if response.get('success') is True:
                logger.info(f"Fetched profiles list, "
                            f"success: {response.get('success')}")
                return response.get('data')
            else:
                logger.error(
                    f"Failed to fetch profiles list, success: "
                    f"{response.get('success')}")
        else:
            logger.error("Failed to fetch profiles list, no response")
        return None

    async def get_profile_by_name(self, name=None) -> Optional[Dict[str, Any]]:
        """Получить профиль по имени.

        Args:
            name: Имя профиля для поиска.

        Returns:
            Данные профиля или None если профиль не найден.
        """
        if not name:
            logger.error("Name must be provided")
            return None

        try:
            headers = self.headers.copy()
            headers.update(self.token)
            response = await self._request(
                "GET",
                OctoConfig.get_profiles,
                headers=headers)
        except Exception as e:
            logger.error(f"Exception fetching profiles list error={e}")
            return None

        if response is not None and response.get('success') is True:
            profiles = response.get('data', [])
            for profile in profiles:
                if profile.get('title') == name:
                    logger.info(f"Found profile by name={name}")
                    return profile

    async def update_profile(
        self, profile_uuid: str, **kwargs
    ) -> Optional[Dict[str, Any]]:
        """Обновить профиль браузера.

        Args:
            profile_uuid: UUID профиля для обновления.
            **kwargs: Параметры для обновления профиля.

        Returns:
            Данные обновленного профиля или None.
        """
        pass

    async def close(self):
        """Закрыть HTTP клиент и освободить ресурсы."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            logger.info("HTTP client closed")
