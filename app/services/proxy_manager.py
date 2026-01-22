from itertools import cycle
import random
import os
from typing import Optional

import psycopg2
from dotenv import load_dotenv
from psycopg2 import sql
from psycopg2.extensions import connection, cursor
from app.core.logger import logger
from resources.project import ROOT_DIR

load_dotenv(os.path.join(ROOT_DIR, ".env"))


class ProxyDBConnector:
    """Коннектор для работы с базой данных прокси.

    Использует PostgreSQL для хранения и получения прокси-серверов.
    """

    def __init__(self):
        """Инициализация коннектора базы данных."""
        self.conn_params = {
            "host": os.getenv("DB_PROXY_HOST"),
            "port": os.getenv("DB_PROXY_PORT"),
            "dbname": os.getenv("DB_PROXY_NAME"),
            "user": os.getenv("DB_PROXY_USER"),
            "password": os.getenv("DB_PROXY_PASSWD"),
        }
        self.conn: Optional[connection] = None
        self.cursor: Optional[cursor] = None

    def __enter__(self):
        try:
            self.conn = psycopg2.connect(**self.conn_params)
            self.cursor = self.conn.cursor()
            logger.info("Успешно подключено к базе данных")
            return self
        except psycopg2.Error as e:
            logger.error(f"Failed to connect to database: {e}")
            raise ConnectionError("Failed to connect to database") from e

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.cursor:
            try:
                self.cursor.close()
            except Exception as e:
                logger.error(f"Failed to close cursor: {e}")
        if self.conn:
            try:
                self.conn.close()
            except Exception as e:
                logger.error(f"Failed to close connection: {e}")

        logger.info("Подключение к базе данных закрыто")

    def get_proxies_by_seller(self, seller: str):
        """Получить прокси по названию продавца.

        Args:
            seller: Название продавца прокси.

        Returns:
            Список кортежей (host, login, password).
        """
        try:
            select_query = sql.SQL(
                """
                SELECT host, login, password FROM proxies WHERE seller = %s
            """
            )
            self.cursor.execute(select_query, (seller,))
            proxies = self.cursor.fetchall()
            return proxies
        except psycopg2.Error as e:
            logger.error(f"Failed to select proxies for seller {seller}: {e}")
            self.conn.rollback()

    def get_all_proxies(self, exclude_seller: str = None):
        """Получить все прокси с возможностью исключения продавца.

        Args:
            exclude_seller: Название продавца для исключения.

        Returns:
            Список кортежей (host, login, password, seller).
        """
        try:
            if exclude_seller:
                select_query = sql.SQL(
                    "SELECT host, login, password, seller "
                    "FROM proxies WHERE seller != %s"
                )
                self.cursor.execute(select_query, (exclude_seller,))
            else:
                select_query = sql.SQL(
                    """
                    SELECT host, login, password, seller FROM proxies
                """
                )
                self.cursor.execute(select_query)
            proxies = self.cursor.fetchall()
            return proxies
        except psycopg2.Error as e:
            logger.error(f"Failed to select proxies: {e}")
            self.conn.rollback()


class ProxyManager:
    """Менеджер для управления прокси-серверами.

    Обеспечивает ротацию прокси в циклическом порядке.
    """

    def __init__(self):
        """Инициализация менеджера прокси."""
        self.proxies = self.get_http_proxies()
        random.shuffle(self.proxies)
        self.proxies = cycle(self.proxies)

    @classmethod
    def get_http_proxies(cls):
        """Получить HTTP прокси из базы данных.

        Returns:
            Список строк в формате 'login:password@host:port'.
        """
        with ProxyDBConnector() as connector:
            proxies = connector.get_proxies_by_seller("proxys.io")
            # login:password@host:port
            proxies = [f"{proxy[1]}:{proxy[2]}@{proxy[0]}" for proxy in proxies]
            return proxies

    def get_proxy(self) -> str:
        return next(self.proxies)
