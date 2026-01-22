import os
from typing import Dict, List

from pydantic import Field, field_validator, ValidationError
from pydantic_settings import BaseSettings

from app.resources.project import ROOT_DIR
from app.resources.proxy_urls import proxy_urls


def _default_proxy_urls() -> Dict[str, List[str]]:
    """Возвращает копию словаря proxy URLs,
    чтобы Settings не разделяли изменяемое состояние.
    """
    return {provider: list(urls) for provider, urls in proxy_urls.items()}


class Settings(BaseSettings):
    """Класс настроек приложения. Загружает конфигурацию из .env файла."""
    # host: str = '0.0.0.0'
    host: str = '127.0.0.1'
    port: int = 8085
    log_level: str = "info"
    auth_token: str = Field(..., description="API authentication token")
    count_workers: int = 50
    proxy_rotation_interval: int = 30  # seconds
    proxy_rotation_urls: dict = Field(
        default_factory=_default_proxy_urls,
        description="Proxy rotation URLs",
    )

    @field_validator('auth_token')
    @classmethod
    def validate_auth_token(cls, v: str) -> str:
        """Проверяет что AUTH_TOKEN не пустой."""
        if not v or v.strip() == '':
            raise ValueError(
                "❌ ОШИБКА: Переменная AUTH_TOKEN не задана в .env файле! "
                "Добавьте строку AUTH_TOKEN=your_token_here в файл app/.env"
            )
        return v

    @field_validator('count_workers')
    @classmethod
    def validate_count_workers(cls, v: int) -> int:
        """Проверяет что количество воркеров положительное."""
        if v <= 0:
            raise ValueError(
                f"❌ ОШИБКА: count_workers должен быть положительным "
                f"числом, получено: {v}"
            )
        if v > 100:
            raise ValueError(
                f"⚠️ ПРЕДУПРЕЖДЕНИЕ: count_workers={v} слишком большое "
                f"значение. Рекомендуется использовать не более 100 "
                f"браузеров."
            )
        return v

    @field_validator('port')
    @classmethod
    def validate_port(cls, v: int) -> int:
        """Проверяет что порт в допустимом диапазоне."""
        if not (1 <= v <= 65535):
            raise ValueError(
                f"❌ ОШИБКА: Порт должен быть в диапазоне "
                f"1-65535, получено: {v}"
            )
        return v

    class Config:
        env_file = os.path.join(ROOT_DIR, '.env')
        env_file_encoding = 'utf-8'
        extra = 'ignore'


try:
    settings = Settings()
except ValidationError as e:
    print("=" * 80)
    print("❌ ОШИБКА КОНФИГУРАЦИИ:")
    print("=" * 80)
    for error in e.errors():
        field = error['loc'][0]
        msg = error['msg']
        print(f"\n🔸 Поле: {field}")
        print(f"   Ошибка: {msg}")
    print("\n" + "=" * 80)
    msg1 = "📝 Проверьте файл app/.env и убедитесь что все необходимые"
    msg2 = " переменные заданы:"
    print(msg1 + msg2)
    print("   - AUTH_TOKEN (обязательно)")
    print("   - TOKEN (для OctoBrowser API, опционально)")
    print("   - count_workers (по умолчанию: 50)")
    print("   - port (по умолчанию: 8085)")
    print("=" * 80)
    raise SystemExit(1)

