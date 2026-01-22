from pydantic import BaseModel
from typing import Optional, Dict, Any


class TaskRequest(BaseModel):
    """Модель запроса на скрейпинг страницы.

    Attributes:
        url: URL страницы для загрузки.
        timeout: Таймаут загрузки в секундах.
        cookies: Куки для запроса (необязательно).
        selector: CSS селектор для ожидания элемента (необязательно).
    """
    url: str
    timeout: int = 10
    cookies: Optional[str] = None
    selector: Optional[str] = None


class TaskResponse(BaseModel):
    """Модель ответа с результатами скрейпинга.

    Attributes:
        url: URL загруженной страницы.
        html: HTML содержимое страницы.
        cookies: Куки полученные после загрузки.
        status_code: HTTP статус код ответа.
    """
    url: str
    html: str
    cookies: Dict[str, Any]
    status_code: int
