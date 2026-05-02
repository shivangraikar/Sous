from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    photon_project_id: str = ""
    photon_project_secret: str = ""
    photon_api_base: str = "https://spectrum.photon.codes"
    photon_from_number: str = ""
    bridge_url: str = "http://127.0.0.1:8001"

    gmi_api_key: str = ""
    gmi_api_base: str = "https://api.gmi-serving.com/v1"
    gmi_video_base: str = "https://console.gmicloud.ai/api/v1/ie/requestqueue/apikey"
    gmi_vision_model: str = "openai/gpt-4o-mini"
    gmi_chat_model: str = "openai/gpt-4o-mini"
    pixverse_model_id: str = "pixverse-v5.6-t2v"
    pixverse_duration_seconds: int = 5
    pixverse_aspect_ratio: str = "9:16"

    hydradb_api_key: str = ""
    hydradb_tenant_id: str = "sous"

    demo_mode: bool = False
    demo_video_url: str = ""
    demo_fridge_hash: str = ""
    log_level: str = "INFO"
    tz: str = "America/Los_Angeles"
    port: int = 8000


@lru_cache
def get_settings() -> Settings:
    return Settings()
