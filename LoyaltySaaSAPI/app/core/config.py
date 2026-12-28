import re
from collections.abc import Callable
from ipaddress import ip_address, ip_network
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, Self
from urllib.parse import SplitResult, urlsplit

from pydantic import (
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)
from sqlalchemy import URL


API_V1_PREFIX = "/api/v1"
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Port = Annotated[int, Field(ge=1, le=65535)]
Attempts = Annotated[int, Field(ge=1, le=10000)]
RateSeconds = Annotated[int, Field(ge=1, le=604800)]
_COMPOSE_AND_UI_KEYS = {
    "LOYALTYSAAS_DEV_ENV_FILE",
    "LOYALTYSAAS_PROD_ENV_FILE",
    "POSTGRES_HOST_PORT",
    "ADMINER_HOST_PORT",
    "API_HOST_PORT",
    "UI_HOST_PORT",
    "VITE_API_URL",
    "VITE_API_PROXY_TARGET",
    "APPLE_CREDENTIALS_DIR",
    "GOOGLE_WALLET_CREDENTIALS_HOST_PATH",
    "COMPOSE_PROFILES",
}


def _url(value: str, schemes: set[str], *, credentials: bool = False) -> SplitResult:
    if any(character.isspace() for character in value) or "\\" in value:
        raise ValueError("URL contains invalid characters.")
    parts = urlsplit(value)
    if (
        parts.scheme not in schemes
        or not parts.hostname
        or parts.port == 0
        or (not credentials and parts.username is not None)
        or "#" in value
    ):
        raise ValueError("Use an explicit URL with a supported scheme and host.")
    return parts


def _absolute_path(value: str) -> str:
    path = PurePosixPath(value) if value.startswith("/") else Path(value)
    if (
        not path.is_absolute()
        or ".." in path.parts
        or len(path.parts) < 2
        or "\0" in value
    ):
        raise ValueError("Use an absolute, non-root path without parent traversal.")
    return value


def _production_https(value: str) -> None:
    host = _url(value, {"https"}).hostname
    assert host is not None
    host = host.rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
        raise ValueError("Production public URLs cannot use localhost.")
    try:
        address = ip_address(host)
    except ValueError:
        return
    if address.is_loopback or address.is_unspecified:
        raise ValueError(
            "Production public URLs cannot use loopback or unspecified addresses."
        )


class Settings(BaseSettings):
    APP_NAME: NonEmpty
    APP_ENV: Literal["development", "production", "test"] = "development"
    PUBLIC_BASE_URL: str = "http://localhost:5173"

    DATABASE_HOST: NonEmpty
    DATABASE_PORT: Port
    DATABASE_USER: NonEmpty
    DATABASE_PASSWORD: SecretStr
    DATABASE_NAME: NonEmpty

    REDIS_URL: SecretStr

    LOGIN_IP_MAX_ATTEMPTS: Attempts = 5
    LOGIN_IP_WINDOW_SECONDS: RateSeconds = 900
    LOGIN_IP_BLOCK_SECONDS: RateSeconds = 900
    LOGIN_ACCOUNT_MAX_ATTEMPTS: Attempts = 10
    LOGIN_ACCOUNT_WINDOW_SECONDS: RateSeconds = 900
    LOGIN_ACCOUNT_BLOCK_SECONDS: RateSeconds = 900

    SECRET_KEY: SecretStr

    ACCESS_TOKEN_EXPIRE_MINUTES: Annotated[int, Field(ge=1, le=1440)]
    REFRESH_TOKEN_EXPIRE_DAYS: Annotated[int, Field(ge=1, le=365)]

    ALGORITHM: Literal["HS256", "HS384", "HS512"] = "HS256"
    JWT_ISSUER: NonEmpty | None = None
    JWT_AUDIENCE: NonEmpty | None = None

    CORS_ORIGINS: str = "http://localhost:5173"
    FORWARDED_ALLOW_IPS: str = ""
    API_DOCS_ENABLED: bool | None = None

    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "strict"
    UPLOAD_DIR: str = "/app/uploads"
    CUSTOMER_RECOVERY_TTL_SECONDS: Annotated[int, Field(ge=60, le=3600)] = 600

    BREVO_API_KEY: SecretStr | None = None
    BREVO_SENDER_EMAIL: EmailStr | None = None
    BREVO_SENDER_NAME: str = "ETA Technology"
    RECEIPT_COMPANY_NAME: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ] = "ETA Technology"
    RECEIPT_COMPANY_WEBSITE: str = "https://etatech.vercel.app/"
    RECEIPT_COMPANY_EMAIL: EmailStr = "eta.tech.sol@gmail.com"
    RECEIPT_COMPANY_PHONE: Annotated[
        str, StringConstraints(pattern=r"^\+[0-9 ()-]{7,24}$")
    ] = "+972 566080310"
    BREVO_LOGO_URL: str | None = None
    BREVO_DAILY_LIMIT: Annotated[int, Field(ge=1, le=300)] = 250
    MYMEMORY_ENABLED: bool = False
    MYMEMORY_ALLOW_PRODUCTION: bool = False
    MYMEMORY_CONTACT_EMAIL: EmailStr | None = None
    MYMEMORY_DAILY_BYTES: Annotated[int, Field(ge=1, le=50000)] = 4000
    MYMEMORY_USER_DAILY_BYTES: Annotated[int, Field(ge=1, le=50000)] = 2000

    APPLE_WALLET_ENABLED: bool = False
    APPLE_TEAM_ID: str | None = None
    APPLE_PASS_TYPE_ID: str | None = None
    APPLE_ORGANIZATION_NAME: str | None = "ETA Technology"
    APPLE_CERT_PATH: str | None = None
    APPLE_KEY_PATH: str | None = None
    APPLE_WWDR_CERT_PATH: str | None = None
    APPLE_ROOT_CERT_PATH: str | None = None
    APPLE_WEB_SERVICE_URL: str | None = None
    APPLE_TOKEN_ENCRYPTION_KEY: SecretStr | None = None
    APPLE_APNS_ENABLED: bool = False
    APPLE_APNS_HOST: str = "https://api.push.apple.com"

    GOOGLE_WALLET_ENABLED: bool = False
    GOOGLE_PROMOTIONAL_DELIVERY_ENABLED: bool = False
    APPLE_PROMOTIONAL_DELIVERY_ENABLED: bool = False
    GOOGLE_WALLET_BALANCE_NOTIFICATIONS: bool = False
    APPLE_WALLET_BALANCE_NOTIFICATIONS: bool = False
    GOOGLE_WALLET_ISSUER_ID: str | None = None
    GOOGLE_WALLET_CREDENTIALS_PATH: str | None = None
    GOOGLE_WALLET_PROJECT_ID: str | None = None
    GOOGLE_WALLET_ASSET_BASE_URL: str | None = None
    GOOGLE_WALLET_REQUEST_TIMEOUT_SECONDS: Annotated[
        float, Field(ge=2, le=10, allow_inf_nan=False)
    ] = 6

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_file_encoding="utf-8",
        extra="forbid",
        hide_input_in_errors=True,
    )

    @field_validator(
        "BREVO_API_KEY",
        "BREVO_SENDER_EMAIL",
        "BREVO_LOGO_URL",
        "MYMEMORY_CONTACT_EMAIL",
        mode="before",
    )
    @classmethod
    def blank_provider_setting(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("BREVO_LOGO_URL")
    @classmethod
    def validate_brevo_logo(cls, value: str | None) -> str | None:
        if value:
            _production_https(value)
            parts = _url(value, {"https"})
            if parts.query or parts.path in {"", "/"}:
                raise ValueError(
                    "Use a public HTTPS image URL without credentials or query parameters."
                )
            try:
                address = ip_address(parts.hostname or "")
            except ValueError:
                if "." not in (parts.hostname or "") or (parts.hostname or "").endswith(
                    (".local", ".internal")
                ):
                    raise ValueError(
                        "Use a publicly available email image host."
                    ) from None
            else:
                if not address.is_global:
                    raise ValueError("Use a publicly available email image host.")
        return value

    @field_validator("RECEIPT_COMPANY_WEBSITE")
    @classmethod
    def validate_receipt_website(cls, value: str) -> str:
        _production_https(value)
        if len(value) > 120 or _url(value, {"https"}).query:
            raise ValueError(
                "Provide a short public HTTPS website without a query string."
            )
        return value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: DotEnvSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource | Callable[[], dict[str, Any]], ...]:
        def shared_dotenv() -> dict[str, Any]:
            return {
                key: value
                for key, value in dotenv_settings().items()
                if key.upper() not in _COMPOSE_AND_UI_KEYS
            }

        return init_settings, env_settings, shared_dotenv, file_secret_settings

    @field_validator("CORS_ORIGINS")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        for origin in value.split(","):
            origin = origin.strip()
            if not origin:
                continue
            parts = _url(origin, {"http", "https"})
            if parts.path or "?" in origin or "*" in origin:
                raise ValueError("CORS origins must be explicit HTTP or HTTPS origins.")
        return value

    @field_validator("FORWARDED_ALLOW_IPS")
    @classmethod
    def validate_forwarded_ips(cls, value: str) -> str:
        entries = [part.strip() for part in value.split(",") if part.strip()]
        for entry in entries:
            if ip_network(entry, strict=False).prefixlen == 0:
                raise ValueError(
                    "Forwarded headers require specific trusted IP addresses or ranges."
                )
        return ",".join(entries)

    @field_validator("DATABASE_HOST")
    @classmethod
    def validate_database_host(cls, value: str) -> str:
        try:
            ip_address(value)
        except ValueError:
            if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", value):
                raise ValueError("Use a PostgreSQL host name or IP address.") from None
        return value

    @field_validator("REDIS_URL")
    @classmethod
    def validate_redis(cls, value: SecretStr) -> SecretStr:
        try:
            parts = _url(
                value.get_secret_value(), {"redis", "rediss"}, credentials=True
            )
            if "?" in value.get_secret_value() or not re.fullmatch(
                r"/?[0-9]*", parts.path
            ):
                raise ValueError
        except ValueError:
            raise ValueError(
                "Use a Redis URL with an optional numeric database path."
            ) from None
        return value

    @field_validator("PUBLIC_BASE_URL", "APPLE_APNS_HOST")
    @classmethod
    def validate_public_url(cls, value: str) -> str:
        _url(value, {"http", "https"})
        if "?" in value:
            raise ValueError("Base URLs cannot include a query.")
        return value

    @field_validator("UPLOAD_DIR")
    @classmethod
    def validate_upload_path(cls, value: str) -> str:
        return _absolute_path(value)

    @field_validator(
        "APPLE_TEAM_ID",
        "APPLE_PASS_TYPE_ID",
        "APPLE_ORGANIZATION_NAME",
        "APPLE_CERT_PATH",
        "APPLE_KEY_PATH",
        "APPLE_WWDR_CERT_PATH",
        "APPLE_ROOT_CERT_PATH",
        "APPLE_WEB_SERVICE_URL",
        "GOOGLE_WALLET_ISSUER_ID",
        "GOOGLE_WALLET_PROJECT_ID",
        "GOOGLE_WALLET_CREDENTIALS_PATH",
        "GOOGLE_WALLET_ASSET_BASE_URL",
        "JWT_ISSUER",
        "JWT_AUDIENCE",
        mode="before",
    )
    @classmethod
    def normalize_optional_fields(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_cookie_and_signing_settings(self) -> Self:
        if self.COOKIE_SAMESITE == "none" and not self.COOKIE_SECURE:
            raise ValueError("SameSite=None requires secure cookies.")
        secret = self.SECRET_KEY.get_secret_value()
        if len(secret.encode("utf-8")) < int(
            self.ALGORITHM[2:]
        ) // 8 or secret.lower().startswith(
            ("replace", "change_me", "changeme", "your_secret")
        ):
            raise ValueError("Set a unique JWT signing key of the required length.")
        password = self.DATABASE_PASSWORD.get_secret_value()
        if not password.strip():
            raise ValueError("A database password is required.")
        if self.APP_ENV == "production":
            if not self.COOKIE_SECURE:
                raise ValueError("Production requires secure cookies.")
            if self.API_DOCS_ENABLED:
                raise ValueError("Public API documentation is disabled in production.")
            if password.strip().lower() in {
                "postgres",
                "password",
                "changeme",
                "change_me",
                "replace_me",
                "admin",
                "development",
                "dev",
                "test",
            } or password.strip().lower().startswith(("replace_", "your_")):
                raise ValueError("Production requires a non-default database password.")
            for value in [self.PUBLIC_BASE_URL, *self.cors_origins]:
                _production_https(value)
        if self.APPLE_APNS_ENABLED and not self.APPLE_WALLET_ENABLED:
            raise ValueError("Apple APNs requires Apple Wallet to be enabled.")
        if self.APPLE_WALLET_ENABLED:
            if not re.fullmatch(
                r"[A-Z0-9]{10}", self.APPLE_TEAM_ID or ""
            ) or not re.fullmatch(
                r"pass\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
                self.APPLE_PASS_TYPE_ID or "",
            ):
                raise ValueError("Apple Wallet requires a valid team and Pass Type ID.")
            for path in (
                self.APPLE_CERT_PATH,
                self.APPLE_KEY_PATH,
                self.APPLE_WWDR_CERT_PATH,
                self.APPLE_ROOT_CERT_PATH,
            ):
                if not path:
                    raise ValueError("Apple Wallet requires signing credential paths.")
                _absolute_path(path)
            if not self.APPLE_TOKEN_ENCRYPTION_KEY or not self.APPLE_WEB_SERVICE_URL:
                raise ValueError(
                    "Apple Wallet requires a token encryption key and Web Service URL."
                )
            parts = _url(
                self.validate_public_url(self.APPLE_WEB_SERVICE_URL), {"http", "https"}
            )
            if parts.path.rstrip("/") != "/apple-wallet":
                raise ValueError("Apple Web Service URL must end with /apple-wallet.")
            if self.APP_ENV == "production":
                _production_https(self.APPLE_WEB_SERVICE_URL)
            if self.APPLE_APNS_HOST != "https://api.push.apple.com":
                raise ValueError(
                    "Wallet notifications require Apple's production APNs endpoint."
                )
        if self.GOOGLE_WALLET_ENABLED:
            if not re.fullmatch(r"[0-9]{1,24}", self.GOOGLE_WALLET_ISSUER_ID or ""):
                raise ValueError("Google Wallet requires a numeric issuer ID.")
            if not re.fullmatch(
                r"[a-z][a-z0-9-]{4,28}[a-z0-9]", self.GOOGLE_WALLET_PROJECT_ID or ""
            ):
                raise ValueError(
                    "Google Wallet requires a valid Google Cloud project ID."
                )
            if not self.GOOGLE_WALLET_CREDENTIALS_PATH:
                raise ValueError("Google Wallet requires a credential path.")
            _absolute_path(self.GOOGLE_WALLET_CREDENTIALS_PATH)
            if not self.GOOGLE_WALLET_ASSET_BASE_URL:
                raise ValueError(
                    "Google Wallet requires a public HTTPS asset base URL."
                )
            _production_https(
                self.validate_public_url(self.GOOGLE_WALLET_ASSET_BASE_URL)
            )
            _production_https(self.PUBLIC_BASE_URL)
        return self

    @property
    def docs_enabled(self) -> bool:
        return (
            self.API_DOCS_ENABLED
            if self.API_DOCS_ENABLED is not None
            else self.APP_ENV != "production"
        )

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
