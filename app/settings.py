from pathlib import Path
from urllib.parse import quote

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[1] / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    api_host: str
    api_port: int = Field(ge=1, le=65535)
    api_key: SecretStr = Field(min_length=1)

    postgres_host: str
    postgres_port: int = Field(ge=1, le=65535)
    postgres_db: str
    postgres_user: str
    postgres_password: SecretStr
    database_url: SecretStr | None = None

    rabbitmq_host: str
    rabbitmq_port: int = Field(ge=1, le=65535)
    rabbitmq_default_user: str
    rabbitmq_default_pass: SecretStr
    rabbitmq_url: SecretStr | None = None

    gateway_delay_min: float = Field(ge=0)
    gateway_delay_max: float = Field(ge=0)
    gateway_success_rate: float = Field(ge=0, le=1)
    webhook_timeout: float = Field(gt=0)
    outbox_poll_interval: float = Field(gt=0)
    outbox_retry_interval: float = Field(gt=0)
    broker_publish_timeout: float = Field(gt=0)

    @model_validator(mode="after")
    def check_gateway_delays(self):
        if self.gateway_delay_max < self.gateway_delay_min:
            raise ValueError("GATEWAY_DELAY_MAX must be >= GATEWAY_DELAY_MIN")
        return self

    def postgres_dsn(self) -> str | URL:
        if self.database_url is not None:
            return self.database_url.get_secret_value()
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    def rabbitmq_dsn(self) -> str:
        if self.rabbitmq_url is not None:
            return self.rabbitmq_url.get_secret_value()
        user = quote(self.rabbitmq_default_user, safe="")
        password = quote(self.rabbitmq_default_pass.get_secret_value(), safe="")
        return f"amqp://{user}:{password}@{self.rabbitmq_host}:{self.rabbitmq_port}/"


settings = Settings()
