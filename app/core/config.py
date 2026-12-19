from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "VoiceForge AI"
    service_name: str = "voiceforge-ai"
    app_version: str = "0.1.0"
    environment: str = "development"
    debug: bool = False
    database_url: SecretStr | None = None


settings = Settings()
