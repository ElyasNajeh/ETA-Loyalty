from ipaddress import ip_network
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    APP_NAME: str

    DATABASE_HOST: str
    DATABASE_PORT: int
    DATABASE_USER: str
    DATABASE_PASSWORD: SecretStr
    DATABASE_NAME: str

    REDIS_URL: str

    LOGIN_IP_MAX_ATTEMPTS: PositiveInt = 5
    LOGIN_IP_WINDOW_SECONDS: PositiveInt = 900
    LOGIN_IP_BLOCK_SECONDS: PositiveInt = 900
    LOGIN_ACCOUNT_MAX_ATTEMPTS: PositiveInt = 10
    LOGIN_ACCOUNT_WINDOW_SECONDS: PositiveInt = 900
    LOGIN_ACCOUNT_BLOCK_SECONDS: PositiveInt = 900

    SECRET_KEY: SecretStr

    ACCESS_TOKEN_EXPIRE_MINUTES: PositiveInt
    REFRESH_TOKEN_EXPIRE_DAYS: PositiveInt

    ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"

    CORS_ORIGINS: str = "http://localhost:5173"
    FORWARDED_ALLOW_IPS: str = ""
    API_DOCS_ENABLED: bool = True

    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "strict"

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @field_validator("CORS_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        for origin in value.split(","):
            origin = origin.strip()
            if not origin:
                continue
            parts = urlsplit(origin)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or parts.path
                or parts.query
                or parts.fragment
                or "*" in origin
            ):
                raise ValueError("CORS origins must be explicit HTTP or HTTPS origins.")
        return value

    @field_validator("FORWARDED_ALLOW_IPS")
    @classmethod
    def validate_forwarded_ips(cls, value: str) -> str:
        for entry in filter(None, (part.strip() for part in value.split(","))):
            if ip_network(entry, strict=False).prefixlen == 0:
                raise ValueError("Forwarded headers require specific trusted IP addresses or ranges.")
        return value

    @model_validator(mode="after")
    def validate_cookie_and_signing_settings(self) -> Self:
        if self.COOKIE_SAMESITE == "none" and not self.COOKIE_SECURE:
            raise ValueError("SameSite=None requires secure cookies.")
        key_length = len(self.SECRET_KEY.get_secret_value().encode("utf-8"))
        if not key_length or self.COOKIE_SECURE and key_length < int(self.ALGORITHM[2:]) // 8:
            raise ValueError("Set a non-empty JWT signing key of the required length.")
        return self

    @property
    def DATABASE_URL(self) -> URL:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.DATABASE_USER,
            password=self.DATABASE_PASSWORD.get_secret_value(),
            host=self.DATABASE_HOST,
            port=self.DATABASE_PORT,
            database=self.DATABASE_NAME,
        )

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()
        ]


settings = Settings()
