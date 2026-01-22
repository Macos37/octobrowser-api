from dataclasses import dataclass
from dotenv import load_dotenv
import os

load_dotenv()


@dataclass(frozen=True)
class OctoConfig:
    """Конфигурация для взаимодействия с API OctoBrowser.

    Содержит URL-адреса эндпоинтов и токен аутентификации.
    """
    ws: str = "http://127.0.0.1:49787"
    api_url_local: str = "http://localhost:58888"
    token: str = os.getenv("TOKEN", "")
    get_lst_active_profiles: str = "/api/profiles/active"
    post_start_profile: str = "/api/profiles/start"
    post_stop_profile: str = "/api/profiles/stop"

    get_profiles: str = (
        "https://app.octobrowser.net/api/v2/automation/profiles"
        "?page_len=100&page=0"
        "&fields=title,description,proxy,start_pages,tags,status,"
        "last_active,version,storage_options,created_at,updated_at"
        "&ordering=active"
    )

    create_profile: str = (
        "https://app.octobrowser.net/api/v2/automation/profiles"
    )

    delete_profiles: str = (
        "https://app.octobrowser.net/api/v2/automation/profiles"
    )

    get_profile: str = (
        "https://app.octobrowser.net/api/v2/automation/profiles/{uuid}"
    )

    update_profile: str = (
        "https://app.octobrowser.net/api/v2/automation/profiles/{uuid}"
    )

    force_stop_profile: str = (
        "https://app.octobrowser.net/api/v2/automation/profiles/{uuid}/force_stop"
    )
