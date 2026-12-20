from uuid import UUID

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "VoiceForge AI"
    service_name: str = "voiceforge-ai"
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False
    database_url: SecretStr | None = None
    pool_size: int = Field(default=5, gt=0)
    max_overflow: int = Field(default=2, ge=0)
    pool_timeout: float = Field(default=5, gt=0, allow_inf_nan=False)
    pool_pre_ping: bool = True
    groq_api_key: SecretStr | None = None
    groq_model: str = ""
    tabletalk_agent_id: UUID | None = None


settings = Settings()
