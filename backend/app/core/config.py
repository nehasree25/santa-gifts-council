"""Environment-based application settings."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings are loaded from environment variables and the local .env file."""

    app_name: str = "Santa's Gift Council"
    debug: bool = True
    database_url: str = "sqlite:///./santa_gift_council.db"
    frontend_url: str = "http://localhost:5173"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"
    image_generation_enabled: bool = True
    image_generation_delay: float = 45
    image_request_timeout: float = 60
    image_rate_limit_max_retry_delay: float = 90

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
